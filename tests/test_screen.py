"""用合成色块验证 Windows 抓屏缓冲区，不读取真实桌面。"""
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
