"""临时分享只保存在当前服务进程，访客从不加入账号的消息广播。"""
import asyncio
import hashlib
import json
import re
import secrets
import time
from dataclasses import dataclass

from starlette.responses import JSONResponse
from starlette.websockets import WebSocketDisconnect


@dataclass
class Grant:
    sid: str
    digest: bytes
    owner: int
    device: str
    display: int
    name: str
    permission: str
    expires: int
    origin: str
    session: object
    visitor: object = None

    def info(self):
        return dict(id=self.sid, name=self.name, permission=self.permission,
                    expires_at=self.expires, connected=self.visitor is not None)


class FrameSink:
    """只接收指定屏幕帧。发送前再次核验，避免排队帧在撤销后继续转发。"""
    def __init__(self, ws, valid, role="guest_view"):
        self.ws = ws
        self.valid = valid
        self.role = role
        self.seen = False

    async def send_text(self, raw):
        if self.valid():
            await self.ws.send_text(raw)
            self.seen = True

    async def send_json(self, msg):
        # 设备在鉴权和订阅之间下线时，不转发账号通道的内部错误。
        if msg.get("type") == "error":
            raise WebSocketDisconnect(code=4403)

    async def close(self, code):
        await self.ws.close(code=code)


DANMAKU_COLORS = ("white", "blue", "amber", "green", "rose")


def guest_input(msg, grant):
    """重建允许的消息，目标固定取自授权记录，不能透传任务、审批或设备字段。"""
    if not isinstance(msg, dict):
        return
    if "device_id" in msg or "display_id" in msg:
        return
    kind = msg.get("type")
    result = dict(type=kind, device_id=grant.device, display_id=grant.display)
    # 仅查看和键鼠控制访客均可向主电脑发送桌面弹幕（不触碰任何键鼠或系统操作）
    if kind == "share.danmaku":
        raw_text = msg.get("text")
        if not isinstance(raw_text, str) or "\x00" in raw_text:
            return
        clean = " ".join("".join(" " if ord(c) < 32 or ord(c) == 127 else c for c in raw_text).split())
        if not (0 < len(clean) <= 80):
            return
        color = msg.get("color", "white")
        if color not in DANMAKU_COLORS:
            color = "white"
        return dict(result, text=clean, color=color)
    if grant.permission != "control":
        return
    if kind == "input.mouse":
        action = msg.get("action")
        x, y, dy = msg.get("x"), msg.get("y"), msg.get("dy", 0)
        if action not in ("click", "double", "right_click", "move", "scroll"):
            return
        if not all(type(v) in (float, int) and 0 <= v <= 1 for v in (x, y)):
            return
        if type(dy) is not int or abs(dy) > 120:
            return
        return dict(result, action=action, x=x, y=y, dy=dy)
    if kind == "input.keyboard" and msg.get("key") in ("esc", "enter", "backspace", "tab", "alt+tab"):
        return dict(result, key=msg["key"])
    if kind == "input.text":
        text = msg.get("text")
        if isinstance(text, str) and 0 < len(text) <= 1000 and "\x00" not in text:
            return dict(result, text=text, press_enter=msg.get("press_enter") is True)


def error(status, detail):
    return JSONResponse({"detail": detail}, status_code=status)


