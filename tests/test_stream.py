from contextlib import contextmanager
import math
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image

from trofeo_stream import cli
from trofeo_stream.desktop import MacDesktop, Monitor, SwayDesktop
from trofeo_stream.device import Display, DisplayInfo
from trofeo_stream.video import Rect, logical_size, render, validate_zoom


class RenderTests(unittest.TestCase):
    def setUp(self):
        self.info = DisplayInfo("test", 6, 2, 4, 70, True)

    def test_orientations_and_scanout_padding(self):
        expected = {
            0: (0x001F, 0xF800, 0xFFFF, 0x07E0),
            90: (0xF800, 0x07E0, 0x001F, 0xFFFF),
            180: (0x07E0, 0xFFFF, 0xF800, 0x001F),
            270: (0xFFFF, 0x001F, 0x07E0, 0xF800),
        }
        for rotation, corners in expected.items():
            with self.subTest(rotation=rotation):
                w, h = logical_size(self.info.width, self.info.height, rotation)
                image = Image.new("RGB", (w, h))
                for point, color in zip(((0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1)),
                                        ("red", "lime", "blue", "white")):
                    image.paste(color, (*point, point[0] + 1, point[1] + 1))
                pixels = np.frombuffer(render(image, self.info, rotation, 1, "contain"), dtype="<u2").reshape(6, 4)
                self.assertEqual(tuple(pixels[[0, 0, -1, -1], [0, 1, 0, 1]]), corners)
                self.assertFalse(pixels[:, 2:].any())

    def test_contain_cover_and_zoom(self):
        image = Image.new("RGB", (2, 2), "red")
        counts = {(1, "contain"): 4, (1, "cover"): 12, (0.5, "contain"): 1, (2, "contain"): 8}
        for (zoom, fit), count in counts.items():
            with self.subTest(zoom=zoom, fit=fit):
                pixels = np.frombuffer(render(image, self.info, 0, zoom, fit), dtype="<u2")
                self.assertEqual(np.count_nonzero(pixels), count)

    def test_zoom_limits_and_extremes(self):
        for zoom in (0, -1, math.inf, math.nan):
            with self.assertRaises(ValueError):
                validate_zoom(zoom, True)
        for zoom in (0.001, 10000, 1e308, 5e-324):
            with self.assertRaises(ValueError):
                validate_zoom(zoom, False)
            validate_zoom(zoom, True)
            pixels = render(Image.new("RGB", (2, 2)), self.info, 0, zoom, "contain")
            self.assertEqual(len(pixels), self.info.frame_bytes)


class CaptureTests(unittest.TestCase):
    def test_mac_composites_negative_desktop_coordinates(self):
        desktop = MacDesktop.__new__(MacDesktop)
        desktop.monitors = lambda: [
            Monitor("1", "Left", Rect(-2, 0, 2, 2)),
            Monitor("2", "Right", Rect(0, 0, 2, 2)),
        ]
        original_capture = desktop.capture

        @contextmanager
        def capture(bounds, monitor):
            if monitor is None:
                with original_capture(bounds, monitor) as read:
                    yield read
            else:
                yield lambda: Image.new("RGB", (bounds.width, bounds.height),
                                        "red" if monitor.key == "1" else "blue")

        desktop.capture = capture
        with desktop.capture(Rect(-1, 0, 2, 2), None) as read:
            image = read()
        self.assertEqual(image.getpixel((0, 0)), (255, 0, 0))
        self.assertEqual(image.getpixel((1, 0)), (0, 0, 255))

    def test_sway_disables_created_output_on_failure(self):
        desktop = SwayDesktop()
        commands = []
        desktop._command = commands.append
        with patch.object(desktop, "_outputs", side_effect=[{}, {"HEADLESS-1": {}}]):
            with patch.object(desktop, "monitors", return_value=[
                Monitor("HEADLESS-1", "virtual", Rect(0, 0, 462, 1920))
            ]):
                with self.assertRaisesRegex(RuntimeError, "send failed"):
                    with desktop.virtual((462, 1920), None):
                        raise RuntimeError("send failed")
        self.assertEqual(commands[0], "create_output")
        self.assertIn("462x1920@60Hz", commands[1])
        self.assertEqual(commands[-1], "output HEADLESS-1 disable")


class StreamTests(unittest.TestCase):
    def test_region_to_usb_frame(self):
        class Host:
            def __init__(self):
                self.frames = []

            def send_raw_frame(self, payload, *, wait_vsync, hold):
                self.frames.append((bytes(payload), wait_vsync, hold))

                class Reply:
                    val0 = len(payload)
                return Reply()

        class Source:
            @contextmanager
            def capture(self, bounds, monitor):
                yield lambda: Image.new("RGB", (bounds.width, bounds.height), "lime")

        device = Display()
        device.info = DisplayInfo("test", 1920, 462, 544, 70, True)  # RGB565-only firmware
        device._dev = Host()
        args = cli.parser().parse_args(["region", "--frames", "1", "--rotate", "90"])
        cli._stream(device, Source(), None, Rect(40, 20, 462, 1920), args)
        (pixels, vsync, hold), (_again, _vsync, released) = device._dev.frames
        self.assertEqual((len(pixels), vsync, hold, released), (2088960, True, True, False))
        self.assertEqual(pixels[:2], b"\xe0\x07")
        self.assertEqual(pixels[2 * 462 : 2 * 544], bytes(2 * (544 - 462)))


if __name__ == "__main__":
    unittest.main()
