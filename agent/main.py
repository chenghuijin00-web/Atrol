"""Freefall Remote 电脑端守护 Agent 主程序。

用法：
  1. 首次配对绑定：
     python -m agent.main pair --server http://127.0.0.1:18765 --code 123456 --name 家里主机
  2. 启动常驻守护（自动重连、多屏推流、接收手控与 Freefall 指令）：
     python -m agent.main run
"""

from __future__ import annotations

import argparse
import asyncio
import json
import platform
import re
import socket
import sys
import time
from typing import Any
from urllib.parse import urlparse

import websockets

from .apps import AppShelf
from .config_store import AgentCredential, load_credential, save_credential
from .danmaku import DanmakuOverlay
from .freefall_runner import FreefallTaskRunner
from .input_ctrl import handle_keyboard, handle_mouse, handle_text
from .video import stream_video
from .screen import QUALITY_PRESETS, ScreenStreamer, get_displays_payload

AGENT_VERSION = "0.3.0"


def _http_to_ws(server_url: str) -> str:
    parsed = urlparse(server_url)
    scheme = "wss" if parsed.scheme == "https" else "ws"
    return f"{scheme}://{parsed.netloc}/ws/agent"


def do_pair(server_url: str, code: str, name: str) -> int:
    """使用网页端 6 位配对码完成设备绑定，并将长期令牌加密存盘。"""
    import httpx

    base = server_url.strip().rstrip("/")
    os_label = f"{platform.system()} {platform.release()}".strip()
    print(f"[Agent] 正在向 {base} 提交配对码...")
    try:
        resp = httpx.post(
            f"{base}/api/devices/pairing/claim",
            json={"code": code, "name": name, "os_type": os_label, "agent_version": AGENT_VERSION},
            timeout=15.0,
        )
    except Exception as exc:
        print(f"[Agent] 连接服务端失败：{exc}")
        return 1
    if resp.status_code >= 400:
        detail = resp.text
        try:
            detail = str(resp.json().get("detail") or detail)
        except Exception:
            pass
        print(f"[Agent] 配对失败 ({resp.status_code})：{detail}")
        return 1
    data = resp.json()
    cred = AgentCredential(
        server_url=base,
        device_id=data["device_id"],
        device_name=data["device_name"],
        device_token=data["device_token"],
    )
    saved = save_credential(cred)
    print(f"[Agent] 配对成功！设备「{cred.device_name}」({cred.device_id}) 凭证已加密保存至 {saved}")
    return 0


