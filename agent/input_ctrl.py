"""Windows 原生键鼠注入控制器（优先复用 Freefall WindowsBackend，无 Freefall 时自动回退纯 Win32 SendInput）。

将手机/浏览器发来的归一化坐标 (0..1, 0..1) 精准换算到指定显示器的物理像素坐标，
天然兼容多屏负坐标（例如主屏上方的副屏 origin=(192, -1440)）。
"""

from __future__ import annotations

import threading
import time
from typing import Any

from .displays import list_displays

try:
    from freefall.act.events import OSEvent  # type: ignore
    from freefall.act.keys import MODIFIERS, parse_combo  # type: ignore
    from freefall.act.windows import WindowsBackend  # type: ignore
except Exception:
    from .win_input import (
        FALLBACK_MODIFIERS as MODIFIERS,
        FallbackEvent as OSEvent,
        Win32SendInputBackend as WindowsBackend,
        parse_combo_fallback as parse_combo,
    )

_BACKEND_LOCK = threading.Lock()
_BACKEND: WindowsBackend | None = None


def _get_backend() -> WindowsBackend:
    """延迟初始化并复用 WindowsBackend 实例（避免无谓的重复 ctypes 绑定）。"""
    global _BACKEND
    if _BACKEND is None:
        with _BACKEND_LOCK:
            if _BACKEND is None:
                _BACKEND = WindowsBackend()
    return _BACKEND


def resolve_xy(display_id: int, nx: float, ny: float) -> tuple[float, float]:
    """将目标显示器上的归一化坐标换算为 Windows 虚拟桌面物理坐标。"""
    displays = list_displays()
    if not displays:
        raise RuntimeError("未检测到可用显示器")
    target = next((d for d in displays if int(d.display_id) == int(display_id)), None)
    if target is None:
        raise RuntimeError("目标显示器已断开")
    cx = max(0.0, min(1.0, float(nx)))
    cy = max(0.0, min(1.0, float(ny)))
    px = float(target.x) + cx * max(0, float(target.width_pt) - 1)
    py = float(target.y) + cy * max(0, float(target.height_pt) - 1)
    return px, py


def build_mouse_events(action: str, x: float, y: float, *, dx: int = 0, dy: int = -3) -> list[OSEvent]:
    """将前端鼠标动作转换为 Freefall WindowsBackend 可执行的标准 OSEvent 序列。"""
    if action == "click":
        return [
            OSEvent(kind="mouse_move", x=x, y=y),
            OSEvent(kind="mouse_down", x=x, y=y, button="left", click_state=1),
            OSEvent(kind="mouse_up", x=x, y=y, button="left", click_state=1),
        ]
    if action == "double":
        return [
            OSEvent(kind="mouse_move", x=x, y=y),
            OSEvent(kind="mouse_down", x=x, y=y, button="left", click_state=1),
            OSEvent(kind="mouse_up", x=x, y=y, button="left", click_state=1),
            OSEvent(kind="sleep", ms=40),
            OSEvent(kind="mouse_down", x=x, y=y, button="left", click_state=2),
            OSEvent(kind="mouse_up", x=x, y=y, button="left", click_state=2),
        ]
    if action == "right_click":
        return [
            OSEvent(kind="mouse_move", x=x, y=y),
            OSEvent(kind="mouse_down", x=x, y=y, button="right", click_state=1),
            OSEvent(kind="mouse_up", x=x, y=y, button="right", click_state=1),
        ]
    if action == "move":
        return [OSEvent(kind="mouse_move", x=x, y=y)]
    if action == "scroll":
        return [
            OSEvent(kind="mouse_move", x=x, y=y),
            OSEvent(kind="scroll", x=x, y=y, dx=int(dx), dy=int(dy)),
        ]
    return []


def build_keyboard_events(key_combo: str) -> list[OSEvent]:
    """将单键或组合快捷键（如 esc / enter / win / alt+tab / ctrl+c）转为 key_down/key_up 序列。"""
    raw = (key_combo or "").strip().lower()
    if not raw:
        return []
    keys = parse_combo(raw)
    if not keys:
        return []
    mods = [k for k in keys if k in MODIFIERS]
    mains = [k for k in keys if k not in MODIFIERS]
    # 单独按下修饰键（如 Win 键打开开始菜单）按普通点击处理
    if not mains:
        mains = mods
        mods = []
    events: list[OSEvent] = []
    for m in mods:
        events.append(OSEvent(kind="key_down", key=m))
    for k in mains:
        events.append(OSEvent(kind="key_down", key=k))
        events.append(OSEvent(kind="key_up", key=k))
    for m in reversed(mods):
        events.append(OSEvent(kind="key_up", key=m))
    return events


def handle_mouse(msg: dict[str, Any]) -> None:
    """执行鼠标点击、双击、右键、移动或滚轮操作。"""
    action = str(msg.get("action") or "click")
    display_id = int(msg.get("display_id") or 1)
    x, y = resolve_xy(display_id, float(msg.get("x", 0.5)), float(msg.get("y", 0.5)))
    dx = int(round(float(msg.get("dx", 0))))
    dy = int(round(float(msg.get("dy", -3))))
    backend = _get_backend()
    for ev in build_mouse_events(action, x, y, dx=dx, dy=dy):
        backend.post(ev)


def handle_keyboard(msg: dict[str, Any]) -> None:
    """执行单键或组合快捷键（如 esc / enter / win / alt+tab / ctrl+c / backspace）。"""
    key = str(msg.get("key") or "").strip().lower()
    events = build_keyboard_events(key)
    if not events:
        return
    backend = _get_backend()
    for ev in events:
        backend.post(ev)


def handle_text(msg: dict[str, Any]) -> None:
    """直接注入 Unicode 文本（中文免输入法切换，不乱码）。"""
    text = str(msg.get("text") or "")
    if not text:
        return
    # 限制单次注入长度，避免超长文本阻塞 SendInput
    text = text[:1000]
    backend = _get_backend()
    backend.post(OSEvent(kind="unicode", text=text))
    if msg.get("press_enter"):
        time.sleep(0.05)
        backend.post(OSEvent(kind="key_down", key="return"))
        backend.post(OSEvent(kind="key_up", key="return"))


def emergency_release() -> None:
    """急停兜底：释放常见修饰键并连按两次 Esc 触发 Freefall 急停。"""
    try:
        backend = _get_backend()
        for mod in ("control", "option", "shift", "cmd"):
            try:
                backend.post(OSEvent(kind="key_up", key=mod))
            except Exception:
                pass
        for _ in range(2):
            backend.post(OSEvent(kind="key_down", key="escape"))
            backend.post(OSEvent(kind="key_up", key="escape"))
            time.sleep(0.06)
    except Exception:
        pass
