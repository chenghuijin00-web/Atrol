"""FreefallTaskRunner 独立隔离单元测试。

使用 Freefall 嵌入式 Python 运行，不操作实际桌面、不调用真实模型、不修改任何用户数据、不重启服务。
覆盖：
1. 独立 FREEFALL_DATA_DIR 队列隔离（验证与真实 freefall.config.load_config / TaskStore 联动且不污染旧队列）；
2. 审批开关与高危风控环境变量覆盖（覆盖本机 config.toml 中的 confirmations=false / risk_check=off）；
3. result 行解析与嵌套方括号（如 `type [redacted]`）提取；
4. 全部结束状态分类与中文提示（done / stopped / takeover / Esc x2 / UIPI / stuck / timeout / max_turns / unverified / asked / error / 无 result 静默退出 0）；
5. 权限问题仅作可能原因之一表述校验；
6. 交互式无换行 [confirm] 审批放行、拒绝、超时自动拒绝与急停、看门狗总超时、任务互斥及临时目录清理。
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import agent.freefall_runner as runner_mod
from agent.freefall_runner import (
    FreefallTaskRunner,
    classify_run_outcome,
    parse_result_line,
)


def _base_msg(**overrides) -> dict:
    msg = {
        "task_id": "tsk_unit_001",
        "prompt": "打开记事本并输入你好",
        "mode": "live",
        "display_id": 1,
        "max_turns": 6,
        "confirmations": False,
        "provider_spec": "deepseek:deepseek-flash",
        "vendor": "deepseek",
        "base_url": "https://api.deepseek.com",
        "key_env": "DEEPSEEK_API_KEY",
        "api_key": "sk-fake-test-key-never-on-disk",
    }
    msg.update(overrides)
    return msg


class TestResultParsingAndClassification(unittest.TestCase):
    """纯函数测试：result 行解析与状态映射，确保绝不误报成功且权限仅作可能性提示。"""

    def test_parse_real_stuck_with_nested_redacted_bracket(self) -> None:
        line = (
            "[ 24.133] result: stuck after 4 turn(s), 27 command(s) "
            "[skipped a third attempt at the same actions: click 523 638; press ctrl+n; type [redacted]]"
        )
        parsed = parse_result_line(line)
        self.assertIsNotNone(parsed)
        assert parsed is not None
        self.assertEqual(parsed.status, "stuck")
        self.assertEqual(parsed.turns, 4)
        self.assertEqual(parsed.commands, 27)
        self.assertEqual(
            parsed.error,
            "skipped a third attempt at the same actions: click 523 638; press ctrl+n; type [redacted]",
        )
        status, message = classify_run_outcome(exit_code=1, parsed=parsed)
        self.assertEqual(status, "failed")
        self.assertIn("任务停滞", message)
        self.assertIn("click 523 638; press ctrl+n; type [redacted]", message)
        self.assertIn("可能原因", message)
        self.assertIn("管理员权限", message)
        self.assertNotIn("必然", message)

    def test_parse_ignores_result_text_inside_command_line(self) -> None:
        self.assertIsNone(parse_result_line('[  1.000] cmd 1.1  say "result: done after 1 turn(s), 1 command(s)"'))

    def test_max_turns_and_asked_with_exit_zero_never_report_succeeded(self) -> None:
        # Freefall cli.py 对 max_turns / asked 均返回退出码 0，必须严格识别为未完成（failed）
        parsed_max = parse_result_line("[ 35.120] result: max_turns after 10 turn(s), 22 command(s)")
        assert parsed_max is not None
        st_max, msg_max = classify_run_outcome(exit_code=0, parsed=parsed_max)
        self.assertEqual(st_max, "failed")
        self.assertIn("10 轮上限", msg_max)

        parsed_asked = parse_result_line("[  3.200] result: asked after 1 turn(s), 1 command(s): 请确认要发送的收件人")
        assert parsed_asked is not None
        st_asked, msg_asked = classify_run_outcome(exit_code=0, parsed=parsed_asked)
        self.assertEqual(st_asked, "failed")
        self.assertIn("请确认要发送的收件人", msg_asked)

    def test_unverified_with_exit_zero_or_one_never_reports_succeeded(self) -> None:
        parsed = parse_result_line(
            "[  8.500] result: unverified after 2 turn(s), 4 command(s); model claimed: 已点击关闭按钮"
        )
        assert parsed is not None
        parsed.error = "model said done but its last action changed nothing on screen (no turns left)"
        for code in (0, 1):
            st, msg = classify_run_outcome(exit_code=code, parsed=parsed)
            self.assertEqual(st, "failed")
            self.assertIn("未通过完成校验", msg)
            self.assertIn("未引起可见界面变化", msg)
            self.assertIn("已点击关闭按钮", msg)

    def test_stopped_subcases_distinguished_accurately(self) -> None:
        # 1. 人工接管
        p_takeover = parse_result_line("[ 66.320] result: stopped after 10 turn(s), 33 command(s): the user took over")
        st, msg = classify_run_outcome(exit_code=1, parsed=p_takeover)
        self.assertEqual(st, "aborted")
        self.assertIn("人工接管", msg)

        # 2. 人工接管等待空闲超时
        p_takeover_to = parse_result_line(
            "[120.500] result: stopped after 3 turn(s), 5 command(s): the user took over "
            "[the run's time limit passed while waiting for the user to be idle]"
        )
        st, msg = classify_run_outcome(exit_code=1, parsed=p_takeover_to)
        self.assertEqual(st, "aborted")
        self.assertIn("等待空闲超时", msg)

        # 3. 本地 Esc x2 急停
        p_esc = parse_result_line("[  4.200] result: stopped after 1 turn(s), 2 command(s): Esc pressed twice")
        st, msg = classify_run_outcome(exit_code=1, parsed=p_esc, killswitch_esc=True)
        self.assertEqual(st, "aborted")
        self.assertIn("Esc 急停", msg)

        # 4. SendInput / UIPI 失败（权限仅作可能原因之一）
        p_uipi = parse_result_line(
            "[  2.100] result: stopped after 1 turn(s), 1 command(s): "
            "click failed: SendInput failed (0/1 events); the target window may be elevated (UIPI)"
        )
        st, msg = classify_run_outcome(exit_code=1, parsed=p_uipi)
        self.assertEqual(st, "failed")
        self.assertIn("可能原因", msg)
        self.assertIn("UIPI", msg)

        # 5. 策略硬拦截
        p_deny = parse_result_line("[  1.500] result: stopped after 1 turn(s), 1 command(s): type denied")
        st, msg = classify_run_outcome(
            exit_code=1,
            parsed=p_deny,
            last_denied_reason='type "rm -rf /"（dangerous shell command）',
        )
        self.assertEqual(st, "failed")
        self.assertIn("安全策略拦截", msg)
        self.assertIn("dangerous shell command", msg)

    def test_timeout_and_error_and_silent_exit_zero(self) -> None:
        p_to = parse_result_line("[120.100] result: timeout after 7 turn(s), 15 command(s)")
        st, msg = classify_run_outcome(exit_code=1, parsed=p_to)
        self.assertEqual(st, "failed")
        self.assertIn("超时", msg)

        p_err = parse_result_line(
            "[  5.001] result: error after 0 turn(s), 0 command(s) "
            "[no frames captured (Screen Recording permission?)]"
        )
        st, msg = classify_run_outcome(exit_code=1, parsed=p_err)
        self.assertEqual(st, "failed")
        self.assertIn("未采集到屏幕画面", msg)
        self.assertIn("可能原因", msg)

        # 无 result 行但退出码为 0，绝不误报成功
        st_silent, msg_silent = classify_run_outcome(exit_code=0, parsed=None, last_useful="执行中")
        self.assertEqual(st_silent, "failed")
        self.assertIn("未返回明确完成结果", msg_silent)


class TestLaunchIsolationAndFreefallConfig(unittest.IsolatedAsyncioTestCase):
    """验证队列隔离与真实 freefall.config.load_config / TaskStore 的交互，不修改任何用户数据。"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="ffr_runner_cfg_")
        self.tmp_path = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    async def test_launch_spec_isolates_freefall_data_dir_and_confirmations(self) -> None:
        # 记录本机用户 tasks.sqlite 状态（若存在）用于断言测试过程绝不修改它
        user_tasks = Path(r"D:\Freefall\data\tasks.sqlite")
        before_stat = user_tasks.stat() if user_tasks.exists() else None

        events: list[dict] = []

        async def emit(ev: dict) -> None:
            events.append(ev)

        runner = FreefallTaskRunner(
            emit,
            runs_dir=self.tmp_path / "runs",
            task_data_root=self.tmp_path / "task_sessions",
        )
        with mock.patch.object(runner_mod, "resolve_display_index", return_value=1):
            dir1 = runner._prepare_task_data_dir("tsk_alpha")
            cmd1, env1, mode1 = runner._build_launch_spec(_base_msg(task_id="tsk_alpha", confirmations=True), dir1)

            dir2 = runner._prepare_task_data_dir("tsk_beta")
            cmd2, env2, mode2 = runner._build_launch_spec(
                _base_msg(
                    task_id="tsk_beta",
                    mode="dry-run",
                    confirmations=False,
                    vendor="ollama",
                    base_url="http://127.0.0.1:11434/v1",
                    provider_spec="ollama:qwen2.5vl",
                ),
                dir2,
            )

        self.assertNotEqual(dir1, dir2)
        self.assertEqual(mode1, "live")
        self.assertEqual(mode2, "dry-run")
        self.assertEqual(env1["FREEFALL_DATA_DIR"], str(dir1))
        self.assertEqual(env2["FREEFALL_DATA_DIR"], str(dir2))
        # -I 会忽略 PYTHONUTF8/PYTHONUNBUFFERED，必须显式带 -u -X utf8 确保中文 stdout 与实时无缓冲
        self.assertIn("-u", cmd1)
        self.assertIn("utf8", cmd1)
        # 开启远程审批时必须同时覆盖 config.toml 中的 confirmations=false 与 risk_check=off
        self.assertNotIn("--no-confirm", cmd1)
        self.assertEqual(env1["FREEFALL_CONFIRMATIONS"], "1")
        self.assertEqual(env1["FREEFALL_RISK_CHECK"], "mutating")
        # 关闭远程审批时传递 --no-confirm 且写入 FREEFALL_CONFIRMATIONS=0
        self.assertIn("--no-confirm", cmd2)
        self.assertEqual(env2["FREEFALL_CONFIRMATIONS"], "0")
        self.assertEqual(env2["FREEFALL_ALLOW_CLEARTEXT_BASE_URL"], "1")
        # API Key 绝不能出现在命令行参数或磁盘文件里
        self.assertFalse(any("sk-fake-test-key" in arg for arg in cmd1))
        self.assertEqual(env1["DEEPSEEK_API_KEY"], "sk-fake-test-key-never-on-disk")

        # 用真实嵌入式 Python 子进程运行 freefall.config.load_config + TaskStore，验证两次任务完全隔离、零旧队列混入
        probe = (
            "import json, sys; from pathlib import Path; "
            "from freefall.config import load_config; from freefall.tasks import TaskStore; "
            "cfg = load_config(None, {'runs_dir': sys.argv[1]}); "
            "store = TaskStore(Path(cfg.data_dir) / 'tasks.sqlite', session='probe'); "
            "store.add(sys.argv[2], activate=True); "
            "out = {'data_dir': cfg.data_dir, 'confirmations': cfg.confirmations, "
            "'risk_check': cfg.risk_check, 'summary': store.summary(), 'count': len(store.list())}; "
            "store.close(); print(json.dumps(out, ensure_ascii=False))"
        )
        proc1 = await asyncio.create_subprocess_exec(
            sys.executable,
            "-I",
            "-B",
            "-u",
            "-X",
            "utf8",
            "-c",
            probe,
            str(self.tmp_path / "runs"),
            "第一个未完成任务",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env1,
        )
        out1, err1 = await proc1.communicate()
        self.assertEqual(proc1.returncode, 0, f"probe1 failed: {err1.decode('utf-8', 'replace')}")
        data1 = json.loads(out1.decode("utf-8"))
        self.assertEqual(Path(data1["data_dir"]), dir1)
        self.assertTrue(data1["confirmations"])
        self.assertEqual(data1["risk_check"], "mutating")
        self.assertEqual(data1["count"], 1)
        self.assertEqual(data1["summary"], "#1 [active] 第一个未完成任务")

        # 第一次任务保持未 done，再以第二次任务环境启动，确认第二次看不到第一次也看不到本机旧队列
        proc2 = await asyncio.create_subprocess_exec(
            sys.executable,
            "-I",
            "-B",
            "-u",
            "-X",
            "utf8",
            "-c",
            probe,
            str(self.tmp_path / "runs"),
            "第二个独立任务",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env2,
        )
        out2, err2 = await proc2.communicate()
        self.assertEqual(proc2.returncode, 0, f"probe2 failed: {err2.decode('utf-8', 'replace')}")
        data2 = json.loads(out2.decode("utf-8"))
        self.assertEqual(Path(data2["data_dir"]), dir2)
        self.assertFalse(data2["confirmations"])
        self.assertEqual(data2["count"], 1)
        self.assertEqual(data2["summary"], "#1 [active] 第二个独立任务")
        self.assertNotIn("第一个未完成任务", data2["summary"])

        # 确认本机用户数据文件丝毫未被改动
        if before_stat is not None:
            after_stat = user_tasks.stat()
            self.assertEqual(before_stat.st_mtime_ns, after_stat.st_mtime_ns)
            self.assertEqual(before_stat.st_size, after_stat.st_size)


