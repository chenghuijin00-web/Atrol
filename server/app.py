r"""Freefall Remote 中心服务端 HTTP API 与 WebSocket 路由入口。

启动方式：
  D:\Freefall\brain\python\python.exe -m uvicorn server.app:app --host 0.0.0.0 --port 18765
"""

from __future__ import annotations

import io
import json
import os
import re
import zipfile
import sqlite3
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator

from pydantic import ValidationError
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response
from starlette.routing import Mount, Route, WebSocketRoute
from starlette.staticfiles import StaticFiles
from starlette.websockets import WebSocket, WebSocketDisconnect

from .db import Database
from .hub import RealtimeHub
from .shares import Shares
from .presets import MODEL_PRESETS
from .schemas import (
    AuthBootstrapStatus,
    AuthCredentials,
    AuthResponse,
    DeviceUpdateRequest,
    ModelProfileUpsertRequest,
    ModelTestRequest,
    PairingClaimRequest,
    PairingClaimResponse,
    PairingCreateResponse,
    UserProfile,
)
from .security import LoginRateLimiter, SecretBox
from .settings import ServerSettings, load_settings
from .tunnel import PublicTunnelManager


def _client_ip(request: Request) -> str:
    # Uvicorn applies forwarded headers only for its trusted proxy list.
    return request.client.host if request.client else "unknown"


def _extract_token(request: Request) -> str:
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return request.cookies.get("ffr_session", "").strip()


def _is_https_request(request: Request) -> bool:
    proto = request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
    return proto == "https" or request.url.scheme == "https"


def _public_origin(request: Request | WebSocket) -> str:
    proto = request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower() or request.url.scheme
    proto = {"ws":"http", "wss":"https"}.get(proto, proto)
    host = request.headers.get("x-forwarded-host", "").split(",")[0].strip() or request.headers.get("host", "")
    if host:
        return f"{proto}://{host}".rstrip("/")
    return str(request.base_url).rstrip("/")


def _err(status: int, message: str) -> JSONResponse:
    return JSONResponse({"detail": message}, status_code=status)


def _format_validation_error(exc: Exception) -> str:
    """将 Pydantic 校验异常压缩为简洁中文提示，避免多行英文堆栈污染前端弹窗。"""
    if isinstance(exc, ValidationError):
        field_labels = {
            "username": "用户名",
            "password": "密码",
            "name": "名称",
            "base_url": "接口地址",
            "model_name": "视觉模型名",
            "vendor": "厂商协议",
            "code": "配对码",
        }
        first = exc.errors()[0] if exc.errors() else None
        if first:
            loc = first.get("loc") or ()
            key = str(loc[-1]) if loc else ""
            label = field_labels.get(key, key or "字段")
            err_type = str(first.get("type") or "")
            if "too_short" in err_type:
                min_len = (first.get("ctx") or {}).get("min_length")
                return f"{label}长度不足" + (f"（至少 {min_len} 个字符）" if min_len else "")
            if "too_long" in err_type:
                return f"{label}过长，请缩短后重试"
            if "missing" in err_type:
                return f"请填写{label}"
            msg = str(first.get("msg") or "格式不正确").removeprefix("Value error, ")
            return f"{label}：{msg}"
    return str(exc)


