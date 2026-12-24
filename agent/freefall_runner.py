"""Freefall 任务托管执行器。

负责：
1. 启动 D:/Freefall/brain/python/python.exe -I -B -m freefall.cli run；
2. 为每次远程任务分配独立临时 FREEFALL_DATA_DIR，避免混入本机历史未完成任务队列（tasks.sqlite），任务结束后自动清理；
3. 仅通过子进程内存环境变量注入 API Key、Base URL 与审批策略，绝不把明文 Key 写入磁盘；
4. 将显示器 display_id 准确映射为 Freefall 的 1-based 排序索引；
5. 流式解析执行步骤、结果状态（done/stopped/takeover/stuck/timeout/max_turns/unverified/asked/error）并输出准确中文提示，杜绝误报成功；
6. 拦截 Freefall 敏感操作确认行（[confirm] ... [y/N]），推送给手机审批并回写 stdin；
7. 收到急停指令或超时挂起时立即终止进程并调用 emergency_release()。
"""

from __future__ import annotations

import asyncio
import importlib.util
import os
import re
import shutil
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Awaitable, Callable
from urllib.parse import urlsplit

from .displays import list_displays

from .input_ctrl import emergency_release

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_RUNS_DIR = PROJECT_ROOT / "data" / "runs"
DEFAULT_TASK_DATA_ROOT = PROJECT_ROOT / "data" / "task_sessions"
DEFAULT_CONFIRM_TIMEOUT_S = 45.0
DEFAULT_TASK_TIMEOUT_S = 300.0

_TS_PREFIX = r"(?:\[\s*\d+(?:\.\d+)?\]\s+)?"
STEP_RE = re.compile(rf"^{_TS_PREFIX}cmd\s+(\d+)\.(\d+)\s+(.+)$")
CONFIRM_RE = re.compile(r"\[confirm\]\s+(.+?)\s+Run it\?\s*\[y/N\]", re.I)
RESULT_RE = re.compile(rf"^{_TS_PREFIX}result:\s+(.+)$")
RESULT_LINE_RE = re.compile(
    rf"^{_TS_PREFIX}result:\s+(done|asked|unverified|max_turns|timeout|stopped|stuck|error)\b(.*)$",
    re.I,
)
RESULT_BODY_RE = re.compile(r"^\s+after\s+(\d+)\s+turn\(s\),\s+(\d+)\s+command\(s\)(.*)$", re.I)
UNVERIFIED_WHY_RE = re.compile(rf"^{_TS_PREFIX}why:\s+(.+)$", re.I)
TURN_RE = re.compile(rf"^{_TS_PREFIX}turn\s+(\d+):\s+frame\s+#\d+", re.I)
DENIED_RE = re.compile(rf"^{_TS_PREFIX}DENIED\s+(.+?):\s+(.+)$")
REFUSED_RE = re.compile(rf"^{_TS_PREFIX}REFUSED\s+(.+?):\s+(.+)$")
SKIPPED_RE = re.compile(rf"^{_TS_PREFIX}SKIPPED\s+(.+?):\s+(.+)$")
PROVIDER_ERR_RE = re.compile(rf"^{_TS_PREFIX}provider error:\s+(.+)$", re.I)


@dataclass
class ParsedResult:
    """Freefall CLI 最终 result 行结构化解析结果。"""

    status: str  # done | asked | unverified | max_turns | timeout | stopped | stuck | error
    raw: str  # "result: " 后的完整原文，供 done 状态保持与旧接口一致的摘要
    turns: int | None = None
    commands: int | None = None
    summary: str = ""
    error: str = ""


def resolve_display_index(display_id: int) -> int:
    """将 Windows DISPLAY 编号映射为 Freefall pick_display() 所需的 1-based 排序索引。"""
    try:
        displays = list_displays()
        for idx, d in enumerate(displays, start=1):
            if int(d.display_id) == int(display_id):
                return idx
    except Exception:
        pass
    return max(1, int(display_id or 1))


