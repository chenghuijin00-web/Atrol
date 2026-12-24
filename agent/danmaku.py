"""Windows 桌面右下角悬浮弹幕与观看人数角标渲染器（纯 ctypes Win32 Layered Window + Pillow）。

设计特点：
1. 锚定在目标显示器的屏幕右下角（自动避让底部任务栏，兼容多屏与负坐标）；
2. 使用 WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOPMOST | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW，
   鼠标点击 100% 穿透、绝不抢夺键盘焦点、不出现在任务栏与 Alt+Tab 列表；
3. 有人远程查看或控制时，在右下角常驻一枚极简磨砂胶囊显示实时观看/可控人数（归零自动隐藏）；
4. 最多同屏堆叠 5 条访客弹幕，自动排布在观看人数角标正上方（互不遮挡），停留约 6.5 秒后平滑淡出销毁。
"""

from __future__ import annotations

import ctypes
import queue
import sys
import threading
import time
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from PIL import Image, ImageDraw, ImageFont

from .displays import list_displays

DANMAKU_COLORS: dict[str, tuple[int, int, int]] = {
    "white": (245, 245, 247),
    "blue": (100, 181, 255),
    "amber": (255, 209, 102),
    "green": (92, 230, 138),
    "rose": (255, 133, 157),
}

MAX_ACTIVE_DANMAKU = 5

# Win32 常量
WS_POPUP = 0x80000000
WS_EX_TOPMOST = 0x00000008
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_LAYERED = 0x00080000
WS_EX_NOACTIVATE = 0x08000000

SW_SHOWNOACTIVATE = 4
ULW_ALPHA = 0x00000002
AC_SRC_OVER = 0x00
AC_SRC_ALPHA = 0x01
DIB_RGB_COLORS = 0
PM_REMOVE = 0x0001


def sanitize_danmaku_text(raw: str) -> str:
    """清洗弹幕文本：去除控制字符与换行，裁剪至最多 80 字符。"""
    cleaned = "".join(" " if ord(ch) < 32 or ord(ch) == 127 else ch for ch in (raw or ""))
    cleaned = " ".join(cleaned.split())
    return cleaned[:80]


def format_watcher_label(viewers: int, controllers: int) -> str:
    """生成主电脑桌面右下角观看人数文案。"""
    v = max(0, int(viewers))
    c = max(0, min(v, int(controllers)))
    if v <= 0:
        return ""
    if c <= 0:
        return f"{v} 人正在查看"
    if c == v:
        return f"{v} 人正在控制"
    return f"{v} 人在看 · {c} 人可控"


def _load_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    from PIL import ImageFont

    for path in (
        r"C:\Windows\Fonts\msyhbd.ttc",
        r"C:\Windows\Fonts\msyh.ttc",
        r"C:\Windows\Fonts\simhei.ttf",
        r"C:\Windows\Fonts\segoeui.ttf",
    ):
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, size)
            except OSError:
                continue
    return ImageFont.load_default()


def _wrap_lines(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.ImageFont, max_w: int) -> list[str]:
    """按像素宽度将长弹幕折行（最多 3 行），适配中英文混排。"""
    lines: list[str] = []
    cur = ""
    for ch in text:
        cand = cur + ch
        box = draw.textbbox((0, 0), cand, font=font)
        if cur and (box[2] - box[0]) > max_w:
            lines.append(cur)
            cur = ch
            if len(lines) >= 2:
                rest_ok = ""
                for rc in text[sum(len(x) for x in lines):]:
                    rb = draw.textbbox((0, 0), rest_ok + rc + "…", font=font)
                    if (rb[2] - rb[0]) > max_w:
                        lines.append(rest_ok + "…")
                        return lines
                    rest_ok += rc
                lines.append(rest_ok)
                return lines
        else:
            cur = cand
    if cur:
        lines.append(cur)
    return lines or [text]


