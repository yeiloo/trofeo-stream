"""One streaming session, shared by the command line and the desktop app."""

from __future__ import annotations

from dataclasses import dataclass, replace
import math
import threading
import time
from typing import Callable

from PIL import Image

from .desktop import MacDesktop, Monitor, choose_monitor
from .device import DeviceLost, Display, DisplayInfo
from .video import Rect, compose, logical_size, validate_zoom

ROTATIONS = (0, 90, 180, 270)
DEFAULT_ROTATION = 0
FITS = ("contain", "cover")


@dataclass(frozen=True)
class Settings:
    rotate: int = DEFAULT_ROTATION
    fps: float = 30.0
    fit: str = "contain"
    zoom: float = 1.0
    unlimited_zoom: bool = False

    @property
    def native_rotation(self) -> int:
        """Convert the mounting angle to the panel's native orientation."""
        return (self.rotate + 180) % 360

    def validate(self) -> Settings:
        if self.rotate not in ROTATIONS:
            raise ValueError("Rotation must be 0, 90, 180, or 270 degrees.")
        if not math.isfinite(self.fps) or not 0 < self.fps <= 60:
            raise ValueError("FPS must be greater than 0 and at most 60.")
        if self.fit not in FITS:
            raise ValueError("Fit must be 'contain' or 'cover'.")
        validate_zoom(self.zoom, self.unlimited_zoom)
        return self


@dataclass(frozen=True)
class Stats:
    frames: int
    fps: float
    elapsed: float


def desktop_bounds(monitors: list[Monitor]) -> Rect:
    if not monitors:
        raise ValueError("No active displays were found.")
    left, top = min(m.bounds.x for m in monitors), min(m.bounds.y for m in monitors)
    right, bottom = max(m.bounds.box[2] for m in monitors), max(m.bounds.box[3] for m in monitors)
    return Rect(left, top, right - left, bottom - top)


def resolve_region(source, monitors: list[Monitor], bounds: Rect, display: str | None) -> Monitor | None:
    """Check a desktop rectangle and return the display that captures it (None spans displays)."""
    if bounds.width < 1 or bounds.height < 1:
        raise ValueError("Region width and height must be positive.")
    chosen = choose_monitor(monitors, display)
    if display is not None and not chosen.bounds.contains(bounds):
        raise ValueError("The rectangle is outside the selected display.")
    if not desktop_bounds(monitors).contains(bounds):
        raise ValueError("The rectangle is outside the desktop.")
    if isinstance(source, MacDesktop):
        return next((monitor for monitor in monitors if monitor.bounds.contains(bounds)), None)
    return chosen