class Shares:
    def __init__(self, hub, tunnel, db, current_user, origin):
        self.hub, self.tunnel, self.db = hub, tunnel, db
        self.current_user, self.origin = current_user, origin
        self.items = {}

    def valid(self, g):
        return (self.items.get(g.sid) is g and time.time() < g.expires
                and g.origin == self.tunnel.public_origin
                and self.hub.share_target(g.owner, g.device, g.display) is g.session)

    def drop(self, sid):
        g = self.items.pop(sid, None)
        if g and g.visitor:
            g.visitor.set()

    def clear(self):
        for sid in list(self.items):
            self.drop(sid)

    async def manage(self, request):
        """本机已登录用户创建、列举和撤销自己的限时链接。列表不返回凭证。"""
        user = self.current_user(request)
        if not user:
            return error(401, "请先登录")
        if not request.client or request.client.host not in ("127.0.0.1", "::1"):
            return error(403, "请在中心电脑本机管理分享")
        if request.url.hostname not in ("localhost", "127.0.0.1", "::1"):
            return error(403, "请使用本机控制台")
        if request.method != "GET" and request.headers.get("origin") != str(request.base_url).rstrip("/"):
            return error(403, "请从本机控制台操作")
        for g in list(self.items.values()):
            if not self.valid(g):
                self.drop(g.sid)
        owned = [g for g in self.items.values() if g.owner == user.id]
        if request.method == "GET":
            return JSONResponse([g.info() for g in owned], headers={"Cache-Control": "no-store"})
        if request.method == "DELETE":
            g = self.items.get(request.path_params["sid"])
            if not g or g.owner != user.id:
                return error(404, "分享已失效")
            self.drop(g.sid)
            self.audit(g, "revoke")
            return JSONResponse({"ok": True})
        if len(owned) >= 10:
            return error(409, "已有 10 条分享，请先撤销旧链接")
        try:
            body = await request.json()
        except ValueError:
            return error(400, "无效参数")
        return self.create(user.id, body)

    def create(self, uid, body):
        """仅允许当前在线 HTTPS 通道，令牌只在创建响应的 URL 片段里出现一次。"""
        origin = self.tunnel.public_origin
        if not re.fullmatch(r"https://[a-zA-Z0-9.-]+(?::[0-9]{1,5})?", origin):
            return error(409, "请先开启公网 HTTPS")
        if not isinstance(body, dict):
            return error(400, "无效参数")
        device, display = body.get("device_id"), body.get("display_id")
        minutes, permission = body.get("minutes"), body.get("permission")
        if (not isinstance(device, str) or type(display) is not int or type(minutes) is not int
                or minutes not in (5, 15, 30, 60) or permission not in ("view", "control")):
            return error(400, "请选择有效的设备、权限和时长")
        sess = self.hub.share_target(uid, device, display)
        dev = self.db.get_device(uid, device) if sess else None
        if not dev:
            return error(409, "电脑或显示器不可用")
        label = next(d.label for d in sess.displays if d.display_id == display)
        token = secrets.token_urlsafe(32)
        g = Grant(secrets.token_hex(12), hashlib.sha256(token.encode()).digest(), uid, device,
                  display, f"{dev.name} · {label}", permission, int(time.time()) + minutes*60, origin, sess)
        self.audit(g, "create")
        self.items[g.sid] = g
        asyncio.get_running_loop().call_later(minutes*60, self.drop, g.sid)
        return JSONResponse(dict(g.info(), url=f"{origin}/#share={token}"), headers={"Cache-Control": "no-store"})

    def audit(self, g, action):
        self.db.write_audit("share_" + action, user_id=g.owner, device_id=g.device,
                            summary=f"{g.permission} display={g.display} expires={g.expires}")

    async def visit(self, ws):
        """独立访客连接，首包验证凭证，单链接同一时间只接受一人。"""
        origin = self.tunnel.public_origin
        if not origin or ws.headers.get("origin") != origin or self.origin(ws) != origin:
            await ws.close(code=4403)
            return
        await ws.accept()
        try:
            body = await asyncio.wait_for(ws.receive_json(), 8)
            token = body.get("token") if isinstance(body, dict) else None
            if not isinstance(token, str) or len(token) != 43:
                return
            digest = hashlib.sha256(token.encode()).digest()
            g = next((g for g in self.items.values() if secrets.compare_digest(digest, g.digest)), None)
            if not g or not self.valid(g):
                return
            if g.visitor:
                await ws.send_json(dict(type="share.end", message="此链接已有访客，请稍后再试"))
                return
            stop = g.visitor = asyncio.Event()
            role = "guest_control" if g.permission == "control" else "guest_view"
            sink = FrameSink(ws, lambda: self.valid(g) and g.visitor is stop, role=role)
            try:
                self.audit(g, "join")
                await ws.send_json(dict(type="share.ready", frame_ack=True, **g.info()))
                if not self.valid(g):
                    return
                await self.hub.handle_client_message(g.owner, sink, dict(
                    type="screen.subscribe", device_id=g.device, display_id=g.display, quality="standard",
                    frame_ack=body.get("frame_ack") is True))
                await self.listen(ws, g, sink, stop)
            finally:
                g.visitor = None
                await self.hub.unregister_client(g.owner, sink)
        except (WebSocketDisconnect, ValueError, TimeoutError, OSError, KeyError, RecursionError):
            pass
        finally:
            try:
                await ws.close(code=4403)
            except (RuntimeError, OSError, WebSocketDisconnect):
                pass

    async def listen(self, ws, g, sink, stop):
        """撤销主动唤醒阻塞读取，空闲时也检查到期、断线和锁屏。"""
        ended = asyncio.create_task(stop.wait())
        receive = asyncio.create_task(ws.receive_text())
        danmaku_times: list[float] = []
        try:
            while self.valid(g):
                done, _ = await asyncio.wait([ended, receive], timeout=1, return_when=asyncio.FIRST_COMPLETED)
                if ended in done or not self.valid(g):
                    break
                if receive not in done:
                    continue
                raw = receive.result()
                if not sink.seen or len(raw) > 8192:
                    return
                payload = json.loads(raw)
                if payload == {"type": "screen.ack"}:
                    self.hub.frame_received(sink)
                    receive = asyncio.create_task(ws.receive_text())
                    continue
                msg = guest_input(payload, g)
                if not msg:
                    return
                if not self.valid(g):
                    break
                if msg["type"] == "share.danmaku":
                    now = time.monotonic()
                    danmaku_times = [t for t in danmaku_times if now - t < 10.0]
                    if len(danmaku_times) >= 8 or (danmaku_times and now - danmaku_times[-1] < 0.35):
                        await ws.send_json(dict(type="danmaku.notice", ok=False, message="发送太快了，请稍等片刻"))
                        receive = asyncio.create_task(ws.receive_text())
                        continue
                    danmaku_times.append(now)
                    await self.hub.handle_client_message(g.owner, sink, msg)
                    await ws.send_json(dict(type="danmaku.notice", ok=True))
                else:
                    await self.hub.handle_client_message(g.owner, sink, msg)
                receive = asyncio.create_task(ws.receive_text())
            await ws.send_json(dict(type="share.end", message="分享已结束或电脑已断开，请联系分享者。"))
        finally:
            ended.cancel()
            receive.cancel()
            await asyncio.gather(ended, receive, return_exceptions=True)