class AgentDaemon:
    """常驻主循环：维护断线重连、心跳上报、屏幕推流和任务执行。"""

    def __init__(self, cred: AgentCredential):
        self._cred = cred
        self._streams: dict[int, tuple[str, bool]] = {}
        self._stream_changed = asyncio.Event()
        self._ws: Any = None
        self._revoked = False
        self._apps = AppShelf()
        self._app_lock = asyncio.Lock()
        self._refresh_apps = asyncio.Event()
        self._results: dict[str, dict] = {}
        self._danmaku = DanmakuOverlay()
        self._runner = FreefallTaskRunner(self._task_message)

    async def _task_message(self, payload: dict) -> None:
        if payload["type"] == "task.done":
            self._results[payload["task_id"]] = payload
            if len(self._results) > 32:
                self._results.pop(next(iter(self._results)))
        await self._send_json(payload)

    async def _send_json(self, payload: dict[str, Any]) -> None:
        ws = self._ws
        if ws is None:
            return
        try:
            await ws.send(json.dumps(payload, ensure_ascii=False))
        except Exception:
            pass

    async def run_forever(self) -> None:
        backoff = 1.5
        while not self._revoked:
            ws_url = _http_to_ws(self._cred.server_url)
            try:
                print(f"[Agent] 正在连接 {self._cred.server_url} （设备：{self._cred.device_name}）...")
                async with websockets.connect(
                    ws_url,
                    compression=None,
                    max_size=8 * 1024 * 1024,
                    additional_headers={"Authorization": f"Bearer {self._cred.device_token}"},
                    ping_interval=20,
                    ping_timeout=35,
                ) as ws:
                    self._ws = ws
                    for result in list(self._results.values()):
                        await self._send_json(result)
                    backoff = 1.5
                    print(f"[Agent] 已上线！设备 ID：{self._cred.device_id}")
                    hb_task = asyncio.create_task(self._heartbeat_loop())
                    st_task = asyncio.create_task(self._stream_loop())
                    try:
                        async for raw in ws:
                            msg = json.loads(raw)
                            try:
                                await self._on_message(msg)
                            except (ValueError, RuntimeError, OSError, KeyError) as exc:
                                print(f"[Agent] 操作失败：{type(exc).__name__}")
                                await self._send_json({"type": "input.error", "message": "请检查目标窗口、显示器和电脑权限"})
                    finally:
                        self._streams = {}
                        self._danmaku.set_watchers([])
                        hb_task.cancel()
                        st_task.cancel()
                        self._ws = None
                        await asyncio.gather(hb_task, st_task, return_exceptions=True)
                        if self._runner.active_task_id:
                            await self._runner.abort()
            except websockets.InvalidStatus as exc:
                print(f"[Agent] 连接被拒绝（{exc}），等待 {backoff:.0f}s 后重试...")
            except Exception as exc:
                print(f"[Agent] 连接中断（{exc}），{backoff:.0f}s 后自动重连...")
            if self._revoked:
                print("[Agent] 设备授权已被网页端吊销，守护进程退出。如需重连请重新配对。")
                break
            await asyncio.sleep(backoff)
            backoff = min(backoff * 1.6, 15.0)

    async def _heartbeat_loop(self) -> None:
        last_displays_key = ""
        while True:
            locked = False
            try:
                displays = await asyncio.to_thread(get_displays_payload)
            except Exception:
                displays = []
                locked = True
            d_key = json.dumps(displays, sort_keys=True)
            changed = d_key != last_displays_key
            last_displays_key = d_key
            await self._send_json(
                {
                    "type": "agent.heartbeat",
                    "ts": time.time(),
                    "displays": displays,
                    "displays_changed": changed,
                    "locked": locked,
                    "agent_version": AGENT_VERSION,
                }
            )
            try:
                async with self._app_lock:
                    apps = await asyncio.to_thread(self._apps.snapshot)
                    await self._send_json({"type": "apps.list", "apps": apps})
            except Exception as exc:
                print(f"[Agent] 应用列表暂不可用：{type(exc).__name__}")
            try:
                await asyncio.wait_for(self._refresh_apps.wait(), timeout=8)
                self._refresh_apps.clear()
            except asyncio.TimeoutError:
                pass

    async def _stream_loop(self) -> None:
        tasks = {}
        try:
            while True:
                await self._stream_changed.wait()
                self._stream_changed.clear()
                wanted = self._streams
                stopping = []
                for did, (settings, task) in list(tasks.items()):
                    if wanted.get(did) != settings or task.done():
                        task.cancel()
                        stopping.append(task)
                        del tasks[did]
                await asyncio.gather(*stopping, return_exceptions=True)
                for did, settings in wanted.items():
                    if did not in tasks:
                        tasks[did] = settings, asyncio.create_task(self._stream_display(did, *settings))
        finally:
            for _, task in tasks.values():
                task.cancel()
            await asyncio.gather(*(task for _, task in tasks.values()), return_exceptions=True)

    async def _stream_display(self, disp, quality, video):
        if video and self._ws:
            try:
                await stream_video(disp, quality, self._ws.send)
            except Exception as exc:
                print(f"[Agent] DXGI fallback: {type(exc).__name__}")
        print(f"[Agent] WebP display={disp} {quality}", flush=True)
        streamer = ScreenStreamer()
        preset = QUALITY_PRESETS.get(quality, QUALITY_PRESETS["standard"])
        while True:
            t0 = time.perf_counter()
            try:
                frame = await asyncio.to_thread(streamer.capture_frame, disp, quality)
                if frame is not None:
                    await self._send_json(frame)
            except Exception:
                await asyncio.sleep(1.0)
                continue
            await asyncio.sleep(max(0.03, 1 / preset.fps - (time.perf_counter() - t0)))

    async def _on_message(self, msg: dict[str, Any]) -> None:
        mtype = msg.get("type")
        if mtype == "screen.start":
            self._streams = {
                int(item.get("display_id") or 1): (
                    ("wan-" if item.get("remote") else "") + str(item.get("quality") or "standard"),
                    item.get("codec") == "h264",
                )
                for item in msg.get("streams") or [msg]
            }
            self._stream_changed.set()
        elif mtype == "screen.stop":
            self._streams = {}
            self._stream_changed.set()
        elif mtype == "task.received":
            self._results.pop(msg.get("task_id"), None)
        elif mtype in ("apps.open", "apps.close"):
            key = msg.get("app_id")
            async with self._app_lock:
                try:
                    if mtype == "apps.close":
                        message = await asyncio.to_thread(self._apps.close, key, msg.get("window"))
                    else:
                        message = await asyncio.to_thread(self._apps.open, key)
                except OSError:
                    message = "应用操作失败，请在电脑检查窗口状态"
                await self._send_json({"type": "apps.result", "app_id": key, "message": message})
            self._refresh_apps.set()
            asyncio.get_running_loop().call_later(1.5, self._refresh_apps.set)
        elif mtype == "input.mouse":
            await asyncio.to_thread(handle_mouse, msg)
        elif mtype == "input.keyboard":
            await asyncio.to_thread(handle_keyboard, msg)
        elif mtype == "input.text":
            await asyncio.to_thread(handle_text, msg)
        elif mtype == "danmaku.show":
            self._danmaku.show(
                int(msg.get("display_id") or 1),
                str(msg.get("text") or ""),
                str(msg.get("color") or "white"),
            )
        elif mtype == "watchers.update":
            self._danmaku.set_watchers(msg.get("displays") or [])
        elif mtype == "task.start":
            await self._runner.start(msg)
        elif mtype == "task.confirm_reply":
            if msg.get("task_id") == self._runner.active_task_id:
                self._runner.reply_confirm(msg.get("allow") is True)
        elif mtype == "task.abort":
            if self._runner.active_task_id and self._runner.active_task_id == msg.get("task_id"):
                await self._runner.abort()
        elif mtype == "device.revoked":
            self._revoked = True
            await self._runner.abort()