def create_app(settings: ServerSettings | None = None) -> Starlette:
    """工厂函数：便于本地运行与自动化测试隔离数据库。"""
    cfg = settings or load_settings()
    box = SecretBox(cfg.master_key_path)
    db = Database(cfg.db_path, box)
    hub = RealtimeHub(db, heartbeat_timeout_s=cfg.heartbeat_timeout_seconds)
    pair_limiter = LoginRateLimiter(8, 300)
    limiter = LoginRateLimiter(cfg.login_max_attempts, cfg.login_lock_seconds)
    tunnel = PublicTunnelManager(cfg.port)

    def current_user(request: Request) -> UserProfile | None:
        payload = box.verify_session_token(_extract_token(request))
        if not payload:
            return None
        return db.get_user(int(payload["uid"]))

    def require_user(request: Request) -> tuple[UserProfile | None, JSONResponse | None]:
        user = current_user(request)
        if not user:
            return None, _err(401, "未登录或登录已过期，请重新登录")
        return user, None

    shares = Shares(hub, tunnel, db, current_user, _public_origin)

    # ---------- 认证接口 ----------

    async def auth_status(request: Request) -> JSONResponse:
        has_user = db.count_users() > 0
        # 已有首个账号后默认关闭公开注册，防止公网暴露被陌生人注册；需要多账号时设 FFR_ALLOW_REGISTER=1
        allow_reg = (not has_user) or os.environ.get("FFR_ALLOW_REGISTER", "0") == "1"
        return JSONResponse(AuthBootstrapStatus(initialized=has_user, allow_register=allow_reg).model_dump())

    async def auth_register(request: Request) -> JSONResponse:
        if db.count_users() > 0 and os.environ.get("FFR_ALLOW_REGISTER", "0") != "1":
            return _err(403, "当前站点已关闭公开注册")
        try:
            body = AuthCredentials(**(await request.json()))
        except (ValidationError, ValueError) as exc:
            return _err(400, _format_validation_error(exc))
        try:
            user = db.create_user(body.username, body.password)
        except sqlite3.IntegrityError:
            return _err(409, "该用户名已被注册")
        token = box.issue_session_token(user.id, user.username, cfg.token_ttl_seconds)
        db.write_audit("register", user_id=user.id, ip_addr=_client_ip(request), summary=f"创建账号 {user.username}")
        resp = JSONResponse(AuthResponse(token=token, user=user).model_dump(), status_code=201)
        resp.set_cookie(
            "ffr_session",
            token,
            httponly=True,
            secure=_is_https_request(request),
            samesite="lax",
            max_age=cfg.token_ttl_seconds,
        )
        if os.environ.get("FFR_AUTO_PUBLIC") == "1" and tunnel.available and tunnel.snapshot()["status"] == "stopped":
            await tunnel.start(wait_seconds=0)
        return resp

    async def auth_login(request: Request) -> JSONResponse:
        ip = _client_ip(request)
        allowed, retry_after = limiter.check_allowed(ip)
        if not allowed:
            return _err(429, f"登录失败次数过多，请在 {retry_after} 秒后再试")
        try:
            body = AuthCredentials(**(await request.json()))
        except (ValidationError, ValueError):
            return _err(400, "请输入正确的用户名与密码")
        user = db.authenticate_user(body.username, body.password)
        if not user:
            limiter.record_failure(ip)
            db.write_audit("login_failed", ip_addr=ip, summary=f"登录失败 {body.username}")
            return _err(401, "用户名或密码错误")
        limiter.clear(ip)
        token = box.issue_session_token(user.id, user.username, cfg.token_ttl_seconds)
        db.write_audit("login", user_id=user.id, ip_addr=ip, summary=f"登录成功 {user.username}")
        resp = JSONResponse(AuthResponse(token=token, user=user).model_dump())
        resp.set_cookie(
            "ffr_session",
            token,
            httponly=True,
            secure=_is_https_request(request),
            samesite="lax",
            max_age=cfg.token_ttl_seconds,
        )
        return resp

    async def auth_me(request: Request) -> JSONResponse:
        user, err = require_user(request)
        if err:
            return err
        assert user is not None
        return JSONResponse(user.model_dump())

    async def auth_logout(request: Request) -> JSONResponse:
        resp = JSONResponse({"ok": True})
        resp.delete_cookie("ffr_session")
        return resp

    # ---------- 设备与配对接口 ----------

    async def list_devices(request: Request) -> JSONResponse:
        user, err = require_user(request)
        if err:
            return err
        assert user is not None
        devices = hub.enrich_devices(db.list_devices(user.id))
        return JSONResponse([d.model_dump() for d in devices])

    async def create_pairing(request: Request) -> JSONResponse:
        user, err = require_user(request)
        if err:
            return err
        assert user is not None
        code, expires_at = db.create_pairing_code(user.id, cfg.pairing_ttl_seconds)
        server_origin = _public_origin(request)
        if not re.fullmatch(r"https?://[a-zA-Z0-9._-]+(?::[0-9]{1,5})?", server_origin):
            return _err(400, "服务地址无效，请从电脑控制台重新配对")
        cmd_hint = f'.\\start-agent.cmd pair --server "{server_origin}" --code {code} --run'
        return JSONResponse(PairingCreateResponse(code=code, expires_at=expires_at, command_hint=cmd_hint).model_dump())

    async def download_agent(request: Request) -> Response:
        _, err = require_user(request)
        if err:
            return err
        root = Path(__file__).resolve().parent.parent
        # Explicit source files only. Never walk data/, credentials or the local Python runtime.
        files = [
            "run_agent.py",
            "start-agent.cmd",
            "pair-agent.cmd",
            "requirements-agent.txt",
            "agent/__init__.py",
            "agent/apps.py",
            "agent/danmaku.py",
            "agent/displays.py",
            "agent/guarded_cli.py",
            "agent/config_store.py",
            "agent/freefall_runner.py",
            "agent/input_ctrl.py",
            "agent/main.py",
            "agent/screen.py",
            "agent/video.py",
            "agent/win_input.py",
        ]
        if not all((root / name).is_file() for name in files):
            return _err(404, "中心服务未安装电脑端文件")
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
            for name in files:
                bundle.write(root / name, "Atrol-Agent/" + name)
        return Response(buf.getvalue(), media_type="application/zip", headers={
            "Content-Disposition": "attachment; filename=Atrol-Agent.zip",
            "Cache-Control": "no-store"})

    async def claim_pairing(request: Request) -> JSONResponse:
        ip = _client_ip(request)
        allowed, retry = pair_limiter.check_allowed(ip)
        if not allowed:
            return _err(429, f"配对失败次数过多，请在 {retry} 秒后重试")
        try:
            body = PairingClaimRequest(**(await request.json()))
        except (ValidationError, ValueError) as exc:
            return _err(400, _format_validation_error(exc))
        claimed = db.claim_pairing_code(body.code, body.name, body.os_type, body.agent_version)
        if not claimed:
            pair_limiter.record_failure(ip)
            return _err(400, "配对码无效或已过期，请在网页端重新生成")
        pair_limiter.clear(ip)
        dev, raw_token = claimed
        db.write_audit("pair", user_id=dev.user_id, device_id=dev.id, ip_addr=_client_ip(request), summary=f"绑定设备 {dev.name}")
        await hub.broadcast_device_list(dev.user_id)
        return JSONResponse(
            PairingClaimResponse(
                device_id=dev.id,
                device_token=raw_token,
                device_name=dev.name,
                user_id=dev.user_id,
            ).model_dump()
        )

    async def update_device(request: Request) -> JSONResponse:
        user, err = require_user(request)
        if err:
            return err
        assert user is not None
        device_id = request.path_params["device_id"]
        try:
            body = DeviceUpdateRequest(**(await request.json()))
            updated = db.update_device(
                user.id,
                device_id,
                name=body.name,
                active_model_profile_id=body.active_model_profile_id,
            )
        except (ValidationError, ValueError) as exc:
            return _err(400, _format_validation_error(exc))
        if not updated:
            return _err(404, "设备不存在或无权操作")
        if body.active_model_profile_id:
            prof = db.get_model_profile(user.id, body.active_model_profile_id)
            if prof:
                await hub.notify_model_synced(user.id, device_id, f"{prof.vendor}:{prof.model_name}")
        else:
            await hub.broadcast_device_list(user.id)
        return JSONResponse(hub.enrich_devices([updated])[0].model_dump())

    async def revoke_device(request: Request) -> JSONResponse:
        user, err = require_user(request)
        if err:
            return err
        assert user is not None
        device_id = request.path_params["device_id"]
        if not db.revoke_device(user.id, device_id):
            return _err(404, "设备不存在")
        await hub.revoke_online_agent(device_id)
        db.write_audit("revoke", user_id=user.id, device_id=device_id, ip_addr=_client_ip(request), summary="吊销设备授权")
        await hub.broadcast_device_list(user.id)
        return JSONResponse({"ok": True})

    # ---------- 模型预设模板与配置方案 ----------

    async def get_presets(request: Request) -> JSONResponse:
        return JSONResponse([p.model_dump() for p in MODEL_PRESETS])

    async def list_models(request: Request) -> JSONResponse:
        user, err = require_user(request)
        if err:
            return err
        assert user is not None
        return JSONResponse([m.model_dump() for m in db.list_model_profiles(user.id)])

    async def create_model(request: Request) -> JSONResponse:
        user, err = require_user(request)
        if err:
            return err
        assert user is not None
        try:
            body = ModelProfileUpsertRequest(**(await request.json()))
            dto = db.upsert_model_profile(user.id, body)
        except (ValidationError, ValueError) as exc:
            return _err(400, _format_validation_error(exc))
        db.write_audit("model_create", user_id=user.id, summary=f"新增模型方案 {dto.name} ({dto.vendor}:{dto.model_name})")
        return JSONResponse(dto.model_dump(), status_code=201)

    async def update_model(request: Request) -> JSONResponse:
        user, err = require_user(request)
        if err:
            return err
        assert user is not None
        pid = request.path_params["profile_id"]
        try:
            body = ModelProfileUpsertRequest(**(await request.json()))
            dto = db.upsert_model_profile(user.id, body, profile_id=pid)
        except (ValidationError, ValueError) as exc:
            return _err(400, _format_validation_error(exc))
        db.write_audit("model_update", user_id=user.id, summary=f"更新模型方案 {dto.name}")
        return JSONResponse(dto.model_dump())

    async def delete_model(request: Request) -> JSONResponse:
        user, err = require_user(request)
        if err:
            return err
        assert user is not None
        pid = request.path_params["profile_id"]
        if not db.delete_model_profile(user.id, pid):
            return _err(404, "模型配置不存在")
        await hub.broadcast_device_list(user.id)
        return JSONResponse({"ok": True})

    async def test_model(request: Request) -> JSONResponse:
        user, err = require_user(request)
        if err:
            return err
        assert user is not None
        try:
            body = ModelTestRequest(**(await request.json()))
        except (ValidationError, ValueError) as exc:
            return _err(400, _format_validation_error(exc))

        vendor = body.vendor or ""
        base_url = body.base_url or ""
        model_name = body.model_name or ""
        api_key = (body.api_key or "").strip()

        if body.profile_id:
            pair = db.get_decrypted_model_secret(user.id, body.profile_id)
            if not pair:
                return _err(404, "模型配置不存在")
            prof, saved_key = pair
            vendor = vendor or prof.vendor
            base_url = base_url or prof.base_url
            model_name = model_name or prof.model_name
            api_key = api_key or saved_key

        if not vendor or not base_url or not model_name:
            return _err(400, "请补全接口地址与视觉模型名")

        from .vision_test import test_vision_connectivity
        result = await test_vision_connectivity(
            vendor=vendor, base_url=base_url, model_name=model_name, api_key=api_key
        )
        if body.profile_id:
            db.record_model_test(user.id, body.profile_id, result.ok, result.message, result.latency_ms)
        return JSONResponse(result.model_dump())

    async def remote_models(request: Request) -> JSONResponse:
        user, err = require_user(request)
        if err:
            return err
        assert user is not None
        try:
            body = ModelTestRequest(**(await request.json()))
        except (ValidationError, ValueError) as exc:
            return _err(400, _format_validation_error(exc))

        vendor = body.vendor or "openai-compatible"
        base_url = body.base_url or ""
        api_key = (body.api_key or "").strip()
        if body.profile_id:
            pair = db.get_decrypted_model_secret(user.id, body.profile_id)
            if pair:
                prof, saved_key = pair
                base_url = base_url or prof.base_url
                api_key = api_key or saved_key
        if not base_url:
            return _err(400, "请先填写 Base URL")
        try:
            from .vision_test import fetch_remote_models
            res = await fetch_remote_models(vendor=vendor, base_url=base_url, api_key=api_key)
        except Exception as exc:
            return _err(400, str(exc))
        return JSONResponse(res.model_dump())

    # ---------- 历史任务与语音转写 ----------

    async def list_tasks(request: Request) -> JSONResponse:
        user, err = require_user(request)
        if err:
            return err
        assert user is not None
        device_id = request.query_params.get("device_id")
        tasks = db.list_task_runs(user.id, device_id=device_id, limit=25)
        return JSONResponse([t.model_dump() for t in tasks])

    async def voice_transcribe(request: Request) -> JSONResponse:
        user, err = require_user(request)
        if err:
            return err
        assert user is not None
        form = await request.form()
        upload = form.get("file")
        profile_id = str(form.get("profile_id") or "") or None
        if upload is None or not hasattr(upload, "read"):
            return _err(400, "缺少音频文件")
        wav_bytes = await upload.read()
        if not wav_bytes or len(wav_bytes) > 15 * 1024 * 1024:
            return _err(400, "音频为空或超过 15MB 上限")

        pair = db.get_decrypted_model_secret(user.id, profile_id)
        if not pair:
            return _err(400, "请先配置支持语音转写的模型方案（如 DeepSeek 或 OpenAI 模板）")
        prof, api_key = pair
        stt_spec = prof.stt_spec
        base_url = prof.base_url
        if not stt_spec or (not api_key and prof.vendor not in ("ollama", "openai-compatible")):
            # 回退查找用户已配置了 stt_spec 且可用密钥的其它方案（例如 DeepSeek ASR / OpenAI / Gemini）
            for item in db.list_model_profiles(user.id):
                if item.stt_spec and (item.has_key or item.vendor in ("ollama", "openai-compatible")):
                    fallback = db.get_decrypted_model_secret(user.id, item.id)
                    if fallback:
                        stt_spec = fallback[0].stt_spec
                        base_url = fallback[0].base_url
                        api_key = fallback[1]
                        break
        if not stt_spec:
            return _err(400, "当前模型未配置 STT，请使用 DeepSeek / OpenAI / Gemini 模板并填写有效 Key")
        try:
            from .vision_test import transcribe_voice
            res = await transcribe_voice(wav_bytes=wav_bytes, stt_spec=stt_spec, base_url=base_url, api_key=api_key)
        except Exception as exc:
            return _err(400, str(exc))
        return JSONResponse(res.model_dump())

    # ---------- WebSocket：Agent 与 Web 客户端 ----------

    async def ws_agent(websocket: WebSocket) -> None:
        token = websocket.query_params.get("token", "").strip()
        if not token:
            auth = websocket.headers.get("authorization", "")
            if auth.lower().startswith("bearer "):
                token = auth[7:].strip()
        dev = db.verify_device_token(token)
        if not dev:
            await websocket.close(code=4401, reason="invalid device token")
            return
        await websocket.accept()
        sess = await hub.register_agent(dev, websocket)
        await websocket.send_json({"type": "server.welcome", "device_id": dev.id, "device_name": dev.name})
        try:
            while True:
                packet = await websocket.receive()
                if packet["type"] == "websocket.disconnect":
                    break
                if packet.get("bytes") is not None:
                    await hub.handle_video(sess, packet["bytes"])
                else:
                    await hub.handle_agent_message(sess, json.loads(packet["text"]))
        except WebSocketDisconnect:
            pass
        finally:
            await hub.unregister_agent(dev.id, websocket)

    async def ws_client(websocket: WebSocket) -> None:
        origin = websocket.headers.get("origin")
        if origin and origin.rstrip("/") != _public_origin(websocket):
            await websocket.close(code=4403, reason="invalid origin")
            return
        token = websocket.query_params.get("token", "").strip() or websocket.cookies.get("ffr_session", "").strip()
        payload = box.verify_session_token(token)
        if not payload:
            await websocket.close(code=4401, reason="unauthorized")
            return
        user = db.get_user(int(payload["uid"]))
        if not user:
            await websocket.close(code=4401, reason="user not found")
            return
        await websocket.accept()
        await hub.register_client(user.id, websocket)
        try:
            while True:
                msg = await websocket.receive_json()
                await hub.handle_client_message(user.id, websocket, msg)
        except WebSocketDisconnect:
            pass
        finally:
            await hub.unregister_client(user.id, websocket)

    # ---------- 手机公网/局域网访问入口 ----------

    async def network_access(request: Request) -> JSONResponse:
        user, err = require_user(request)
        if err:
            return err
        return JSONResponse(tunnel.snapshot())

    async def network_public_start(request: Request) -> JSONResponse:
        user, err = require_user(request)
        if err:
            return err
        assert user is not None
        snap = await tunnel.start(wait_seconds=8.0)
        db.write_audit("public_tunnel_start", user_id=user.id, ip_addr=_client_ip(request), summary=snap.get("public_url") or snap.get("status", ""))
        return JSONResponse(snap)

    async def network_public_stop(request: Request) -> JSONResponse:
        user, err = require_user(request)
        if err:
            return err
        assert user is not None
        if tunnel.snapshot()["external"]:
            return _err(409, "此地址由外部服务管理，请在服务提供方关闭")
        shares.clear()
        snap = await tunnel.stop()
        db.write_audit("public_tunnel_stop", user_id=user.id, ip_addr=_client_ip(request), summary="关闭公网通道")
        return JSONResponse(snap)

    @asynccontextmanager
    async def lifespan(_app: Starlette) -> AsyncIterator[None]:
        if os.environ.get("FFR_AUTO_PUBLIC", "0") == "1" and db.count_users() and tunnel.available:
            await tunnel.start(wait_seconds=0.0)
        try:
            yield
        finally:
            await tunnel.stop()

    async def health(request: Request) -> JSONResponse:
        return JSONResponse({"ok": True, "service": "freefall-remote"})

    async def spa_index(request: Request) -> Response:
        index_html = cfg.web_dist_dir / "index.html"
        if index_html.exists():
            return FileResponse(index_html, headers={"Cache-Control":"no-cache"})
        return JSONResponse({"service": "freefall-remote", "hint": "请先构建 web 前端 (npm run build)"})

    routes: list[Any] = [
        Route("/api/health", health, methods=["GET"]),
        Route("/api/auth/status", auth_status, methods=["GET"]),
        Route("/api/auth/register", auth_register, methods=["POST"]),
        Route("/api/auth/login", auth_login, methods=["POST"]),
        Route("/api/auth/me", auth_me, methods=["GET"]),
        Route("/api/auth/logout", auth_logout, methods=["POST"]),
        Route("/api/devices", list_devices, methods=["GET"]),
        Route("/api/devices/agent.zip", download_agent, methods=["GET"]),
        Route("/api/devices/pairing", create_pairing, methods=["POST"]),
        Route("/api/devices/pairing/claim", claim_pairing, methods=["POST"]),
        Route("/api/devices/{device_id}", update_device, methods=["PATCH"]),
        Route("/api/devices/{device_id}", revoke_device, methods=["DELETE"]),
        Route("/api/models/presets", get_presets, methods=["GET"]),
        Route("/api/models/profiles", list_models, methods=["GET"]),
        Route("/api/models/profiles", create_model, methods=["POST"]),
        Route("/api/models/profiles/{profile_id}", update_model, methods=["PUT"]),
        Route("/api/models/profiles/{profile_id}", delete_model, methods=["DELETE"]),
        Route("/api/models/test", test_model, methods=["POST"]),
        Route("/api/models/remote", remote_models, methods=["POST"]),
        Route("/api/tasks", list_tasks, methods=["GET"]),
        Route("/api/voice/transcribe", voice_transcribe, methods=["POST"]),
        Route("/api/network/access", network_access, methods=["GET"]),
        Route("/api/network/public/start", network_public_start, methods=["POST"]),
        Route("/api/network/public/stop", network_public_stop, methods=["POST"]),
        WebSocketRoute("/ws/agent", ws_agent),
        WebSocketRoute("/ws/client", ws_client),
        Route("/api/shares", shares.manage, methods=["GET", "POST"]),
        Route("/api/shares/{sid}", shares.manage, methods=["DELETE"]),
        WebSocketRoute("/ws/share", shares.visit),
    ]

    assets_dir = cfg.web_dist_dir / "assets"
    if assets_dir.exists():
        routes.append(Mount("/assets", app=StaticFiles(directory=str(assets_dir)), name="assets"))
    routes.append(Route("/", spa_index, methods=["GET"]))
    routes.append(Route("/{path:path}", spa_index, methods=["GET"]))

    app = Starlette(routes=routes, lifespan=lifespan)
    app.state.db = db
    app.state.hub = hub
    app.state.settings = cfg
    app.state.tunnel = tunnel
    return app


app = create_app()
