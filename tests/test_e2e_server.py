"""Freefall Remote 真实网络全链路自动化测试。

在本地随机空闲端口拉起真实 Uvicorn HTTP/WS 服务，使用真实 httpx 与 websockets 客户端验证：
1. 账号初始化、注册、登录、跨账号越权隔离、中文参数校验报错；
2. 7 大模型预设模板、AES-256-GCM 密文落库（零明文泄露）、删除默认方案自动顺延；
3. 一次性配对码绑定设备（含 --run 命令提示）、重命名、防重复使用；
4. Agent 与 Web 真实双端 WebSocket 长连接、在线状态实时推送、断线重连自动续订画面、屏幕按需推流、任务启动与急停；
5. Agent input_ctrl 全量键鼠/滚轮/组合键事件构建与 Freefall WindowsBackend VK_NAMES 对齐；
6. FreefallTaskRunner 真实调用 fake:demo --dry-run 子进程流式解析步骤与结果，以及 [confirm] 无换行审批不死锁验证；
7. 本机 Windows DPAPI 凭证加解密与真实多屏 WebP 抓屏；
8. 前端构建产物 SPA 托管可达。
"""

from __future__ import annotations

import asyncio
import json
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import httpx
import uvicorn
import websockets
from freefall.act.windows import VK_NAMES

import agent.main  # noqa: F401  # 确保 Agent 主模块可无错导入
from agent.config_store import AgentCredential, load_credential, save_credential
from agent.freefall_runner import FreefallTaskRunner, resolve_display_index
from agent.input_ctrl import build_keyboard_events, build_mouse_events, resolve_xy
from agent.screen import ScreenStreamer, get_displays_payload
from server.app import create_app
from server.settings import ServerSettings
from server.vision_test import _normalize_deepseek_asr_url


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _make_settings(tmp: Path, port: int) -> ServerSettings:
    return ServerSettings(
        host="127.0.0.1",
        port=port,
        data_dir=tmp,
        db_path=tmp / "test.sqlite3",
        master_key_path=tmp / ".master.key",
        web_dist_dir=ROOT / "web" / "dist",
        token_ttl_seconds=3600,
        pairing_ttl_seconds=300,
        heartbeat_timeout_seconds=25,
        login_max_attempts=5,
        login_lock_seconds=60,
    )


def _verify_input_ctrl_and_helpers() -> None:
    """验证键鼠事件构建与 Freefall WindowsBackend 100% 兼容，不触发真实点击。"""
    displays = get_displays_payload()
    assert len(displays) >= 1
    did = displays[0]["display_id"]
    px, py = resolve_xy(did, 0.5, 0.5)
    assert isinstance(px, float) and isinstance(py, float)
    assert resolve_display_index(did) == 1

    # 鼠标动作序列校验
    assert [e.kind for e in build_mouse_events("click", px, py)] == ["mouse_move", "mouse_down", "mouse_up"]
    assert [e.kind for e in build_mouse_events("double", px, py)] == [
        "mouse_move",
        "mouse_down",
        "mouse_up",
        "sleep",
        "mouse_down",
        "mouse_up",
    ]
    right_evs = build_mouse_events("right_click", px, py)
    assert right_evs[1].button == "right" and right_evs[2].button == "right"
    scroll_evs = build_mouse_events("scroll", px, py, dx=0, dy=-3)
    assert scroll_evs[1].kind == "scroll" and isinstance(scroll_evs[1].dy, int) and scroll_evs[1].dy == -3

    # 常见前端快捷键全部能映射到合法 Windows VK_NAMES
    for combo in ("esc", "enter", "backspace", "win", "alt+tab", "ctrl+c", "ctrl+v", "ctrl+a", "tab", "space"):
        evs = build_keyboard_events(combo)
        assert len(evs) >= 2, f"快捷键解析失败: {combo}"
        for ev in evs:
            assert ev.kind in ("key_down", "key_up")
            assert ev.key in VK_NAMES, f"未在 Windows VK_NAMES 中找到按键: {ev.key} (来自 {combo})"

    # DeepSeek ASR URL 规范化
    assert _normalize_deepseek_asr_url("https://api.deepseek.com") == "https://api.deepseek.com/v1/tools/asr"
    assert _normalize_deepseek_asr_url("https://api.deepseek.com/v1") == "https://api.deepseek.com/v1/tools/asr"