def render_watcher_badge(viewers: int, controllers: int, font_size: int = 15) -> Image.Image:
    """渲染主电脑右下角实时观看/控制人数磨砂胶囊（2× 超采样抗锯齿）。"""
    label = format_watcher_label(viewers, controllers)
    is_ctrl = controllers > 0
    dot_rgb = (255, 159, 10) if is_ctrl else (48, 209, 88)
    outline_rgba = (255, 159, 10, 128) if is_ctrl else (255, 255, 255, 48)

    scale = 2
    fs = max(13, min(20, int(font_size))) * scale
    font = _load_font(fs)

    from PIL import Image, ImageDraw

    dummy = Image.new("RGBA", (8, 8), (0, 0, 0, 0))
    draw = ImageDraw.Draw(dummy)
    bbox = draw.textbbox((0, 0), label, font=font)
    tw = max(1, bbox[2] - bbox[0])
    th = max(1, bbox[3] - bbox[1])

    pad_x = 14 * scale
    pad_y = 9 * scale
    dot_d = 9 * scale
    dot_gap = 8 * scale
    margin = 5 * scale

    pill_w = pad_x * 2 + dot_d + dot_gap + tw
    pill_h = max(36 * scale, th + pad_y * 2)
    img_w = pill_w + margin * 2
    img_h = pill_h + margin * 2

    img = Image.new("RGBA", (img_w, img_h), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    # 柔和底影
    d.rounded_rectangle(
        (margin, margin + 2 * scale, margin + pill_w, margin + pill_h + 2 * scale),
        radius=pill_h // 2,
        fill=(0, 0, 0, 92),
    )

    # 磨砂胶囊底 + 细描边
    d.rounded_rectangle(
        (margin, margin, margin + pill_w, margin + pill_h),
        radius=pill_h // 2,
        fill=(22, 22, 26, 224),
        outline=outline_rgba,
        width=max(1, scale),
    )

    # 状态圆点 + 柔光外圈
    dot_x = margin + pad_x
    dot_y = margin + (pill_h - dot_d) // 2
    halo = 3 * scale
    d.ellipse((dot_x - halo, dot_y - halo, dot_x + dot_d + halo, dot_y + dot_d + halo), fill=(*dot_rgb, 64))
    d.ellipse((dot_x, dot_y, dot_x + dot_d, dot_y + dot_d), fill=(*dot_rgb, 255))

    tx = dot_x + dot_d + dot_gap - bbox[0]
    ty = margin + (pill_h - th) // 2 - bbox[1]
    d.text((tx, ty), label, font=font, fill=(245, 245, 247, 255))

    return img.resize((img_w // scale, img_h // scale), Image.Resampling.LANCZOS)


def render_danmaku_pill(
    text: str,
    color_name: str = "white",
    font_size: int = 20,
    max_width: int = 380,
) -> Image.Image:
    """渲染单条右下角弹幕的 2× 超采样抗锯齿 RGBA 磨砂卡片图像。"""
    accent = DANMAKU_COLORS.get(color_name, DANMAKU_COLORS["white"])
    scale = 2
    fs = max(16, min(28, int(font_size))) * scale
    font = _load_font(fs)
    tag_font = _load_font(max(11, int(font_size * 0.58)) * scale)

    from PIL import Image, ImageDraw

    dummy = Image.new("RGBA", (8, 8), (0, 0, 0, 0))
    draw = ImageDraw.Draw(dummy)

    pad_x = 16 * scale
    pad_y = 12 * scale
    dot_d = 8 * scale
    dot_gap = 9 * scale
    margin = 6 * scale
    max_text_w = max(140 * scale, (max_width - 56) * scale)

    lines = _wrap_lines(draw, text, font, max_text_w)
    line_boxes = [draw.textbbox((0, 0), ln, font=font) for ln in lines]
    line_h = max(int(fs * 1.28), max((b[3] - b[1]) for b in line_boxes))
    line_gap = 4 * scale
    text_block_w = max((b[2] - b[0]) for b in line_boxes)
    text_block_h = len(lines) * line_h + max(0, len(lines) - 1) * line_gap

    tag_text = "访客弹幕"
    tag_box = draw.textbbox((0, 0), tag_text, font=tag_font)
    tag_w = tag_box[2] - tag_box[0]
    tag_h = max(14 * scale, tag_box[3] - tag_box[1])
    header_gap = 5 * scale

    content_w = max(text_block_w, dot_d + dot_gap + tag_w)
    card_w = max(168 * scale, pad_x * 2 + content_w)
    card_h = pad_y * 2 + tag_h + header_gap + text_block_h
    radius = 16 * scale
    img_w = card_w + margin * 2
    img_h = card_h + margin * 2

    img = Image.new("RGBA", (img_w, img_h), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    d.rounded_rectangle(
        (margin, margin + 3 * scale, margin + card_w, margin + card_h + 3 * scale),
        radius=radius,
        fill=(0, 0, 0, 96),
    )

    d.rounded_rectangle(
        (margin, margin, margin + card_w, margin + card_h),
        radius=radius,
        fill=(24, 24, 28, 224),
        outline=(255, 255, 255, 42),
        width=max(1, scale),
    )

    dot_x = margin + pad_x
    dot_y = margin + pad_y + (tag_h - dot_d) // 2
    d.ellipse((dot_x, dot_y, dot_x + dot_d, dot_y + dot_d), fill=(*accent, 255))
    d.text(
        (dot_x + dot_d + dot_gap - tag_box[0], margin + pad_y - tag_box[1]),
        tag_text,
        font=tag_font,
        fill=(182, 184, 192, 235),
    )

    base_y = margin + pad_y + tag_h + header_gap
    for idx, (ln, lb) in enumerate(zip(lines, line_boxes)):
        ty = base_y + idx * (line_h + line_gap) - lb[1]
        tx = margin + pad_x - lb[0]
        d.text((tx, ty + scale), ln, font=font, fill=(0, 0, 0, 110))
        d.text((tx, ty), ln, font=font, fill=(*accent, 255))

    return img.resize((img_w // scale, img_h // scale), Image.Resampling.LANCZOS)


def _rgba_to_premultiplied_bgra(img: Image.Image) -> bytes:
    """将 Pillow RGBA 转换为 Win32 UpdateLayeredWindow 所需的预乘 Alpha BGRA 字节流。"""
    rgba = img.convert("RGBA")
    raw = rgba.tobytes()
    out = bytearray(len(raw))
    for i in range(0, len(raw), 4):
        r, g, b, a = raw[i], raw[i + 1], raw[i + 2], raw[i + 3]
        if a == 255:
            out[i] = b
            out[i + 1] = g
            out[i + 2] = r
            out[i + 3] = 255
        elif a == 0:
            continue
        else:
            out[i] = (b * a + 127) // 255
            out[i + 1] = (g * a + 127) // 255
            out[i + 2] = (r * a + 127) // 255
            out[i + 3] = a
    return bytes(out)


class _POINT(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


class _SIZE(ctypes.Structure):
    _fields_ = [("cx", wintypes.LONG), ("cy", wintypes.LONG)]


class _BLENDFUNCTION(ctypes.Structure):
    _fields_ = [
        ("BlendOp", ctypes.c_ubyte),
        ("BlendFlags", ctypes.c_ubyte),
        ("SourceConstantAlpha", ctypes.c_ubyte),
        ("AlphaFormat", ctypes.c_ubyte),
    ]


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class _BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", _BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 3)]


_WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)


class _WNDCLASSEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.UINT),
        ("style", wintypes.UINT),
        ("lpfnWndProc", _WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HICON),
        ("hCursor", wintypes.HANDLE),
        ("hbrBackground", wintypes.HBRUSH),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
        ("hIconSm", wintypes.HICON),
    ]


@dataclass
class _ToastItem:
    hwnd: int
    mem_dc: int
    hbmp: int
    old_bmp: int
    display_id: int
    target_x: float
    cur_x: float
    cur_y: float
    target_y: float
    width: int
    height: int
    started_at: float
    hold_seconds: float
    last_alpha: int = 0


@dataclass
class _BadgeItem:
    hwnd: int
    mem_dc: int
    hbmp: int
    old_bmp: int
    display_id: int
    viewers: int
    controllers: int
    x: int
    y: int
    width: int
    height: int


class DanmakuOverlay:
    """线程安全的桌面右下角弹幕与观看人数角标调度器。"""

    def __init__(self) -> None:
        self._queue: queue.Queue[tuple[str, Any]] = queue.Queue(maxsize=64)
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._lock = threading.Lock()

    def show(self, display_id: int, text: str, color: str = "white") -> bool:
        """投递一条弹幕到目标显示器右下角（非阻塞，立即返回）。"""
        clean = sanitize_danmaku_text(text)
        if not clean:
            return False
        safe_color = color if color in DANMAKU_COLORS else "white"
        if sys.platform != "win32":
            return True
        self._ensure_thread()
        try:
            self._queue.put_nowait(("danmaku", (int(display_id or 1), clean, safe_color)))
            return True
        except queue.Full:
            return False

    def set_watchers(self, displays: list[dict[str, Any]]) -> None:
        """同步各显示器当前正在查看/控制的人数（人数为 0 时自动隐藏角标）。"""
        if sys.platform != "win32":
            return
        normalized: list[tuple[int, int, int]] = []
        for item in displays or []:
            if not isinstance(item, dict):
                continue
            did = int(item.get("display_id") or 1)
            v = max(0, int(item.get("viewers") or 0))
            c = max(0, min(v, int(item.get("controllers") or 0)))
            if v > 0:
                normalized.append((did, v, c))
        if not normalized and (self._thread is None or not self._thread.is_alive()):
            return
        self._ensure_thread()
        try:
            self._queue.put_nowait(("watchers", normalized))
        except queue.Full:
            pass

    def close(self) -> None:
        self._stop.set()

    def _ensure_thread(self) -> None:
        with self._lock:
            if self._thread and self._thread.is_alive():
                return
            self._stop.clear()
            self._thread = threading.Thread(target=self._run_loop, name="ffr-danmaku", daemon=True)
            self._thread.start()

    def _run_loop(self) -> None:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

        user32.RegisterClassExW.argtypes = [ctypes.POINTER(_WNDCLASSEXW)]
        user32.RegisterClassExW.restype = wintypes.ATOM
        user32.UnregisterClassW.argtypes = [wintypes.LPCWSTR, wintypes.HINSTANCE]
        user32.UnregisterClassW.restype = wintypes.BOOL
        user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        user32.DefWindowProcW.restype = ctypes.c_ssize_t
        user32.CreateWindowExW.argtypes = [
            wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
        ]
        user32.CreateWindowExW.restype = wintypes.HWND
        user32.DestroyWindow.argtypes = [wintypes.HWND]
        user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        user32.UpdateLayeredWindow.argtypes = [
            wintypes.HWND, wintypes.HDC, ctypes.POINTER(_POINT), ctypes.POINTER(_SIZE),
            wintypes.HDC, ctypes.POINTER(_POINT), wintypes.COLORREF,
            ctypes.POINTER(_BLENDFUNCTION), wintypes.DWORD,
        ]
        user32.GetDC.argtypes = [wintypes.HWND]
        user32.GetDC.restype = wintypes.HDC
        user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
        user32.PeekMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT, wintypes.UINT]
        user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
        user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]

        gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
        gdi32.CreateCompatibleDC.restype = wintypes.HDC
        gdi32.DeleteDC.argtypes = [wintypes.HDC]
        gdi32.CreateDIBSection.argtypes = [
            wintypes.HDC, ctypes.POINTER(_BITMAPINFO), wintypes.UINT,
            ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD,
        ]
        gdi32.CreateDIBSection.restype = wintypes.HBITMAP
        gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
        gdi32.SelectObject.restype = wintypes.HGDIOBJ
        gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]

        kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
        kernel32.GetModuleHandleW.restype = wintypes.HINSTANCE

        def wnd_proc(hwnd, msg, wp, lp):
            return user32.DefWindowProcW(hwnd, msg, wp, lp)

        cb = _WNDPROC(wnd_proc)
        hinst = kernel32.GetModuleHandleW(None)
        cls_name = f"FFRDanmaku_{threading.get_ident()}"
        wc = _WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(_WNDCLASSEXW)
        wc.lpfnWndProc = cb
        wc.hInstance = hinst
        wc.lpszClassName = cls_name
        user32.RegisterClassExW(ctypes.byref(wc))

        active: list[_ToastItem] = []
        badges: dict[int, _BadgeItem] = {}
        display_bounds: dict[int, tuple[int, int, int, int]] = {}
        msg_struct = wintypes.MSG()
        screen_dc = user32.GetDC(None)

        def create_surface(img: Image.Image) -> tuple[int, int, int, int, int] | None:
            pw, ph = img.size
            bgra = _rgba_to_premultiplied_bgra(img)
            mem_dc = gdi32.CreateCompatibleDC(screen_dc)
            bmi = _BITMAPINFO()
            bmi.bmiHeader.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
            bmi.bmiHeader.biWidth = pw
            bmi.bmiHeader.biHeight = -ph
            bmi.bmiHeader.biPlanes = 1
            bmi.bmiHeader.biBitCount = 32
            bits = ctypes.c_void_p()
            hbmp = gdi32.CreateDIBSection(screen_dc, ctypes.byref(bmi), DIB_RGB_COLORS, ctypes.byref(bits), None, 0)
            if not (hbmp and bits.value):
                gdi32.DeleteDC(mem_dc)
                return None
            ctypes.memmove(bits.value, bgra, len(bgra))
            old_bmp = gdi32.SelectObject(mem_dc, hbmp)
            return mem_dc, hbmp, old_bmp, pw, ph

        def destroy_window_res(hwnd: int, mem_dc: int, hbmp: int, old_bmp: int) -> None:
            try:
                user32.DestroyWindow(hwnd)
            except Exception:
                pass
            if mem_dc:
                if old_bmp:
                    gdi32.SelectObject(mem_dc, old_bmp)
                gdi32.DeleteDC(mem_dc)
            if hbmp:
                gdi32.DeleteObject(hbmp)

        def paint_layered(hwnd: int, mem_dc: int, x: int, y: int, w: int, h: int, alpha: int) -> None:
            pt_dst = _POINT(x, y)
            sz = _SIZE(w, h)
            pt_src = _POINT(0, 0)
            blend = _BLENDFUNCTION(AC_SRC_OVER, 0, max(0, min(255, alpha)), AC_SRC_ALPHA)
            user32.UpdateLayeredWindow(
                hwnd, screen_dc, ctypes.byref(pt_dst), ctypes.byref(sz),
                mem_dc, ctypes.byref(pt_src), 0, ctypes.byref(blend), ULW_ALPHA,
            )

        def resolve_display(display_id: int) -> tuple[int, int, int, int, int]:
            displays = list_displays()
            target = next((d for d in displays if int(d.display_id) == int(display_id)), None) or displays[0]
            bounds = (int(round(target.x)), int(round(target.y)), int(round(target.width_pt)), int(round(target.height_pt)))
            display_bounds[int(target.display_id)] = bounds
            return int(target.display_id), *bounds

        def relayout_display(did: int) -> None:
            """将同一显示器的活跃弹幕排布在右下角（若存在观看人数角标，则自动排在角标正上方）。"""
            bounds = display_bounds.get(did)
            if not bounds:
                return
            dx, dy, dw, dh = bounds
            right_pad = max(20, int(dw * 0.015))
            bottom_pad = max(64, int(dh * 0.056))
            gap = 8
            cursor_bottom = dy + dh - bottom_pad
            badge = badges.get(did)
            if badge is not None:
                cursor_bottom = badge.y - gap
            same_disp = [it for it in active if it.display_id == did]
            for it in reversed(same_disp):
                it.target_x = float(dx + dw - right_pad - it.width)
                it.target_y = float(cursor_bottom - it.height)
                cursor_bottom = int(it.target_y) - gap

        def sync_watchers(entries: list[tuple[int, int, int]]) -> None:
            wanted: dict[int, tuple[int, int]] = {}
            for raw_did, v, c in entries:
                if v <= 0:
                    continue
                try:
                    did, dx, dy, dw, dh = resolve_display(raw_did)
                except Exception:
                    continue
                wanted[did] = (v, c)
                existing = badges.get(did)
                if existing and existing.viewers == v and existing.controllers == c:
                    continue
                if existing:
                    destroy_window_res(existing.hwnd, existing.mem_dc, existing.hbmp, existing.old_bmp)
                    badges.pop(did, None)
                font_sz = max(14, min(18, int(dh * 0.013)))
                img = render_watcher_badge(v, c, font_sz)
                surf = create_surface(img)
                if not surf:
                    continue
                mem_dc, hbmp, old_bmp, pw, ph = surf
                right_pad = max(20, int(dw * 0.015))
                bottom_pad = max(64, int(dh * 0.056))
                bx = dx + dw - right_pad - pw
                by = dy + dh - bottom_pad - ph
                ex_style = WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOPMOST | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW
                hwnd = user32.CreateWindowExW(
                    ex_style, cls_name, "", WS_POPUP,
                    bx, by, pw, ph, None, None, hinst, None,
                )
                if not hwnd:
                    destroy_window_res(0, mem_dc, hbmp, old_bmp)
                    continue
                paint_layered(hwnd, mem_dc, bx, by, pw, ph, 255)
                user32.ShowWindow(hwnd, SW_SHOWNOACTIVATE)
                badges[did] = _BadgeItem(hwnd, mem_dc, hbmp, old_bmp, did, v, c, bx, by, pw, ph)
                relayout_display(did)

            for did in list(badges):
                if did not in wanted:
                    b = badges.pop(did)
                    destroy_window_res(b.hwnd, b.mem_dc, b.hbmp, b.old_bmp)
                    relayout_display(did)

        def spawn_danmaku(display_id: int, text: str, color: str) -> None:
            did, dx, dy, dw, dh = resolve_display(display_id)
            same = [it for it in active if it.display_id == did]
            while len(same) >= MAX_ACTIVE_DANMAKU:
                oldest = same.pop(0)
                active.remove(oldest)
                destroy_window_res(oldest.hwnd, oldest.mem_dc, oldest.hbmp, oldest.old_bmp)

            font_sz = max(18, min(25, int(dh * 0.017)))
            max_w = max(280, min(440, int(dw * 0.3)))
            pill = render_danmaku_pill(text, color, font_sz, max_width=max_w)
            surf = create_surface(pill)
            if not surf:
                return
            mem_dc, hbmp, old_bmp, pw, ph = surf

            ex_style = WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOPMOST | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW
            right_pad = max(20, int(dw * 0.015))
            bottom_pad = max(64, int(dh * 0.056))
            target_x = float(dx + dw - right_pad - pw)
            start_x = float(dx + dw + 24)
            badge = badges.get(did)
            target_y = float((badge.y - 8 if badge else dy + dh - bottom_pad) - ph)

            hwnd = user32.CreateWindowExW(
                ex_style, cls_name, "", WS_POPUP,
                int(start_x), int(target_y), pw, ph, None, None, hinst, None,
            )
            if not hwnd:
                destroy_window_res(0, mem_dc, hbmp, old_bmp)
                return

            hold_s = max(6.0, min(9.5, 6.2 + len(text) * 0.04))
            item = _ToastItem(
                hwnd=hwnd,
                mem_dc=mem_dc,
                hbmp=hbmp,
                old_bmp=old_bmp,
                display_id=did,
                target_x=target_x,
                cur_x=start_x,
                cur_y=target_y,
                target_y=target_y,
                width=pw,
                height=ph,
                started_at=time.perf_counter(),
                hold_seconds=hold_s,
            )
            active.append(item)
            relayout_display(did)
            paint_layered(hwnd, mem_dc, int(round(item.cur_x)), int(round(item.cur_y)), pw, ph, 0)
            user32.ShowWindow(hwnd, SW_SHOWNOACTIVATE)

        def handle_event(kind: str, payload: Any) -> None:
            if kind == "danmaku":
                spawn_danmaku(*payload)
            elif kind == "watchers":
                sync_watchers(payload)

        try:
            while not self._stop.is_set():
                if not active:
                    try:
                        kind, payload = self._queue.get(timeout=0.25 if badges else 0.4)
                        handle_event(kind, payload)
                    except queue.Empty:
                        pass
                else:
                    while True:
                        try:
                            kind, payload = self._queue.get_nowait()
                            handle_event(kind, payload)
                        except queue.Empty:
                            break

                while user32.PeekMessageW(ctypes.byref(msg_struct), None, 0, 0, PM_REMOVE):
                    user32.TranslateMessage(ctypes.byref(msg_struct))
                    user32.DispatchMessageW(ctypes.byref(msg_struct))

                if not active:
                    continue

                now = time.perf_counter()
                remaining: list[_ToastItem] = []
                removed_displays: set[int] = set()
                for it in active:
                    age = now - it.started_at
                    fade_in = 0.24
                    fade_out = 0.36
                    total = fade_in + it.hold_seconds + fade_out
                    if age >= total:
                        removed_displays.add(it.display_id)
                        destroy_window_res(it.hwnd, it.mem_dc, it.hbmp, it.old_bmp)
                        continue
                    if age < fade_in:
                        t = age / fade_in
                        ease = 1.0 - (1.0 - t) ** 3
                        it.cur_x = it.target_x + (1.0 - ease) * 44.0
                        alpha = int(round(255 * ease))
                    elif age > fade_in + it.hold_seconds:
                        t = (age - fade_in - it.hold_seconds) / fade_out
                        ease = t * t
                        it.cur_x = it.target_x + ease * 24.0
                        alpha = int(round(255 * (1.0 - ease)))
                    else:
                        it.cur_x += (it.target_x - it.cur_x) * 0.28
                        alpha = 255
                    it.cur_y += (it.target_y - it.cur_y) * 0.24
                    paint_layered(it.hwnd, it.mem_dc, int(round(it.cur_x)), int(round(it.cur_y)), it.width, it.height, alpha)
                    it.last_alpha = alpha
                    remaining.append(it)
                active = remaining
                for did in removed_displays:
                    relayout_display(did)
                time.sleep(0.016)
        finally:
            for it in active:
                destroy_window_res(it.hwnd, it.mem_dc, it.hbmp, it.old_bmp)
            for b in badges.values():
                destroy_window_res(b.hwnd, b.mem_dc, b.hbmp, b.old_bmp)
            user32.ReleaseDC(None, screen_dc)
            user32.UnregisterClassW(cls_name, hinst)
