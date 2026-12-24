"""密码哈希、会话签名、AES-256-GCM 密钥信封加密与登录防爆破。

安全设计红线：
1. 数据库不保存明文密码、明文设备 Token 或明文模型 API Key；
2. 服务端日志与接口响应绝不输出明文密钥，仅展示脱敏掩码；
3. 主加密密钥首次启动生成在 data/.master.key，权限尽量收紧。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives.ciphers.aead import AESGCM


def hash_password(password: str) -> str:
    """使用 PBKDF2-HMAC-SHA256（260,000 轮）加随机盐生成密码摘要。"""
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 260_000)
    return f"pbkdf2_sha256$260000${base64.b64encode(salt).decode()}${base64.b64encode(dk).decode()}"


def verify_password(password: str, stored: str) -> bool:
    """常量时间比对密码摘要。"""
    try:
        algo, rounds_s, salt_b64, dk_b64 = stored.split("$", 3)
        if algo != "pbkdf2_sha256":
            return False
        salt = base64.b64decode(salt_b64)
        expected = base64.b64decode(dk_b64)
        actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, int(rounds_s))
        return hmac.compare_digest(actual, expected)
    except Exception:
        return False


def hash_token(raw_token: str) -> str:
    """对高熵设备令牌做 SHA-256 单向摘要入库。"""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def mask_api_key(raw_key: str) -> str:
    """生成用于前端展示的脱敏掩码，如 sk-3bd••••601e。"""
    clean = (raw_key or "").strip()
    if not clean:
        return ""
    if len(clean) <= 8:
        return clean[:2] + "••••"
    return f"{clean[:6]}••••••••{clean[-4:]}"


class SecretBox:
    """基于本地 256-bit 主密钥的 AES-256-GCM 加解密与会话 Token 签发器。"""

    def __init__(self, master_key_path: Path):
        self._key = self._load_or_create_key(master_key_path)
        self._aes = AESGCM(self._key)

    @staticmethod
    def _load_or_create_key(path: Path) -> bytes:
        env_key = os.environ.get("FFR_MASTER_KEY", "").strip()
        if env_key:
            return hashlib.sha256(env_key.encode("utf-8")).digest()
        if path.exists():
            raw = base64.b64decode(path.read_text(encoding="utf-8").strip())
            if len(raw) == 32:
                return raw
        key = secrets.token_bytes(32)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(base64.b64encode(key).decode("ascii"), encoding="utf-8")
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        return key

    def encrypt_secret(self, plaintext: str) -> str:
        """加密敏感字符串（如第三方模型 API Key）返回 Base64 密文包。"""
        if not plaintext:
            return ""
        nonce = secrets.token_bytes(12)
        ct = self._aes.encrypt(nonce, plaintext.encode("utf-8"), None)
        return base64.b64encode(nonce + ct).decode("ascii")

    def decrypt_secret(self, ciphertext: str) -> str:
        """解密密文包；密文为空返回空串。"""
        if not ciphertext:
            return ""
        blob = base64.b64decode(ciphertext)
        nonce, ct = blob[:12], blob[12:]
        return self._aes.decrypt(nonce, ct, None).decode("utf-8")

    def issue_session_token(self, user_id: int, username: str, ttl_seconds: int) -> str:
        """签发带过期时间的 HMAC-SHA256 会话 Token。"""
        payload = {
            "uid": user_id,
            "u": username,
            "exp": int(time.time()) + ttl_seconds,
            "jti": secrets.token_hex(8),
        }
        body = base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":")).encode("utf-8")).decode("ascii")
        sig = hmac.new(self._key, body.encode("ascii"), hashlib.sha256).digest()
        sig_b64 = base64.urlsafe_b64encode(sig).decode("ascii")
        return f"{body}.{sig_b64}"

    def verify_session_token(self, token: str) -> dict[str, Any] | None:
        """验签并校验有效期，失败返回 None。"""
        if not token or "." not in token:
            return None
        try:
            body, sig_b64 = token.split(".", 1)
            expected_sig = hmac.new(self._key, body.encode("ascii"), hashlib.sha256).digest()
            actual_sig = base64.urlsafe_b64decode(sig_b64.encode("ascii"))
            if not hmac.compare_digest(expected_sig, actual_sig):
                return None
            payload = json.loads(base64.urlsafe_b64decode(body.encode("ascii")).decode("utf-8"))
            if int(payload.get("exp", 0)) < int(time.time()):
                return None
            return payload
        except Exception:
            return None


class LoginRateLimiter:
    """按 IP 统计连续登录失败次数，超过阈值临时锁定，防暴力破解。"""

    def __init__(self, max_attempts: int = 8, lock_seconds: int = 300):
        self._max = max_attempts
        self._lock = lock_seconds
        self._failures: dict[str, list[float]] = {}

    def check_allowed(self, ip: str) -> tuple[bool, int]:
        now = time.time()
        window = [ts for ts in self._failures.get(ip, []) if now - ts < self._lock]
        self._failures[ip] = window
        if len(window) >= self._max:
            retry_after = max(1, int(self._lock - (now - window[0])))
            return False, retry_after
        return True, 0

    def record_failure(self, ip: str) -> None:
        now = time.time()
        self._failures.setdefault(ip, []).append(now)

    def clear(self, ip: str) -> None:
        self._failures.pop(ip, None)