def _split_trailing_bracket(text: str) -> tuple[str, str]:
    """从行尾平衡括号中拆出 `[error]`，兼容内部嵌套 `[redacted]` 等括号片段。"""
    stripped = text.rstrip()
    if not stripped.endswith("]"):
        return stripped, ""
    depth = 0
    open_idx = -1
    for idx in range(len(stripped) - 1, -1, -1):
        ch = stripped[idx]
        if ch == "]":
            depth += 1
        elif ch == "[":
            depth -= 1
            if depth == 0:
                open_idx = idx
                break
    if open_idx == -1:
        return stripped, ""
    # Freefall cli.py 拼接格式为 ` [{result.error}]`，前面要么为空要么为空白字符
    if open_idx > 0 and not stripped[open_idx - 1].isspace():
        return stripped, ""
    return stripped[:open_idx].rstrip(), stripped[open_idx + 1 : -1].strip()


def parse_result_line(line: str) -> ParsedResult | None:
    """解析 Freefall CLI 的 `result:` 输出行，提取状态、轮数、命令数、摘要与错误信息。"""
    match = RESULT_LINE_RE.match(line.strip())
    if not match:
        return None
    status = match.group(1).lower()
    rest = match.group(2)
    raw = f"{status}{rest}".strip()

    turns: int | None = None
    commands: int | None = None
    summary = ""
    error = ""

    body = RESULT_BODY_RE.match(rest)
    if body:
        turns = int(body.group(1))
        commands = int(body.group(2))
        tail = body.group(3)
        if status == "unverified":
            marker = "; model claimed:"
            idx = tail.lower().find(marker)
            summary = tail[idx + len(marker) :].strip() if idx >= 0 else tail.lstrip(":; ").strip()
        elif status == "done":
            summary = tail[2:].strip() if tail.startswith(": ") else tail.lstrip(": ").strip()
        else:
            before, error = _split_trailing_bracket(tail)
            summary = before[2:].strip() if before.startswith(": ") else before.lstrip(": ").strip()
    else:
        before, error = _split_trailing_bracket(rest) if status != "done" else (rest, "")
        summary = before.lstrip(":; ").strip()

    return ParsedResult(
        status=status,
        raw=raw,
        turns=turns,
        commands=commands,
        summary=summary,
        error=error,
    )


def _format_stuck_message(parsed: ParsedResult) -> str:
    """将 Freefall `stuck` 状态格式化为准确中文说明，权限仅作为可能原因之一提示。"""
    err = parsed.error or parsed.summary
    lower = err.lower()
    if "every line was refused" in lower:
        return f"任务停滞：连续多轮动作被安全或模式规则拦截，未能执行有效操作（{err}）"
    actions = ""
    marker = "same actions:"
    pos = lower.find(marker)
    if pos >= 0:
        actions = err[pos + len(marker) :].strip()
    action_part = f"（{actions}）" if actions else ""
    return (
        f"任务停滞：连续重复相同操作仍无界面进展{action_part}，已自动停止"
        "（可能原因：目标坐标或焦点偏差、界面控件未响应，或目标窗口为管理员权限等）"
    )


def _format_unverified_message(parsed: ParsedResult) -> str:
    """将 Freefall `unverified` 状态格式化为明确未确认完成的中文提示。"""
    err = parsed.error or ""
    low = err.lower()
    if "changed nothing on screen" in low:
        reason = "最后一步操作未引起可见界面变化"
    elif "only drew on the screen" in low:
        reason = "仅绘制了屏幕标注，未执行实际点击或输入"
    elif "typing the same text again" in low:
        reason = "重复输入了与上一轮相同的文本"
    elif "held the screen" in low:
        reason = "屏幕画面被暂停，未能完成结果校验"
    elif "step_done" in low:
        reason = "最新屏幕画面未验证到预期结果"
    else:
        reason = err or "结果未通过画面校验"
    claimed = f"；模型自称：{parsed.summary}" if parsed.summary else ""
    return f"任务未通过完成校验：{reason}{claimed}"


