"""WebSocket 实时信令、屏幕帧中转与多设备状态中心。

核心职责：
1. 管理同一账号下所有在线电脑 Agent 的长连接与最新屏幕/任务运行态；
2. 网页端订阅哪台设备/哪块屏幕，才通知该 Agent 开始推流，无人观看自动停流省带宽；
3. 转发手动键鼠控制、Freefall AI 任务执行、敏感操作远程审批与急停指令；
4. 严格校验 user_id 归属，防止跨账号窃看屏幕或下发操控指令。
"""

from __future__ import annotations

import asyncio
import json
import time
import secrets
from dataclasses import dataclass, field
from typing import Any

from starlette.websockets import WebSocket

from .db import Database
from .presets import VENDOR_KEY_ENV
from .schemas import DeviceDTO, DisplayInfo


@dataclass
class AgentSession:
    """一台在线被控电脑的运行时连接上下文。"""

    device_id: str
    user_id: int
    ws: WebSocket
    connected_at: float = field(default_factory=time.time)
    last_heartbeat: float = field(default_factory=time.time)
    latency_ms: int = 15
    status: str = "online"
    displays: list[DisplayInfo] = field(default_factory=list)
    active_task_id: str | None = None
    active_task_summary: str | None = None
    apps: list[dict] | None = None
    recent_requests: dict[str, float] = field(default_factory=dict)
    approval: dict | None = None
    subscribers: dict[WebSocket, tuple[int, str]] = field(default_factory=dict)
    video_clients: set[WebSocket] = field(default_factory=set)
    needs_key: set[WebSocket] = field(default_factory=set)
    state_clients: set[WebSocket] = field(default_factory=set)
    last_stream_states: dict[WebSocket, dict[str, Any]] = field(default_factory=dict)
    streaming_display_id: int | None = None
    last_watchers: list[dict[str, int]] = field(default_factory=list)


def _subscriber_role(ws: Any) -> str:
    """区分本机控制台与远程查看/控制连接，避免主电脑打开本地管理页误报有人观看。"""
    explicit = getattr(ws, "role", None)
    if isinstance(explicit, str) and explicit:
        return explicit
    try:
        headers = getattr(ws, "headers", None) or {}
        forwarded = headers.get("x-forwarded-for") or ""
        if forwarded.strip():
            return "owner_remote"
        client = getattr(ws, "client", None)
        host = getattr(client, "host", "") if client else ""
        if host and host not in ("127.0.0.1", "::1", "localhost"):
            return "owner_remote"
    except Exception:
        pass
    return "owner_local"


def _watcher_summary(sess: AgentSession) -> tuple[int, int, list[dict[str, int]]]:
    """统计各显示器上的远程观看与可控人数（访客连接 + 手机/异地本人连接）。"""
    per_disp: dict[int, list[int]] = {}
    total_v = 0
    total_c = 0
    for ws, (disp_id, _q) in list(sess.subscribers.items()):
        role = _subscriber_role(ws)
        if role == "owner_local":
            continue
        is_ctrl = role in ("guest_control", "owner_remote")
        total_v += 1
        if is_ctrl:
            total_c += 1
        slot = per_disp.setdefault(int(disp_id), [0, 0])
        slot[0] += 1
        if is_ctrl:
            slot[1] += 1
    displays = [
        {"display_id": did, "viewers": counts[0], "controllers": counts[1]}
        for did, counts in sorted(per_disp.items())
    ]
    return total_v, total_c, displays