def main() -> int:
    parser = argparse.ArgumentParser(prog="freefall-remote-agent", description="Freefall Remote 电脑端守护程序")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_pair = sub.add_parser("pair", help="使用网页端生成的 6 位配对码绑定本机")
    p_pair.add_argument("--server", required=True, help="中心服务端地址，例如 http://127.0.0.1:18765")
    p_pair.add_argument("--code", required=True, help="网页端显示的 6 位数字配对码")
    p_pair.add_argument("--name", default=socket.gethostname(), help="本机显示名称（默认计算机名）")
    p_pair.add_argument("--run", action="store_true", help="配对成功后立即启动常驻守护进程")

    sub.add_parser("setup", help="交互配对并上线")
    sub.add_parser("run", help="启动被控电脑常驻守护进程")

    args = parser.parse_args()
    if args.cmd == "setup":
        print("只连接你信任的控制台。配对后该账号可以查看屏幕并操作此电脑。")
        if load_credential() and input("本机已经配对，输入 YES 确认重新绑定：").strip() != "YES":
            return 1
        server = input("控制台地址（含 http:// 或 https://）：").strip().rstrip("/")
        if not re.fullmatch(r"https?://[a-zA-Z0-9._-]+(?::[0-9]{1,5})?", server):
            print("地址格式有误，请复制配对页显示的完整地址。")
            return 1
        code = input("6 位配对码：").replace(" ", "").strip()
        if not re.fullmatch(r"[0-9]{6}", code):
            print("配对码应为 6 位数字。")
            return 1
        name = input("给电脑起名（直接回车使用计算机名）：").strip() or socket.gethostname()
        if do_pair(server, code, name):
            return 1
    if args.cmd == "pair":
        rc = do_pair(args.server, args.code, args.name)
        if rc != 0 or not args.run:
            return rc
        print("[Agent] 配对完成，正在自动启动常驻守护...")

    cred = load_credential()
    if not cred:
        print("[Agent] 本机尚未配对。请先登录网页端点击「配对电脑」获取 6 位配对码，然后运行：")
        print('  .\\start-agent.cmd pair --server "http://127.0.0.1:18765" --code <6位配对码> --run')
        return 2

    # One desktop agent per device prevents two launchers repeatedly replacing one another.
    import ctypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.restype = ctypes.c_void_p
    mutex = kernel.CreateMutexW(None, False, "Local\\FreefallRemote-" + cred.device_id)
    if not mutex or ctypes.get_last_error() == 183:
        print("[Agent] 本机已有守护进程或无法独占此设备，请先退出旧进程。")
        return 1
    try:
        asyncio.run(AgentDaemon(cred).run_forever())
    except KeyboardInterrupt:
        print("\n[Agent] 已安全退出。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
