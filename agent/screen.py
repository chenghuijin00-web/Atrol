"""多显示器枚举与自适应屏幕帧抓取。

直接复用 Freefall 内置的 Windows 显示器枚举（精准处理 DPI 与副屏负坐标），
使用 mss + Pillow 输出压缩 WebP/JPEG 帧，并带静止帧变化检测，避免静态桌面空烧带宽。
"""

from __future__ import annotations

import base64
import zlib
import io
import time
from dataclasses import dataclass
from typing import Any

from .displays import list_displays


@dataclass(frozen=True)
class QualityPreset:
    """三档画质/帧率配置。"""

    max_width: int
    fps: float
    quality: int


QUALITY_PRESETS: dict[str, QualityPreset] = {
    "wan-eco": QualityPreset(max_width=704, fps=7.0, quality=40),
    "wan-standard": QualityPreset(max_width=960, fps=10.0, quality=52),
    "wan-hd": QualityPreset(max_width=1280, fps=12.0, quality=66),
    "eco": QualityPreset(max_width=960, fps=4.0, quality=58),
    "standard": QualityPreset(max_width=1280, fps=8.0, quality=70),
    "hd": QualityPreset(max_width=1600, fps=11.0, quality=80),
}


def get_displays_payload() -> list[dict[str, Any]]:
    """返回符合中心服务端 DisplayInfo 结构的显示器列表。"""
    out: list[dict[str, Any]] = []
    for idx, d in enumerate(list_displays(), start=1):
        w = int(round(d.width_pt))
        h = int(round(d.height_pt))
        tag = f"主屏 {w}×{h}" if d.is_main else f"副屏 {idx - 1} · {w}×{h}"
        out.append(
            {
                "display_id": int(d.display_id),
                "x": float(d.x),
                "y": float(d.y),
                "width": w,
                "height": h,
                "is_main": bool(d.is_main),
                "label": tag,
            }
        )
    return out


class ScreenStreamer:
    """单显示器高速抓屏器，支持静止画面降帧与锁屏检测。"""

    def __init__(self) -> None:
        self._last_sig: int | None = None
        self._last_display_id: int | None = None
        self._last_sent_at: float = 0.0

    def capture_frame(self, display_id: int, quality_name: str = "standard", force: bool = False) -> dict[str, Any] | None:
        """抓取指定显示器并编码为 Base64 WebP 帧。

        返回 None 表示与上一帧完全静止且未到保活刷新间隔，可跳过发送省流量。
        """
        preset = QUALITY_PRESETS.get(quality_name, QUALITY_PRESETS["standard"])
        displays = list_displays()
        target = next((d for d in displays if int(d.display_id) == int(display_id)), None)
        if target is None:
            raise RuntimeError("未检测到可用显示器")

        if self._last_display_id != int(target.display_id):
            force = True
            self._last_display_id = int(target.display_id)

        region = {
            "left": int(round(target.x)),
            "top": int(round(target.y)),
            "width": int(round(target.width_pt)),
            "height": int(round(target.height_pt)),
        }
        import mss
        from PIL import Image

        with mss.mss() as sct:
            shot = sct.grab(region)
            # 直接映射 BGRA 缓冲区。缩放对各通道独立处理，等缩小后再交换红蓝。
            img = Image.frombuffer("RGBX", shot.size, shot.raw, "raw", "RGBX", 0, 1)

        # Hash the mapped source buffer without filtering a second thumbnail.
        sig = zlib.crc32(shot.raw)
        now = time.time()
        if not force and sig == self._last_sig and (now - self._last_sent_at) < 1.5:
            return None

        src_w, src_h = img.size
        if src_w > preset.max_width:
            scale = preset.max_width / float(src_w)
            size = (preset.max_width, max(1, int(round(src_h * scale))))
            factor = src_w // preset.max_width
            if factor >= 2:
                img = img.reduce(factor)
            if img.size != size:
                img = img.resize(size, Image.Resampling.BILINEAR)

        del shot
        img = Image.frombytes("RGB", img.size, img.tobytes(), "raw", "BGRX")
        buf = io.BytesIO()
        img.save(buf, format="WEBP", quality=preset.quality, method=0)
        self._last_sig = sig
        self._last_sent_at = now
        return {
            "type": "screen.frame",
            "display_id": int(target.display_id),
            "width": img.size[0],
            "height": img.size[1],
            "src_width": src_w,
            "src_height": src_h,
            "mime": "image/webp",
            "ts": now,
            "data": base64.b64encode(buf.getvalue()).decode("ascii"),
        }
