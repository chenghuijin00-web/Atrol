"""跨环境 Windows 多显示器枚举模块。

优先复用本机已安装的 Freefall 枚举实现；在未安装 Freefall 的独立 Windows 电脑上，
自动回退到纯 Win32 ctypes (`EnumDisplayMonitors` + `GetMonitorInfoW`)，
完整支持高分屏 DPI 缩放与多屏负坐标布局。
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes as w
from dataclasses import dataclass


@dataclass(frozen=True)
class DisplayInfo:
    """统一显示器描述对象（与 Freefall DisplayInfo 字段保持兼容）。"""

    display_id: int
    x: float
    y: float
    width_pt: float
    height_pt: float
    is_main: bool


def _enable_dpi_awareness() -> None:
    """确保 Win32 坐标与 mss 抓屏区域一致，不受系统缩放比例偏移。"""
    try:
        user32 = ctypes.windll.user32
        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4
        if hasattr(user32, "SetProcessDpiAwarenessContext"):
            if user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
                return
    except Exception:
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
        return
    except Exception:
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


class _MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", w.DWORD),
        ("rcMonitor", w.RECT),
        ("rcWork", w.RECT),
        ("dwFlags", w.DWORD),
    ]


def list_displays_win32() -> list[DisplayInfo]:
    """纯 Win32 枚举所有在线显示器，主屏排在首位。"""
    _enable_dpi_awareness()
    user32 = ctypes.windll.user32
    found: list[tuple[bool, int, int, int, int]] = []

    monitor_enum_proc = ctypes.WINFUNCTYPE(
        w.BOOL,
        w.HMONITOR,
        w.HDC,
        ctypes.POINTER(w.RECT),
        w.LPARAM,
    )

    def _callback(hmon, _hdc, _lprect, _lparam):
        info = _MONITORINFO()
        info.cbSize = ctypes.sizeof(_MONITORINFO)
        if user32.GetMonitorInfoW(hmon, ctypes.byref(info)):
            rc = info.rcMonitor
            width = int(rc.right - rc.left)
            height = int(rc.bottom - rc.top)
            if width > 0 and height > 0:
                is_main = bool(info.dwFlags & 1)
                found.append((is_main, int(rc.left), int(rc.top), width, height))
        return True

    user32.EnumDisplayMonitors(0, 0, monitor_enum_proc(_callback), 0)
    # 主屏固定在第一位，其余按位置稳定排序
    found.sort(key=lambda item: (0 if item[0] else 1, item[1], item[2]))
    return [
        DisplayInfo(
            display_id=idx,
            x=float(x),
            y=float(y),
            width_pt=float(width),
            height_pt=float(height),
            is_main=is_main,
        )
        for idx, (is_main, x, y, width, height) in enumerate(found, start=1)
    ]


def list_displays() -> list[DisplayInfo]:
    """枚举当前电脑所有显示器（优先 Freefall，不可用时自动使用纯 Win32 实现）。"""
    try:
        from freefall.capture.displays_win import list_displays as _ff_list_displays  # type: ignore

        raw = _ff_list_displays()
        if raw:
            return [
                DisplayInfo(
                    display_id=int(d.display_id),
                    x=float(d.x),
                    y=float(d.y),
                    width_pt=float(d.width_pt),
                    height_pt=float(d.height_pt),
                    is_main=bool(d.is_main),
                )
                for d in raw
            ]
    except Exception:
        pass
    return list_displays_win32()
