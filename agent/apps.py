"""Local Windows application shortcuts. Only opaque catalogue IDs cross the wire."""
from __future__ import annotations

import ctypes
from ctypes import wintypes as w
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import time


# Stable ID, display name, main-window process, Start menu name pattern.
CATALOG = (
    ("t3", "T3 Code", "electron", r"T3 Code"),
    ("chatgpt", "ChatGPT", "ChatGPT", r"ChatGPT"),
    ("codex", "Codex", "Codex", r"Codex"),
    ("claude", "Claude", "Claude", r"Claude"),
    ("anti", "Antigravity", "Antigravity", r"Antigravity"),
    ("sharkode", "Sharkode", "Sharkode-Windows-x64", r"Sharkode"),
    ("trae", "Trae", "Trae", r"Trae"),
    ("trae-cn", "Trae CN", "Trae CN", r"Trae CN"),
    ("buddy", "CodeBuddy CN", "CodeBuddy CN", r"CodeBuddy CN"),
    ("cursor", "Cursor", "Cursor", r"Cursor"),
    ("opencode", "OpenCode", "OpenCode", r"OpenCode"),
    ("kiro", "Kiro", "Kiro", r"Kiro"),
    ("vscode", "VS Code", "Code", r"Visual Studio Code"),
    ("idea", "IDEA", "idea64", r"IntelliJ IDEA( [\d.]+)?"),
    ("datagrip", "DataGrip", "datagrip64", r"DataGrip( [\d.]+)?"),
    ("terminal", "终端", "WindowsTerminal", r"终端|Terminal|Windows Terminal"),
    ("wechat", "微信", "Weixin", r"微信|WeChat|Weixin"),
    ("feishu", "飞书", "Feishu", r"飞书|Feishu"),
    ("edge", "Edge", "msedge", r"Microsoft Edge"),
    ("chrome", "Chrome", "chrome", r"Google Chrome"),
    ("notes", "记事本", "notepad", r"记事本|Notepad"),
    ("marktext", "MarkText", "marktext", r"marktext"),
    ("music", "网易云音乐", "cloudmusic", r"网易云音乐"),
)
def _detect_t3_home() -> Path | None:
    env_home = (os.environ.get("ATROL_T3_HOME") or os.environ.get("FFR_T3_HOME") or "").strip()
    candidates = [Path(env_home)] if env_home else []
    local_app = os.environ.get("LOCALAPPDATA")
    if local_app:
        candidates.append(Path(local_app) / "Programs" / "T3 Code")
    candidates.append(Path(r"D:\t3code-local"))
    for p in candidates:
        if (p / "T3 Code.exe").is_file():
            return p
    return None


T3_HOME = _detect_t3_home()
SYSTEM = Path(os.environ["SystemRoot"])


def installed() -> dict[str, str]:
    script = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8; "
              "Get-StartApps | Select-Object Name,AppID | ConvertTo-Json -Compress")
    result = subprocess.run(
        [str(SYSTEM / "System32/WindowsPowerShell/v1.0/powershell.exe"), "-NoProfile", "-NonInteractive",
         "-Command", script], capture_output=True, timeout=12, creationflags=subprocess.CREATE_NO_WINDOW,
        check=True, encoding="utf-8", errors="replace",
    )
    rows = json.loads(result.stdout.lstrip("\ufeff") or "[]")
    targets = {}
    for key, _, _, pattern in CATALOG:
        matches = [r for r in rows if re.fullmatch(pattern, r["Name"], re.I)]
        if matches:
            targets[key] = max(matches, key=lambda r: r["Name"])["AppID"]
    if T3_HOME and (T3_HOME / "T3 Code.exe").is_file():
        targets["t3"] = str(T3_HOME / "T3 Code.exe")
    return targets


