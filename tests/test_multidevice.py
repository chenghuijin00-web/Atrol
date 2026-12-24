"""Loopback only. Run with --seconds 4500 for a longer switching/reconnect soak."""
import argparse
import asyncio
import json
import os
from pathlib import Path
import tempfile
import time

os.environ["FFR_AUTO_PUBLIC"] = "0"
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from test_e2e_server import _free_port, _make_settings, create_app, httpx, uvicorn, websockets


async def send(ws, kind, **data):
    await ws.send(json.dumps(dict(type=kind, **data)))


async def receive(ws, kind):
    async with asyncio.timeout(5):
        while True:
            m = json.loads(await ws.recv())
            if m["type"] == kind:
                return m


async def exercise(url, seconds):
    async with httpx.AsyncClient(base_url=url, trust_env=False) as http:
        auth = await http.post("/api/auth/register", json={"username":"soak", "password":"Sample-pass-123"})
        auth.raise_for_status()
        cookie = "ffr_session=" + auth.cookies["ffr_session"]
        base = url.replace("http:", "ws:") + "/ws/"
        devices = []
        for name in ("studio", "home"):
            code = (await http.post("/api/devices/pairing")).json()["code"]
            result = await http.post("/api/devices/pairing/claim", json=dict(code=code, name=name, os_type="Windows"))
            result.raise_for_status()
            devices.append(result.json())

    async def connect(i):
        ws = await websockets.connect(base+"agent", additional_headers={"Authorization":"Bearer "+devices[i]["device_token"]})
        await receive(ws, "server.welcome")
        await send(ws,"agent.heartbeat",ts=time.time(),displays=[],locked=False)
        await receive(ws,"server.pong")
        await send(ws,"apps.list",apps=[dict(id="app"+str(i),name="App",running=True)])
        return ws

    agents = [await connect(i) for i in range(2)]
    count = switches = reconnects = 0
    start = time.monotonic()
    async with websockets.connect(base+"client", origin=url, additional_headers={"Cookie":cookie}) as client:
        await receive(client, "devices.update")
        while not count or time.monotonic() - start < seconds:
            i = switches % 2
            device = devices[i]["device_id"]
            if switches % 8 == 2:
                await agents[i].close()
                agents[i] = await connect(i)
                reconnects += 1
            for ws in agents:
                await send(ws, "agent.heartbeat", ts=time.time(), displays=[], locked=False)
                await receive(ws,"server.pong")
            await send(client,"screen.subscribe",device_id=device,display_id=1)
            assert (await receive(agents[i],"screen.start"))["display_id"] == 1
            await send(client,"apps.open",device_id=device,app_id="app"+str(1-i))
            assert (await receive(client,"error"))["device_id"] == device
            await send(client,"apps.open",device_id=device,app_id="app"+str(i),path="ignored")
            assert await receive(agents[i],"apps.open") == {"type":"apps.open","app_id":"app"+str(i)}
            for _ in range(8):
                await send(agents[1-i],"screen.frame", display_id=1, data="wrong")
                await send(agents[i],"screen.frame", display_id=1, data="A"*32000)
                frame = await receive(client,"screen.frame")
                assert frame["device_id"] == device and len(frame["data"]) == 32000
                count += 1
                await asyncio.sleep(.12)
            switches += 1
            if switches % 300 == 0:
                print("progress",count,switches,reconnects,flush=True)
        for ws in agents:
            await ws.close()
    print("PASS", count, "frames", switches, "subscriptions", reconnects, "reconnections", round(time.monotonic()-start), "seconds")


async def main(seconds):
    with tempfile.TemporaryDirectory() as tmp:
        port = _free_port()
        app = create_app(_make_settings(Path(tmp),port))
        server = uvicorn.Server(uvicorn.Config(app,host="127.0.0.1",port=port,log_level="error"))
        task = asyncio.create_task(server.serve())
        try:
            while not server.started:
                if task.done():
                    await task
                await asyncio.sleep(.05)
            await exercise("http://127.0.0.1:"+str(port),seconds)
        finally:
            server.should_exit = True
            await task
            app.state.db._conn.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--seconds",type=int,default=4)
    asyncio.run(main(parser.parse_args().seconds))
