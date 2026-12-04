import ctypes
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from xml.etree import ElementTree

from trofeo_stream import vdd, windows
from trofeo_stream.vdd import _updated_xml, import_resolutions


DEFAULT_SETTINGS = b"""<?xml version="1.0" encoding="UTF-8"?>
<!-- User configuration -->
<vdd_settings>
    <monitors><count>2</count></monitors>
    <global><g_refresh_rate>60</g_refresh_rate></global>
    <resolutions>
        <resolution><width>2560</width><height>1440</height><refresh_rate>120</refresh_rate></resolution>
    </resolutions>
</vdd_settings>
"""


class VddImportTests(unittest.TestCase):
    def test_uses_global_refresh_rate_and_preserves_existing_settings(self):
        updated = _updated_xml(DEFAULT_SETTINGS)
        root = ElementTree.fromstring(updated)
        self.assertIn(b"<!-- User configuration -->", updated)
        self.assertEqual(root.findtext("monitors/count"), "2")
        self.assertEqual(root.findtext("global/g_refresh_rate"), "60")
        self.assertEqual(
            [(mode.findtext("width"), mode.findtext("height"), mode.findtext("refresh_rate"))
             for mode in root.findall("resolutions/resolution")],
            [("2560", "1440", "120"), ("1920", "462", None), ("462", "1920", None)],
        )
        self.assertIsNone(_updated_xml(updated))

    def test_only_adds_missing_rate_when_no_global_60hz(self):
        original = b"""<vdd_settings><resolutions>
            <resolution><width>1920</width><height>462</height><refresh_rate>60.0</refresh_rate></resolution>
            <resolution><width>462</width><height>1920</height><refresh_rate>120</refresh_rate></resolution>
        </resolutions></vdd_settings>"""
        updated = _updated_xml(original)
        modes = ElementTree.fromstring(updated).findall("resolutions/resolution")
        self.assertEqual([mode.findtext("refresh_rate") for mode in modes], ["60.0", "120", "60"])
        self.assertEqual((modes[-1].findtext("width"), modes[-1].findtext("height")), ("462", "1920"))
        self.assertIsNone(_updated_xml(updated))

    def test_rejects_invalid_or_unrelated_xml(self):
        for xml in (b"<vdd_settings>", b"<other><resolutions /></other>"):
            with self.subTest(xml=xml), self.assertRaises(ValueError):
                _updated_xml(xml)

    @unittest.skipUnless(sys.platform == "win32", "Windows settings replacement")
    def test_import_backs_up_original_and_repeating_does_not_write(self):
        with TemporaryDirectory() as folder:
            config = Path(folder) / "vdd_settings.xml"
            config.write_bytes(DEFAULT_SETTINGS)
            backup = import_resolutions(config)
            self.assertEqual(backup.read_bytes(), DEFAULT_SETTINGS)
            updated = config.read_bytes()
            self.assertEqual(updated, _updated_xml(DEFAULT_SETTINGS))
            self.assertIsNone(import_resolutions(config))
            self.assertEqual(config.read_bytes(), updated)
            self.assertEqual(set(Path(folder).iterdir()), {config, backup})

    def test_apply_skips_restart_when_modes_are_loaded(self):
        ready = {"DISPLAY9": set(vdd.MODES)}
        with patch.object(vdd, "import_resolutions") as import_config, \
                patch.object(vdd, "_restart_driver") as restart_driver, \
                patch.object(windows, "vdd_modes", return_value=ready):
            self.assertEqual(vdd.apply_resolutions(), ready)
            import_config.assert_called_once()
            restart_driver.assert_not_called()

    def test_apply_rechecks_windows_after_restart_even_if_xml_already_has_modes(self):
        ready = {"DISPLAY10": set(vdd.MODES)}
        with patch.object(vdd, "import_resolutions", return_value=None), \
                patch.object(vdd, "_restart_driver") as restart_driver, \
                patch.object(windows, "vdd_modes", side_effect=[{"DISPLAY9": set()}, ready]):
            self.assertEqual(vdd.apply_resolutions(), ready)
            restart_driver.assert_called_once()

    def test_stream_uses_enumerated_60hz_portrait_mode_and_restores_desktop(self):
        device = windows.DisplayDevice()
        device.name = "DISPLAY9"
        device.description = "Virtual Display Driver"
        device.flags = windows.ATTACHED
        current = windows.DevMode(width=800, height=600, frequency=30)
        portrait = windows.DevMode(width=462, height=1920, frequency=60, orientation=0)
        changes = []

        def enum_settings(_name, index, pointer, _flags):
            source = current if index == windows.CURRENT else portrait if index == 0 else None
            if source is None:
                return False
            ctypes.memmove(pointer, ctypes.byref(source), ctypes.sizeof(source))
            return True

        def change_settings(_name, mode_pointer, _window, flags, _parameters):
            mode = ctypes.cast(mode_pointer, ctypes.POINTER(windows.DevMode)).contents
            changes.append((mode.width, mode.height, mode.frequency, mode.orientation, flags))
            if not flags:
                ctypes.memmove(ctypes.byref(current), mode_pointer, ctypes.sizeof(current))
            return 0

        with patch.object(windows, "_api") as api, patch.object(windows, "_active", return_value=[device]):
            api.return_value.EnumDisplaySettingsExW.side_effect = enum_settings
            api.return_value.ChangeDisplaySettingsExW.side_effect = change_settings
            with windows.virtual((462, 1920), device.name) as monitor:
                self.assertEqual((monitor.bounds.width, monitor.bounds.height), (462, 1920))
                self.assertEqual(current.frequency, 60)

        self.assertEqual(changes, [(462, 1920, 60, 0, windows.CDS_TEST), (462, 1920, 60, 0, 0),
                                   (800, 600, 30, 0, 0)])
