from contextlib import contextmanager
from io import BytesIO
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image

from trofeo_stream.desktop import Monitor
from trofeo_stream.device import DeviceLost, Display, DisplayInfo, StockFirmware
from trofeo_stream.engine import Session, Settings, resolve_region
from trofeo_stream.video import Rect, encode, logical_size, native_image

CAP_FRAME_JPEG, CAP_CONFIG, CAP_API_V1 = 0x001, 0x100, 0x200


class Reply:
    def __init__(self, val0=0):
        self.val0 = val0


class FakeHost:
    """Stands in for trofeo.open_protocol.OpenTrofeoDevice behind Display."""

    def __init__(self, fail_after=None):
        self.calls = []
        self.fail_after = fail_after

    def _record(self, *call):
        if self.fail_after is not None and len(self.calls) >= self.fail_after:
            self.fail_after = None
            raise OSError(5, "Input/Output Error")
        self.calls.append(call)

    def send_raw_frame(self, payload, *, wait_vsync, hold):
        self._record("raw", bytes(payload), wait_vsync, hold)
        return Reply(len(payload))

    def send_jpeg_frame(self, jpeg, *, vsync, hold):
        self._record("jpeg", bytes(jpeg), vsync, hold)
        return Reply(len(jpeg))

    def set_brightness(self, value):
        self._record("brightness", value)

    def close(self):
        pass


def fake_display(info, host=None):
    display = Display()
    display._dev = host or FakeHost()
    display.info = info
    return display


class FakeDevice:
    """A Display stand-in for session tests."""

    def __init__(self, fail_at=()):
        self.info = DisplayInfo("test", 1920, 462, 544, 70, True, CAP_FRAME_JPEG | CAP_API_V1)
        self.frames = []
        self.brightness = []
        self.fail_at = set(fail_at)
        self.connected = True
        self.reopened = 0

    def send(self, logical, rotation, *, hold):
        if len(self.frames) in self.fail_at:
            self.fail_at.discard(len(self.frames))
            self.connected = False
            raise DeviceLost("unplugged")
        self.frames.append((logical.size, rotation, hold))

    def set_brightness(self, value):
        self.brightness.append(value)

    def reopen(self, stop=None):
        self.reopened += 1
        self.connected = True
        return self.info


class FakeSource:
    def __init__(self, image=None):
        self.opened = []
        self.image = image

    @contextmanager
    def capture(self, bounds, monitor):
        self.opened.append(bounds)
        yield lambda: self.image if self.image is not None else Image.new("RGB", (bounds.width, bounds.height), "red")


