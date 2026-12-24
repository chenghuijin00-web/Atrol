"""Exercise the built web UI with two simulated agents. Requires Playwright Core and Chromium."""
import asyncio
import base64
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ["FFR_AUTO_PUBLIC"] = "0"
from test_e2e_server import _free_port, _make_settings, create_app, uvicorn, websockets, httpx
from PIL import Image


async def serve_agent(url, token, index, events, ready):
    sample = None
    if os.getenv("TEST_VIDEO") and not index:
        from agent.video import ffmpeg_path
        proc = await asyncio.create_subprocess_exec(
            ffmpeg_path(), "-loglevel", "error", "-f", "lavfi", "-i", "color=blue:size=1280x800",
            "-frames:v", "1", "-c:v", "libx264", "-f", "h264", "pipe:1", stdout=asyncio.subprocess.PIPE)
        sample, _ = await proc.communicate()
        assert sample and proc.returncode == 0
    image = io.BytesIO()
    Image.new("RGB", (1280, 800), ["#263a55", "#4d3950"][index]).save(image, "WEBP")
    data = base64.b64encode(image.getvalue()).decode()
    async with websockets.connect(url,additional_headers={"Authorization":"Bearer "+token}) as ws:
        async def send(kind, **params):
            await ws.send(json.dumps({"type":kind, **params}))
        displays = [dict(display_id=1,x=0,y=0,width=1280,height=800,is_main=True,label="主屏")]
        if index == 0:
            displays.append(dict(display_id=2,x=0,y=-720,width=1280,height=720,is_main=False,label="副屏"))
        await send("agent.heartbeat", ts=time.time(), displays=displays, displays_changed=True)
        names = ["T3 Code","ChatGPT","Claude","Antigravity","Sharkode","IDEA"] if index == 0 else ["Trae CN","终端"]
        await send("apps.list",apps=[dict(id=str(i),name=n,running=i<2,window="w"+str(i) if i<2 else "") for i,n in enumerate(names)])
        ready.set()
        streaming = False
        heartbeat = time.monotonic()
        display = 1
        while True:
            try:
                m = json.loads(await asyncio.wait_for(ws.recv(),1))
            except TimeoutError:
                m = {}
            if time.monotonic() - heartbeat > 8:
                heartbeat = time.monotonic()
                await send("agent.heartbeat", ts=time.time(), displays=displays, displays_changed=False)
            kind = m.get("type")
            if kind == "screen.start":
                streaming = True
                display = m["display_id"]
                video = sample and display == 1 and m["streams"][0].get("codec") == "h264"
            if kind == "screen.stop":
                streaming = False
            if kind in ("apps.open","apps.close","input.text","task.start","task.confirm_reply","task.abort","danmaku.show","watchers.update"):
                events.append((index,kind,m))
            if kind == "task.start":
                await send("task.confirm_request",task_id=m["task_id"],reason="模拟审批，请核对设备")
            if kind in ("task.confirm_reply","task.abort"):
                await send("task.done",task_id=m["task_id"],status="aborted",message="已停止模拟任务")
            if kind == "apps.open":
                await send("apps.result",app_id=m["app_id"],message="已切到 "+names[int(m["app_id"])])
            if streaming and video:
                await ws.send(bytes.fromhex("00000001 0500 0320 01") + sample)
            elif streaming:
                await send("screen.frame",display_id=display,width=1280,height=800,data=data,mime="image/webp")


async def run():
    with tempfile.TemporaryDirectory() as tmp:
        port = _free_port()
        app = create_app(_make_settings(Path(tmp),port))
        server = uvicorn.Server(uvicorn.Config(app,host="127.0.0.1",port=port,log_level="error",timeout_graceful_shutdown=3))
        task = asyncio.create_task(server.serve())
        agents,events = [],[]
        try:
            while not server.started:
                await asyncio.sleep(.05)
            url = "http://127.0.0.1:"+str(port)
            async with httpx.AsyncClient(base_url=url, trust_env=False) as http:
                r = await http.post("/api/auth/register",json=dict(username="mobile",password="Demo-pass-123"))
                r.raise_for_status()
                profile = await http.post("/api/models/profiles", json=dict(
                    name="测试专用", template_code="deepseek", vendor="deepseek", base_url="https://example.invalid",
                    model_name="simulated", stt_spec="deepseek:asr", api_key="local-test-only", is_default=True))
                profile.raise_for_status()
                for i, name in enumerate(["工作室主机","家里的笔记本电脑"]):
                    code = (await http.post("/api/devices/pairing")).json()["code"]
                    info = (await http.post("/api/devices/pairing/claim",json=dict(code=code,name=name,os_type="Windows"))).json()
                    ready = asyncio.Event()
                    agents.append(asyncio.create_task(serve_agent(url.replace("http:","ws:")+"/ws/agent",info["device_token"],i,events,ready)))
                    await asyncio.wait_for(ready.wait(),5)
            proc = await asyncio.create_subprocess_exec("node",str(Path(__file__).with_name("mobile.cjs")),url)
            assert await proc.wait() == 0
            assert [(i,k) for i,k,_ in events[:3]] == [(0,"apps.open"),(0,"apps.close"),(0,"apps.open")]
            assert events[1][2]["window"] == "w1"
            events = events[2:]
            assert [(i,k) for i,k,_ in events] == [
                (0,"apps.open"), (0,"input.text"), (1,"apps.open"), (0,"task.start"), (0,"task.confirm_reply"),
                (0,"task.start"), (0,"task.abort")]
            assert events[4][2]["allow"] is False
            assert events[4][2]["task_id"] == events[3][2]["task_id"]
            assert events[6][2]["task_id"] == events[5][2]["task_id"]
            assert not events[1][2]["press_enter"] and "汇报" in events[1][2]["text"]
            print("PASS mobile device routing, quick apps, draft, text delivery, cross-device approval and emergency stop")
        finally:
            for agent in agents:
                agent.cancel()
            await asyncio.gather(*agents,return_exceptions=True)
            server.should_exit = True
            await asyncio.wait_for(task,8)
            app.state.db._conn.close()


if __name__ == "__main__":
    asyncio.run(run())
