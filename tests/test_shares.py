"""隔离的 HTTP + HTTPS 共享测试。仅使用临时证书、临时用户和模拟设备。"""
import asyncio
import datetime as dt
import json
import os
import ssl
import tempfile
from dataclasses import replace
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_mobile import serve_agent, _free_port, _make_settings, create_app, uvicorn, httpx, websockets


def tls(tmp):
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "localhost")])
    now = dt.datetime.now(dt.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - dt.timedelta(minutes=2))
            .not_valid_after(now + dt.timedelta(hours=1))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost")]), critical=False)
            .sign(key, hashes.SHA256()))
    (tmp / "test.pem").write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    (tmp / "test.key").write_bytes(key.private_bytes(serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    return dict(ssl_keyfile=str(tmp/"test.key"), ssl_certfile=str(tmp/"test.pem"))


async def verify(http, public, tmp, device, events, app):
    ctx = ssl.create_default_context(cafile=str(tmp/"test.pem"))

    async def join(token):
        ws = await websockets.connect(public.replace("https:", "wss:")+"/ws/share",
                                      origin=public, ssl=ctx, proxy=None)
        await ws.send(json.dumps(dict(token=token)))
        return ws

    async def receive(ws):
        return json.loads(await asyncio.wait_for(ws.recv(), 4))

    body = dict(device_id=device, display_id=1, minutes=5, permission="view")
    for patch in [dict(minutes=0), dict(permission="admin"), dict(display_id=9), dict(device_id="other")]:
        assert (await http.post("/api/shares",json={**body, **patch})).status_code in (400,409)
    assert (await http.post("/api/shares",json=body, headers={"Origin":"https://example.invalid"})).status_code == 403
    bad = await join("x"*43)
    await asyncio.wait_for(bad.wait_closed(), 3)
    assert bad.close_code == 4403
    for permission in ["view","control"]:
        body["permission"] = permission
        r = await http.post("/api/shares",json=body)
        assert r.status_code == 200, r.status_code
        item = r.json()
        token = item["url"].split("#share=")[1]
        assert token not in (await http.get("/api/shares")).text
        ws = await join(token)
        assert (await receive(ws))["permission"] == permission
        assert (await receive(ws))["type"] == "screen.frame"
        # 校验主电脑端收到实时观看人数推送，且设备接口返回准确人数
        await asyncio.sleep(.15)
        w_updates = [e[2]["displays"] for e in events if e[1] == "watchers.update"]
        assert w_updates and w_updates[-1] == [dict(display_id=1, viewers=1, controllers=int(permission == "control"))]
        dev_now = (await http.get("/api/devices")).json()[0]
        assert dev_now["viewer_count"] == 1 and dev_now["controller_count"] == int(permission == "control")
        other = await join(token)
        assert (await receive(other))["type"] == "share.end"
        await other.close()
        # 查看和控制链接均允许发送右下角弹幕，且服务端返回回执并精准转发到目标显示器
        before_dm = len(events)
        await ws.send(json.dumps(dict(type="share.danmaku", text=f"来自{permission}的弹幕", color="blue")))
        notice = await receive(ws)
        while notice.get("type") == "screen.frame":
            notice = await receive(ws)
        assert notice.get("type") == "danmaku.notice" and notice.get("ok") is True
        await asyncio.sleep(.15)
        assert len(events) == before_dm + 1
        assert events[-1][1] == "danmaku.show"
        assert events[-1][2]["text"] == f"来自{permission}的弹幕"
        assert events[-1][2]["color"] == "blue"
        assert events[-1][2]["display_id"] == 1
        if permission == "control":
            before_ctrl = len(events)
            await ws.send(json.dumps(dict(type="input.text",text="test")))
            await asyncio.sleep(.2)
            assert len(events) == before_ctrl + 1 and events[-1][2]["device_id"] == device
        before_block = len([e for e in events if e[1] != "watchers.update"])
        await ws.send(json.dumps(dict(type="input.text",text="blocked") if permission=="view"
                                 else dict(type="task.start",prompt_text="blocked")))
        await asyncio.wait_for(ws.wait_closed(),3)
        await asyncio.sleep(.15)
        assert len([e for e in events if e[1] != "watchers.update"]) == before_block
        assert [e[2]["displays"] for e in events if e[1] == "watchers.update"][-1] == []
        ws = await join(token)
        assert (await receive(ws))["type"] == "share.ready"
        if permission == "view":
            assert (await http.delete("/api/shares/"+item["id"])).status_code == 200
        else:
            manager = next(r.endpoint.__self__ for r in app.routes if r.path == "/ws/share")
            manager.items[item["id"]].expires = 0
        await asyncio.wait_for(ws.wait_closed(),3)
        again = await join(token)
        await asyncio.wait_for(again.wait_closed(),3)
        assert again.close_code == 4403
        await asyncio.sleep(.15)
        dev_after = (await http.get("/api/devices")).json()[0]
        assert dev_after["viewer_count"] == 0 and dev_after["controller_count"] == 0
    assert (await http.get("/api/shares")).json() == []
    os.environ["FFR_ALLOW_REGISTER"] = "1"
    async with httpx.AsyncClient(base_url=str(http.base_url),headers=http.headers,trust_env=False) as second:
        await second.post("/api/auth/register",json=dict(username="other",password="Demo-pass-123"))
        assert (await second.post("/api/shares",json=body)).status_code == 409
        item = (await http.post("/api/shares",json=body)).json()
        assert (await second.get("/api/shares")).json() == []
        assert (await second.delete("/api/shares/"+item["id"])).status_code == 404
        assert (await http.delete("/api/shares/"+item["id"])).status_code == 200
    print("PASS permissions, forged messages, expiry, revocation, single viewer, invalid credentials")


async def run(tmp):
    port, secure = _free_port(), _free_port()
    public = f"https://localhost:{secure}"
    os.environ["FFR_PUBLIC_URL"] = public
    url = f"http://127.0.0.1:{port}"
    settings = _make_settings(tmp,port)
    if os.getenv("SHARE_DIST"):
        settings = replace(settings,web_dist_dir=Path(os.environ["SHARE_DIST"]))
    app = create_app(settings)
    servers = [uvicorn.Server(uvicorn.Config(app,host="127.0.0.1",port=p,log_level="error",
               lifespan="off",timeout_keep_alive=1,timeout_graceful_shutdown=15,**opts)) for p,opts in [(port,{}),(secure,tls(tmp))]]
    tasks = [asyncio.create_task(s.serve()) for s in servers]
    events, ready = [], asyncio.Event()
    try:
        while not all(s.started for s in servers):
            await asyncio.sleep(.05)
        async with httpx.AsyncClient(base_url=url,trust_env=False,headers={"origin":url}) as http:
            assert (await http.get("/api/shares")).status_code == 401
            await http.post("/api/auth/register",json=dict(username="mobile",password="Demo-pass-123"))
            code = (await http.post("/api/devices/pairing")).json()["code"]
            info = (await http.post("/api/devices/pairing/claim",json=dict(code=code,name="模拟电脑",os_type="Windows"))).json()
            agent = asyncio.create_task(serve_agent(url.replace("http:","ws:")+"/ws/agent",
                                                  info["device_token"],0,events,ready))
            await asyncio.wait_for(ready.wait(),5)
            await asyncio.sleep(.2)
            device = (await http.get("/api/devices")).json()[0]["id"]
            await verify(http,public,tmp,device,events,app)
            if os.getenv("PLAYWRIGHT_CORE"):
                proc = await asyncio.create_subprocess_exec("node",str(Path(__file__).with_name("shares.cjs")),url)
                assert await proc.wait() == 0
                dm_texts = [e[2]["text"] for e in events if e[1] == "danmaku.show"]
                assert "仅查看弹幕" in dm_texts and "控制端弹幕" in dm_texts
                assert any(e[1] == "input.text" and e[2]["text"] == "访客输入" for e in events)
            from agent.danmaku import format_watcher_label, render_danmaku_pill, render_watcher_badge, sanitize_danmaku_text
            assert sanitize_danmaku_text("  你好\n世界\x00  ") == "你好 世界"
            assert format_watcher_label(1, 0) == "1 人正在查看"
            assert format_watcher_label(2, 1) == "2 人在看 · 1 人可控"
            assert format_watcher_label(1, 1) == "1 人正在控制"
            pill = render_danmaku_pill("右下角访客弹幕测试，看看效果怎么样！", "blue")
            assert pill.mode == "RGBA" and pill.width > 120 and pill.height > 40
            badge = render_watcher_badge(2, 1)
            assert badge.mode == "RGBA" and badge.width > 100 and badge.height > 30
    finally:
        if "agent" in locals():
            await asyncio.sleep(.3)
            agent.cancel()
            await asyncio.gather(agent,return_exceptions=True)
        for s in servers:
            s.should_exit = True
        await asyncio.gather(*tasks)
        app.state.db.close()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        asyncio.run(asyncio.wait_for(run(Path(folder)),100))
