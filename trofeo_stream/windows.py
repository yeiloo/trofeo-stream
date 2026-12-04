"""Select the VDD output and configure its temporary desktop mode on Windows."""

from __future__ import annotations

from contextlib import contextmanager
import ctypes as c
from ctypes import wintypes as w
from itertools import count
import sys
import time

from .desktop import Monitor, choose_monitor
from .vdd import MODES, REFRESH_RATE
from .video import Rect

ATTACHED = 0x1
PRIMARY = 0x4
MIRROR = 0x8
CURRENT = 0xFFFFFFFF
DM_DISPLAYORIENTATION = 0x80
DM_PELSWIDTH = 0x80000
DM_PELSHEIGHT = 0x100000
DM_DISPLAYFREQUENCY = 0x400000
CDS_TEST = 2


class DisplayDevice(c.Structure):
    _fields_ = [
        ("size", w.DWORD),
        ("name", w.WCHAR * 32),
        ("description", w.WCHAR * 128),
        ("flags", w.DWORD),
        ("hardware_id", w.WCHAR * 128),
        ("registry_key", w.WCHAR * 128),
    ]


class DevMode(c.Structure):
    _fields_ = [
        ("name", w.WCHAR * 32), ("spec_version", w.WORD), ("driver_version", w.WORD),
        ("size", w.WORD), ("driver_extra", w.WORD), ("fields", w.DWORD),
        ("x", w.LONG), ("y", w.LONG), ("orientation", w.DWORD), ("fixed_output", w.DWORD),
        ("color", c.c_short), ("duplex", c.c_short), ("y_resolution", c.c_short),
        ("tt_option", c.c_short), ("collate", c.c_short), ("form_name", w.WCHAR * 32),
        ("log_pixels", w.WORD), ("bits_per_pixel", w.DWORD), ("width", w.DWORD), ("height", w.DWORD),
        ("display_flags", w.DWORD), ("frequency", w.DWORD), ("icm_method", w.DWORD),
        ("icm_intent", w.DWORD), ("media_type", w.DWORD), ("dither_type", w.DWORD),
        ("reserved1", w.DWORD), ("reserved2", w.DWORD), ("panning_width", w.DWORD), ("panning_height", w.DWORD),
    ]


def _api():
    user = c.WinDLL("user32", use_last_error=True)
    user.EnumDisplayDevicesW.argtypes = [w.LPCWSTR, w.DWORD, c.POINTER(DisplayDevice), w.DWORD]
    user.EnumDisplayDevicesW.restype = w.BOOL
    user.EnumDisplaySettingsExW.argtypes = [w.LPCWSTR, w.DWORD, c.POINTER(DevMode), w.DWORD]
    user.EnumDisplaySettingsExW.restype = w.BOOL
    user.ChangeDisplaySettingsExW.argtypes = [w.LPCWSTR, c.POINTER(DevMode), w.HWND, w.DWORD, c.c_void_p]
    user.ChangeDisplaySettingsExW.restype = w.LONG
    return user


def _mode(user, key: str) -> DevMode:
    mode = DevMode()
    mode.size = c.sizeof(mode)
    if not user.EnumDisplaySettingsExW(key, CURRENT, c.byref(mode), 0):
        raise OSError(f"Cannot query the Windows display mode for {key}.")
    return mode


def _active(user):
    for device in _all(user):
        if device.flags & ATTACHED and not device.flags & MIRROR:
            yield device


def _monitor(user, device: DisplayDevice) -> Monitor:
    mode = _mode(user, device.name)
    return Monitor(device.name, device.description, Rect(mode.x, mode.y, mode.width, mode.height),
                   bool(device.flags & PRIMARY))


def monitors() -> list[Monitor]:
    user = _api()
    return [_monitor(user, device) for device in _active(user)]


def _all(user):
    index = 0
    while True:
        device = DisplayDevice()
        device.size = c.sizeof(device)
        if not user.EnumDisplayDevicesW(None, index, c.byref(device), 0):
            return
        index += 1
        yield device