def _classify_stopped_outcome(
    parsed: ParsedResult,
    *,
    confirm_outcome: str | None,
    last_confirm_reason: str,
    last_denied_reason: str,
    killswitch_esc: bool,
    saw_takeover: bool,
    saw_sendinput_error: bool,
) -> tuple[str, str]:
    """细分 Freefall `stopped` 的真实终止原因，区分人工接管/急停、审批拒绝/超时、安全拦截与执行失败。"""
    detail = "；".join(p for p in (parsed.summary, parsed.error) if p).strip()
    low = detail.lower()

    if "remote_duplicate_blocked" in low:
        return "aborted", "已拦截重复输入或回车，任务已停止。请核对首次操作结果，不会自动重试。"

    if killswitch_esc or "esc pressed twice" in low:
        return "aborted", "检测到本机连按两次 Esc 急停，任务已中止"

    if "user took over" in low or "interrupted by user input" in low:
        if "time limit" in low or "waiting for the user to be idle" in low:
            return "aborted", "检测到本机持续人工接管键鼠（等待空闲超时），任务已中止"
        return "aborted", "检测到本机人工接管键鼠，任务已自动中止"

    if confirm_outcome == "timeout" and ("denied" in low or "not confirmed" in low):
        reason = last_confirm_reason or detail
        suffix = f"：{reason}" if reason else ""
        return "failed", f"敏感操作审批超时（已自动拒绝），任务已中止{suffix}"

    if confirm_outcome == "rejected" and ("denied" in low or "not confirmed" in low):
        reason = last_confirm_reason or detail
        suffix = f"：{reason}" if reason else ""
        return "aborted", f"敏感操作审批已拒绝，任务已中止{suffix}"

    if "not sent again" in low:
        return "failed", "为防止重复发送，未获确认的二次发送已被拦截，任务已中止"

    if saw_sendinput_error or "sendinput failed" in low or "uipi" in low:
        return (
            "failed",
            "输入事件注入失败，任务已中止（可能原因：目标窗口为管理员权限触发系统 UIPI 隔离，或界面处于锁屏/受保护状态）",
        )

    if "target app is not in front" in low:
        return "failed", "目标应用未处于前台，为防误输入已拦截键盘操作并中止任务"

    if "screen capture failed" in low:
        return "failed", "屏幕画面采集失败，任务已中止（可能原因：系统锁屏、UAC 弹窗、安全桌面或采集受限）"

    if "ctrl+c" in low:
        return "aborted", "任务被本地中断（Ctrl+C）"

    if "denied" in low:
        reason = last_denied_reason or detail
        return "failed", f"操作被安全策略拦截，任务已中止：{reason}"

    if "failed" in low:
        return "failed", f"动作执行失败并中止：{detail}"

    if saw_takeover:
        return "aborted", f"任务已中止（受本机人工接管影响）：{detail or 'stopped'}"

    return "failed", f"任务已中止：{detail or 'stopped'}"


def classify_run_outcome(
    *,
    exit_code: int,
    parsed: ParsedResult | None,
    aborted: bool = False,
    timed_out: bool = False,
    confirm_outcome: str | None = None,
    last_confirm_reason: str = "",
    last_denied_reason: str = "",
    killswitch_esc: bool = False,
    saw_takeover: bool = False,
    saw_sendinput_error: bool = False,
    last_error_line: str = "",
    last_useful: str = "",
) -> tuple[str, str]:
    """将 Freefall 子进程退出码与流式解析状态映射为远程端最终 `(status, message)`。

    严格避免误报成功：仅当明确解析到 `result: done` 且进程退出码为 0 时才返回 `succeeded`；
    Freefall 对 `max_turns`、`asked`、dry-run `unverified` 同样可能返回退出码 0，这里统一判定为 `failed`。
    """
    if aborted:
        return "aborted", "已急停并释放键鼠"

    if timed_out:
        return "failed", "任务执行超时（超过最大等待时长），已强制中止并释放键鼠"

    if parsed is not None:
        if parsed.status == "done":
            if exit_code == 0:
                return "succeeded", parsed.raw or "任务已完成"
            return "failed", f"任务收尾异常（退出码 {exit_code}）：{parsed.raw}"

        if parsed.status == "stopped":
            return _classify_stopped_outcome(
                parsed,
                confirm_outcome=confirm_outcome,
                last_confirm_reason=last_confirm_reason,
                last_denied_reason=last_denied_reason,
                killswitch_esc=killswitch_esc,
                saw_takeover=saw_takeover,
                saw_sendinput_error=saw_sendinput_error,
            )

        if parsed.status == "stuck":
            return "failed", _format_stuck_message(parsed)

        if parsed.status == "timeout":
            return "failed", "任务执行超时（达到 Freefall 单次时长上限），已自动中止"

        if parsed.status == "max_turns":
            turns_txt = f"（已达 {parsed.turns} 轮上限）" if parsed.turns else "（已达最大轮次上限）"
            return "failed", f"任务未完成{turns_txt}，请检查当前屏幕状态、拆分步骤或调大步数后重试"

        if parsed.status == "unverified":
            return "failed", _format_unverified_message(parsed)

        if parsed.status == "asked":
            question = parsed.summary or "需要您进一步说明或操作"
            return "failed", f"任务未完成，AI 需要您进一步确认或补充：{question}"

        if parsed.status == "error":
            err = parsed.error or parsed.summary or last_error_line or last_useful
            low = err.lower()
            if "no frames captured" in low:
                return (
                    "failed",
                    "未采集到屏幕画面，任务失败（可能原因：锁屏、显示器不可用、安全桌面或采集权限受限）",
                )
            if "stopped sending the screen" in low:
                return "failed", f"屏幕画面中断，任务失败：{err}"
            return "failed", f"任务执行出错：{err or '未知错误'}"

    # 未解析到 result 行时的提前退出或启动失败场景
    if exit_code == 130:
        return "aborted", "任务被本地中断（Ctrl+C）"

    err_source = last_error_line or last_useful
    low = err_source.lower()
    if "another freefall agent is acting" in low:
        return "failed", "本机已有另一个 Freefall 任务正在执行，请先停止该任务后再试"
    if "without the input monitor" in low or "could not install" in low:
        return (
            "failed",
            "无法安装 Windows 键鼠监听钩子，实控模式已拒绝启动（可能原因：系统策略限制、安全软件拦截或当前会话权限受限）",
        )
    if "capture unavailable" in low:
        return "failed", f"屏幕采集初始化失败：{err_source}（可能处于锁屏或显示器不可用状态）"
    if "scripted model" in low:
        return "failed", "演示模型（fake）不支持实控模式，请切换到真实视觉模型或使用演练模式"
    if "sendinput failed" in low or "uipi" in low or saw_sendinput_error:
        return (
            "failed",
            "输入事件注入失败（可能原因：目标窗口为管理员权限触发系统 UIPI 隔离，或界面处于锁屏/受保护状态）",
        )
    if exit_code == 0:
        return "failed", f"任务提前结束且未返回明确完成结果：{last_useful or '无输出'}"
    return "failed", f"执行失败（退出码 {exit_code}）：{err_source or '未知错误'}"