class SessionTests(unittest.TestCase):
    def test_mounting_angles_encode_with_panel_compensation(self):
        info = DisplayInfo("test", 6, 2, 4, 70, True)  # no JPEG capability: RGB565
        for angle, turns in ((0, 1), (90, 2), (180, -1), (270, 0)):
            with self.subTest(angle=angle):
                width, height = logical_size(info.width, info.height, angle)
                image = Image.new("RGB", (width, height))
                image.putpixel((0, 0), (255, 0, 0))
                image.putpixel((width - 1, height - 1), (0, 255, 0))
                logical_pixels = np.zeros((height, width), dtype="<u2")
                logical_pixels[0, 0] = 0xF800
                logical_pixels[-1, -1] = 0x07E0
                expected = np.zeros((info.width, info.stride), dtype="<u2")
                expected[:, :info.height] = np.rot90(logical_pixels, k=turns)
                display = fake_display(info)
                stats = Session(Settings(rotate=angle), frames=1).pump(
                    display, FakeSource(image), None, Rect(0, 0, width, height))
                self.assertEqual(stats.frames, 1)
                # The streamed frame holds; the same frame goes out again without HOLD when the stream ends.
                self.assertEqual(display._dev.calls, [("raw", expected.tobytes(), True, True),
                                                      ("raw", expected.tobytes(), True, False)])

    def test_jpeg_matches_the_rgb565_orientation(self):
        info = DisplayInfo("test", 1920, 462, 544, 70, True, CAP_FRAME_JPEG)
        rng = np.random.default_rng(1)
        for angle in (0, 90, 180, 270):
            with self.subTest(angle=angle):
                size = logical_size(info.width, info.height, angle)
                logical = Image.fromarray(rng.integers(0, 256, (size[1], size[0], 3), dtype=np.uint8))
                native = np.asarray(native_image(logical, info, angle), dtype=np.uint16)
                rgb565 = ((native[..., 0] >> 3) << 11) | ((native[..., 1] >> 2) << 5) | (native[..., 2] >> 3)
                self.assertEqual(rgb565.astype("<u2").tobytes(), encode(logical, info, angle))

    def test_jpeg_frames_are_baseline_and_held(self):
        info = DisplayInfo("test", 1920, 462, 544, 70, True, CAP_FRAME_JPEG)
        image = Image.new("RGB", (1920, 462), (20, 40, 60))
        image.paste((250, 200, 0), (0, 0, 400, 120))
        display = fake_display(info)
        Session(Settings(), frames=2).pump(display, FakeSource(image), None, Rect(0, 0, 1920, 462))
        kinds = [(kind, vsync, hold) for kind, _data, vsync, hold in display._dev.calls]
        self.assertEqual(kinds, [("jpeg", True, True)] * 2 + [("jpeg", True, False)])
        data = display._dev.calls[0][1]
        self.assertIn(b"\xff\xc0", data)        # SOF0: baseline
        self.assertNotIn(b"\xff\xc2", data)     # no progressive scan
        self.assertNotIn(b"\xff\xdd", data)     # no restart interval
        decoded = Image.open(BytesIO(data))
        self.assertEqual(decoded.size, (544, 1920))
        reference = np.asarray(native_image(image, info, Settings().native_rotation), dtype=np.int16)
        error = np.abs(np.asarray(decoded.convert("RGB"), dtype=np.int16) - reference).mean()
        self.assertLessEqual(error, 2)

    def test_busy_jpeg_drops_quality_to_fit(self):
        from trofeo_stream.video import MAX_JPEG_BYTES, encode_jpeg

        info = DisplayInfo("test", 1920, 462, 544, 70, True, CAP_FRAME_JPEG)
        noise = Image.fromarray(np.random.default_rng(0).integers(0, 256, (462, 1920, 3), dtype=np.uint8))
        self.assertLessEqual(len(encode_jpeg(noise, info, 180, 95)), MAX_JPEG_BYTES)

    def test_live_updates_retarget_and_brightness(self):
        device, source = FakeDevice(), FakeSource()
        session = Session(Settings(fps=60), frames=6)
        session.set_brightness(40)
        seen = []

        def poll(active):
            seen.append(active.settings.zoom)
            if len(seen) == 2:
                active.update(zoom=2.0, rotate=90)
                active.retarget(None, Rect(10, 10, 100, 50))
            return True

        session.poll = poll
        stats = session.pump(device, source, None, Rect(0, 0, 200, 100))
        self.assertEqual(stats.frames, 6)
        self.assertEqual(source.opened, [Rect(0, 0, 200, 100), Rect(10, 10, 100, 50)])
        self.assertEqual(device.brightness, [40])
        self.assertEqual(device.frames[-2], ((462, 1920), 270, True))
        self.assertEqual(device.frames[-1], ((462, 1920), 270, False))
        self.assertEqual(session.settings.zoom, 2.0)

    def test_reconnects_after_unplug(self):
        device = FakeDevice(fail_at={2})
        session = Session(Settings(fps=60), frames=4)
        events = []
        session.on_disconnect = lambda error: events.append(("lost", error))
        session.on_device = lambda info: events.append(("back", info.firmware))
        stats = session.pump(device, FakeSource(), None, Rect(0, 0, 20, 10))
        self.assertEqual(stats.frames, 4)
        self.assertEqual(events, [("lost", "unplugged"), ("back", "test")])
        self.assertEqual(device.reopened, 1)
        self.assertEqual([hold for *_rest, hold in device.frames], [True] * 4 + [False])

    def test_stop_while_disconnected(self):
        device = FakeDevice(fail_at={0})
        session = Session(Settings())

        def reopen(stop=None):
            session.stop()
            raise DeviceLost("still gone")

        device.reopen = reopen
        stats = session.pump(device, FakeSource(), None, Rect(0, 0, 4, 4))
        self.assertEqual((stats.frames, device.frames), (0, []))

    def test_stop_and_validation(self):
        session = Session(Settings())
        with self.assertRaises(ValueError):
            session.update(zoom=10)
        session.update(zoom=10, unlimited_zoom=True)
        with self.assertRaises(ValueError):
            Settings(fps=0).validate()
        session.stop()
        self.assertEqual(session.pump(FakeDevice(), FakeSource(), None, Rect(0, 0, 4, 4)).frames, 0)

    def test_resolve_region(self):
        monitors = [Monitor("A", "a", Rect(0, 0, 100, 100), True), Monitor("B", "b", Rect(100, 0, 100, 100))]
        self.assertEqual(resolve_region(FakeSource(), monitors, Rect(110, 10, 20, 20), "B").key, "B")
        with self.assertRaises(ValueError):
            resolve_region(FakeSource(), monitors, Rect(150, 50, 100, 10), None)
        with self.assertRaises(ValueError):
            resolve_region(FakeSource(), monitors, Rect(10, 10, 20, 20), "B")


