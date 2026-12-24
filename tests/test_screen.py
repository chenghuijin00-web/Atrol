"""用合成色块验证 Windows 抓屏缓冲区，不读取真实桌面。"""
import asyncio
import base64
import io
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agent.screen import ScreenStreamer
from agent.video import access_units, stream_video


class VideoTests(unittest.IsolatedAsyncioTestCase):
    async def test_split_access_units(self):
        aud = bytes.fromhex("00000001 0910")
        first = aud + bytes.fromhex("000001 67 640020 000001 65 01")
        second = aud + bytes.fromhex("000001 41 02")
        reader = asyncio.StreamReader()
        units = access_units(reader)
        read = asyncio.create_task(anext(units))
        reader.feed_data(first + aud[:3])
        await asyncio.sleep(0)
        self.assertFalse(read.done())
        reader.feed_data(second[3:] + aud)
        self.assertEqual(await read, first)
        self.assertEqual(await anext(units), second)
        await units.aclose()

    async def test_secondary_and_missing_encoder_fall_back(self):
        displays = [SimpleNamespace(display_id=1, is_main=True), SimpleNamespace(display_id=2, is_main=False)]
        with patch("agent.video.list_displays", return_value=displays), \
                patch("agent.video.ffmpeg_path", return_value=None) as lookup, \
                patch("asyncio.create_subprocess_exec") as start:
            await stream_video(2, "standard", None)
            lookup.assert_not_called()
            await stream_video(1, "standard", None)
            lookup.assert_called_once()
            start.assert_not_called()


class ScreenTests(unittest.TestCase):
    def test_bgrx_color_scaling_and_keepalive(self):
        for width in (128, 1920):
            with self.subTest(width=width), patch("agent.screen.list_displays") as displays, \
                    patch("mss.mss") as capture, patch("agent.screen.time.time") as clock:
                height = 64
                displays.return_value = [SimpleNamespace(
                    display_id=1, x=-width, y=0, width_pt=width, height_pt=height)]
                row = bytearray([0, 0, 255, 0]) * (width // 2) + bytearray([255, 0, 0, 255]) * (width // 2)
                grab = capture.return_value.__enter__.return_value.grab
                grab.return_value = SimpleNamespace(size=(width, height), raw=row * height)
                stream = ScreenStreamer()
                clock.return_value = 100
                frame = stream.capture_frame(1, "eco")
                with Image.open(io.BytesIO(base64.b64decode(frame["data"]))) as img:
                    self.assertEqual(img.size, (min(width, 960), 64 if width == 128 else 32))
                    self.assertGreater(img.getpixel((8, 8))[0], 240)
                    self.assertGreater(img.getpixel((img.width - 8, 8))[2], 240)
                self.assertIsNone(stream.capture_frame(1, "eco"))
                clock.return_value += 2
                self.assertIsNotNone(stream.capture_frame(1, "eco"))


if __name__ == "__main__":
    unittest.main()