def windows() -> dict[str, int]:
    """Enumerate visible application windows without collecting window titles."""
    user, kernel = ctypes.windll.user32, ctypes.windll.kernel32
    kernel.OpenProcess.restype = w.HANDLE
    kernel.QueryFullProcessImageNameW.argtypes = [w.HANDLE, w.DWORD, w.LPWSTR, ctypes.POINTER(w.DWORD)]
    kernel.CloseHandle.argtypes = [w.HANDLE]
    found: dict[str, int] = {}
    names = {exe.lower() + ".exe": key for key, _, exe, _ in CATALOG}

    @ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
    def visit(hwnd, _):
        if not user.IsWindowVisible(hwnd) or not user.GetWindowTextLengthW(hwnd):
            return True
        pid = w.DWORD()
        user.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        handle = kernel.OpenProcess(0x1000, False, pid)
        if handle:
            try:
                length = w.DWORD(4096)
                buf = ctypes.create_unicode_buffer(length.value)
                if kernel.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(length)):
                    path = Path(buf.value)
                    key = names.get(path.name.lower())
                    if key and (key != "t3" or (T3_HOME is not None and path.is_relative_to(T3_HOME))):
                        found.setdefault(key, hwnd)
            finally:
                kernel.CloseHandle(handle)
        return True

    user.EnumWindows(visit, 0)
    return found


class AppShelf:
    def __init__(self):
        self.targets: dict[str, str] = {}
        self.refresh_after = 0.0
        self.last_launch: dict[str, float] = {}
        self.handles: dict[str, tuple[int, int, str]] = {}

    @staticmethod
    def _pid(hwnd: int) -> int:
        pid = w.DWORD()
        ctypes.windll.user32.GetWindowThreadProcessId(w.HWND(hwnd), ctypes.byref(pid))
        return pid.value

    def close(self, key: str, token: str) -> str:
        entry = self.handles.get(key)
        if not entry or entry[2] != token:
            return "窗口已变化，请重新选择"
        hwnd, pid, _ = entry
        if not pid or windows().get(key) != hwnd or self._pid(hwnd) != pid:
            return "窗口已变化，未关闭其他窗口"
        self.handles.pop(key, None)
        # WM_CLOSE leaves save prompts and cancellation under the application's control.
        if not ctypes.windll.user32.PostMessageW(w.HWND(hwnd), 0x0010, 0, 0):
            return "关闭请求被拒绝，请检查窗口权限"
        return "已请求关闭窗口，如有保存提示请在画面中处理"

    def snapshot(self):
        if time.monotonic() >= self.refresh_after:
            try:
                self.targets = installed()
                self.refresh_after = time.monotonic() + 300
            except (ValueError, OSError, subprocess.SubprocessError):
                self.refresh_after = time.monotonic() + 30
        visible = windows()
        handles = {}
        for key, hwnd in visible.items():
            pid = self._pid(hwnd)
            old = self.handles.get(key)
            handles[key] = old if old and old[:2] == (hwnd, pid) else (hwnd, pid, secrets.token_hex(12))
        self.handles = handles
        return [dict(id=k, name=name, running=k in visible,
                     window=handles[k][2] if k in handles else "") for k, name, _, _ in CATALOG
                if k in self.targets or k in visible]

    def open(self, key: str) -> str:
        name = next((name for k, name, _, _ in CATALOG if k == key), None)
        if not name:
            return "未知应用，请刷新列表"
        hwnd = windows().get(key)
        if hwnd:
            user = ctypes.windll.user32
            if user.IsIconic(hwnd):
                user.ShowWindowAsync(hwnd, 9)
            user.SetForegroundWindow(hwnd)
            time.sleep(0.12)
            if user.GetForegroundWindow() == hwnd:
                return f"已切到 {name}"
            return f"{name} 已在运行，请点任务栏切换窗口"
        target = self.targets.get(key)
        if not target:
            return f"未找到 {name}，请刷新应用"
        if time.monotonic() - self.last_launch.get(key, -10) < 4:
            return f"正在等待 {name} 启动"
        self.last_launch[key] = time.monotonic()
        if key == "t3" and T3_HOME and target == str(T3_HOME / "T3 Code.exe"):
            subprocess.Popen([target], cwd=T3_HOME)
        else:
            subprocess.Popen([str(SYSTEM / "explorer.exe"), "shell:AppsFolder\\" + target])
        return f"已请求打开 {name}，请查看画面"