def vdd_status() -> tuple[int, int]:
    """Count Virtual Display Driver outputs as (installed, extended desktop)."""
    user = _api()
    devices = [device for device in _all(user) if _is_vdd(device)]
    extended = [device for device in devices
                if device.flags & ATTACHED and not device.flags & (MIRROR | PRIMARY)]
    return len(devices), len(extended)


def _is_vdd(device: DisplayDevice) -> bool:
    return "mttvdd" in device.hardware_id.casefold() or device.description.casefold() == "virtual display driver"


def _panel_modes(user, name: str) -> dict[tuple[int, int], DevMode]:
    modes = {}
    for index in count():
        mode = DevMode()
        mode.size = c.sizeof(mode)
        if not user.EnumDisplaySettingsExW(name, index, c.byref(mode), 0):
            return modes
        size = (mode.width, mode.height)
        if size in MODES and mode.frequency == REFRESH_RATE:
            modes.setdefault(size, mode)


def vdd_modes() -> dict[str, set[tuple[int, int]]]:
    """Return the panel modes currently advertised by each extended VDD display."""
    user = _api()
    return {device.name: set(_panel_modes(user, device.name))
            for device in _active(user) if _is_vdd(device) and not device.flags & PRIMARY}


@contextmanager
def virtual(size: tuple[int, int], display: str | None):
    user = _api()
    devices = list(_active(user))
    if display is None:
        candidates = [device for device in devices if _is_vdd(device) and not (device.flags & PRIMARY)]
        if len(candidates) != 1:
            raise RuntimeError("Enable one extended display in the Virtual Display Driver, "
                               "or choose its display key with --display.")
        target, = candidates
    else:
        monitor = choose_monitor([_monitor(user, device) for device in devices], display)
        target = next(device for device in devices if device.name == monitor.key)
    current = _monitor(user, target)
    if current.primary or any(
        other.name != target.name and _monitor(user, other).bounds == current.bounds for other in devices
    ):
        raise RuntimeError("Select a virtual display in extended mode, separate from the primary screen.")
    if not _is_vdd(target):
        yield current
        return

    original = _mode(user, target.name)
    panel_mode = _panel_modes(user, target.name).get(size) if size in MODES else None
    if size in MODES and panel_mode is None:
        raise RuntimeError(f"Windows 尚未加载 {size[0]}×{size[1]} @ {REFRESH_RATE} Hz。"
                           "请点击「导入并应用副屏分辨率」。")
    if (original.width, original.height) == size and (panel_mode is None or original.frequency == REFRESH_RATE):
        yield _monitor(user, target)
        return

    requested = panel_mode if panel_mode is not None else DevMode.from_buffer_copy(original)
    requested.fields = DM_PELSWIDTH | DM_PELSHEIGHT | DM_DISPLAYORIENTATION
    if panel_mode is not None:
        requested.fields |= DM_DISPLAYFREQUENCY
    else:
        requested.width, requested.height = size
        requested.orientation = int(size[0] < size[1])
    test = user.ChangeDisplaySettingsExW(target.name, c.byref(requested), None, CDS_TEST, None)
    if test:
        raise RuntimeError(f"Windows 拒绝了虚拟屏模式 {size[0]}×{size[1]}（状态 {test}）。")
    result = user.ChangeDisplaySettingsExW(target.name, c.byref(requested), None, 0, None)
    if result:
        raise RuntimeError(f"Windows could not switch the virtual display mode (status {result}).")
    try:
        for _ in range(20):
            applied = _mode(user, target.name)
            if (applied.width, applied.height) == size and (panel_mode is None or applied.frequency == REFRESH_RATE):
                yield Monitor(target.name, target.description,
                              Rect(applied.x, applied.y, applied.width, applied.height), False)
                return
            time.sleep(0.1)
        raise RuntimeError("Windows did not enter the requested virtual display mode.")
    finally:
        result = user.ChangeDisplaySettingsExW(target.name, c.byref(original), None, 0, None)
        if result:
            print(f"Windows could not restore the original mode of {target.name} (status {result}).", file=sys.stderr)
