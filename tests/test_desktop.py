"""Windows EXE 冒烟测试，临时目录独立账号、模拟桌面、本机回环，不操作真实桌面。"""
import asyncio
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
from test_mobile import serve_agent, _free_port, httpx, uvicorn, create_app, _make_settings
from dataclasses import replace
from starlette.routing import Route
from starlette.responses import Response

PROBE = """
<script>
(async () => {
  const wait = async f => {
    for (let i=0; i<120; ++i) {
      if (f()) return f()
      await new Promise(r=>setTimeout(r,100))
    }
    throw Error('timeout')
  }
  const find = s => document.querySelector(s)
  const input = (el, val) => {el.value=val; el.dispatchEvent(new Event('input',{bubbles:true}))}
  if (!navigator.userAgent.includes('FreefallDesktop/')) throw Error('desktop')
  await wait(()=>find('.auth-input'))
  input(document.querySelectorAll('.auth-input')[0],'mobile')
  input(document.querySelectorAll('.auth-input')[1],'Demo-pass-123')
  await wait(()=>find('.auth-submit:not(:disabled)'))
  find('.auth-submit').click()
  await wait(()=>find('.access-pill'))
  find('.access-pill').click()
  await wait(()=>find('.tabs button:last-child'))
  find('.tabs button:last-child').click()
  await wait(()=>find('.share select'))
  for (const mode of ['view','control']) {
    const sel = find('.share select')
    sel.value = mode
    sel.dispatchEvent(new Event('change',{bubbles:true}))
    await wait(()=>find('.share > .btn-primary:not(:disabled)'))
    find('.share > .btn-primary').click()
    await wait(()=>find('.share img')?.naturalWidth && find('.share input')?.value.startsWith('https://example.invalid/#share='))
    await wait(()=>find('.entry button:not(:disabled)'))
    find('.entry button').click()
    await wait(()=>!find('.entry'))
  }
  await fetch('/desktop-pass',{method:'POST'})
})()
</script>
"""


async def check(tmp):
    port = _free_port()
    url = f"http://127.0.0.1:{port}"
    os.environ["FFR_PUBLIC_URL"] = "https://example.invalid"
    dist = tmp/"web"/"dist"
    shutil.copytree(ROOT/"web"/"dist",dist)
    index = dist/"index.html"
    index.write_text(index.read_text(encoding="utf8").replace("</body>",PROBE+"</body>"),encoding="utf8")
    shutil.copytree(ROOT/"desktop"/"runtime",tmp/"desktop"/"runtime")
    (tmp/"server").mkdir()
    (tmp/"server"/"app.py").touch()
    exe = shutil.copy(ROOT/"FreefallRemote.exe",tmp)
    app = create_app(replace(_make_settings(tmp,port),web_dist_dir=dist))
    done = asyncio.Event()

    async def passed(request):
        done.set()
        return Response(status_code=204)

    app.routes.insert(0,Route("/desktop-pass",passed,methods=["POST"]))
    server = uvicorn.Server(uvicorn.Config(app,host="127.0.0.1",port=port,log_level="error"))
    task = asyncio.create_task(server.serve())
    agent = proc = None
    try:
        while not server.started:
            await asyncio.sleep(.1)
        async with httpx.AsyncClient(base_url=url,trust_env=False) as http:
            r = await http.post("/api/auth/register",json=dict(username="mobile",password="Demo-pass-123"))
            r.raise_for_status()
            code = (await http.post("/api/devices/pairing")).json()["code"]
            info = (await http.post("/api/devices/pairing/claim",json=dict(code=code,name="电脑",os_type="Windows"))).json()
            ready = asyncio.Event()
            agent = asyncio.create_task(serve_agent(url.replace("http:","ws:")+"/ws/agent",info["device_token"],0,[],ready))
            await asyncio.wait_for(ready.wait(),5)
            env = dict(os.environ, FFR_PORT=str(port))
            proc = subprocess.Popen([exe,"--tray"],cwd=tmp,env=env)
            await asyncio.sleep(2)
            second = subprocess.Popen([exe],cwd=tmp,env=env)
            assert await asyncio.to_thread(second.wait,5) == 0
            await asyncio.wait_for(done.wait(),28)
            assert proc.poll() is None and (await http.get("/api/shares")).json()==[]
            rows = app.state.db._conn.execute(
                "select action_type,summary from audit_logs where action_type like 'share_%' order by id")
            assert [(action, summary.split()[0]) for action, summary in rows] == [
                ("share_create", "view"), ("share_revoke", "view"),
                ("share_create", "control"), ("share_revoke", "control")]
            print("PASS EXE tray restore, single instance, WebView2 login, two share modes, QR, revoke")
    finally:
        if proc and proc.poll() is None:
            proc.terminate()
            proc.wait(5)
        if agent:
            agent.cancel()
            await asyncio.gather(agent,return_exceptions=True)
        server.should_exit=True
        await task
        app.state.db.close()
        await asyncio.sleep(1)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(dir=ROOT/"data") as directory:
        asyncio.run(check(Path(directory)))
