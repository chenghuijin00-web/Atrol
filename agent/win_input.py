"""纯 Win32 SendInput 键鼠注入后备实现（无 Freefall 依赖时自动启用）。

支持：
1. 多显示器虚拟桌面绝对坐标鼠标移动、左键/右键/双击与滚轮；
2. 常用按键与组合快捷键（Ctrl / Alt / Shift / Win / Esc / Enter / 方向键 / F1-F12 / 字母数字）；
3. 原生 Unicode 文本注入（KEYEVENTF_UNICODE，中文及符号免切换输入法不乱码）。
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes as w
import time
from dataclasses import dataclass

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_HWHEEL = 0x1000
MOUSEEVENTF_VIRTUALDESK = 0x4000
MOUSEEVENTF_ABSOLUTE = 0x8000

KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004

SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79

ULONG_PTR = ctypes.c_uint64 if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_uint32


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", w.LONG),
        ("dy", w.LONG),
        ("mouseData", w.DWORD),
        ("dwFlags", w.DWORD),
        ("time", w.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", w.WORD),
        ("wScan", w.WORD),
        ("dwFlags", w.DWORD),
        ("time", w.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class _HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", w.DWORD),
        ("wParamL", w.WORD),
        ("wParamH", w.WORD),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [
        ("mi", _MOUSEINPUT),
        ("ki", _KEYBDINPUT),
        ("hi", _HARDWAREINPUT),
    ]


class _INPUT(ctypes.Structure):
    _fields_ = [
        ("type", w.DWORD),
        ("union", _INPUT_UNION),
    ]


@dataclass(frozen=True)
class FallbackEvent:
    """与 Freefall OSEvent 字段对齐的轻量动作对象。"""

    kind: str
    x: float = 0.0
    y: float = 0.0
    button: str = "left"
    click_state: int = 1
    dx: int = 0
    dy: int = 0
    key: str = ""
    text: str = ""
    ms: int = 0


FALLBACK_MODIFIERS = {"control", "option", "shift", "cmd"}

_KEY_ALIASES: dict[str, str] = {
    "ctrl": "control",
    "control": "control",
    "alt": "option",
    "option": "option",
    "shift": "shift",
    "win": "cmd",
    "super": "cmd",
    "meta": "cmd",
    "cmd": "cmd",
    "command": "cmd",
    "esc": "escape",
    "escape": "escape",
    "enter": "return",
    "return": "return",
    "bs": "backspace",
    "backspace": "backspace",
    "del": "delete",
    "delete": "delete",
    "tab": "tab",
    "space": "space",
    "up": "up",
    "down": "down",
    "left": "left",
    "right": "right",
    "home": "home",
    "end": "end",
    "pageup": "pageup",
    "pgup": "pageup",
    "pagedown": "pagedown",
    "pgdn": "pagedown",
}

_VK_MAP: dict[str, int] = {
    "backspace": 0x08,
    "tab": 0x09,
    "return": 0x0D,
    "shift": 0x10,
    "control": 0x11,
    "option": 0x12,
    "escape": 0x1B,
    "space": 0x20,
    "pageup": 0x21,
    "pagedown": 0x22,
    "end": 0x23,
    "home": 0x24,
    "left": 0x25,
    "up": 0x26,
    "right": 0x27,
    "down": 0x28,
    "delete": 0x2E,
    "cmd": 0x5B,
    "minus": 0xBD,
    "equal": 0xBB,
    "comma": 0xBC,
    "period": 0xBE,
    "slash": 0xBF,
    "semicolon": 0xBA,
    "quote": 0xDE,
    "lbracket": 0xDB,
    "rbracket": 0xDD,
    "backslash": 0xDC,
    "grave": 0xC0,
}
for _ch in "abcdefghijklmnopqrstuvwxyz":
    _VK_MAP[_ch] = ord(_ch.upper())
for _d in "0123456789":
    _VK_MAP[_d] = ord(_d)
for _n in range(1, 13):
    _VK_MAP[f"f{_n}"] = 0x6F + _n

_EXTENDED_KEYS = {"cmd", "left", "up", "right", "down", "home", "end", "pageup", "pagedown", "delete"}


def parse_combo_fallback(raw: str) -> list[str]:
    """解析类似 `ctrl+shift+s`、`alt+tab`、`win` 的按键组合。"""
    parts = [p.strip().lower() for p in raw.replace("-", "+").split("+") if p.strip()]
    out: list[str] = []
    for part in parts:
        canonical = _KEY_ALIASES.get(part, part)
        if canonical in _VK_MAP:
            out.append(canonical)
    return out


class Win32SendInputBackend:
    """使用 Windows 原生 SendInput 投递鼠标、键盘与 Unicode 文本事件。"""

    def __init__(self) -> None:
        self._user32 = ctypes.windll.user32
        self._user32.SendInput.argtypes = [w.UINT, ctypes.POINTER(_INPUT), ctypes.c_int]
        self._user32.SendInput.restype = w.UINT

    def _send(self, *items: _INPUT) -> None:
        if not items:
            return
        arr = (_INPUT * len(items))(*items)
        self._user32.SendInput(len(items), arr, ctypes.sizeof(_INPUT))

    def _to_abs_xy(self, x: float, y: float) -> tuple[int, int]:
        vx = self._user32.GetSystemMetrics(SM_XVIRTUALSCREEN)
        vy = self._user32.GetSystemMetrics(SM_YVIRTUALSCREEN)
        vw = max(1, self._user32.GetSystemMetrics(SM_CXVIRTUALSCREEN) - 1)
        vh = max(1, self._user32.GetSystemMetrics(SM_CYVIRTUALSCREEN) - 1)
        ax = int(round((float(x) - vx) * 65535.0 / vw))
        ay = int(round((float(y) - vy) * 65535.0 / vh))
        return max(0, min(65535, ax)), max(0, min(65535, ay))

    def post(self, ev: FallbackEvent) -> None:
        kind = ev.kind
        if kind == "sleep":
            time.sleep(max(0.0, float(ev.ms) / 1000.0))
            return
        if kind == "mouse_move":
            ax, ay = self._to_abs_xy(ev.x, ev.y)
            inp = _INPUT(type=INPUT_MOUSE)
            inp.union.mi = _MOUSEINPUT(
                dx=ax,
                dy=ay,
                mouseData=0,
                dwFlags=MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK,
                time=0,
                dwExtraInfo=0,
            )
            self._send(inp)
            return
        if kind in ("mouse_down", "mouse_up"):
            is_right = ev.button == "right"
            if kind == "mouse_down":
                flag = MOUSEEVENTF_RIGHTDOWN if is_right else MOUSEEVENTF_LEFTDOWN
            else:
                flag = MOUSEEVENTF_RIGHTUP if is_right else MOUSEEVENTF_LEFTUP
            inp = _INPUT(type=INPUT_MOUSE)
            inp.union.mi = _MOUSEINPUT(dx=0, dy=0, mouseData=0, dwFlags=flag, time=0, dwExtraInfo=0)
            self._send(inp)
            return
        if kind == "scroll":
            inputs: list[_INPUT] = []
            if ev.dy:
                inp = _INPUT(type=INPUT_MOUSE)
                delta = int(ev.dy) * 120
                inp.union.mi = _MOUSEINPUT(
                    dx=0,
                    dy=0,
                    mouseData=w.DWORD(delta & 0xFFFFFFFF).value,
                    dwFlags=MOUSEEVENTF_WHEEL,
                    time=0,
                    dwExtraInfo=0,
                )
                inputs.append(inp)
            if ev.dx:
                inp = _INPUT(type=INPUT_MOUSE)
                delta = int(ev.dx) * 120
                inp.union.mi = _MOUSEINPUT(
                    dx=0,
                    dy=0,
                    mouseData=w.DWORD(delta & 0xFFFFFFFF).value,
                    dwFlags=MOUSEEVENTF_HWHEEL,
                    time=0,
                    dwExtraInfo=0,
                )
                inputs.append(inp)
            self._send(*inputs)
            return
        if kind in ("key_down", "key_up"):
            vk = _VK_MAP.get(ev.key)
            if vk is None:
                return
            flags = 0
            if ev.key in _EXTENDED_KEYS:
                flags |= KEYEVENTF_EXTENDEDKEY
            if kind == "key_up":
                flags |= KEYEVENTF_KEYUP
            inp = _INPUT(type=INPUT_KEYBOARD)
            inp.union.ki = _KEYBDINPUT(wVk=vk, wScan=0, dwFlags=flags, time=0, dwExtraInfo=0)
            self._send(inp)
            return
        if kind == "unicode":
            encoded = ev.text.encode("utf-16-le")
            units = [int.from_bytes(encoded[i : i + 2], "little") for i in range(0, len(encoded), 2)]
            batch: list[_INPUT] = []
            for code_unit in units:
                down = _INPUT(type=INPUT_KEYBOARD)
                down.union.ki = _KEYBDINPUT(wVk=0, wScan=code_unit, dwFlags=KEYEVENTF_UNICODE, time=0, dwExtraInfo=0)
                up = _INPUT(type=INPUT_KEYBOARD)
                up.union.ki = _KEYBDINPUT(
                    wVk=0,
                    wScan=code_unit,
                    dwFlags=KEYEVENTF_UNICODE | KEYEVENTF_KEYUP,
                    time=0,
                    dwExtraInfo=0,
                )
                batch.append(down)
                batch.append(up)
            self._send(*batch)
