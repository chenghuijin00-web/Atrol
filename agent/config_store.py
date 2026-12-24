"""Agent 本机凭证存储（Windows DPAPI 用户态加密）。

设备长期令牌 device_token 通过 Windows CryptProtectData 加密后存入
D:/FreefallRemote/data/agent-credential.json，确保只有当前本机 Windows 用户可解密。
"""

from __future__ import annotations

import base64
import ctypes
import json
import os
import sys
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CRED_PATH = PROJECT_ROOT / "data" / "agent-credential.json"


@dataclass
class AgentCredential:
    """本机已配对的设备连接凭证。"""

    server_url: str
    device_id: str
    device_name: str
    device_token: str


class _DATA_BLOB(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _dpapi_protect(data: bytes) -> bytes:
    if sys.platform != "win32":
        return data
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    in_buf = ctypes.create_string_buffer(data, len(data))
    in_blob = _DATA_BLOB(len(data), in_buf)
    out_blob = _DATA_BLOB()
    if not crypt32.CryptProtectData(ctypes.byref(in_blob), "FreefallRemote", None, None, None, 0, ctypes.byref(out_blob)):
        raise OSError(ctypes.get_last_error(), "CryptProtectData 失败")
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        kernel32.LocalFree(out_blob.pbData)


def _dpapi_unprotect(data: bytes) -> bytes:
    if sys.platform != "win32":
        return data
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    in_buf = ctypes.create_string_buffer(data, len(data))
    in_blob = _DATA_BLOB(len(data), in_buf)
    out_blob = _DATA_BLOB()
    if not crypt32.CryptUnprotectData(ctypes.byref(in_blob), None, None, None, None, 0, ctypes.byref(out_blob)):
        raise OSError(ctypes.get_last_error(), "CryptUnprotectData 失败")
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        kernel32.LocalFree(out_blob.pbData)


def save_credential(cred: AgentCredential, path: Path | None = None) -> Path:
    """将设备凭证经 DPAPI 加密后落盘。"""
    target = path or Path(os.environ.get("FFR_AGENT_CRED", str(DEFAULT_CRED_PATH)))
    target.parent.mkdir(parents=True, exist_ok=True)
    enc = base64.b64encode(_dpapi_protect(cred.device_token.encode("utf-8"))).decode("ascii")
    payload = {
        "server_url": cred.server_url.rstrip("/"),
        "device_id": cred.device_id,
        "device_name": cred.device_name,
        "token_dpapi": enc,
    }
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return target


def load_credential(path: Path | None = None) -> AgentCredential | None:
    """读取并解密本机设备凭证，未配对时返回 None。"""
    target = path or Path(os.environ.get("FFR_AGENT_CRED", str(DEFAULT_CRED_PATH)))
    if not target.exists():
        return None
    data = json.loads(target.read_text(encoding="utf-8"))
    raw_token = _dpapi_unprotect(base64.b64decode(data["token_dpapi"])).decode("utf-8")
    return AgentCredential(
        server_url=str(data["server_url"]).rstrip("/"),
        device_id=str(data["device_id"]),
        device_name=str(data.get("device_name") or "本机电脑"),
        device_token=raw_token,
    )