class DisplayTests(unittest.TestCase):
    def test_link_failures_become_device_lost(self):
        info = DisplayInfo("test", 6, 2, 4, 70, True)
        display = fake_display(info, FakeHost(fail_after=0))
        with self.assertRaises(DeviceLost):
            display.send(Image.new("RGB", (6, 2)), 180, hold=True)
        self.assertFalse(display.connected)

    def test_rejected_commands_are_not_link_failures(self):
        display = fake_display(DisplayInfo("test", 6, 2, 4, 70, True))

        def reject(_value):
            raise RuntimeError("TDOF cmd 0x0003 failed with status=3 (val0=0x0)")

        display._dev.set_brightness = reject
        with self.assertRaisesRegex(RuntimeError, "status=3"):
            display.set_brightness(50)
        self.assertTrue(display.connected)

    def test_stock_firmware_is_recognised(self):
        with patch("trofeo.ly_protocol.list_usb_devices", return_value=[(0x0416, 0x5408, "stock")]):
            with self.assertRaises(StockFirmware):
                Display().open()

    def test_notices(self):
        self.assertEqual(DisplayInfo("x", 1920, 462, 544, 70, True, CAP_FRAME_JPEG | CAP_API_V1).notices(), [])
        self.assertEqual(DisplayInfo("x", 1920, 462, 544, 70, True, CAP_FRAME_JPEG).notices(), ["old-firmware"])
        self.assertEqual(DisplayInfo("x", 1920, 462, 544, 70, True).notices(), ["no-jpeg", "old-firmware"])


try:
    import PySide6  # noqa: F401
except ImportError:
    PySide6 = None