@dataclass
class FrameWindow:
    # A completed send only means that the local proxy accepted the bytes.
    # WebSocket delivery is ordered, so one receipt releases one frame.
    outstanding: int = 0
    latest: str | None = None
    sent: list[float] = field(default_factory=list)
    slow_samples: int = 0
    fast_since: float = 0
    last_ack: float = 0
    reduction: int = 0

    def received(self, now: float) -> None:
        """按 WebSocket 顺序统计发送至回执的耗时，队列最多 8 项。"""
        if not self.sent:
            return
        started = self.sent.pop(0)
        if not started:
            return
        delay = now - started
        self.slow_samples = min(8, self.slow_samples + 1) if delay >= .20 else 0
        if now - self.last_ack > 1:
            self.fast_since = 0
        self.last_ack = now
        if delay < .11:
            self.fast_since = self.fast_since or now
        else:
            self.fast_since = 0

    def adjust(self, quality: str, now: float) -> bool:
        # 连续慢回执才降档，稳定 15 秒再逐档恢复，避免反复重启硬编码进程。
        maximum = {"eco": 0, "standard": 1, "hd": 2}.get(quality, 0)
        if self.slow_samples >= 6 and self.reduction < maximum:
            self.reduction += 1
        elif self.reduction and self.fast_since and now - self.fast_since >= 15 and now - self.last_ack < 1:
            self.reduction -= 1
        else:
            return False
        self.fast_since = self.slow_samples = 0
        # 切档前的在途帧仍需释放计数，但不能用于判断新档位。
        self.sent = [0.0] * len(self.sent)
        return True