class TestRunnerEndToEndMockSubprocess(unittest.IsolatedAsyncioTestCase):
    """使用模拟 Python 子进程端到端验证 FreefallTaskRunner 流式解析、审批、超时、急停与清理。"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="ffr_runner_e2e_")
        self.tmp_path = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    async def _run_script(
        self,
        script: str,
        *,
        on_event=None,
        confirm_timeout_s: float = 5.0,
        task_timeout_s: float | None = 15.0,
        msg_overrides: dict | None = None,
    ) -> tuple[list[dict], dict, list[str], Path]:
        events: list[dict] = []
        done_evt = asyncio.Event()
        release_calls: list[str] = []
        captured_data_dir: list[Path] = []
        task_data_root = self.tmp_path / "task_sessions"

        async def emit(ev: dict) -> None:
            events.append(ev)
            if on_event is not None:
                res = on_event(ev, runner)
                if asyncio.iscoroutine(res):
                    await res
            if ev.get("type") == "task.done":
                done_evt.set()

        runner = FreefallTaskRunner(
            emit,
            runs_dir=self.tmp_path / "runs",
            task_data_root=task_data_root,
            confirm_timeout_s=confirm_timeout_s,
            task_timeout_s=task_timeout_s,
        )

        real_create = asyncio.create_subprocess_exec

        async def fake_create(*cmd, **kwargs):
            env = kwargs.get("env") or {}
            if "FREEFALL_DATA_DIR" in env:
                captured_data_dir.append(Path(env["FREEFALL_DATA_DIR"]))
            return await real_create(
                sys.executable,
                "-I",
                "-B",
                "-u",
                "-X",
                "utf8",
                "-c",
                script,
                stdin=kwargs.get("stdin"),
                stdout=kwargs.get("stdout"),
                stderr=kwargs.get("stderr"),
                env=env,
            )

        msg = _base_msg(**(msg_overrides or {}))
        with (
            mock.patch.object(runner_mod, "resolve_display_index", return_value=1),
            mock.patch.object(runner_mod, "emergency_release", side_effect=lambda: release_calls.append("released")),
            mock.patch.object(asyncio, "create_subprocess_exec", side_effect=fake_create),
        ):
            await runner.start(msg)
            await asyncio.wait_for(done_evt.wait(), timeout=10.0)

        done_msg = next(e for e in events if e.get("type") == "task.done")
        self.assertEqual(len(captured_data_dir), 1)
        return events, done_msg, release_calls, captured_data_dir[0]

    async def test_done_succeeded_and_cleans_up_temp_data_dir(self) -> None:
        script = (
            "import os, pathlib; "
            "d = pathlib.Path(os.environ['FREEFALL_DATA_DIR']); "
            "(d / 'tasks.sqlite').write_text('dummy', encoding='utf-8'); "
            "print('[  0.100] turn 1: frame #1 age 10 ms, 1280x800, 10 KB -> fake:demo', flush=True); "
            "print('[  0.120] cmd 1.1  click 640 360', flush=True); "
            "print('[  0.200] result: done after 1 turn(s), 1 command(s): 演练已完成', flush=True)"
        )
        events, done_msg, releases, data_dir = await self._run_script(script)
        self.assertEqual(done_msg["status"], "succeeded")
        self.assertEqual(done_msg["step"], 1)
        self.assertIn("done after 1 turn(s), 1 command(s)", done_msg["message"])
        self.assertIn("演练已完成", done_msg["message"])
        self.assertEqual(releases, [])
        # 子进程退出后临时隔离目录应已被自动清理
        self.assertFalse(data_dir.exists())
        self.assertTrue(any("第 1 轮" in e.get("message", "") for e in events if e.get("type") == "task.event"))

    async def test_max_turns_exit_zero_reports_failed(self) -> None:
        script = (
            "print('[  0.100] cmd 1.1  click 100 100', flush=True); "
            "print('[  2.000] result: max_turns after 6 turn(s), 6 command(s)', flush=True)"
        )
        _, done_msg, _, data_dir = await self._run_script(script)
        self.assertEqual(done_msg["status"], "failed")
        self.assertIn("6 轮上限", done_msg["message"])
        self.assertFalse(data_dir.exists())

    async def test_unverified_multiline_why_reports_failed(self) -> None:
        script = (
            "import sys; "
            "print('[  0.500] cmd 1.1  click 385 604', flush=True); "
            "print('[  3.000] result: unverified after 1 turn(s), 1 command(s); model claimed: 已关闭窗口', flush=True); "
            "print('[  3.001]   why: model said done but its last action changed nothing on screen (no turns left)', flush=True); "
            "sys.exit(0)"
        )
        _, done_msg, _, _ = await self._run_script(script)
        self.assertEqual(done_msg["status"], "failed")
        self.assertIn("未引起可见界面变化", done_msg["message"])
        self.assertIn("已关闭窗口", done_msg["message"])

    async def test_takeover_and_stuck_and_freefall_timeout(self) -> None:
        # 1. 人工接管
        script_takeover = (
            "import sys; "
            "print('[  1.000] interrupted: waiting for the user to be idle for 1.5 s', flush=True); "
            "print('[  5.000] result: stopped after 2 turn(s), 3 command(s): the user took over', flush=True); "
            "sys.exit(1)"
        )
        ev_to, done_to, _, _ = await self._run_script(script_takeover)
        self.assertEqual(done_to["status"], "aborted")
        self.assertIn("人工接管", done_to["message"])
        self.assertTrue(any("暂停等待人工空闲" in e.get("message", "") for e in ev_to if e.get("type") == "task.event"))

        # 2. stuck 停滞（权限仅作可能原因）
        script_stuck = (
            "import sys; "
            "print('[  2.000]   SKIPPED click 492 483 left: repeated', flush=True); "
            "print('[  3.000] result: stuck after 3 turn(s), 7 command(s) "
            "[skipped a third attempt at the same actions: click 385 604]', flush=True); "
            "sys.exit(1)"
        )
        ev_st, done_st, _, _ = await self._run_script(script_stuck)
        self.assertEqual(done_st["status"], "failed")
        self.assertIn("任务停滞", done_st["message"])
        self.assertIn("click 385 604", done_st["message"])
        self.assertIn("可能原因", done_st["message"])
        self.assertTrue(any("跳过" in e.get("message", "") for e in ev_st if e.get("type") == "task.event"))

        # 3. Freefall 内部超时
        script_timeout = (
            "import sys; "
            "print('[120.100] result: timeout after 8 turn(s), 14 command(s)', flush=True); "
            "sys.exit(1)"
        )
        _, done_tm, _, _ = await self._run_script(script_timeout)
        self.assertEqual(done_tm["status"], "failed")
        self.assertIn("超时", done_tm["message"])

    async def test_confirm_approve_reject_and_timeout(self) -> None:
        # 1. 无换行 [confirm] 放行
        confirm_script = (
            "import sys\n"
            "sys.stdout.write('\\n[confirm] click 10 10  (Send message). Run it? [y/N] ')\n"
            "sys.stdout.flush()\n"
            "ans = sys.stdin.readline().strip()\n"
            "if ans == 'y':\n"
            "    print('[  1.000] result: done after 1 turn(s), 1 command(s): reply=y', flush=True)\n"
            "    sys.exit(0)\n"
            "print('[  1.000]   DENIED click 10 10: Send message (not confirmed)', flush=True)\n"
            "print('[  1.010] result: stopped after 1 turn(s), 1 command(s): click denied', flush=True)\n"
            "sys.exit(1)\n"
        )

        def approve_handler(ev, runner):
            if ev.get("type") == "task.confirm_request":
                runner.reply_confirm(True)

        ev_ok, done_ok, _, _ = await self._run_script(confirm_script, on_event=approve_handler)
        self.assertTrue(any(e.get("type") == "task.confirm_request" for e in ev_ok))
        self.assertEqual(done_ok["status"], "succeeded")
        self.assertIn("reply=y", done_ok["message"])

        # 2. 远程拒绝审批 -> aborted + 中文审批已拒绝
        def reject_handler(ev, runner):
            if ev.get("type") == "task.confirm_request":
                runner.reply_confirm(False)

        _, done_rej, _, _ = await self._run_script(confirm_script, on_event=reject_handler)
        self.assertEqual(done_rej["status"], "aborted")
        self.assertIn("审批已拒绝", done_rej["message"])

        # 3. 审批超时 -> 自动写 n 退出 -> failed + 中文审批超时
        ev_to, done_to, _, _ = await self._run_script(confirm_script, confirm_timeout_s=0.15)
        self.assertTrue(any("审批超时" in e.get("message", "") for e in ev_to if e.get("type") == "task.event"))
        self.assertEqual(done_to["status"], "failed")
        self.assertIn("审批超时", done_to["message"])

    async def test_runner_watchdog_timeout_and_abort(self) -> None:
        # 1. 子进程完全挂起触发看门狗超时，应终止进程、释放键鼠并清理目录
        hang_script = "import time; print('[  0.100] cmd 1.1  wait 10000', flush=True); time.sleep(30)"
        _, done_hang, releases_hang, data_dir_hang = await self._run_script(hang_script, task_timeout_s=0.35)
        self.assertEqual(done_hang["status"], "failed")
        self.assertIn("超时", done_hang["message"])
        self.assertGreaterEqual(len(releases_hang), 1)
        self.assertFalse(data_dir_hang.exists())

        # 2. 运行中触发远程急停 abort()
        async def abort_on_step(ev, runner):
            if ev.get("type") == "task.event" and "执行动作" in ev.get("message", ""):
                await runner.abort()

        _, done_ab, releases_ab, data_dir_ab = await self._run_script(
            hang_script,
            on_event=abort_on_step,
            task_timeout_s=10.0,
        )
        self.assertEqual(done_ab["status"], "aborted")
        self.assertIn("急停", done_ab["message"])
        self.assertGreaterEqual(len(releases_ab), 1)
        self.assertFalse(data_dir_ab.exists())

    async def test_early_cli_refusals_and_mutex(self) -> None:
        # 1. 本机已有另一个 Freefall 在执行（acting.lock 冲突）
        acting_script = (
            "import sys; "
            "print('refusing --live: Another Freefall agent is acting on this computer.', flush=True); "
            "sys.exit(2)"
        )
        _, done_act, _, _ = await self._run_script(acting_script)
        self.assertEqual(done_act["status"], "failed")
        self.assertIn("另一个 Freefall 任务", done_act["message"])

        # 2. 输入钩子安装失败（权限仅作可能原因之一）
        hook_script = (
            "import sys; "
            "print('[  0.100] warning: could not install keyboard hook (Windows error 5)', flush=True); "
            "print('[  0.101] refusing --live without the input monitor', flush=True); "
            "sys.exit(2)"
        )
        _, done_hook, _, _ = await self._run_script(hook_script)
        self.assertEqual(done_hook["status"], "failed")
        self.assertIn("监听钩子", done_hook["message"])
        self.assertIn("可能原因", done_hook["message"])

        # 3. 同一 runner 互斥：运行中再次 start 应拒绝第二个任务，不影响第一个任务正常结束
        events: list[dict] = []
        first_done = asyncio.Event()
        second_rejected = asyncio.Event()

        async def emit(ev: dict) -> None:
            events.append(ev)
            if ev.get("type") == "task.done" and ev.get("task_id") == "tsk_first":
                first_done.set()
            if ev.get("type") == "task.done" and ev.get("task_id") == "tsk_second":
                second_rejected.set()

        runner = FreefallTaskRunner(
            emit,
            runs_dir=self.tmp_path / "runs",
            task_data_root=self.tmp_path / "task_sessions",
            task_timeout_s=10.0,
        )
        slow_ok = (
            "import time; time.sleep(0.3); "
            "print('[  0.300] result: done after 1 turn(s), 1 command(s): first ok', flush=True)"
        )
        real_create = asyncio.create_subprocess_exec

        async def fake_create(*cmd, **kwargs):
            return await real_create(
                sys.executable,
                "-I",
                "-B",
                "-u",
                "-X",
                "utf8",
                "-c",
                slow_ok,
                stdin=kwargs.get("stdin"),
                stdout=kwargs.get("stdout"),
                stderr=kwargs.get("stderr"),
                env=kwargs.get("env"),
            )

        with (
            mock.patch.object(runner_mod, "resolve_display_index", return_value=1),
            mock.patch.object(asyncio, "create_subprocess_exec", side_effect=fake_create),
        ):
            await runner.start(_base_msg(task_id="tsk_first"))
            await runner.start(_base_msg(task_id="tsk_second"))
            await asyncio.wait_for(second_rejected.wait(), timeout=5.0)
            await asyncio.wait_for(first_done.wait(), timeout=5.0)

        d1 = next(e for e in events if e.get("type") == "task.done" and e.get("task_id") == "tsk_first")
        d2 = next(e for e in events if e.get("type") == "task.done" and e.get("task_id") == "tsk_second")
        self.assertEqual(d1["status"], "succeeded")
        self.assertEqual(d2["status"], "failed")
        self.assertIn("已有任务正在运行", d2["message"])

    async def test_legacy_direct_pump_output_and_abort_during_confirm_and_spawn_error(self) -> None:
        # 1. 兼容旧测试直接赋值 _task_id/_proc 后调用 _pump_output()（不经过 start）
        confirm_events: list[dict] = []

        async def emit_c(ev: dict) -> None:
            confirm_events.append(ev)
            if ev.get("type") == "task.confirm_request":
                runner_legacy.reply_confirm(True)

        runner_legacy = FreefallTaskRunner(emit_c)
        py_code = (
            "import sys\n"
            "sys.stdout.write('\\n[confirm] click 10 10  (Send message). Run it? [y/N] ')\n"
            "sys.stdout.flush()\n"
            "ans = sys.stdin.readline().strip()\n"
            "print(f'result: done after 1 turn(s), 1 command(s): reply={ans}', flush=True)\n"
        )
        runner_legacy._task_id = "tsk_legacy_confirm"
        runner_legacy._proc = await asyncio.create_subprocess_exec(
            sys.executable,
            "-I",
            "-B",
            "-u",
            "-X",
            "utf8",
            "-c",
            py_code,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        await asyncio.wait_for(runner_legacy._pump_output(), timeout=10.0)
        final_legacy = next(e for e in confirm_events if e.get("type") == "task.done")
        self.assertEqual(final_legacy["status"], "succeeded")
        self.assertIn("reply=y", final_legacy["message"])

        # 2. 等待审批期间触发急停 abort()
        abort_confirm_script = (
            "import sys, time\n"
            "sys.stdout.write('\\n[confirm] press alt+f4  (Close window). Run it? [y/N] ')\n"
            "sys.stdout.flush()\n"
            "sys.stdin.readline()\n"
            "time.sleep(5)\n"
        )

        async def abort_on_confirm(ev, runner):
            if ev.get("type") == "task.confirm_request":
                await runner.abort()

        ev_ac, done_ac, rel_ac, dir_ac = await self._run_script(
            abort_confirm_script,
            on_event=abort_on_confirm,
            confirm_timeout_s=5.0,
        )
        self.assertEqual(done_ac["status"], "aborted")
        self.assertIn("急停", done_ac["message"])
        self.assertGreaterEqual(len(rel_ac), 1)
        self.assertFalse(dir_ac.exists())
        self.assertTrue(any("取消待审批操作" in e.get("message", "") for e in ev_ac if e.get("type") == "task.event"))

        # 3. 首次审批放行后，后续动作被硬策略拦截，不应误判为审批拒绝
        approve_then_deny = (
            "import sys\n"
            "sys.stdout.write('\\n[confirm] click 10 10  (Send). Run it? [y/N] ')\n"
            "sys.stdout.flush()\n"
            "sys.stdin.readline()\n"
            "print('[  2.000]   DENIED type \"del C:\\\\x\": destructive Windows command', flush=True)\n"
            "print('[  2.010] result: stopped after 1 turn(s), 2 command(s): type denied', flush=True)\n"
            "sys.exit(1)\n"
        )

        def allow_first(ev, runner):
            if ev.get("type") == "task.confirm_request":
                runner.reply_confirm(True)

        _, done_ad, _, _ = await self._run_script(approve_then_deny, on_event=allow_first)
        self.assertEqual(done_ad["status"], "failed")
        self.assertIn("安全策略拦截", done_ad["message"])
        self.assertNotIn("审批已拒绝", done_ad["message"])

        # 4. 子进程启动失败（OSError）时释放 active_task_id 并清理临时目录
        err_events: list[dict] = []
        task_root = self.tmp_path / "spawn_err_sessions"

        async def emit_err(ev: dict) -> None:
            err_events.append(ev)

        runner_err = FreefallTaskRunner(
            emit_err,
            runs_dir=self.tmp_path / "runs",
            task_data_root=task_root,
        )
        with (
            mock.patch.object(runner_mod, "resolve_display_index", return_value=1),
            mock.patch.object(asyncio, "create_subprocess_exec", side_effect=OSError("spawn boom")),
        ):
            await runner_err.start(_base_msg(task_id="tsk_spawn_err"))
        self.assertIsNone(runner_err.active_task_id)
        self.assertEqual(list(task_root.iterdir()), [])
        done_err = next(e for e in err_events if e.get("type") == "task.done")
        self.assertEqual(done_err["status"], "failed")
        self.assertIn("启动失败", done_err["message"])


if __name__ == "__main__":
    unittest.main()
