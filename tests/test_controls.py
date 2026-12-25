"""Regression checks for app routing, display isolation, approvals and result recovery."""
import asyncio
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch, Mock
from zipfile import ZipFile
from io import BytesIO

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_e2e_server import create_app, _make_settings
from agent.apps import AppShelf
from agent.guarded_cli import GuardedExecutor
from agent.freefall_runner import classify_run_outcome, parse_result_line
from freefall.commands import parse_line
from agent.config_store import AgentCredential
from agent.main import AgentDaemon
from server.hub import AgentSession, RealtimeHub
from agent.video import sized_units
from httpx import ASGITransport, AsyncClient


class Socket:
    def __init__(self):
        self.messages = []

    async def send_json(self, payload):
        self.messages.append(payload)

    async def send_bytes(self, data):
        self.messages.append(data)

    async def send_text(self, text):
        self.messages.append(json.loads(text))

    async def close(self, **kwargs):
        pass


class Controls(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        app = create_app(_make_settings(Path(self.dir.name), 12345))
        self.app = app
        self.db = app.state.db
        self.hub = RealtimeHub(self.db)
        self.client = Socket()
        self.agent = Socket()
        self.sess = AgentSession("dev", 1, self.agent)
        self.hub._agents["dev"] = self.sess
        self.hub._user_clients[1] = {self.client}

    def tearDown(self):
        self.db._conn.close()
        self.dir.cleanup()

    async def test_bundle(self):
        async with AsyncClient(transport=ASGITransport(app=self.app), base_url="http://test") as c:
            assert (await c.get("/api/devices/agent.zip")).status_code == 401
            assert (await c.post("/api/auth/register",json={"username":"tester","password":"Example-123"})).status_code == 201
            r = await c.get("/api/devices/agent.zip")
            with ZipFile(BytesIO(r.content)) as archive:
                names = archive.namelist()
                assert len(names) == 16 and "Atrol-Agent/agent/video.py" in names and "Atrol-Agent/agent/guarded_cli.py" in names
                assert "Atrol-Agent/agent/displays.py" in names and "Atrol-Agent/agent/win_input.py" in names
                assert "Atrol-Agent/requirements-agent.txt" in names
                assert all(n.startswith("Atrol-Agent/") and "/data/" not in n for n in names)
                assert "Atrol-Agent/pair-agent.cmd" in names

    async def test_monitors(self):
        b = Socket()
        for c, did in [(self.client, 1), (b, 2)]:
            await self.hub.handle_client_message(1,c,dict(type="screen.subscribe",device_id="dev",display_id=did))
        message = self.agent.messages[-1]
        assert [s["display_id"] for s in message["streams"]] == [1,2]
        daemon = AgentDaemon(AgentCredential("http://127.0.0.1","dev","test","dummy"))
        await daemon._on_message(message)
        assert list(daemon._streams) == [1,2]
        for did in (2,1):
            await self.hub.handle_agent_message(self.sess,dict(type="screen.frame",display_id=did,data=str(did)))
        await asyncio.gather(*self.hub._frame_writers.values())
        assert [f["data"] for f in self.client.messages] == ["1"]
        assert [f["data"] for f in b.messages] == ["2"]
        await self.hub.unregister_client(1,b)
        assert self.agent.messages[-1]["streams"] == [{"display_id":1,"quality":"standard","codec":"webp"}]

    async def test_tunnel_receipts(self):
        self.client.headers = {"origin": "https://screen.example"}
        subscribe = dict(type="screen.subscribe", device_id="dev", display_id=1, frame_ack=True)
        await self.hub.handle_client_message(1, self.client, subscribe)
        assert self.agent.messages[-1]["streams"][0]["remote"]
        for i in range(10):
            await self.hub.handle_agent_message(self.sess, dict(type="screen.frame", display_id=1, data=i))
            await asyncio.gather(*self.hub._frame_writers.values())
        assert [m["data"] for m in self.client.messages] == [0]
        await self.hub.handle_client_message(1, self.client, dict(type="screen.ack"))
        await asyncio.gather(*self.hub._frame_writers.values())
        assert [m["data"] for m in self.client.messages] == [0, 9]
        await self.hub.handle_client_message(1, self.client, dict(subscribe, codec="h264"))
        header = bytes.fromhex("00000001 0500 0320")
        for i in range(11):
            await self.hub.handle_video(self.sess, header + bytes([i == 0, i]))
            await asyncio.gather(*self.hub._frame_writers.values())
        assert len(self.client.messages) == 10
        self.hub.frame_received(self.client)
        await self.hub.handle_video(self.sess, header + bytes([0, 11]))
        await self.hub.handle_video(self.sess, header + bytes([1, 12]))
        await asyncio.gather(*self.hub._frame_writers.values())
        assert len(self.client.messages) == 11 and self.client.messages[-1][-1] == 12
        await self.hub.unregister_client(1, self.client)
        assert not self.hub._windows

    async def test_frame_without_next_picture(self):
        data, sizes = asyncio.StreamReader(), asyncio.StreamReader()
        data.feed_data(b"abcdef")
        sizes.feed_data(b"4\r\n2\n8388609\n")
        frames = sized_units(data, sizes)
        assert await asyncio.wait_for(anext(frames), .5) == b"abcd"
        assert await anext(frames) == b"ef"
        with self.assertRaises(ValueError):
            await anext(frames)

    async def test_slow_public_video_recovers(self):
        self.client.headers = {"origin": "https://screen.example"}
        sub = dict(type="screen.subscribe", device_id="dev", display_id=1,
                   frame_ack=True, codec="h264", quality="standard")
        await self.hub.handle_client_message(1, self.client, sub)
        window = self.hub._windows[self.client]
        key = bytes.fromhex("00000001 0500 0320 01 00")
        for _ in range(8):
            await self.hub.handle_video(self.sess, key)
            await asyncio.gather(*self.hub._frame_writers.values())
            window.sent[0] -= .35
            await self.hub.handle_client_message(1, self.client, dict(type="screen.ack"))
        assert self.agent.messages[-1]["streams"][0]["quality"] == "eco"
        assert self.sess.subscribers[self.client] == (1, "standard")
        for _ in range(30):
            await self.hub.handle_video(self.sess, key)
            await asyncio.gather(*self.hub._frame_writers.values())
            self.hub.frame_received(self.client)
        assert self.agent.messages[-1]["streams"][0]["quality"] == "eco"
        window.fast_since -= 20
        window.last_ack -= 2
        await self.hub.handle_video(self.sess, key)
        await asyncio.gather(*self.hub._frame_writers.values())
        assert self.agent.messages[-1]["streams"][0]["quality"] == "eco"
        self.hub.frame_received(self.client)
        window.fast_since -= 20
        await self.hub.handle_video(self.sess, key)
        assert self.agent.messages[-1]["streams"][0]["quality"] == "standard"
        await asyncio.gather(*self.hub._frame_writers.values())

    async def test_stream_state_notifies_adaptation_and_fallback(self):
        self.client.headers = {"origin": "https://screen.example"}
        sub = dict(type="screen.subscribe", device_id="dev", display_id=1,
                   frame_ack=True, stream_state=True, codec="h264", quality="standard")
        await self.hub.handle_client_message(1, self.client, sub)
        states = [m for m in self.client.messages if isinstance(m, dict) and m.get("type") == "stream.state"]
        assert states[-1] == {
            "type": "stream.state",
            "device_id": "dev",
            "display_id": 1,
            "codec": "h264",
            "requested_quality": "standard",
            "effective_quality": "standard",
            "adapted": False,
            "remote": True,
        }
        window = self.hub._windows[self.client]
        key = bytes.fromhex("00000001 0500 0320 01 00")
        for _ in range(8):
            await self.hub.handle_video(self.sess, key)
            await asyncio.gather(*self.hub._frame_writers.values())
            window.sent[0] -= .35
            await self.hub.handle_client_message(1, self.client, dict(type="screen.ack"))
        states = [m for m in self.client.messages if isinstance(m, dict) and m.get("type") == "stream.state"]
        assert states[-1]["effective_quality"] == "eco" and states[-1]["adapted"] is True
        # 访客/旧客户端回退 WebP 时实时通知前端
        legacy = Socket()
        await self.hub.handle_client_message(1, legacy, dict(type="screen.subscribe", device_id="dev", display_id=1))
        states = [m for m in self.client.messages if isinstance(m, dict) and m.get("type") == "stream.state"]
        assert states[-1]["codec"] == "webp" and states[-1]["adapted"] is False
        assert not [m for m in legacy.messages if isinstance(m, dict) and m.get("type") == "stream.state"]
        await self.hub.unregister_client(1, legacy)
        await self.hub.unregister_client(1, self.client)
        assert not self.sess.state_clients and not self.sess.last_stream_states

    async def test_local_video_keeps_selected_quality(self):
        await self.hub.handle_client_message(1, self.client, dict(
            type="screen.subscribe", device_id="dev", display_id=1, quality="hd",
            frame_ack=True, codec="h264"))
        window = self.hub._windows[self.client]
        window.slow_samples = 8
        await self.hub.handle_video(self.sess, bytes.fromhex("00000001 0500 0320 01 00"))
        await asyncio.gather(*self.hub._frame_writers.values())
        assert window.reduction == 0
        assert self.agent.messages[-1]["streams"] == [{"display_id":1,"quality":"hd","codec":"h264"}]

    async def test_video_subscription(self):
        subscribe = dict(type="screen.subscribe", device_id="dev", display_id=1)
        await self.hub.handle_client_message(1, self.client, dict(subscribe, codec="h264"))
        assert self.agent.messages[-1]["streams"][0]["codec"] == "h264"
        header = bytes.fromhex("00000001 0500 0320")
        key, delta = header + b"\x01idr", header + b"\x00delta"
        await self.hub.handle_video(self.sess, delta)
        await self.hub.handle_video(self.sess, key)
        await self.hub.handle_video(self.sess, delta)  # writer busy
        await asyncio.gather(*self.hub._frame_writers.values())
        await self.hub.handle_video(self.sess, delta)
        assert self.client in self.sess.needs_key
        assert self.client.messages == [b"dev\n" + key]
        legacy = Socket()
        await self.hub.handle_client_message(1, legacy, subscribe)
        assert self.agent.messages[-1]["streams"][0]["codec"] == "webp"
        await self.hub.handle_video(self.sess, key)
        await asyncio.gather(*self.hub._frame_writers.values())
        assert not legacy.messages
        await self.hub.unregister_client(1, legacy)
        assert self.agent.messages[-1]["streams"][0]["codec"] == "h264"
        await self.hub.unregister_client(1, self.client)
        assert not self.sess.video_clients and not self.sess.needs_key

    async def test_stale_session_and_device(self):
        self.sess.apps = [dict(id="t3")]
        await self.hub.handle_client_message(2,self.client,dict(type="apps.open",device_id="dev",app_id="t3"))
        assert not self.agent.messages
        await self.hub.handle_agent_message(AgentSession("dev",1,Socket()),dict(type="apps.list",apps=[]))
        assert self.sess.apps == [dict(id="t3")]

    async def test_approval(self):
        self.sess.active_task_id = "one"
        await self.hub.handle_agent_message(self.sess, dict(type="task.confirm_request",task_id="one",reason="test"))
        valid = dict(type="task.confirm_reply",device_id="dev",task_id="one",
                     request_id=self.sess.approval["request_id"],allow=True)
        for invalid in [dict(valid,task_id="old"),dict(valid,request_id="old")]:
            await self.hub.handle_client_message(1,self.client,invalid)
            assert self.client.messages[-1]["type"] == "error"
        assert not self.agent.messages
        await self.hub.handle_client_message(1,self.client,valid)
        await self.hub.handle_client_message(1,self.client,valid)
        assert self.agent.messages == [valid]

    async def test_recover(self):
        async with AsyncClient(transport=ASGITransport(app=self.app), base_url="http://test") as c:
            await c.post("/api/auth/register",json={"username":"tester","password":"Example-123"})
            code = (await c.post("/api/devices/pairing")).json()["code"]
            dev = (await c.post("/api/devices/pairing/claim",json={"code":code,"name":"test","os_type":"Windows"})).json()
            did = dev["device_id"]
            run = self.db.create_task_run(user_id=1,device_id=did,model_name="fake",input_type="text",
                prompt_text="test",display_id=1, mode="dry-run")
            result = dict(type="task.done",task_id=run.id,status="aborted",message="已停止")
            await self.hub.handle_agent_message(self.sess,result)
            assert self.db.list_task_runs(1,did)[0].status == "running"
            self.sess = self.hub._agents[did] = AgentSession(did,1,self.agent,active_task_id=run.id)
            await self.hub.unregister_agent(did,self.agent)
            self.sess = self.hub._agents[did] = AgentSession(did,1,Socket())
            await self.hub.handle_agent_message(self.sess,result)
            await self.hub.handle_agent_message(self.sess,dict(result,status="succeeded"))
            assert self.db.list_task_runs(1,did)[0].status == "aborted"

    async def test_duplicate_submission(self):
        payload = dict(type="input.text", device_id="dev", request_id="same", text="example")
        for _ in range(2):
            await self.hub.handle_client_message(1,self.client,payload)
        assert self.agent.messages == [payload]

    async def test_repeat_guard_before_keyboard(self):
        events = []
        backend = Mock(max_type_chars=1000)
        backend.post.side_effect = events.append
        executor = GuardedExecutor(backend, Mock(), live=True)
        for line in ["press win", "type codex", "press return", "type 你好", "press return"]:
            result = await executor.execute(parse_line(line), None)
            self.assertTrue(result.injected, result.error)
        before = len(events)
        result = await executor.execute(parse_line("type 你好"), None)
        self.assertFalse(result.injected)
        self.assertTrue(executor.killswitch.stopped)
        self.assertEqual(before, len(events))
        parsed = parse_result_line("result: stopped after 3 turn(s), 9 command(s): " + executor.killswitch.reason)
        status, message = classify_run_outcome(exit_code=1, parsed=parsed)
        self.assertEqual(status, "aborted")
        self.assertIn("已拦截重复输入", message)
        other = GuardedExecutor(backend, Mock(), live=True)
        self.assertTrue((await other.execute(parse_line("type 你好"), None)).injected)
        self.assertTrue((await other.execute(parse_line("press return"), None)).injected)
        self.assertFalse((await other.execute(parse_line("press return"), None)).injected)

    async def test_window_close(self):
        shelf = AppShelf()
        shelf.handles["t3"] = (123, 45, "w1")
        with patch("agent.apps.windows",return_value={"t3":123}), patch.object(shelf,"_pid",return_value=45), \
                patch("agent.apps.ctypes.windll.user32.PostMessageW",return_value=1) as post:
            shelf.close("t3","expired")
            self.assertFalse(post.called)
            shelf.close("t3","w1")
            shelf.close("t3","w1")
            self.assertEqual(post.call_count,1)
            self.assertEqual(post.call_args.args[1],0x0010)
        self.sess.apps = [dict(id="t3",window="w1")]
        for token in ["expired","w1"]:
            await self.hub.handle_client_message(1,self.client,dict(
                type="apps.close",device_id="dev",app_id="t3",window=token))
        self.assertEqual(self.agent.messages,[dict(type="apps.close",app_id="t3",window="w1")])

    def test_allowlist(self):
        shelf = AppShelf()
        shelf.targets = {"t3":"test", "untrusted":"test"}
        with patch("agent.apps.windows",return_value={}), patch("agent.apps.subprocess.Popen") as popen:
            shelf.open("untrusted")
            assert not popen.called
            shelf.open("t3")
            shelf.open("t3")
            assert popen.call_count == 1


if __name__ == "__main__":
    unittest.main()
