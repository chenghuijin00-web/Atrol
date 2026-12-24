"""SQLite WAL 持久化层。

所有表操作均使用参数化 SQL 与强类型 Pydantic DTO 映射，
并严格按 user_id 隔离设备、模型配置和任务记录。
"""

from __future__ import annotations

import json
import secrets
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from .schemas import (
    DeviceDTO,
    DisplayInfo,
    ModelProfileDTO,
    ModelProfileUpsertRequest,
    TaskRunDTO,
    UserProfile,
)
from .security import SecretBox, hash_password, hash_token, mask_api_key, verify_password


class Database:
    """线程安全的 SQLite 数据访问封装。"""

    def __init__(self, db_path: Path, secret_box: SecretBox):
        self._path = db_path
        self._box = secret_box
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL;")
        self._conn.execute("PRAGMA foreign_keys=ON;")
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock, self._conn:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS users (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    username TEXT NOT NULL UNIQUE,
                    password_hash TEXT NOT NULL,
                    created_at REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS model_profiles (
                    id TEXT PRIMARY KEY,
                    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    name TEXT NOT NULL,
                    template_code TEXT NOT NULL,
                    vendor TEXT NOT NULL,
                    base_url TEXT NOT NULL,
                    model_name TEXT NOT NULL,
                    stt_spec TEXT NOT NULL DEFAULT '',
                    api_key_enc TEXT NOT NULL DEFAULT '',
                    key_masked TEXT NOT NULL DEFAULT '',
                    is_default INTEGER NOT NULL DEFAULT 0,
                    last_test_status TEXT NOT NULL DEFAULT 'untested',
                    last_test_message TEXT NOT NULL DEFAULT '',
                    last_test_ms INTEGER,
                    updated_at REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS devices (
                    id TEXT PRIMARY KEY,
                    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    name TEXT NOT NULL,
                    os_type TEXT NOT NULL DEFAULT 'Windows',
                    device_token_hash TEXT NOT NULL UNIQUE,
                    status TEXT NOT NULL DEFAULT 'offline',
                    last_seen_at REAL,
                    active_model_profile_id TEXT REFERENCES model_profiles(id) ON DELETE SET NULL,
                    displays_json TEXT NOT NULL DEFAULT '[]',
                    agent_version TEXT NOT NULL DEFAULT '0.1.0',
                    created_at REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS pairing_codes (
                    code TEXT PRIMARY KEY,
                    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    expires_at REAL NOT NULL,
                    consumed INTEGER NOT NULL DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS task_runs (
                    id TEXT PRIMARY KEY,
                    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    device_id TEXT NOT NULL REFERENCES devices(id) ON DELETE CASCADE,
                    model_name TEXT NOT NULL,
                    input_type TEXT NOT NULL,
                    prompt_text TEXT NOT NULL,
                    display_id INTEGER NOT NULL DEFAULT 1,
                    mode TEXT NOT NULL,
                    status TEXT NOT NULL,
                    step_count INTEGER NOT NULL DEFAULT 0,
                    last_message TEXT NOT NULL DEFAULT '',
                    started_at REAL NOT NULL,
                    finished_at REAL
                );

                CREATE TABLE IF NOT EXISTS audit_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER,
                    device_id TEXT,
                    action_type TEXT NOT NULL,
                    ip_addr TEXT NOT NULL DEFAULT '',
                    summary TEXT NOT NULL DEFAULT '',
                    created_at REAL NOT NULL
                );
                """
            )

    # ---------- 用户账号 ----------

    def count_users(self) -> int:
        with self._lock:
            row = self._conn.execute("SELECT COUNT(1) AS c FROM users").fetchone()
            return int(row["c"]) if row else 0

    def create_user(self, username: str, password: str) -> UserProfile:
        now = time.time()
        pw_hash = hash_password(password)
        with self._lock, self._conn:
            cur = self._conn.execute(
                "INSERT INTO users (username, password_hash, created_at) VALUES (?, ?, ?)",
                (username, pw_hash, now),
            )
            uid = int(cur.lastrowid)
        return UserProfile(id=uid, username=username, created_at=now)

    def authenticate_user(self, username: str, password: str) -> UserProfile | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT id, username, password_hash, created_at FROM users WHERE username = ?",
                (username,),
            ).fetchone()
        if not row or not verify_password(password, row["password_hash"]):
            return None
        return UserProfile(id=int(row["id"]), username=row["username"], created_at=float(row["created_at"]))

    def get_user(self, user_id: int) -> UserProfile | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT id, username, created_at FROM users WHERE id = ?",
                (user_id,),
            ).fetchone()
        if not row:
            return None
        return UserProfile(id=int(row["id"]), username=row["username"], created_at=float(row["created_at"]))

    # ---------- 配对与设备 ----------

    def create_pairing_code(self, user_id: int, ttl_seconds: int) -> tuple[str, float]:
        """生成 6 位数字配对码（清理已过期旧码）。"""
        now = time.time()
        expires = now + ttl_seconds
        code = f"{secrets.randbelow(900000) + 100000}"
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM pairing_codes WHERE expires_at < ? OR consumed = 1", (now,))
            self._conn.execute(
                "INSERT OR REPLACE INTO pairing_codes (code, user_id, expires_at, consumed) VALUES (?, ?, ?, 0)",
                (code, user_id, expires),
            )
        return code, expires

    def claim_pairing_code(
        self, code: str, name: str, os_type: str, agent_version: str
    ) -> tuple[DeviceDTO, str] | None:
        """原子校验并消费配对码，创建新设备记录并返回一次性明文 device_token。"""
        clean = "".join(ch for ch in code if ch.isdigit())
        now = time.time()
        with self._lock, self._conn:
            row = self._conn.execute(
                "SELECT code, user_id, expires_at, consumed FROM pairing_codes WHERE code = ?",
                (clean,),
            ).fetchone()
            if not row or row["consumed"] or float(row["expires_at"]) < now:
                return None
            user_id = int(row["user_id"])
            self._conn.execute("UPDATE pairing_codes SET consumed = 1 WHERE code = ?", (clean,))
            default_profile = self._conn.execute(
                "SELECT id FROM model_profiles WHERE user_id = ? ORDER BY is_default DESC, updated_at DESC LIMIT 1",
                (user_id,),
            ).fetchone()
            device_id = f"dev_{secrets.token_hex(6)}"
            raw_token = f"ffdev_{secrets.token_urlsafe(32)}"
            token_hash = hash_token(raw_token)
            self._conn.execute(
                """
                INSERT INTO devices
                (id, user_id, name, os_type, device_token_hash, status, last_seen_at,
                 active_model_profile_id, displays_json, agent_version, created_at)
                VALUES (?, ?, ?, ?, ?, 'offline', NULL, ?, '[]', ?, ?)
                """,
                (
                    device_id,
                    user_id,
                    name.strip(),
                    os_type.strip() or "Windows",
                    token_hash,
                    default_profile["id"] if default_profile else None,
                    agent_version,
                    now,
                ),
            )
        dto = self.get_device(user_id, device_id)
        assert dto is not None
        return dto, raw_token

    def verify_device_token(self, raw_token: str) -> DeviceDTO | None:
        """校验 Agent 持有的长期令牌，吊销状态拒绝接入。"""
        token_hash = hash_token(raw_token)
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM devices WHERE device_token_hash = ? AND status != 'revoked'",
                (token_hash,),
            ).fetchone()
        return self._row_to_device(row) if row else None

    def list_devices(self, user_id: int) -> list[DeviceDTO]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM devices WHERE user_id = ? AND status != 'revoked' ORDER BY created_at ASC",
                (user_id,),
            ).fetchall()
        return [self._row_to_device(r) for r in rows]

    def get_device(self, user_id: int, device_id: str) -> DeviceDTO | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM devices WHERE id = ? AND user_id = ? AND status != 'revoked'",
                (device_id, user_id),
            ).fetchone()
        return self._row_to_device(row) if row else None

    def update_device(
        self, user_id: int, device_id: str, *, name: str | None = None, active_model_profile_id: str | None = None
    ) -> DeviceDTO | None:
        with self._lock, self._conn:
            existing = self._conn.execute(
                "SELECT id FROM devices WHERE id = ? AND user_id = ? AND status != 'revoked'",
                (device_id, user_id),
            ).fetchone()
            if not existing:
                return None
            if name is not None:
                self._conn.execute("UPDATE devices SET name = ? WHERE id = ?", (name.strip(), device_id))
            if active_model_profile_id is not None:
                # 严格校验目标模型配置归属同一账号
                prof = self._conn.execute(
                    "SELECT id FROM model_profiles WHERE id = ? AND user_id = ?",
                    (active_model_profile_id, user_id),
                ).fetchone()
                if not prof:
                    raise ValueError("模型配置不存在或无权访问")
                self._conn.execute(
                    "UPDATE devices SET active_model_profile_id = ? WHERE id = ?",
                    (active_model_profile_id, device_id),
                )
        return self.get_device(user_id, device_id)

    def update_device_runtime(
        self, device_id: str, *, status: str, displays: list[dict[str, Any]] | None = None, agent_version: str | None = None
    ) -> None:
        now = time.time()
        with self._lock, self._conn:
            if displays is not None:
                self._conn.execute(
                    "UPDATE devices SET status = ?, last_seen_at = ?, displays_json = ? WHERE id = ? AND status != 'revoked'",
                    (status, now, json.dumps(displays, ensure_ascii=False), device_id),
                )
            else:
                self._conn.execute(
                    "UPDATE devices SET status = ?, last_seen_at = ? WHERE id = ? AND status != 'revoked'",
                    (status, now, device_id),
                )
            if agent_version:
                self._conn.execute("UPDATE devices SET agent_version = ? WHERE id = ?", (agent_version, device_id))

    def revoke_device(self, user_id: int, device_id: str) -> bool:
        with self._lock, self._conn:
            cur = self._conn.execute(
                "UPDATE devices SET status = 'revoked' WHERE id = ? AND user_id = ?",
                (device_id, user_id),
            )
            return cur.rowcount > 0

    @staticmethod
    def _row_to_device(row: sqlite3.Row) -> DeviceDTO:
        raw_displays = json.loads(row["displays_json"] or "[]")
        displays = [DisplayInfo(**d) for d in raw_displays]
        return DeviceDTO(
            id=row["id"],
            user_id=int(row["user_id"]),
            name=row["name"],
            os_type=row["os_type"],
            status=row["status"],
            last_seen_at=float(row["last_seen_at"]) if row["last_seen_at"] is not None else None,
            active_model_profile_id=row["active_model_profile_id"],
            displays=displays,
            agent_version=row["agent_version"],
            created_at=float(row["created_at"]),
        )

    # ---------- 模型配置方案 ----------

    def list_model_profiles(self, user_id: int) -> list[ModelProfileDTO]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM model_profiles WHERE user_id = ? ORDER BY is_default DESC, updated_at DESC",
                (user_id,),
            ).fetchall()
        return [self._row_to_profile(r) for r in rows]

    def get_model_profile(self, user_id: int, profile_id: str) -> ModelProfileDTO | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM model_profiles WHERE id = ? AND user_id = ?",
                (profile_id, user_id),
            ).fetchone()
        return self._row_to_profile(row) if row else None

    def get_decrypted_model_secret(self, user_id: int, profile_id: str | None) -> tuple[ModelProfileDTO, str] | None:
        """读取指定或默认模型配置及其解密后的 API Key（仅限服务端内部注入使用，严禁返回给前端）。"""
        with self._lock:
            if profile_id:
                row = self._conn.execute(
                    "SELECT * FROM model_profiles WHERE id = ? AND user_id = ?",
                    (profile_id, user_id),
                ).fetchone()
            else:
                row = self._conn.execute(
                    "SELECT * FROM model_profiles WHERE user_id = ? ORDER BY is_default DESC, updated_at DESC LIMIT 1",
                    (user_id,),
                ).fetchone()
        if not row:
            return None
        return self._row_to_profile(row), self._box.decrypt_secret(row["api_key_enc"])

    def upsert_model_profile(
        self, user_id: int, req: ModelProfileUpsertRequest, profile_id: str | None = None
    ) -> ModelProfileDTO:
        now = time.time()
        with self._lock, self._conn:
            if profile_id:
                existing = self._conn.execute(
                    "SELECT * FROM model_profiles WHERE id = ? AND user_id = ?",
                    (profile_id, user_id),
                ).fetchone()
                if not existing:
                    raise ValueError("模型配置不存在")
                if req.api_key is not None and req.api_key.strip() != "":
                    key_enc = self._box.encrypt_secret(req.api_key.strip())
                    key_masked = mask_api_key(req.api_key.strip())
                else:
                    key_enc = existing["api_key_enc"]
                    key_masked = existing["key_masked"]
                if req.is_default:
                    self._conn.execute("UPDATE model_profiles SET is_default = 0 WHERE user_id = ?", (user_id,))
                self._conn.execute(
                    """
                    UPDATE model_profiles
                    SET name=?, template_code=?, vendor=?, base_url=?, model_name=?, stt_spec=?,
                        api_key_enc=?, key_masked=?, is_default=?, updated_at=?
                    WHERE id=? AND user_id=?
                    """,
                    (
                        req.name.strip(),
                        req.template_code.strip(),
                        req.vendor.strip(),
                        req.base_url.strip().rstrip("/"),
                        req.model_name.strip(),
                        req.stt_spec.strip(),
                        key_enc,
                        key_masked,
                        1 if req.is_default else 0,
                        now,
                        profile_id,
                        user_id,
                    ),
                )
                pid = profile_id
            else:
                pid = f"mp_{secrets.token_hex(6)}"
                count_row = self._conn.execute(
                    "SELECT COUNT(1) AS c FROM model_profiles WHERE user_id = ?", (user_id,)
                ).fetchone()
                make_default = req.is_default or int(count_row["c"]) == 0
                if make_default:
                    self._conn.execute("UPDATE model_profiles SET is_default = 0 WHERE user_id = ?", (user_id,))
                raw_key = (req.api_key or "").strip()
                key_enc = self._box.encrypt_secret(raw_key) if raw_key else ""
                key_masked = mask_api_key(raw_key) if raw_key else ""
                self._conn.execute(
                    """
                    INSERT INTO model_profiles
                    (id, user_id, name, template_code, vendor, base_url, model_name, stt_spec,
                     api_key_enc, key_masked, is_default, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        pid,
                        user_id,
                        req.name.strip(),
                        req.template_code.strip(),
                        req.vendor.strip(),
                        req.base_url.strip().rstrip("/"),
                        req.model_name.strip(),
                        req.stt_spec.strip(),
                        key_enc,
                        key_masked,
                        1 if make_default else 0,
                        now,
                    ),
                )
                # 首次新增默认模型时自动关联尚未绑定模型的设备
                if make_default:
                    self._conn.execute(
                        "UPDATE devices SET active_model_profile_id = ? WHERE user_id = ? AND active_model_profile_id IS NULL",
                        (pid, user_id),
                    )
        dto = self.get_model_profile(user_id, pid)
        assert dto is not None
        return dto

    def record_model_test(self, user_id: int, profile_id: str, ok: bool, message: str, latency_ms: int) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                """
                UPDATE model_profiles
                SET last_test_status=?, last_test_message=?, last_test_ms=?, updated_at=?
                WHERE id=? AND user_id=?
                """,
                ("passed" if ok else "failed", message[:240], latency_ms, time.time(), profile_id, user_id),
            )

    def delete_model_profile(self, user_id: int, profile_id: str) -> bool:
        with self._lock, self._conn:
            row = self._conn.execute(
                "SELECT is_default FROM model_profiles WHERE id = ? AND user_id = ?",
                (profile_id, user_id),
            ).fetchone()
            if not row:
                return False
            was_default = bool(row["is_default"])
            self._conn.execute(
                "DELETE FROM model_profiles WHERE id = ? AND user_id = ?",
                (profile_id, user_id),
            )
            # 若删掉了默认方案，自动把最新一条剩余方案提升为默认，避免设备无默认模型
            if was_default:
                next_row = self._conn.execute(
                    "SELECT id FROM model_profiles WHERE user_id = ? ORDER BY updated_at DESC LIMIT 1",
                    (user_id,),
                ).fetchone()
                if next_row:
                    self._conn.execute("UPDATE model_profiles SET is_default = 1 WHERE id = ?", (next_row["id"],))
            return True

    @staticmethod
    def _row_to_profile(row: sqlite3.Row) -> ModelProfileDTO:
        return ModelProfileDTO(
            id=row["id"],
            user_id=int(row["user_id"]),
            name=row["name"],
            template_code=row["template_code"],
            vendor=row["vendor"],
            base_url=row["base_url"],
            model_name=row["model_name"],
            stt_spec=row["stt_spec"],
            key_masked=row["key_masked"],
            has_key=bool(row["api_key_enc"]),
            is_default=bool(row["is_default"]),
            last_test_status=row["last_test_status"],
            last_test_message=row["last_test_message"],
            last_test_ms=int(row["last_test_ms"]) if row["last_test_ms"] is not None else None,
            updated_at=float(row["updated_at"]),
        )

    # ---------- 任务记录与审计 ----------

    def create_task_run(
        self,
        *,
        user_id: int,
        device_id: str,
        model_name: str,
        input_type: str,
        prompt_text: str,
        display_id: int,
        mode: str,
    ) -> TaskRunDTO:
        tid = f"tsk_{secrets.token_hex(6)}"
        now = time.time()
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO task_runs
                (id, user_id, device_id, model_name, input_type, prompt_text, display_id, mode, status, step_count, last_message, started_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'running', 0, '已下发至设备', ?)
                """,
                (tid, user_id, device_id, model_name, input_type, prompt_text, display_id, mode, now),
            )
        return TaskRunDTO(
            id=tid,
            user_id=user_id,
            device_id=device_id,
            model_name=model_name,
            input_type=input_type,  # type: ignore[arg-type]
            prompt_text=prompt_text,
            display_id=display_id,
            mode=mode,  # type: ignore[arg-type]
            status="running",
            step_count=0,
            last_message="已下发至设备",
            started_at=now,
        )

    def update_task_run(
        self, task_id: str, *, status: str | None = None, step_count: int | None = None, last_message: str | None = None, finished: bool = False
    ) -> None:
        fields: list[str] = []
        vals: list[Any] = []
        if status is not None:
            fields.append("status = ?")
            vals.append(status)
        if step_count is not None:
            fields.append("step_count = ?")
            vals.append(step_count)
        if last_message is not None:
            fields.append("last_message = ?")
            vals.append(last_message[:400])
        if finished:
            fields.append("finished_at = ?")
            vals.append(time.time())
        if not fields:
            return
        vals.append(task_id)
        with self._lock, self._conn:
            self._conn.execute(f"UPDATE task_runs SET {', '.join(fields)} WHERE id = ?", vals)

    def can_recover_result(self, user_id: int, device_id: str, task_id: str) -> bool:
        with self._lock:
            row = self._conn.execute(
                "SELECT status,last_message FROM task_runs WHERE user_id=? AND device_id=? AND id=?",
                (user_id, device_id, task_id),
            ).fetchone()
        return bool(row and (row["status"] in ("running", "waiting_confirm")
                             or row["last_message"] == "连接中断，等待电脑回传结果"))

    def list_task_runs(self, user_id: int, device_id: str | None = None, limit: int = 20) -> list[TaskRunDTO]:
        limit = max(1, min(limit, 50))
        with self._lock:
            if device_id:
                rows = self._conn.execute(
                    "SELECT * FROM task_runs WHERE user_id = ? AND device_id = ? ORDER BY started_at DESC LIMIT ?",
                    (user_id, device_id, limit),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM task_runs WHERE user_id = ? ORDER BY started_at DESC LIMIT ?",
                    (user_id, limit),
                ).fetchall()
        return [
            TaskRunDTO(
                id=r["id"],
                user_id=int(r["user_id"]),
                device_id=r["device_id"],
                model_name=r["model_name"],
                input_type=r["input_type"],
                prompt_text=r["prompt_text"],
                display_id=int(r["display_id"]),
                mode=r["mode"],
                status=r["status"],
                step_count=int(r["step_count"]),
                last_message=r["last_message"],
                started_at=float(r["started_at"]),
                finished_at=float(r["finished_at"]) if r["finished_at"] is not None else None,
            )
            for r in rows
        ]

    def write_audit(
        self, action_type: str, *, user_id: int | None = None, device_id: str | None = None, ip_addr: str = "", summary: str = ""
    ) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO audit_logs (user_id, device_id, action_type, ip_addr, summary, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (user_id, device_id, action_type, ip_addr, summary[:300], time.time()),
            )

    def close(self) -> None:
        with self._lock:
            self._conn.close()
