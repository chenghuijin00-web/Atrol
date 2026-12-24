"""内嵌公网 HTTPS 隧道管理器（基于本机 cpolar）与局域网地址探测。

职责：
1. 让用户双击 start-all.cmd 或在网页点击「开启公网」即可自动建立公网 HTTPS 通道，
   无需再手动开黑框或复制日志里的域名；
2. 实时解析 cpolar 输出的 https://xxxx.cpolar.top 地址并供已登录网页端展示与扫码；
3. 服务端退出时自动清理 cpolar 子进程，不残留孤儿进程。
"""

from __future__ import annotations

import asyncio
import ipaddress
import os
import re
import shutil
import socket
from pathlib import Path
from typing import Any

TUNNEL_HTTPS_RE = re.compile(r"Tunnel established at (https://[^\s\"']+)", re.I)


def _find_cpolar_bin() -> Path:
    """按环境变量 -> PATH -> 常见安装目录自动探测 cpolar 可执行文件。"""
    env_bin = (os.environ.get("ATROL_CPOLAR_BIN") or os.environ.get("FFR_CPOLAR_BIN") or "").strip()
    if env_bin:
        return Path(env_bin)
    found = shutil.which("cpolar")
    if found:
        return Path(found)
    candidates = [
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "cpolar" / "cpolar.exe",
        Path(os.environ.get("LOCALAPPDATA", "")) / "cpolar" / "cpolar.exe",
        Path(r"D:\cpolar\cpolar.exe"),
    ]
    for path in candidates:
        if path.is_file():
            return path
    return Path("cpolar.exe")


def detect_lan_ip() -> str:
    """探测本机真实局域网 IPv4（优先常见私网段，避开 Clash 198.18.x 虚拟网卡与 127/169.254）。"""
    candidates: list[str] = []
    try:
        hostname = socket.gethostname()
        for info in socket.getaddrinfo(hostname, None, socket.AF_INET):
            ip = info[4][0]
            try:
                addr = ipaddress.ip_address(ip)
            except ValueError:
                continue
            if addr.is_loopback or addr.is_link_local:
                continue
            # 跳过常见的代理 TUN 虚拟网段 198.18.0.0/15
            if ip.startswith("198.18.") or ip.startswith("198.19."):
                continue
            candidates.append(ip)
    except Exception:
        pass

    # 优先 192.168.x.x -> 10.x.x.x -> 172.16-31.x.x -> 其它
    for prefix in ("192.168.", "10.", "172."):
        for ip in candidates:
            if ip.startswith(prefix):
                return ip
    if candidates:
        return candidates[0]

    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("223.5.5.5", 80))
            ip = s.getsockname()[0]
            if not ip.startswith("198.18."):
                return ip
    except Exception:
        pass
    return "127.0.0.1"


class PublicTunnelManager:
    """托管本机 cpolar HTTP/HTTPS 隧道生命周期。"""

    def __init__(self, port: int, cpolar_bin: Path | None = None):
        self._port = port
        self._bin = cpolar_bin or _find_cpolar_bin()
        self._region = os.environ.get("FFR_CPOLAR_REGION", "cn_top").strip() or "cn_top"
        self._proc: asyncio.subprocess.Process | None = None
        self._reader_task: asyncio.Task[None] | None = None
        self._status: str = "stopped" if self._bin.exists() else "unavailable"
        self._configured_url = os.environ.get("FFR_PUBLIC_URL", "").strip().rstrip("/")
        self._public_url = self._configured_url
        self._error: str = ""
        self._ready_event: asyncio.Event | None = None
        self._lock = asyncio.Lock()
        if self._public_url:
            self._status = "online"

    @property
    def available(self) -> bool:
        return self._bin.exists() or bool(os.environ.get("FFR_PUBLIC_URL", "").strip())

    @property
    def public_origin(self) -> str:
        """读取在线地址，逐帧校验分享时避免探测局域网网卡。"""
        return self._public_url if self._status == "online" else ""

    def snapshot(self) -> dict[str, Any]:
        lan_ip = detect_lan_ip()
        return {
            "status": self._status,
            "public_url": self._public_url,
            "lan_url": f"http://{lan_ip}:{self._port}",
            "available": self.available,
            "external": bool(self._configured_url),
            "error_message": self._error,
            "register_closed": os.environ.get("FFR_ALLOW_REGISTER", "0") != "1",
        }

    async def start(self, wait_seconds: float = 0.0) -> dict[str, Any]:
        """启动 cpolar 公网 HTTPS 隧道；可选等待最多 wait_seconds 秒拿回公网地址。"""
        async with self._lock:
            if self._configured_url:
                self._public_url = self._configured_url
                self._status = "online"
                return self.snapshot()
            if not self._bin.exists():
                self._status = "unavailable"
                self._error = f"未找到 {self._bin}"
                return self.snapshot()
            if self._proc and self._proc.returncode is None and self._status in ("online", "starting"):
                ready_evt = self._ready_event
            else:
                self._status = "starting"
                self._public_url = ""
                self._error = ""
                ready_evt = asyncio.Event()
                self._ready_event = ready_evt
                try:
                    self._proc = await asyncio.create_subprocess_exec(
                        str(self._bin),
                        "http",
                        str(self._port),
                        f"-region={self._region}",
                        "-log=stdout",
                        stdout=asyncio.subprocess.PIPE,
                        stderr=asyncio.subprocess.STDOUT,
                    )
                    self._reader_task = asyncio.create_task(self._pump_stdout(self._proc, ready_evt))
                except Exception as exc:
                    self._status = "error"
                    self._error = f"启动 cpolar 失败：{exc}"
                    return self.snapshot()

        if wait_seconds > 0 and ready_evt is not None and not ready_evt.is_set():
            try:
                await asyncio.wait_for(ready_evt.wait(), timeout=wait_seconds)
            except asyncio.TimeoutError:
                pass
        return self.snapshot()

    async def _pump_stdout(self, proc: asyncio.subprocess.Process, ready_evt: asyncio.Event) -> None:
        assert proc.stdout is not None
        last_err = ""
        try:
            while True:
                raw = await proc.stdout.readline()
                if not raw:
                    break
                line = raw.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                m = TUNNEL_HTTPS_RE.search(line)
                if m:
                    self._public_url = m.group(1).strip().rstrip("/")
                    self._status = "online"
                    self._error = ""
                    ready_evt.set()
                elif "level=error" in line.lower() or "authtoken" in line.lower():
                    last_err = "cpolar 启动失败，请检查登录状态与可用隧道数"
            code = await proc.wait()
            if self._proc is proc:
                self._proc = None
                if self._status != "stopped":
                    self._status = "error"
                    self._public_url = ""
                    self._error = last_err or f"cpolar 隧道已退出（code={code}）"
                ready_evt.set()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            if self._proc is proc:
                self._status = "error"
                self._error = str(exc)[:180]
                ready_evt.set()

    async def stop(self) -> dict[str, Any]:
        """停止由服务端托管的 cpolar 隧道进程。"""
        async with self._lock:
            self._status = "stopped"
            self._public_url = ""
            self._error = ""
            proc = self._proc
            self._proc = None
            task = self._reader_task
            self._reader_task = None
        if proc and proc.returncode is None:
            try:
                proc.terminate()
                await asyncio.wait_for(proc.wait(), timeout=2.0)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        if task and not task.done():
            task.cancel()
        return self.snapshot()