class FreefallTaskRunner:
    """单设备互斥的 Freefall 执行托管器。"""

    def __init__(
        self,
        emit: Callable[[dict[str, Any]], Awaitable[None]],
        *,
        runs_dir: Path | None = None,
        task_data_root: Path | None = None,
        confirm_timeout_s: float = DEFAULT_CONFIRM_TIMEOUT_S,
        task_timeout_s: float | None = DEFAULT_TASK_TIMEOUT_S,
    ):
        self._emit = emit
        self._runs_dir = runs_dir if runs_dir is not None else DEFAULT_RUNS_DIR
        self._task_data_root = task_data_root if task_data_root is not None else DEFAULT_TASK_DATA_ROOT
        self._confirm_timeout_s = max(0.05, float(confirm_timeout_s))
        self._task_timeout_s = task_timeout_s
        self._proc: asyncio.subprocess.Process | None = None
        self._task_id: str | None = None
        self._pending_confirm: asyncio.Future[bool] | None = None
        self._task_data_dir: Path | None = None
        self._reset_run_state()

    def _reset_run_state(self) -> None:
        """重置单次任务执行期间的流式解析与状态追踪字段。"""
        self._aborted = False
        self._timed_out = False
        self._step_count = 0
        self._result_summary = ""
        self._parsed_result: ParsedResult | None = None
        self._awaiting_unverified_why = False
        self._confirm_outcome: str | None = None
        self._last_confirm_reason = ""
        self._last_denied_reason = ""
        self._killswitch_esc = False
        self._saw_takeover = False
        self._saw_sendinput_error = False
        self._last_error_line = ""
        self._current_timeout_s = self._task_timeout_s

    @property
    def active_task_id(self) -> str | None:
        return self._task_id

    def _prepare_task_data_dir(self, task_id: str) -> Path:
        """为本次远程任务创建独立数据目录，隔离 Freefall 的 tasks.sqlite，彻底避免混入旧任务队列。"""
        self._task_data_root.mkdir(parents=True, exist_ok=True)
        safe_id = re.sub(r"[^A-Za-z0-9_-]", "_", task_id)[:40] or "task"
        return Path(tempfile.mkdtemp(prefix=f"{safe_id}_", dir=self._task_data_root))

    def _cleanup_task_data_dir(self) -> None:
        """子进程退出后清理本次任务的临时 FREEFALL_DATA_DIR。"""
        data_dir = self._task_data_dir
        self._task_data_dir = None
        if data_dir is not None:
            shutil.rmtree(data_dir, ignore_errors=True)

    def _build_launch_spec(self, msg: dict[str, Any], task_data_dir: Path) -> tuple[list[str], dict[str, str], str]:
        """构造 Freefall CLI 启动参数与子进程隔离环境变量。

        关键隔离策略：
        1. 通过 `FREEFALL_DATA_DIR` 覆盖用户 `~/.config/freefall/config.toml` 中的共享 `data_dir`，
           使 `freefall.cli` 每次在空目录中创建全新 `tasks.sqlite`，不读取历史残留 `[queued]` 任务；
        2. 显式写入 `FREEFALL_CONFIRMATIONS`（开启审批时同步启用 `FREEFALL_RISK_CHECK=mutating`），
           避免本机 `config.toml` 中的 `confirmations = false` / `risk_check = "off"` 屏蔽远程审批开关；
        3. 仅在子进程内存中注入密钥与 Base URL，不落盘明文。
        """
        python_exe = sys.executable
        if importlib.util.find_spec("freefall") is None:
            raise RuntimeError("当前电脑未安装 Freefall AI 引擎；远程控屏、触控板、快捷应用、访客分享与弹幕仍可正常使用")

        self._runs_dir.mkdir(parents=True, exist_ok=True)
        display_idx = resolve_display_index(int(msg.get("display_id") or 1))
        mode = "live" if msg.get("mode") == "live" else "dry-run"
        confirmations = msg.get("confirmations") is not False

        cmd = [
            python_exe,
            "-I",
            "-B",
            "-u",
            "-X",
            "utf8",
            str(Path(__file__).with_name("guarded_cli.py")),
            "run",
            "--provider",
            str(msg["provider_spec"]),
            "--decider",
            "local",
            "--display",
            str(display_idx),
            "--max-turns",
            str(int(msg.get("max_turns") or 10)),
            "--runs-dir",
            str(self._runs_dir),
            "--text",
            str(msg["prompt"]),
        ]
        if mode == "live":
            cmd.extend(["--live", "--yes-live"])
        else:
            cmd.append("--dry-run")
        if not confirmations:
            cmd.append("--no-confirm")

        env = os.environ.copy()
        env["PYTHONUTF8"] = "1"
        env["PYTHONUNBUFFERED"] = "1"
        env["FREEFALL_DATA_DIR"] = str(task_data_dir)
        env["FREEFALL_CONFIRMATIONS"] = "1" if confirmations else "0"
        if confirmations:
            env["FREEFALL_RISK_CHECK"] = "mutating"

        raw_max_seconds = msg.get("max_seconds")
        if isinstance(raw_max_seconds, (int, float)) and raw_max_seconds > 0:
            env["FREEFALL_MAX_SECONDS"] = str(float(raw_max_seconds))

        key_env = str(msg.get("key_env") or "").strip()
        api_key = str(msg.get("api_key") or "").strip()
        if key_env and api_key:
            env[key_env] = api_key
        vendor = str(msg.get("vendor") or "").strip()
        base_url = str(msg.get("base_url") or "").strip()
        if vendor and base_url:
            env[f"FREEFALL_{vendor.upper().replace('-', '_')}_BASE_URL"] = base_url
            # 用户显式配置局域网/自建 HTTP 中转或 Ollama 时，允许 Freefall 使用明文 HTTP 地址
            if urlsplit(base_url).scheme == "http":
                env["FREEFALL_ALLOW_CLEARTEXT_BASE_URL"] = "1"

        return cmd, env, mode

    async def start(self, msg: dict[str, Any]) -> None:
        """异步拉起 Freefall 子进程执行自然语言指令。"""
        if self._task_id or (self._proc and self._proc.returncode is None):
            await self._emit(
                {"type": "task.done", "task_id": msg.get("task_id"), "status": "failed", "message": "已有任务正在运行"}
            )
            return

        self._reset_run_state()
        self._task_id = str(msg["task_id"])
        raw_timeout = msg.get("timeout_s")
        if isinstance(raw_timeout, (int, float)) and raw_timeout > 0:
            self._current_timeout_s = float(raw_timeout)

        try:
            self._task_data_dir = self._prepare_task_data_dir(self._task_id)
            cmd, env, mode = self._build_launch_spec(msg, self._task_data_dir)
        except Exception as exc:
            tid = self._task_id
            self._task_id = None
            self._cleanup_task_data_dir()
            await self._emit({"type": "task.done", "task_id": tid, "status": "failed", "message": f"启动准备失败：{exc}"})
            return

        await self._emit(
            {
                "type": "task.event",
                "task_id": self._task_id,
                "step": 0,
                "message": f"正在启动 Freefall（{mode} · {msg['provider_spec']}）",
            }
        )
        try:
            self._proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
                env=env,
            )
            asyncio.create_task(self._pump_output())
        except Exception as exc:
            tid = self._task_id
            self._task_id = None
            self._cleanup_task_data_dir()
            await self._emit({"type": "task.done", "task_id": tid, "status": "failed", "message": f"启动失败：{exc}"})

    async def _terminate_proc(self) -> None:
        """安全终止运行中的子进程，必要时强杀并回收退出码。"""
        proc = self._proc
        if proc is None or proc.returncode is not None:
            return
        try:
            proc.terminate()
            await asyncio.wait_for(proc.wait(), timeout=1.5)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
            try:
                await asyncio.wait_for(proc.wait(), timeout=1.5)
            except Exception:
                pass

    async def _read_chunk(self, deadline: float | None) -> bytes | None:
        """按可选总超时读取子进程输出块；超时返回 None 并标记 `_timed_out`。"""
        assert self._proc is not None and self._proc.stdout is not None
        if deadline is None:
            return await self._proc.stdout.read(256)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            self._timed_out = True
            return None
        try:
            return await asyncio.wait_for(self._proc.stdout.read(256), timeout=remaining)
        except asyncio.TimeoutError:
            self._timed_out = True
            return None

    async def _pump_output(self) -> None:
        """持续消费 Freefall 子进程输出，解析步骤/审批/结果并发送最终 task.done。"""
        assert self._proc is not None and self._proc.stdout is not None
        tid = self._task_id
        last_useful = "执行中"
        buf = bytearray()
        timeout_s = self._current_timeout_s
        deadline = (time.monotonic() + timeout_s) if (timeout_s is not None and timeout_s > 0) else None
        try:
            while True:
                chunk = await self._read_chunk(deadline)
                if chunk is None:
                    await self._terminate_proc()
                    await asyncio.to_thread(emergency_release)
                    break
                if not chunk:
                    break
                buf.extend(chunk)
                # 先逐行消费完整换行内容
                while b"\n" in buf:
                    raw_line, _, rest = buf.partition(b"\n")
                    buf = bytearray(rest)
                    line = raw_line.decode("utf-8", errors="replace").strip()
                    if line:
                        parsed = await self._handle_line(line, tid)
                        if parsed:
                            last_useful = parsed
                # 再检查缓冲尾部是否存在不换行的交互审批提示（如 "\n[confirm] ... [y/N] "）
                if b"[y/n]" in buf.lower():
                    pending_line = buf.decode("utf-8", errors="replace").strip()
                    buf.clear()
                    if pending_line:
                        parsed = await self._handle_line(pending_line, tid)
                        if parsed:
                            last_useful = parsed

            # 进程结束前冲刷残留尾部内容
            if buf and not self._timed_out:
                tail = buf.decode("utf-8", errors="replace").strip()
                if tail:
                    parsed = await self._handle_line(tail, tid)
                    if parsed:
                        last_useful = parsed

            try:
                code = await asyncio.wait_for(self._proc.wait(), timeout=5.0)
            except asyncio.TimeoutError:
                self._timed_out = True
                await self._terminate_proc()
                await asyncio.to_thread(emergency_release)
                code = self._proc.returncode if self._proc.returncode is not None else -1

            status, summary = classify_run_outcome(
                exit_code=code,
                parsed=self._parsed_result,
                aborted=self._aborted,
                timed_out=self._timed_out,
                confirm_outcome=self._confirm_outcome,
                last_confirm_reason=self._last_confirm_reason,
                last_denied_reason=self._last_denied_reason,
                killswitch_esc=self._killswitch_esc,
                saw_takeover=self._saw_takeover,
                saw_sendinput_error=self._saw_sendinput_error,
                last_error_line=self._last_error_line,
                last_useful=last_useful,
            )
        except Exception as exc:
            status, summary = "failed", f"运行异常：{exc}"
        finally:
            await self._terminate_proc()
            self._proc = None
            self._task_id = None
            if self._pending_confirm and not self._pending_confirm.done():
                self._pending_confirm.set_result(False)
            self._pending_confirm = None
            self._cleanup_task_data_dir()

        await self._emit(
            {"type": "task.done", "task_id": tid, "status": status, "step": self._step_count, "message": summary[:260]}
        )

    async def _handle_confirm(self, reason: str, task_id: str | None) -> str:
        """拦截敏感操作确认行，推送手机远程审批并在超时或急停时自动拒绝写回 stdin。"""
        loop = asyncio.get_running_loop()
        self._pending_confirm = loop.create_future()
        self._last_confirm_reason = reason
        timeout_int = max(1, int(round(self._confirm_timeout_s)))
        await self._emit(
            {
                "type": "task.confirm_request",
                "task_id": task_id,
                "reason": reason,
                "timeout_s": timeout_int,
            }
        )
        timed_out = False
        try:
            allow = await asyncio.wait_for(self._pending_confirm, timeout=self._confirm_timeout_s)
        except asyncio.TimeoutError:
            allow = False
            timed_out = True
        finally:
            self._pending_confirm = None

        if self._proc and self._proc.stdin and self._proc.returncode is None:
            try:
                self._proc.stdin.write(b"y\n" if allow else b"n\n")
                await self._proc.stdin.drain()
            except Exception:
                pass

        if self._aborted:
            verdict_txt = "任务已急停，取消待审批操作"
        elif timed_out:
            self._confirm_outcome = "timeout"
            verdict_txt = f"敏感操作审批超时（{timeout_int}秒未响应），已自动拒绝"
        elif allow:
            self._confirm_outcome = "approved"
            verdict_txt = "已远程放行敏感操作"
        else:
            self._confirm_outcome = "rejected"
            verdict_txt = "已拒绝敏感操作"

        await self._emit({"type": "task.event", "task_id": task_id, "step": self._step_count, "message": verdict_txt})
        return verdict_txt

    async def _handle_line(self, line: str, task_id: str | None) -> str:
        """解析单行 Freefall 输出，更新运行状态并上报可读中文事件。"""
        # 1. 敏感操作交互审批行
        m_conf = CONFIRM_RE.search(line)
        if m_conf and self._proc and self._proc.stdin:
            return await self._handle_confirm(m_conf.group(1).strip(), task_id)

        # 2. unverified 结果紧随其后的 why 行
        if self._awaiting_unverified_why:
            self._awaiting_unverified_why = False
            m_why = UNVERIFIED_WHY_RE.match(line)
            if m_why and self._parsed_result is not None:
                self._parsed_result.error = m_why.group(1).strip()
                msg = _format_unverified_message(self._parsed_result)
                await self._emit({"type": "task.event", "task_id": task_id, "step": self._step_count, "message": msg})
                return msg

        # 3. 最终 result 行
        parsed_res = parse_result_line(line)
        if parsed_res is not None:
            self._parsed_result = parsed_res
            self._result_summary = parsed_res.raw
            self._awaiting_unverified_why = parsed_res.status == "unverified"
            if parsed_res.status == "done":
                event_msg = f"结果：{parsed_res.raw}"
            else:
                _, event_msg = classify_run_outcome(
                    exit_code=0 if parsed_res.status in ("asked", "max_turns") else 1,
                    parsed=parsed_res,
                    confirm_outcome=self._confirm_outcome,
                    last_confirm_reason=self._last_confirm_reason,
                    last_denied_reason=self._last_denied_reason,
                    killswitch_esc=self._killswitch_esc,
                    saw_takeover=self._saw_takeover,
                    saw_sendinput_error=self._saw_sendinput_error,
                    last_error_line=self._last_error_line,
                )
            await self._emit(
                {"type": "task.event", "task_id": task_id, "step": self._step_count, "message": event_msg[:220]}
            )
            return event_msg

        # 4. 动作步骤行
        m_step = STEP_RE.match(line)
        if m_step:
            self._step_count += 1
            desc = f"执行动作：{m_step.group(3).strip()}"
            await self._emit({"type": "task.event", "task_id": task_id, "step": self._step_count, "message": desc})
            return desc

        # 5. 关键运行时状态与错误行（转换为清晰中文事件并记录状态标志）
        return await self._handle_status_line(line, task_id)

    async def _handle_status_line(self, line: str, task_id: str | None) -> str:
        """识别 Freefall 运行过程中的急停、人工接管、重复跳过、拦截、模型异常与轮次进展。"""
        lower = line.lower()

        if "sendinput failed" in lower or "uipi" in lower:
            self._saw_sendinput_error = True
            self._last_error_line = line[-180:]
            msg = "输入注入失败（可能受目标窗口权限/UIPI或界面状态影响）"
            await self._emit({"type": "task.event", "task_id": task_id, "step": self._step_count, "message": msg})
            return msg

        if "kill switch" in lower and "esc" in lower:
            self._killswitch_esc = True
            msg = "检测到本机连按两次 Esc 急停，正在中止任务"
            await self._emit({"type": "task.event", "task_id": task_id, "step": self._step_count, "message": msg})
            return msg

        if "interrupted: waiting for the user to be idle" in lower:
            self._saw_takeover = True
            msg = "检测到本机键鼠人工操作，暂停等待人工空闲..."
            await self._emit({"type": "task.event", "task_id": task_id, "step": self._step_count, "message": msg})
            return msg

        m_denied = DENIED_RE.match(line)
        if m_denied:
            self._last_denied_reason = f"{m_denied.group(1).strip()}（{m_denied.group(2).strip()}）"
            msg = f"操作被安全门拦截：{self._last_denied_reason}"
            await self._emit({"type": "task.event", "task_id": task_id, "step": self._step_count, "message": msg[:220]})
            return msg

        m_refused = REFUSED_RE.match(line)
        if m_refused:
            reason = f"{m_refused.group(1).strip()}（{m_refused.group(2).strip()}）"
            msg = f"动作被规则拒绝：{reason}"
            await self._emit({"type": "task.event", "task_id": task_id, "step": self._step_count, "message": msg[:220]})
            return msg

        m_skipped = SKIPPED_RE.match(line)
        if m_skipped:
            why = m_skipped.group(2).strip().lower()
            if "repeated" in why:
                msg = f"检测到重复动作无变化，已跳过：{m_skipped.group(1).strip()}"
            elif "stopped" in why:
                msg = f"任务已中止，跳过未发送动作：{m_skipped.group(1).strip()}"
            else:
                msg = f"已跳过动作：{m_skipped.group(1).strip()}（{m_skipped.group(2).strip()}）"
            await self._emit({"type": "task.event", "task_id": task_id, "step": self._step_count, "message": msg[:220]})
            return msg

        m_prov = PROVIDER_ERR_RE.match(line)
        if m_prov:
            detail = m_prov.group(1).strip()
            self._last_error_line = detail[-180:]
            msg = f"模型调用出错：{detail[:160]}"
            await self._emit({"type": "task.event", "task_id": task_id, "step": self._step_count, "message": msg})
            return msg

        if "trying this turn once more" in lower or "planning this turn once more" in lower:
            msg = "模型响应波动，正在自动重试当前轮次..."
            await self._emit({"type": "task.event", "task_id": task_id, "step": self._step_count, "message": msg})
            return msg

        m_turn = TURN_RE.match(line)
        if m_turn:
            msg = f"第 {m_turn.group(1)} 轮：正在分析屏幕并规划动作"
            await self._emit({"type": "task.event", "task_id": task_id, "step": self._step_count, "message": msg})
            return msg

        # 兜底捕获启动拒绝、采集不可用及其他关键报错，过滤底层噪声
        if any(
            k in lower
            for k in (
                "refusing --live",
                "capture unavailable",
                "could not install",
                "another freefall agent is acting",
                "error",
                "fail",
                "aborted",
                "kill switch",
                "posted:",
            )
        ):
            clean = line[-180:]
            if any(
                k in lower
                for k in (
                    "refusing --live",
                    "capture unavailable",
                    "could not install",
                    "another freefall agent is acting",
                    "error",
                    "fail",
                )
            ):
                self._last_error_line = clean
            await self._emit({"type": "task.event", "task_id": task_id, "step": self._step_count, "message": clean})
            return clean
        return ""

    def reply_confirm(self, allow: bool) -> None:
        """接收手机端回传的高危操作审批结果。"""
        if self._pending_confirm and not self._pending_confirm.done():
            self._pending_confirm.set_result(allow)

    async def abort(self) -> None:
        """最高优先级急停：立即终止 Freefall 进程并释放键鼠。"""
        self._aborted = True
        if self._pending_confirm and not self._pending_confirm.done():
            self._pending_confirm.set_result(False)
        await self._terminate_proc()
        await asyncio.to_thread(emergency_release)