class RealtimeHub:
    """全站实时连接管理器。"""

    def __init__(self, db: Database, heartbeat_timeout_s: int = 25):
        self._db = db
        self._timeout = heartbeat_timeout_s
        self._agents: dict[str, AgentSession] = {}  # device_id -> AgentSession
        self._user_clients: dict[int, set[WebSocket]] = {}  # user_id -> web clients
        self._lock = asyncio.Lock()
        self._windows: dict[WebSocket, FrameWindow] = {}
        self._frame_writers: dict[WebSocket, asyncio.Task] = {}

    # ---------- 设备列表实时状态融合 ----------

    def enrich_devices(self, devices: list[DeviceDTO]) -> list[DeviceDTO]:
        """将数据库静态设备列表与内存实时在线状态/延迟/任务进度合并。"""
        now = time.time()
        out: list[DeviceDTO] = []
        for dev in devices:
            sess = self._agents.get(dev.id)
            if sess and (now - sess.last_heartbeat) <= self._timeout:
                total_v, total_c, _ = _watcher_summary(sess)
                out.append(
                    dev.model_copy(
                        update={
                            "status": sess.status,
                            "latency_ms": sess.latency_ms,
                            "last_seen_at": sess.last_heartbeat,
                            "displays": sess.displays or dev.displays,
                            "active_task_summary": sess.active_task_summary,
                            "active_task_id": sess.active_task_id,
                            "apps": sess.apps,
                            "approval": sess.approval if sess.approval and sess.approval["expires"] > time.time() else None,
                            "viewer_count": total_v,
                            "controller_count": total_c,
                        }
                    )
                )
            else:
                out.append(dev.model_copy(update={"status": "offline", "latency_ms": None, "active_task_summary": None}))
        # 在线与忙碌设备优先排前
        order = {"online": 0, "busy": 1, "locked": 2, "offline": 3, "revoked": 4}
        out.sort(key=lambda d: (order.get(d.status, 9), d.created_at))
        return out

    # ---------- Agent 生命周期 ----------

    async def register_agent(self, dev: DeviceDTO, ws: WebSocket) -> AgentSession:
        carried_subs: dict[WebSocket, tuple[int, str]] = {}
        old_ws: WebSocket | None = None
        async with self._lock:
            old = self._agents.get(dev.id)
            if old and old.ws is not ws:
                if old.active_task_id:
                    self._db.update_task_run(old.active_task_id, status="failed", last_message="连接中断，等待电脑回传结果", finished=True)
                old_ws = old.ws
                carried_subs = dict(old.subscribers)
            sess = AgentSession(
                device_id=dev.id,
                user_id=dev.user_id,
                ws=ws,
                displays=list(dev.displays),
                subscribers=carried_subs,
                video_clients=set(old.video_clients) if old else set(),
                needs_key=set(carried_subs),
                state_clients=set(old.state_clients) if old else set(),
            )
            self._agents[dev.id] = sess
        if old_ws is not None:
            try:
                await old_ws.close(code=4001, reason="replaced by new connection")
            except Exception:
                pass
        self._db.update_device_runtime(dev.id, status="online")
        if carried_subs:
            await self._sync_stream_subscription(sess)
        await self.broadcast_device_list(dev.user_id)
        return sess

    async def unregister_agent(self, device_id: str, ws: WebSocket) -> None:
        user_id: int | None = None
        async with self._lock:
            sess = self._agents.get(device_id)
            if not sess or sess.ws is not ws:
                return
            user_id = sess.user_id
            if sess.active_task_id:
                self._db.update_task_run(sess.active_task_id, status="failed", last_message="连接中断，等待电脑回传结果", finished=True)
            for client in sess.subscribers:
                self._windows.pop(client, None)
            del self._agents[device_id]
        self._db.update_device_runtime(device_id, status="offline")
        if user_id is not None:
            await self.broadcast_device_list(user_id)

    async def revoke_online_agent(self, device_id: str) -> None:
        async with self._lock:
            sess = self._agents.pop(device_id, None)
        if sess:
            try:
                await sess.ws.send_json({"type": "device.revoked"})
                await sess.ws.close(code=4003, reason="device revoked")
            except Exception:
                pass

    # ---------- Web 客户端生命周期 ----------

    async def register_client(self, user_id: int, ws: WebSocket) -> None:
        async with self._lock:
            self._user_clients.setdefault(user_id, set()).add(ws)
        await self._send_device_list_to_one(user_id, ws)

    def share_target(self, uid: int, device: str, display: int) -> AgentSession | None:
        """访客绑定在线设备及指定屏幕，锁屏、心跳过期或移除屏幕后停止转发。"""
        sess = self._agents.get(device)
        if not sess or sess.user_id != uid or sess.status not in ("online", "busy"):
            return None
        if time.time() - sess.last_heartbeat > self._timeout:
            return None
        return sess if any(d.display_id == display for d in sess.displays) else None

    async def unregister_client(self, user_id: int, ws: WebSocket) -> None:
        self._windows.pop(ws, None)
        writer = self._frame_writers.pop(ws, None)
        if writer:
            writer.cancel()
        affected_agents: list[AgentSession] = []
        async with self._lock:
            clients = self._user_clients.get(user_id)
            if clients:
                clients.discard(ws)
                if not clients:
                    del self._user_clients[user_id]
            for sess in self._agents.values():
                if ws in sess.subscribers:
                    del sess.subscribers[ws]
                    sess.video_clients.discard(ws)
                    sess.needs_key.discard(ws)
                    sess.state_clients.discard(ws)
                    sess.last_stream_states.pop(ws, None)
                    affected_agents.append(sess)
        for sess in affected_agents:
            await self._sync_stream_subscription(sess)

    # ---------- 消息处理：Agent 上行 ----------

    async def handle_agent_message(self, sess: AgentSession, msg: dict[str, Any]) -> None:
        mtype = msg.get("type")
        now = time.time()
        if self._agents.get(sess.device_id) is not sess:
            return
        if mtype in ("task.event", "task.confirm_request", "task.done"):
            tid = msg.get("task_id")
            if not isinstance(tid, str) or not tid:
                return
            if tid != sess.active_task_id:
                if mtype != "task.done":
                    return
                if not self._db.can_recover_result(sess.user_id, sess.device_id, tid):
                    await sess.ws.send_json({"type": "task.received", "task_id": tid})
                    return
        if mtype == "agent.heartbeat":
            sess.last_heartbeat = now
            sent_ts = msg.get("ts")
            if isinstance(sent_ts, (int, float)):
                sess.latency_ms = max(1, min(9999, int((now - sent_ts) * 1000)))
            raw_displays = msg.get("displays")
            if isinstance(raw_displays, list):
                sess.displays = [DisplayInfo(**d) for d in raw_displays]
            new_status = "locked" if msg.get("locked") else ("busy" if sess.active_task_id else "online")
            status_changed = new_status != sess.status
            sess.status = new_status
            self._db.update_device_runtime(
                sess.device_id,
                status=new_status,
                displays=[d.model_dump() for d in sess.displays] if sess.displays else None,
                agent_version=msg.get("agent_version"),
            )
            await sess.ws.send_json({"type": "server.pong", "ts": now})
            if status_changed or msg.get("displays_changed"):
                await self.broadcast_device_list(sess.user_id)

        elif mtype == "apps.list":
            apps = [{"id": a["id"], "name": a["name"][:40], "running": a.get("running") is True,
                     "window": str(a.get("window") or "")[:48]}
                    for a in msg.get("apps", [])[:64] if isinstance(a, dict)
                    and isinstance(a.get("id"), str) and isinstance(a.get("name"), str)]
            if apps != sess.apps:
                sess.apps = apps
                await self.broadcast_device_list(sess.user_id)
        elif mtype == "input.error":
            await self._broadcast_to_user(sess.user_id, {"type": "error", "device_id": sess.device_id,
                "message": "操作失败，请检查目标窗口、显示器和电脑权限"})
        elif mtype == "apps.result":
            await self._broadcast_to_user(sess.user_id, {"type": mtype, "device_id": sess.device_id,
                "app_id": msg.get("app_id"), "message": str(msg.get("message", ""))[:120]})
        elif mtype == "screen.frame":
            # 将压缩帧直接广播给订阅了该设备的 Web 客户端
            await self._broadcast_to_subscribers(sess, {**msg, "device_id": sess.device_id})

        elif mtype == "task.event":
            if sess.approval:
                sess.approval = None
                await self.broadcast_device_list(sess.user_id)
            tid = msg.get("task_id") or sess.active_task_id
            step = msg.get("step")
            text = str(msg.get("message") or "")
            if tid:
                self._db.update_task_run(tid, step_count=int(step) if isinstance(step, int) else None, last_message=text)
            sess.active_task_summary = text[:60] if text else sess.active_task_summary
            await self._broadcast_to_user(sess.user_id, {**msg, "device_id": sess.device_id})

        elif mtype == "task.confirm_request":
            tid = msg.get("task_id") or sess.active_task_id
            sess.approval = {"task_id": tid, "request_id": secrets.token_hex(8),
                             "reason": str(msg.get("reason") or "敏感操作"), "expires": now + 45}
            msg.update(sess.approval)
            if tid:
                self._db.update_task_run(tid, status="waiting_confirm", last_message=str(msg.get("reason") or "等待敏感操作审批"))
            await self._broadcast_to_user(sess.user_id, {**msg, "device_id": sess.device_id})
            await self.broadcast_device_list(sess.user_id)

        elif mtype == "task.done":
            tid = msg.get("task_id") or sess.active_task_id
            final_status = str(msg.get("status") or "failed")
            if final_status not in ("succeeded", "failed", "aborted"):
                final_status = "failed"
            summary = str(msg.get("message") or "任务结束")
            if tid:
                self._db.update_task_run(
                    tid,
                    status=final_status,
                    step_count=int(msg["step"]) if isinstance(msg.get("step"), int) else None,
                    last_message=summary,
                    finished=True,
                )
            if sess.active_task_id == tid:
                sess.approval = None
                sess.active_task_id = None
                sess.active_task_summary = None
                sess.status = "online"
            await sess.ws.send_json({"type": "task.received", "task_id": tid})
            await self._broadcast_to_user(sess.user_id, {**msg, "device_id": sess.device_id, "status": final_status})
            await self.broadcast_device_list(sess.user_id)

    # ---------- 消息处理：Web 客户端上行 ----------

    async def handle_client_message(self, user_id: int, ws: WebSocket, msg: dict[str, Any]) -> None:
        mtype = msg.get("type")
        device_id = str(msg.get("device_id") or "")

        if mtype == "screen.ack":
            self.frame_received(ws)
            return
        if mtype == "client.ping":
            await ws.send_json({"type": "server.pong", "ts": time.time(), "sent": msg.get("sent")})
            return

        if not device_id:
            await ws.send_json({"type": "error", "message": "缺少 device_id"})
            return

        sess = self._agents.get(device_id)
        if not sess or sess.user_id != user_id or (time.time() - sess.last_heartbeat) > self._timeout:
            await ws.send_json({"type": "error", "device_id": device_id, "message": "设备离线或无权访问"})
            return

        if mtype in ("task.start", "input.text", "apps.open", "apps.close"):
            request_id = str(msg.get("request_id") or "")[:80]
            if request_id:
                now = time.monotonic()
                if request_id in sess.recent_requests and now - sess.recent_requests[request_id] < 120:
                    return
                sess.recent_requests = {k:v for k,v in sess.recent_requests.items() if now - v < 120}
                sess.recent_requests[request_id] = now
                if len(sess.recent_requests) > 256:
                    sess.recent_requests.pop(next(iter(sess.recent_requests)))

        if mtype == "screen.subscribe":
            display_id = int(msg.get("display_id") or 1)
            quality = str(msg.get("quality") or "standard")
            affected_others: list[AgentSession] = []
            async with self._lock:
                # 同一网页客户端先退订其他设备，避免并发拉多路视频流（网络发送放锁外执行）
                for other in self._agents.values():
                    if other is not sess and ws in other.subscribers:
                        del other.subscribers[ws]
                        other.video_clients.discard(ws)
                        other.needs_key.discard(ws)
                        other.state_clients.discard(ws)
                        other.last_stream_states.pop(ws, None)
                        affected_others.append(other)
                sess.subscribers.pop(ws, None)
                sess.subscribers[ws] = (display_id, quality)
                self._windows.pop(ws, None)
                if msg.get("frame_ack") is True:
                    self._windows[ws] = FrameWindow()
                if msg.get("stream_state") is True:
                    sess.state_clients.add(ws)
                    sess.last_stream_states.pop(ws, None)
                else:
                    sess.state_clients.discard(ws)
                    sess.last_stream_states.pop(ws, None)
                if msg.get("codec") == "h264":
                    sess.video_clients.add(ws)
                    sess.needs_key.add(ws)
                else:
                    sess.video_clients.discard(ws)
                    sess.needs_key.discard(ws)
            for other in affected_others:
                await self._sync_stream_subscription(other)
            await self._sync_stream_subscription(sess)

        elif mtype == "screen.unsubscribe":
            async with self._lock:
                if ws in sess.subscribers:
                    self._windows.pop(ws, None)
                sess.subscribers.pop(ws, None)
                sess.video_clients.discard(ws)
                sess.needs_key.discard(ws)
                sess.state_clients.discard(ws)
                sess.last_stream_states.pop(ws, None)
            await self._sync_stream_subscription(sess)

        elif mtype in ("apps.open", "apps.close"):
            key = msg.get("app_id")
            if sess.status != "online" or not any(a["id"] == key for a in sess.apps or []):
                await ws.send_json({"type": "error", "device_id": device_id, "message": "电脑忙碌、已锁定或应用不可用"})
                return
            action = {"type": mtype, "app_id": key}
            if mtype == "apps.close":
                window = msg.get("window")
                if not window or not any(a["id"] == key and a.get("window") == window for a in sess.apps):
                    await ws.send_json({"type": "error", "device_id": device_id, "message": "窗口已变化，请重新选择"})
                    return
                action["window"] = window
            await sess.ws.send_json(action)
            self._db.write_audit("app_close" if mtype == "apps.close" else "app_open",
                                 user_id=user_id, device_id=device_id, summary=key)
        elif mtype in ("input.mouse", "input.keyboard", "input.text"):
            await sess.ws.send_json(msg)

        elif mtype == "share.danmaku":
            raw_text = str(msg.get("text") or "")
            clean = " ".join("".join(" " if ord(c) < 32 or ord(c) == 127 else c for c in raw_text).split())[:80]
            if not clean:
                return
            color = str(msg.get("color") or "white")
            if color not in ("white", "blue", "amber", "green", "rose"):
                color = "white"
            display_id = int(msg.get("display_id") or 1)
            await sess.ws.send_json(
                {"type": "danmaku.show", "display_id": display_id, "text": clean, "color": color}
            )
            self._db.write_audit("share_danmaku", user_id=user_id, device_id=device_id, summary=clean[:60])

        elif mtype == "task.start":
            await self._dispatch_task_start(user_id, ws, sess, msg)

        elif mtype == "task.confirm_reply":
            if (not sess.approval or msg.get("task_id") != sess.active_task_id
                    or msg.get("request_id") != sess.approval["request_id"] or sess.approval["expires"] <= time.time()):
                await ws.send_json({"type": "error", "device_id": device_id, "message": "审批已失效，请查看当前任务"})
                return
            sess.approval = None
            allow = msg.get("allow") is True
            if sess.active_task_id:
                self._db.update_task_run(
                    sess.active_task_id,
                    status="running",
                    last_message="已远程放行敏感操作" if allow else "已拒绝敏感操作",
                )
            await sess.ws.send_json(msg)
            await self._broadcast_to_user(
                user_id,
                {"type": "task.confirm_resolved", "device_id": device_id, "allow": allow},
            )
            await self.broadcast_device_list(user_id)

        elif mtype == "task.abort":
            if not sess.active_task_id or msg.get("task_id", sess.active_task_id) != sess.active_task_id:
                await ws.send_json({"type": "error", "device_id": device_id, "message": "任务已变化，请核对当前状态"})
                return
            await sess.ws.send_json({"type": "task.abort", "task_id": sess.active_task_id})
            await ws.send_json({"type": "task.abort_sent", "device_id": device_id, "task_id": sess.active_task_id})
            self._db.write_audit("task_abort", user_id=user_id, device_id=device_id, summary="用户触发远程急停")

    async def _dispatch_task_start(
        self, user_id: int, ws: WebSocket, sess: AgentSession, msg: dict[str, Any]
    ) -> None:
        if sess.active_task_id:
            await ws.send_json({"type": "error", "device_id": sess.device_id, "message": "该设备已有任务正在运行，请先等待或点急停"})
            return
        prompt = str(msg.get("prompt") or "").strip()
        if not prompt:
            await ws.send_json({"type": "error", "device_id": sess.device_id, "message": "指令不能为空"})
            return
        mode = "live" if msg.get("mode") == "live" else "dry-run"
        display_id = int(msg.get("display_id") or 1)
        input_type = "voice" if msg.get("input_type") == "voice" else "text"
        max_turns = max(1, min(int(msg.get("max_turns") or 10), 25))
        confirmations = msg.get("confirmations") is not False

        dev = self._db.get_device(user_id, sess.device_id)
        secret_pair = self._db.get_decrypted_model_secret(
            user_id, msg.get("model_profile_id") or (dev.active_model_profile_id if dev else None)
        )
        if not secret_pair:
            await ws.send_json({"type": "error", "device_id": sess.device_id, "message": "尚未配置模型，请先在模型模板中选择并保存配置"})
            return
        profile, api_key = secret_pair
        provider_spec = f"{profile.vendor}:{profile.model_name}"
        key_env = VENDOR_KEY_ENV.get(profile.vendor, "OPENAI_COMPATIBLE_API_KEY")

        run = self._db.create_task_run(
            user_id=user_id,
            device_id=sess.device_id,
            model_name=provider_spec,
            input_type=input_type,
            prompt_text=prompt,
            display_id=display_id,
            mode=mode,
        )
        sess.active_task_id = run.id
        sess.active_task_summary = prompt[:60]
        sess.status = "busy"
        self._db.write_audit(
            "live_task" if mode == "live" else "dry_task",
            user_id=user_id,
            device_id=sess.device_id,
            summary=f"[{mode}] {prompt[:80]}",
        )
        await sess.ws.send_json(
            {
                "type": "task.start",
                "task_id": run.id,
                "prompt": prompt,
                "mode": mode,
                "display_id": display_id,
                "max_turns": max_turns,
                "confirmations": confirmations,
                "provider_spec": provider_spec,
                "vendor": profile.vendor,
                "base_url": profile.base_url,
                "key_env": key_env,
                "api_key": api_key,
            }
        )
        await self._broadcast_to_user(
            user_id,
            {
                "type": "task.started",
                "device_id": sess.device_id,
                "task": run.model_dump(),
            },
        )
        await self.broadcast_device_list(user_id)

    async def notify_model_synced(self, user_id: int, device_id: str, model_label: str) -> None:
        """热切换模型后广播最新设备绑定状态。"""
        await self._broadcast_to_user(
            user_id,
            {"type": "model.synced", "device_id": device_id, "model_label": model_label},
        )
        await self.broadcast_device_list(user_id)

    async def _sync_stream_subscription(self, sess: AgentSession) -> None:
        if not sess.subscribers:
            if sess.streaming_display_id is not None:
                sess.streaming_display_id = None
                try:
                    await sess.ws.send_json({"type": "screen.stop"})
                except Exception:
                    pass
        else:
            # One stream per display, shared by clients. The last selection also serves legacy agents.
            base_streams = dict(sess.subscribers.values())
            streams = dict(base_streams)
            legacy = {did for c, (did, _) in sess.subscribers.items() if c not in sess.video_clients}
            remote = {did for c, (did, _) in sess.subscribers.items()
                      if _subscriber_role(c).startswith("guest") or
                      (getattr(c, "headers", {}) or {}).get("origin", "").startswith("https://")}
            target_display, quality = next(reversed(sess.subscribers.values()))
            # 同屏共享一条流，仅调整实际编码档位，保留用户选择用于恢复和退订。
            levels = ("eco", "standard", "hd")
            reductions = {}
            for client, (did, _) in sess.subscribers.items():
                window = self._windows.get(client)
                if did in remote and did not in legacy and window and window.reduction:
                    reductions[did] = max(reductions.get(did, 0), window.reduction)
            for did, steps in reductions.items():
                if streams[did] in levels:
                    streams[did] = levels[max(0, levels.index(streams[did]) - steps)]
            sess.streaming_display_id = target_display
            try:
                await sess.ws.send_json(
                    {"type": "screen.start", "display_id": target_display, "quality": quality,
                     "streams": [{"display_id": did, "quality": q, **({"remote": True} if did in remote else {}),
                                  "codec": "webp" if did in legacy else "h264"}
                                 for did, q in streams.items()]}
                )
            except Exception:
                pass
            # 向声明支持 stream_state 的客户端同步当前实际编码与自动降档状态（不影响旧版客户端）。
            for client, (did, req_q) in list(sess.subscribers.items()):
                if client not in sess.state_clients or did not in streams:
                    continue
                eff_q = streams[did]
                state_msg = {
                    "type": "stream.state",
                    "device_id": sess.device_id,
                    "display_id": did,
                    "codec": "webp" if did in legacy else "h264",
                    "requested_quality": req_q,
                    "effective_quality": eff_q,
                    "adapted": bool(did in reductions and eff_q != base_streams.get(did)),
                    "remote": did in remote,
                }
                if sess.last_stream_states.get(client) != state_msg:
                    sess.last_stream_states[client] = state_msg
                    try:
                        await client.send_json(state_msg)
                    except Exception:
                        pass

        _, _, per_display = _watcher_summary(sess)
        if per_display != sess.last_watchers:
            sess.last_watchers = per_display
            try:
                await sess.ws.send_json({"type": "watchers.update", "displays": per_display})
            except Exception:
                pass
            await self.broadcast_device_list(sess.user_id)

    async def broadcast_device_list(self, user_id: int) -> None:
        devices = self.enrich_devices(self._db.list_devices(user_id))
        payload = {"type": "devices.update", "devices": [d.model_dump() for d in devices]}
        await self._broadcast_to_user(user_id, payload)

    async def _send_device_list_to_one(self, user_id: int, ws: WebSocket) -> None:
        devices = self.enrich_devices(self._db.list_devices(user_id))
        await ws.send_json({"type": "devices.update", "frame_ack": True, "devices": [d.model_dump() for d in devices]})

    async def _broadcast_to_user(self, user_id: int, payload: dict[str, Any]) -> None:
        clients = list(self._user_clients.get(user_id, ()))
        if not clients:
            return
        raw = json.dumps(payload, ensure_ascii=False)
        for c in clients:
            try:
                await c.send_text(raw)
            except Exception:
                pass

    def frame_received(self, client: WebSocket) -> None:
        window = self._windows.get(client)
        if not window or not window.outstanding:
            return
        window.outstanding -= 1
        window.received(time.monotonic())
        if not window.outstanding and window.latest is not None:
            raw, window.latest = window.latest, None
            self._queue_picture(client, raw)

    def _queue_picture(self, client: WebSocket, raw: str) -> None:
        window = self._windows.get(client)
        if window and window.outstanding:
            window.latest = raw
            return
        pending = self._frame_writers.get(client)
        if pending and not pending.done():
            return
        if window:
            window.outstanding += 1
        self._frame_writers[client] = asyncio.create_task(self._send_frame(client, raw))

    async def handle_video(self, sess: AgentSession, data: bytes) -> None:
        if self._agents.get(sess.device_id) is not sess or not 9 < len(data) <= 8 * 1024 * 1024:
            return
        display = int.from_bytes(data[:4], "big")
        # Device identity comes from the authenticated session, never the agent packet.
        raw = sess.device_id.encode() + b"\n" + data
        changed = False
        now = time.monotonic()
        requested = dict(sess.subscribers.values()).get(display)
        for client, (did, _) in sess.subscribers.items():
            if did != display or client not in sess.video_clients:
                continue
            pending = self._frame_writers.get(client)
            window = self._windows.get(client)
            if window and (getattr(client, "headers", {}) or {}).get("origin", "").startswith("https://"):
                changed |= window.adjust(requested, now)
            if (pending and not pending.done()) or (window and window.outstanding >= 8):
                sess.needs_key.add(client)
                continue
            if not data[8] and client in sess.needs_key:
                continue
            sess.needs_key.discard(client)
            if window:
                window.latest = None
                window.outstanding += 1
                window.sent.append(now)
            self._frame_writers[client] = asyncio.create_task(self._send_frame(client, raw))
        if changed:
            await self._sync_stream_subscription(sess)

    async def _broadcast_to_subscribers(self, sess: AgentSession, payload: dict[str, Any]) -> None:
        subs = list(sess.subscribers.keys())
        if not subs:
            return
        raw = json.dumps(payload, ensure_ascii=False)
        for c in subs:
            if sess.subscribers[c][0] != payload.get("display_id"):
                continue
            # A slow phone may drop video frames, but must never stall task and heartbeat handling.
            self._queue_picture(c, raw)

    @staticmethod
    async def _send_frame(client: WebSocket, raw: str | bytes) -> None:
        try:
            send = client.send_bytes if isinstance(raw, bytes) else client.send_text
            await asyncio.wait_for(send(raw), timeout=8)
        except Exception:
            try:
                await client.close(code=1013)
            except Exception:
                pass
