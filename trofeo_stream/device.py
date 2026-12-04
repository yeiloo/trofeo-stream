"""The Trofeo display through the trofeo-display host library (public API v1, firmware 0.15+)."""

from __future__ import annotations

from dataclasses import dataclass, replace
import time

from PIL import Image

from .video import encode, encode_jpeg

FLASH_GUIDE_URL = "https://github.com/yeiloo/trofeo-display/blob/main/docs/FLASHING.md"
REFRESH_RATES = (48, 55, 60)
MIRROR_REFRESH_HZ = 48
IDLE_TIMEOUT_MAX_MS = 3_600_000
VISIBLE_ROWS, VISIBLE_COLUMNS = 1920, 462


class DeviceNotFound(RuntimeError):
    def __init__(self, count: int = 0):
        self.count = count
        super().__init__("No Trofeo display running Trofeo Open Firmware (0416:540F) was found." if count == 0
                         else f"Found {count} Trofeo displays. Connect only one.")


class StockFirmware(RuntimeError):
    def __init__(self):
        super().__init__("The display still runs the stock firmware (0416:5408). "
                         f"Flash Trofeo Open Firmware first: {FLASH_GUIDE_URL}")


class DeviceLost(OSError):
    """The USB link failed mid-stream. Reopening the device may recover it."""


@dataclass(frozen=True)
class DisplayInfo:
    firmware: str
    width: int                 # native scanout rows (1920)
    height: int                # visible pixels per row (462)
    stride: int                # pixels per scanout row, padding included
    brightness: int
    confirmed: bool
    capabilities: int = 0
    high_speed: bool | None = None
    refresh_hz: int | None = None             # active refresh rate
    configured_refresh_hz: int | None = None  # rate after the next boot
    idle_timeout_ms: int | None = None
    boot_trusted: bool = False   # a trusted image confirms itself shortly after booting

    @property
    def needs_confirmation(self) -> bool:
        return not self.confirmed and not self.boot_trusted

    @property
    def frame_bytes(self) -> int:
        return self.stride * self.width * 2

    @property
    def jpeg(self) -> bool:
        from trofeo.open_protocol import CAP_FRAME_JPEG
        return bool(self.capabilities & CAP_FRAME_JPEG)

    @property
    def api_v1(self) -> bool:
        from trofeo.open_protocol import CAP_API_V1
        return bool(self.capabilities & CAP_API_V1)

    @property
    def configurable(self) -> bool:
        from trofeo.open_protocol import CAP_CONFIG
        return bool(self.capabilities & CAP_CONFIG)

    @property
    def refresh_pending(self) -> bool:
        return None not in (self.refresh_hz, self.configured_refresh_hz) and self.refresh_hz != self.configured_refresh_hz

    def notices(self) -> list[str]:
        """Firmware limitations worth telling the user about, most important first."""
        out = []
        if not self.jpeg:
            out.append("no-jpeg")
        if not self.api_v1:
            out.append("old-firmware")
        return out


def _transport_error(exc: BaseException) -> bool:
    """True for failures of the USB link itself, as opposed to a command the firmware rejected."""
    import usb.core

    if isinstance(exc, (usb.core.USBError, IOError, ValueError)):
        return True
    return isinstance(exc, RuntimeError) and "status=" not in str(exc)