class Session:
    """Thread-safe controls around one stream. ``pump`` and ``run`` block on the streaming thread.

    Every frame carries HOLD so a still desktop stays on the panel. When the stream stops, the last
    frame goes out once more without HOLD, and the firmware returns to its status page after its
    idle timeout. If the USB link drops, the session waits for the display and carries on."""

    def __init__(self, settings: Settings, *, frames: int | None = None, preview_interval: float | None = None):
        self._lock = threading.Lock()
        self._settings = settings.validate()
        self._stop = threading.Event()
        self._target: tuple[Monitor | None, Rect] | None = None
        self._brightness: int | None = None
        self._jobs: list[Callable[[Display], object]] = []
        self.frames = frames
        self.preview_interval = preview_interval
        self.on_device: Callable[[DisplayInfo], None] | None = None
        self.on_disconnect: Callable[[str], None] | None = None
        self.on_job_error: Callable[[Exception], None] | None = None
        self.on_ready: Callable[[Monitor | None, Rect], None] | None = None
        self.on_frame: Callable[[Stats], None] | None = None
        self.on_preview: Callable[[Image.Image], None] | None = None
        self.poll: Callable[[Session], bool] | None = None

    @property
    def settings(self) -> Settings:
        with self._lock:
            return self._settings

    @property
    def stopped(self) -> bool:
        return self._stop.is_set()

    def update(self, **changes) -> None:
        with self._lock:
            self._settings = replace(self._settings, **changes).validate()

    def retarget(self, monitor: Monitor | None, bounds: Rect) -> None:
        with self._lock:
            self._target = (monitor, bounds)

    def set_brightness(self, value: int) -> None:
        if not 0 <= value <= 100:
            raise ValueError("Brightness must be 0..100.")
        with self._lock:
            self._brightness = value

    def submit(self, job: Callable[[Display], object]) -> None:
        """Run ``job(device)`` on the streaming thread before the next frame, then report the device again."""
        with self._lock:
            self._jobs.append(job)

    def stop(self) -> None:
        self._stop.set()

    def run(self, source, *, virtual: bool, display: str | None = None, region: Rect | None = None) -> Stats:
        with Display() as device:
            if self.on_device:
                self.on_device(device.info)
            if virtual:
                size = logical_size(device.info.width, device.info.height, self.settings.rotate)
                with source.virtual(size, display) as monitor:
                    return self.pump(device, source, monitor, monitor.bounds)
            if region is None:
                raise ValueError("Select a screen region first.")
            monitor = resolve_region(source, source.monitors(), region, display)
            return self.pump(device, source, monitor, region)

    def _reconnect(self, device, error: Exception) -> bool:
        """Wait until the display is back. False when the session stopped first."""
        if self.on_disconnect:
            self.on_disconnect(str(error))
        try:
            info = device.reopen(stop=self._stop.is_set)
        except Exception:  # noqa: BLE001 - only raised once the session was stopped
            return False
        if self.on_device:
            self.on_device(info)
        return True

    def pump(self, device, source, monitor: Monitor | None, bounds: Rect) -> Stats:
        sent = window_frames = 0
        fps = 0.0
        started = window_start = time.monotonic()
        last_preview = -math.inf
        last: tuple[Image.Image, int] | None = None
        if self.on_ready:
            self.on_ready(monitor, bounds)
        while not self._stop.is_set():
            with self._lock:
                if self._target is not None:
                    (monitor, bounds), self._target = self._target, None
                    if self.on_ready:
                        self.on_ready(monitor, bounds)
            with source.capture(bounds, monitor) as grab:
                while not self._stop.is_set():
                    if self.poll is not None and not self.poll(self):
                        self._stop.set()
                        break
                    with self._lock:
                        if self._target is not None:
                            break
                        settings, brightness, self._brightness = self._settings, self._brightness, None
                        jobs, self._jobs = self._jobs, []
                    frame_start = time.monotonic()
                    size = logical_size(device.info.width, device.info.height, settings.rotate)
                    logical = compose(grab(), size, settings.zoom, settings.fit)
                    try:
                        if brightness is not None:
                            device.set_brightness(brightness)
                            brightness = None
                        while jobs:
                            try:
                                jobs[0](device)
                            except DeviceLost:
                                raise
                            except Exception as exc:  # noqa: BLE001 - reported, the stream goes on
                                if self.on_job_error:
                                    self.on_job_error(exc)
                            jobs.pop(0)
                            if self.on_device:
                                self.on_device(device.info)
                        device.send(logical, settings.native_rotation, hold=True)
                    except DeviceLost as exc:
                        with self._lock:
                            if brightness is not None and self._brightness is None:
                                self._brightness = brightness
                            self._jobs[:0] = jobs
                        if not self._reconnect(device, exc):
                            break
                        continue
                    last = logical, settings.native_rotation
                    sent += 1
                    window_frames += 1
                    now = time.monotonic()
                    if now - window_start >= 1.0:
                        fps, window_start, window_frames = window_frames / (now - window_start), now, 0
                    if self.on_frame:
                        self.on_frame(Stats(sent, fps or sent / max(now - started, 1e-6), now - started))
                    if self.on_preview and self.preview_interval is not None and now - last_preview >= self.preview_interval:
                        self.on_preview(logical)
                        last_preview = now
                    if self.frames is not None and sent >= self.frames:
                        self._stop.set()
                        break
                    self._stop.wait(max(0.0, 1 / settings.fps - (now - frame_start)))
        if last is not None and device.connected:
            try:
                device.send(last[0], last[1], hold=False)  # release HOLD so the idle timeout applies again
            except (DeviceLost, RuntimeError):
                pass
        return Stats(sent, fps, time.monotonic() - started)