async def _verify_freefall_runner() -> None:
    """真实调用 Freefall fake:demo --dry-run 验证步骤解析与结果汇总，以及审批行不死锁。"""
    events: list[dict] = []
    done_evt = asyncio.Event()

    async def emit(ev: dict) -> None:
        events.append(ev)
        if ev.get("type") == "task.done":
            done_evt.set()

    runner = FreefallTaskRunner(emit)
    displays = get_displays_payload()
    await runner.start(
        {
            "task_id": "tsk_real_dry",
            "prompt": "演练测试任务",
            "mode": "dry-run",
            "display_id": displays[0]["display_id"],
            "max_turns": 2,
            "confirmations": False,
            "provider_spec": "fake:demo",
            "vendor": "fake",
            "base_url": "",
            "key_env": "",
            "api_key": "",
        }
    )
    await asyncio.wait_for(done_evt.wait(), timeout=20)
    done_msg = next(e for e in events if e.get("type") == "task.done")
    assert done_msg["status"] == "succeeded", f"dry-run 未成功: {done_msg}"
    assert done_msg["step"] >= 1, f"未解析到动作步骤: {events}"
    assert "done after" in done_msg["message"], f"未提取到 result 摘要: {done_msg}"

    # 验证带前导换行的不换行 [confirm] ... [y/N] 审批流不会死锁
    confirm_events: list[dict] = []
    confirm_done = asyncio.Event()

    async def emit_confirm(ev: dict) -> None:
        confirm_events.append(ev)
        if ev.get("type") == "task.confirm_request":
            runner2.reply_confirm(True)
        if ev.get("type") == "task.done":
            confirm_done.set()

    runner2 = FreefallTaskRunner(emit_confirm)
    py_code = (
        "import sys; "
        "sys.stdout.write('\\n[confirm] click 10 10  (Send message). Run it? [y/N] '); "
        "sys.stdout.flush(); "
        "ans = sys.stdin.readline().strip(); "
        "print(f'result: done after 1 turn(s), 1 command(s): reply={ans}')"
    )
    runner2._task_id = "tsk_confirm_test"
    runner2._proc = await asyncio.create_subprocess_exec(
        sys.executable,
        "-c",
        py_code,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    await asyncio.wait_for(runner2._pump_output(), timeout=10)
    assert any(e.get("type") == "task.confirm_request" for e in confirm_events)
    final_c = next(e for e in confirm_events if e.get("type") == "task.done")
    assert final_c["status"] == "succeeded" and "reply=y" in final_c["message"], f"审批回写异常: {final_c}"


async def _run_assertions(base_url: str, ws_base: str, tmp: Path) -> None:
    async with httpx.AsyncClient(base_url=base_url, timeout=10.0) as client:
        # 1. 初始化状态 + 注册 + 中文参数报错 + 跨账号准备
        r = await client.get("/api/auth/status")
        assert r.status_code == 200 and r.json()["initialized"] is False

        bad_reg = await client.post("/api/auth/register", json={"username": "a", "password": "123"})
        assert bad_reg.status_code == 400 and "长度不足" in bad_reg.json()["detail"]

        r = await client.post("/api/auth/register", json={"username": "alice", "password": "Password123"})
        assert r.status_code == 201
        alice_token = r.json()["token"]
        h_alice = {"Authorization": f"Bearer {alice_token}"}

        # 已有账号后默认关闭公开注册（公网安全加固验证）
        st_after = (await client.get("/api/auth/status")).json()
        assert st_after["initialized"] is True and st_after["allow_register"] is False
        blocked_reg = await client.post("/api/auth/register", json={"username": "stranger", "password": "Password456"})
        assert blocked_reg.status_code == 403

        # 显式允许注册时创建第二个账号以校验跨账号隔离
        import os
        os.environ["FFR_ALLOW_REGISTER"] = "1"
        try:
            r = await client.post("/api/auth/register", json={"username": "bob", "password": "Password456"})
            assert r.status_code == 201
            bob_token = r.json()["token"]
            h_bob = {"Authorization": f"Bearer {bob_token}"}
        finally:
            os.environ.pop("FFR_ALLOW_REGISTER", None)

        # 2. 预设模板 + 加密模型方案（零明文泄露校验）+ 删除默认自动顺延
        presets = (await client.get("/api/models/presets")).json()
        assert len(presets) == 7 and any(p["code"] == "deepseek" for p in presets)
        gemini_preset = next(p for p in presets if p["code"] == "gemini")
        assert gemini_preset["default_stt"] == "gemini:gemini-2.5-flash"

        secret_key = "sk-unit-test-secret-9988776655"
        mp = await client.post(
            "/api/models/profiles",
            headers=h_alice,
            json={
                "name": "DeepSeek 测试",
                "template_code": "deepseek",
                "vendor": "deepseek",
                "base_url": "https://api.deepseek.com",
                "model_name": "deepseek-flash",
                "stt_spec": "deepseek:asr",
                "api_key": secret_key,
                "is_default": True,
            },
        )
        assert mp.status_code == 201
        mp_data = mp.json()
        assert secret_key not in mp.text
        assert mp_data["has_key"] is True and mp_data["key_masked"].startswith("sk-uni")
        assert secret_key.encode() not in (tmp / "test.sqlite3").read_bytes()

        # 额外建一个备选方案，测试删默认时自动顺延，再还原
        mp2 = await client.post(
            "/api/models/profiles",
            headers=h_alice,
            json={
                "name": "Ollama 备选",
                "template_code": "ollama",
                "vendor": "ollama",
                "base_url": "http://localhost:11434/v1",
                "model_name": "qwen2.5vl:7b",
                "stt_spec": "",
                "is_default": True,
            },
        )
        assert mp2.status_code == 201 and mp2.json()["is_default"] is True
        assert (await client.delete(f"/api/models/profiles/{mp2.json()['id']}", headers=h_alice)).status_code == 200
        remain = (await client.get("/api/models/profiles", headers=h_alice)).json()
        assert len(remain) == 1 and remain[0]["id"] == mp_data["id"] and remain[0]["is_default"] is True

        # 跨账号隔离校验
        assert (await client.get("/api/models/profiles", headers=h_bob)).json() == []
        assert (await client.delete(f"/api/models/profiles/{mp_data['id']}", headers=h_bob)).status_code == 404

        # 3. 一次性配对码绑定设备
        pair = await client.post("/api/devices/pairing", headers=h_alice)
        assert pair.status_code == 200
        code = pair.json()["code"]
        assert len(code) == 6
        assert "--run" in pair.json()["command_hint"]

        claim = await client.post(
            "/api/devices/pairing/claim",
            json={"code": code, "name": "家里主机", "os_type": "Windows 11", "agent_version": "0.1.0"},
        )
        assert claim.status_code == 200
        dev_id = claim.json()["device_id"]
        dev_token = claim.json()["device_token"]

        assert (await client.post("/api/devices/pairing/claim", json={"code": code, "name": "dup"})).status_code == 400
        assert (await client.get("/api/devices", headers=h_bob)).json() == []
        assert (await client.patch(f"/api/devices/{dev_id}", headers=h_bob, json={"name": "hack"})).status_code == 404

        # 4. 真实双端 WebSocket 联动 + 断线重连画面自动续订
        async with websockets.connect(f"{ws_base}/ws/agent?token={dev_token}") as ws_a:
            welcome = json.loads(await asyncio.wait_for(ws_a.recv(), timeout=5))
            assert welcome["type"] == "server.welcome" and welcome["device_id"] == dev_id

            await ws_a.send(
                json.dumps(
                    {
                        "type": "agent.heartbeat",
                        "ts": time.time(),
                        "displays": [{"display_id": 1, "x": 0, "y": 0, "width": 3072, "height": 1920, "is_main": True, "label": "主屏"}],
                        "displays_changed": True,
                        "locked": False,
                    }
                )
            )
            pong = json.loads(await asyncio.wait_for(ws_a.recv(), timeout=5))
            assert pong["type"] == "server.pong"

            async with websockets.connect(f"{ws_base}/ws/client?token={alice_token}") as ws_c:
                init_list = json.loads(await asyncio.wait_for(ws_c.recv(), timeout=5))
                assert init_list["type"] == "devices.update"
                assert init_list["devices"][0]["status"] == "online"

                # 订阅屏幕 -> 推流帧
                await ws_c.send(json.dumps({"type": "screen.subscribe", "device_id": dev_id, "display_id": 1, "quality": "standard"}))
                cmd_start = json.loads(await asyncio.wait_for(ws_a.recv(), timeout=5))
                assert cmd_start["type"] == "screen.start" and cmd_start["display_id"] == 1

                await ws_a.send(json.dumps({"type": "screen.frame", "display_id": 1, "width": 64, "height": 36, "mime": "image/webp", "data": "AA=="}))
                frame = json.loads(await asyncio.wait_for(ws_c.recv(), timeout=5))
                assert frame["type"] == "screen.frame" and frame["data"] == "AA=="
                assert frame["device_id"] == dev_id
                for action in ("move", "click", "double", "right_click", "scroll"):
                    packet = {"type": "input.mouse", "device_id": dev_id, "display_id": 1,
                              "action": action, "x": 0.71, "y": 0.23, "dy": -2 if action == "scroll" else 0}
                    await ws_c.send(json.dumps(packet))
                    assert json.loads(await asyncio.wait_for(ws_a.recv(), timeout=5)) == packet

                # 模拟 Agent 快速闪断重连：新连接应自动继承订阅并收到 screen.start
                async with websockets.connect(f"{ws_base}/ws/agent?token={dev_token}") as ws_a2:
                    w2 = json.loads(await asyncio.wait_for(ws_a2.recv(), timeout=5))
                    # register_agent 可能先发 screen.start 再发 server.welcome，也可能反过来，兼容两种顺序
                    w2_next = json.loads(await asyncio.wait_for(ws_a2.recv(), timeout=5))
                    seen_types = {w2["type"], w2_next["type"]}
                    assert seen_types == {"server.welcome", "screen.start"}, f"重连未自动续订画面: {seen_types}"

                    # 下发 AI 任务 + 急停（走新连接 ws_a2）
                    await ws_c.send(
                        json.dumps(
                            {
                                "type": "task.start",
                                "device_id": dev_id,
                                "prompt": "打开记事本",
                                "mode": "dry-run",
                                "display_id": 1,
                                "confirmations": True,
                            }
                        )
                    )
                    t_start = json.loads(await asyncio.wait_for(ws_a2.recv(), timeout=5))
                    assert t_start["type"] == "task.start"
                    assert t_start["provider_spec"] == "deepseek:deepseek-flash"
                    assert t_start["api_key"] == secret_key
                    assert t_start["confirmations"] is True

                    await ws_c.send(json.dumps({"type": "task.abort", "device_id": dev_id}))
                    t_abort = json.loads(await asyncio.wait_for(ws_a2.recv(), timeout=5))
                    assert t_abort["type"] == "task.abort"

        # 5. DPAPI 本机凭证加解密
        cred_file = tmp / "agent-cred.json"
        save_credential(
            AgentCredential(server_url=base_url, device_id=dev_id, device_name="家里主机", device_token=dev_token),
            path=cred_file,
        )
        assert dev_token not in cred_file.read_text(encoding="utf-8")
        loaded = load_credential(path=cred_file)
        assert loaded is not None and loaded.device_token == dev_token

        # 6. 真实 Windows 多屏枚举与 WebP 抓屏
        displays = get_displays_payload()
        assert len(displays) >= 1
        shot = ScreenStreamer().capture_frame(displays[0]["display_id"], "eco", force=True)
        assert shot is not None and shot["mime"] == "image/webp" and len(shot["data"]) > 100

        # 7. 前端构建产物托管可达
        idx = await client.get("/")
        assert idx.status_code == 200 and "Freefall Remote" in idx.text

    # 8. Agent 键鼠构建校验与 FreefallRunner 真进程 dry-run + 审批防死锁校验
    _verify_input_ctrl_and_helpers()
    await _verify_freefall_runner()


def main() -> None:
    port = _free_port()
    with tempfile.TemporaryDirectory(prefix="ffr_e2e_") as td:
        tmp = Path(td)
        app = create_app(_make_settings(tmp, port))
        config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
        server = uvicorn.Server(config)
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()

        for _ in range(50):
            if server.started:
                break
            time.sleep(0.1)
        assert server.started, "Uvicorn 测试服务启动超时"

        try:
            asyncio.run(_run_assertions(f"http://127.0.0.1:{port}", f"ws://127.0.0.1:{port}", tmp))
        finally:
            server.should_exit = True
            thread.join(timeout=3.0)
            app.state.db.close()

    print("ALL E2E TESTS PASSED!")


if __name__ == "__main__":
    main()