class Display:
    """One open Trofeo display. ``send`` picks hardware JPEG when the firmware has it, else RGB565."""

    def __init__(self, quality: int = 85):
        self.quality = quality
        self._dev = None
        self.info: DisplayInfo | None = None

    def __enter__(self) -> Display:
        return self.open()

    def __exit__(self, *_exc) -> None:
        self.close()

    def open(self) -> Display:
        from trofeo.ly_protocol import PID as STOCK_PID, VID as STOCK_VID, list_usb_devices
        from trofeo.open_protocol import OPEN_PID, OPEN_VID, OpenTrofeoDevice

        present = [(vid, pid) for vid, pid, _ in list_usb_devices()]
        opened = present.count((OPEN_VID, OPEN_PID))
        if opened == 0 and (STOCK_VID, STOCK_PID) in present:
            raise StockFirmware()
        if opened != 1:
            raise DeviceNotFound(opened)
        device = OpenTrofeoDevice()
        device.open()
        try:
            self._dev = device
            self.info = self._read_info()
        except BaseException:
            device.close()
            self._dev = None
            raise
        return self

    def close(self) -> None:
        if self._dev is not None:
            self._dev.close()
            self._dev = None

    @property
    def connected(self) -> bool:
        return self._dev is not None

    def reopen(self, stop=None, interval: float = 0.5) -> DisplayInfo:
        """Wait for the display to come back and open it again. ``stop()`` returning True gives up."""
        self.close()
        while True:
            try:
                return self.open().info
            except (DeviceNotFound, StockFirmware, OSError, RuntimeError):
                if stop is not None and stop():
                    raise
                time.sleep(interval)

    def _call(self, method, *args, **kwargs):
        if self._dev is None:
            raise DeviceLost("The display is not open.")
        try:
            return getattr(self._dev, method)(*args, **kwargs)
        except Exception as exc:  # noqa: BLE001 - sorted into link failures and rejected commands
            if _transport_error(exc):
                self.close()
                raise DeviceLost(str(exc) or type(exc).__name__) from exc
            raise

    def _high_speed(self) -> bool | None:
        """Whether the link runs at USB high speed (None: unknown)."""
        try:
            return self._dev.high_speed
        except AttributeError:  # host library 1.0.0 before the public speed query
            speed = getattr(getattr(self._dev, "_dev", None), "speed", None)  # libusb: 2 full, 3 high
            return None if speed is None else speed >= 3

    def _read_info(self) -> DisplayInfo:
        from trofeo.open_protocol import FB_HEIGHT

        raw = self._call("get_info")
        stride = raw.max_fb_bytes // (FB_HEIGHT * 2)
        if (raw.width, raw.height) != (VISIBLE_ROWS, VISIBLE_COLUMNS) or raw.max_fb_bytes != stride * FB_HEIGHT * 2 \
                or stride < VISIBLE_COLUMNS:
            raise RuntimeError(f"Unsupported panel or frame layout ({raw.width}x{raw.height}, "
                               f"{raw.max_fb_bytes} bytes).")
        info = DisplayInfo(raw.fw_ver, raw.width, raw.height, stride, raw.brightness, raw.boot_confirmed,
                           raw.capabilities, self._high_speed())
        if info.configurable:
            from trofeo.open_protocol import REFRESH_MODES

            hz = {mode: rate for rate, mode in REFRESH_MODES.items()}
            config = self._call("get_config")
            info = replace(info, brightness=config.brightness, refresh_hz=config.refresh_hz,
                           confirmed=info.confirmed or config.boot_confirmed, boot_trusted=config.boot_trusted,
                           configured_refresh_hz=hz.get(config.configured_refresh_mode),
                           idle_timeout_ms=config.idle_timeout_ms)
        return info

    def refresh_info(self) -> DisplayInfo:
        self.info = self._read_info()
        return self.info

    # ------------------------------------------------------------- frames
    def send(self, logical: Image.Image, rotation: int, *, hold: bool) -> None:
        """Encode one logical frame for the panel (``rotation`` is the protocol angle) and submit it."""
        info = self.info
        if info.jpeg:
            jpeg = encode_jpeg(logical, info, rotation, self.quality)
            self._call("send_jpeg_frame", jpeg, vsync=True, hold=hold)
        else:
            reply = self._call("send_raw_frame", encode(logical, info, rotation), wait_vsync=True, hold=hold)
            if reply.val0 != info.frame_bytes:
                raise DeviceLost(f"The display received a partial frame ({reply.val0} bytes).")

    # ----------------------------------------------------------- settings
    def set_brightness(self, value: int) -> None:
        if not 0 <= value <= 100:
            raise ValueError("Brightness must be 0..100.")
        self._call("set_brightness", value)

    def set_refresh_rate(self, hz: int) -> bool:
        """Save the panel refresh rate. Returns True when the display has to restart to apply it."""
        if hz not in REFRESH_RATES:
            raise ValueError(f"Refresh rate must be one of {REFRESH_RATES}.")
        return self._call("set_refresh_rate", hz, persist=True)

    def set_idle_timeout(self, milliseconds: int) -> None:
        from trofeo.open_protocol import CONFIG_KEY_IDLE_TIMEOUT_MS

        if not 0 <= milliseconds <= IDLE_TIMEOUT_MAX_MS:
            raise ValueError(f"Idle timeout must be 0..{IDLE_TIMEOUT_MAX_MS} ms.")
        self._call("set_config", CONFIG_KEY_IDLE_TIMEOUT_MS, milliseconds, persist=True)

    def restart(self, timeout: float = 15.0) -> DisplayInfo:
        """Restart the open firmware (``REBOOT``, not the stock switch) and reopen it."""
        self._call("reboot")
        self.close()
        time.sleep(1.0)
        deadline = time.monotonic() + timeout
        return self.reopen(stop=lambda: time.monotonic() > deadline)