@unittest.skipIf(PySide6 is None, "PySide6 is not installed")
class GuiSmokeTests(unittest.TestCase):
    def test_portrait_picker_click_move_and_resize(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtGui import QImage
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication

        from trofeo_stream.gui.picker import RegionPicker

        app = QApplication.instance() or QApplication([])
        geometry = app.primaryScreen().geometry()
        bounds = Rect(-1200, 60, round(geometry.width() * 1.5), round(geometry.height() * 1.5))
        monitor = Monitor(app.primaryScreen().name(), "Test display", bounds)
        initial = Rect(bounds.x + 150, bounds.y + 150, 30, 270)
        picker = RegionPicker(QImage(1, 1, QImage.Format.Format_RGB32), monitor, 462 / 1920, initial)
        selected = []
        picker.selected.connect(selected.append)
        picker.show()
        app.processEvents()
        left = Qt.MouseButton.LeftButton
        bare = Qt.KeyboardModifier.NoModifier

        QTest.mouseClick(picker, left, bare, QPoint(20, 20))
        self.assertEqual(picker._to_desktop(picker.glass), initial)

        # The narrow centre is still a move target. A physical width of 30 survives moving at 150%.
        QTest.mousePress(picker, left, bare, QPoint(110, 190))
        QTest.mouseMove(picker, QPoint(130, 200))
        self.assertEqual(picker._to_desktop(picker.glass), Rect(initial.x + 30, initial.y + 15, 30, 270))
        QTest.mouseRelease(picker, left, bare, QPoint(140, 210))
        self.assertEqual(picker._to_desktop(picker.glass), Rect(initial.x + 45, initial.y + 30, 30, 270))

        # Grab the edge outside the glass and drag left. Preserve the offset and the other three edges.
        QTest.mousePress(picker, left, bare, QPoint(155, 210))
        QTest.mouseRelease(picker, left, bare, QPoint(147, 210))
        QTest.keyClick(picker, Qt.Key.Key_Return)
        self.assertEqual(selected, [Rect(initial.x + 45, initial.y + 30, 18, 270)])
        self.assertEqual(resolve_region(FakeSource(), [monitor], selected[0], None), monitor)
        app.processEvents()

    def test_portrait_picker_locks_ratio_at_screen_edge(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtGui import QImage
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication

        from trofeo_stream.gui.picker import RegionPicker

        app = QApplication.instance() or QApplication([])
        screen = app.primaryScreen()
        bounds = Rect(0, 0, screen.geometry().width(), screen.geometry().height())
        monitor = Monitor(screen.name(), "Test display", bounds)
        aspect = 462 / 1920
        picker = RegionPicker(QImage(1, 1, QImage.Format.Format_RGB32), monitor, aspect, Rect(0, 0, 0, 200))
        picker.show()
        app.processEvents()
        left = Qt.MouseButton.LeftButton
        shift = Qt.KeyboardModifier.ShiftModifier
        anchor = QPoint(bounds.width - 20, 30)
        QTest.mousePress(picker, left, shift, anchor)
        QTest.mouseRelease(picker, left, shift, QPoint(bounds.width - 1, 230))
        self.assertEqual(picker.glass.topLeft(), anchor.toPointF())
        self.assertEqual(picker.glass.right(), bounds.width)
        self.assertAlmostEqual(picker.glass.width() / picker.glass.height(), aspect)
        self.assertTrue(bounds.contains(picker._to_desktop(picker.glass)))
        picker.close()
        app.processEvents()

    def test_window_builds_offscreen(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from unittest.mock import patch

        from PySide6.QtWidgets import QApplication

        from trofeo_stream.gui import window

        app = QApplication.instance() or QApplication([])
        import tempfile

        from PySide6.QtCore import QSettings

        prefs = tempfile.NamedTemporaryFile(suffix=".ini", delete=False).name
        with patch.object(window.MainWindow, "refresh", lambda self: None), \
                patch.object(window, "desktop", lambda: FakeSource()), \
                patch.object(window, "QSettings", lambda *_a: QSettings(prefs, QSettings.Format.IniFormat)):
            main = window.MainWindow()
            main.mode.set_value("region")
            main._sync_mode()
            main._set_region(Rect(1, 2, 300, 72))
            self.assertEqual([box.value() for box in main.coords], [1, 2, 300, 72])
            main._set_region(Rect(8, 9, 0, 72))
            self.assertEqual(main.region, Rect(1, 2, 300, 72))
            self.assertIn("300×72", main.status.text())
            main.rotation.set_value(90)
            main._settings_changed()
            self.assertEqual(main.preview.logical, (462, 1920))
            main.unlimited.setChecked(True)
            main.zoom_free.setValue(12.5)
            self.assertEqual(main._settings().zoom, 12.5)
            main.close()
            app.processEvents()

    @unittest.skipUnless(sys.platform == "win32", "Windows orientation and layout")
    def test_windows_default_and_portrait_layout(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from unittest.mock import patch

        from PySide6.QtCore import QSettings
        from PySide6.QtWidgets import QApplication

        from trofeo_stream.cli import parser
        from trofeo_stream.gui import window

        self.assertEqual(Settings().rotate, 0)
        self.assertEqual(parser().parse_args(["virtual"]).rotate, 0)
        self.assertEqual(parser().parse_args(["region", "--rotate", "0"]).rotate, 0)

        app = QApplication.instance() or QApplication([])
        with TemporaryDirectory() as folder:
            prefs = QSettings(str(Path(folder) / "prefs.ini"), QSettings.Format.IniFormat)
            prefs.setValue("rotate", 0)
            with patch.object(window.MainWindow, "refresh", lambda self: None), \
                    patch.object(window, "desktop", lambda: FakeSource()), \
                    patch.object(window, "QSettings", return_value=prefs):
                main = window.MainWindow()
                main.resize(1060, 700)
                main.show()
                app.processEvents()
                self.assertEqual(main.rotation.value(), 0)
                landscape_height = main.preview.height()
                first, second = main.mode.tiles.values()
                self.assertEqual(first.y(), second.y())
                for angle in (90, 270):
                    main.rotation.group.button(main.rotation.values.index(angle)).click()
                    app.processEvents()
                    self.assertEqual(main.preview.logical, (462, 1920))
                    self.assertGreater(main.preview.height(), landscape_height)
                    # Mode tiles stay side by side above the preview; settings move to its right.
                    self.assertEqual(first.y(), second.y())
                    self.assertLess(first.mapTo(main, first.rect().bottomLeft()).y(),
                                    main.preview.mapTo(main, main.preview.rect().topLeft()).y())
                    self.assertLess(main.preview.mapTo(main, main.preview.rect().topRight()).x(),
                                    main.picture_card.mapTo(main, main.picture_card.rect().topLeft()).x())
                    self.assertIn("462×1920", main.status.text())
                main.rotation.group.button(main.rotation.values.index(180)).click()
                app.processEvents()
                self.assertFalse(main.portrait_scroll.isVisible())
                self.assertEqual(first.y(), second.y())
                main.close()
                app.processEvents()

                reopened = window.MainWindow()
                self.assertEqual(reopened.rotation.value(), 180)
                reopened.close()
                app.processEvents()

                for old, migrated in ((180, 0), (90, 270), (270, 90)):
                    with self.subTest(old=old):
                        prefs.setValue("rotate", old)
                        prefs.setValue("rotation_default_updated", True)
                        prefs.remove("rotation_upright_at_zero")
                        legacy = window.MainWindow()
                        self.assertEqual(legacy.rotation.value(), migrated)
                        self.assertTrue(prefs.value("rotation_upright_at_zero", type=bool))
                        legacy.close()
                        app.processEvents()


if __name__ == "__main__":
    unittest.main()
