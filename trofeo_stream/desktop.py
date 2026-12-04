"""Desktop sources for Win32, X11, macOS ScreenCaptureKit, and Sway."""

from __future__ import annotations

from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

from PIL import Image

from .video import Rect


@dataclass(frozen=True)
class Monitor:
    key: str
    label: str
    bounds: Rect
    primary: bool = False


def run(*args: str, timeout: float = 10) -> bytes:
    proc = subprocess.run(args, capture_output=True, timeout=timeout)
    if proc.returncode:
        message = proc.stderr.decode(errors="replace").strip() or proc.stdout.decode(errors="replace").strip()
        raise RuntimeError(f"{args[0]} failed: {message or proc.returncode}")
    return proc.stdout


NATIVE = Path(__file__).with_name("native")


def mac_helper() -> str:
    bundled = NATIVE / "trofeo-macos"
    if bundled.is_file() and os.access(bundled, os.X_OK):
        return str(bundled)
    if getattr(sys, "frozen", False):
        raise RuntimeError("The bundled macOS capture helper is missing. Reinstall Trofeo Stream.")
    source = bundled.with_name("macos.m")
    checksum = hashlib.sha256(source.read_bytes()).hexdigest()[:16]
    out_dir = Path.home() / "Library/Caches/trofeo-stream"
    out_dir.mkdir(parents=True, exist_ok=True)
    binary = out_dir / f"trofeo-macos-{checksum}"
    if not binary.is_file():
        with tempfile.TemporaryDirectory(dir=out_dir) as tmp:
            output = Path(tmp) / "trofeo-macos"
            run("xcrun", "clang", "-fobjc-arc", "-fblocks", "-mmacosx-version-min=14.0",
                "-framework", "AppKit", "-framework", "ScreenCaptureKit", "-framework", "CoreGraphics",
                str(source), "-o", str(output), timeout=60)
            os.replace(output, binary)
    return str(binary)


def windows_helper() -> str | None:
    """The DXGI Desktop Duplication helper, when it was built for this install."""
    bundled = NATIVE / "trofeo-win.exe"
    return str(bundled) if bundled.is_file() else None


@contextmanager
def helper_process(*args: str):
    # SIGINT reaches the CLI. Closing stdin releases the child and its display.
    options = ({"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32"
               else {"start_new_session": True})
    with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, **options) as proc:
        try:
            yield proc
        finally:
            try:
                try:
                    proc.stdin.close()
                except BrokenPipeError:
                    pass
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()


@contextmanager
def pipe_capture(bounds: Rect, raw_mode: str, name: str, *args: str):
    """Request one frame per byte written to a helper's stdin and read W*H*4 bytes back."""
    size = bounds.width * bounds.height * 4
    with helper_process(*args) as proc:
        def grab() -> Image.Image:
            try:
                proc.stdin.write(b"F")
                proc.stdin.flush()
            except (BrokenPipeError, OSError):
                raise RuntimeError(f"The {name} capture helper stopped. Check its error above.") from None
            pixels = proc.stdout.read(size)
            if len(pixels) != size:
                raise RuntimeError(f"The {name} capture helper returned an incomplete frame. Check its error above.")
            return Image.frombytes("RGB", (bounds.width, bounds.height), pixels, "raw", raw_mode)

        yield grab


class MacDesktop:
    def __init__(self):
        self.helper = mac_helper()

    def monitors(self) -> list[Monitor]:
        outputs = []
        for line in run(self.helper, "list").decode().splitlines():
            key, x, y, width, height, primary = map(int, line.split())
            outputs.append(Monitor(str(key), f"macOS display {key}", Rect(x, y, width, height), bool(primary)))
        return outputs

    @contextmanager
    def capture(self, bounds: Rect, monitor: Monitor | None):
        if monitor is None:
            with self._capture_across_displays(bounds) as grab:
                yield grab
            return
        relative = (bounds.x - monitor.bounds.x, bounds.y - monitor.bounds.y, bounds.width, bounds.height)
        with pipe_capture(bounds, "RGBX", "macOS", self.helper, "capture", monitor.key, *map(str, relative)) as grab:
            yield grab

    @contextmanager
    def _capture_across_displays(self, bounds: Rect):
        left, top, right, bottom = bounds.box
        with ExitStack() as stack:
            sources = []
            for monitor in self.monitors():
                x, y, r, b = monitor.bounds.box
                x, y, r, b = max(left, x), max(top, y), min(right, r), min(bottom, b)
                if x < r and y < b:
                    grab = stack.enter_context(self.capture(Rect(x, y, r - x, b - y), monitor))
                    sources.append(((x - left, y - top), grab))
            if not sources:
                raise ValueError("The rectangle does not intersect an active display.")

            def composite() -> Image.Image:
                image = Image.new("RGB", (bounds.width, bounds.height))
                for position, grab in sources:
                    image.paste(grab(), position)
                return image

            yield composite

    @contextmanager
    def virtual(self, size: tuple[int, int], display: str | None):
        if display is not None:
            yield choose_monitor(self.monitors(), display)
            return
        with helper_process(self.helper, "virtual", *map(str, size)) as proc:
            key = proc.stdout.readline().decode().strip()
            if not key:
                raise RuntimeError("Could not create a macOS virtual display. Check the helper output above.")
            for _ in range(40):
                candidates = [output for output in self.monitors() if output.key == key]
                if candidates and (candidates[0].bounds.width, candidates[0].bounds.height) == size:
                    yield candidates[0]
                    return
                time.sleep(0.1)
            raise RuntimeError("The macOS virtual display did not enter the requested extended mode.")


class MSSDesktop:
    def monitors(self) -> list[Monitor]:
        if sys.platform == "win32":
            from .windows import monitors
            return monitors()
        from mss import MSS

        with MSS() as backend:
            return [
                Monitor(str(item.get("output") or index), str(item.get("name") or f"Display {index}"),
                        Rect(item["left"], item["top"], item["width"], item["height"]), bool(item.get("is_primary")))
                for index, item in enumerate(backend.monitors[1:], start=1)
            ]

    backend_name = "GDI"

    @contextmanager
    def capture(self, bounds: Rect, monitor: Monitor | None):
        helper = windows_helper() if sys.platform == "win32" else None
        if helper and monitor is not None and monitor.bounds.contains(bounds):
            relative = (bounds.x - monitor.bounds.x, bounds.y - monitor.bounds.y, bounds.width, bounds.height)
            with ExitStack() as stack:
                try:
                    grab = stack.enter_context(pipe_capture(
                        bounds, "BGRX", "DXGI", helper, "capture", monitor.key, *map(str, relative)))
                    first = [grab()]
                except RuntimeError as exc:
                    stack.close()
                    if sys.stderr is not None:
                        print(f"DXGI capture unavailable, using GDI: {exc}", file=sys.stderr)
                else:
                    self.backend_name = "DXGI"
                    yield lambda: first.pop() if first else grab()
                    return
        self.backend_name = "GDI" if sys.platform == "win32" else "X11"
        from mss import MSS

        with MSS() as backend:
            def grab() -> Image.Image:
                frame = backend.grab(bounds.box)
                return Image.frombytes("RGB", frame.size, frame.bgra, "raw", "BGRX")
            yield grab

    @contextmanager
    def virtual(self, size: tuple[int, int], display: str | None):
        if sys.platform == "win32":
            from .windows import virtual
            with virtual(size, display) as monitor:
                yield monitor
        elif display is not None:
            yield choose_monitor(self.monitors(), display)
        else:
            raise RuntimeError("X11 needs an extended virtual output exposed by its video driver. "
                               "Pass its output name with --display, or use Sway to create an output.")


class SwayDesktop:
    def _outputs(self) -> dict[str, dict]:
        return {item["name"]: item for item in json.loads(run("swaymsg", "-r", "-t", "get_outputs"))}

    def monitors(self) -> list[Monitor]:
        return [
            Monitor(key, f"{key} {item.get('model') or ''}".strip(), Rect(**item["rect"]), item.get("focused", False))
            for key, item in self._outputs().items() if item["active"]
        ]

    @contextmanager
    def capture(self, bounds: Rect, monitor: Monitor | None):
        geometry = f"{bounds.x},{bounds.y} {bounds.width}x{bounds.height}"

        def grab() -> Image.Image:
            ppm = run("grim", "-s", "1", "-c", "-g", geometry, "-t", "ppm", "-")
            with Image.open(BytesIO(ppm)) as image:
                return image.convert("RGB")

        yield grab

    def select(self) -> Rect | None:
        proc = subprocess.run(("slurp",), capture_output=True, text=True)
        if proc.returncode == 1 and not proc.stderr.strip():
            return None
        if proc.returncode:
            raise RuntimeError(f"slurp failed: {proc.stderr.strip()}")
        match = re.fullmatch(r"(-?\d+),(-?\d+) (\d+)x(\d+)", proc.stdout.strip())
        if match is None:
            raise RuntimeError("slurp returned an invalid selection.")
        return Rect(*map(int, match.groups()))

    def _command(self, command: str) -> None:
        response = json.loads(run("swaymsg", "-r", "--", command))
        if not response or not all(item.get("success") for item in response):
            raise RuntimeError(f"Sway rejected {command}: {response}")

    @contextmanager
    def virtual(self, size: tuple[int, int], display: str | None):
        if display is not None:
            yield choose_monitor(self.monitors(), display)
            return
        before = self._outputs()
        self._command("create_output")
        created = self._outputs().keys() - before.keys()
        if len(created) != 1:
            raise RuntimeError("Cannot identify the new Sway output.")
        key, = created
        if not re.fullmatch(r"[A-Za-z0-9_-]+", key):
            raise RuntimeError(f"Unexpected Sway output name: {key!r}")
        try:
            self._command(f"output {key} mode --custom {size[0]}x{size[1]}@60Hz scale 1 transform normal")
            monitor = choose_monitor(self.monitors(), key)
            if (monitor.bounds.width, monitor.bounds.height) != size:
                raise RuntimeError(f"Sway did not set the requested {size[0]}x{size[1]} output mode.")
            yield monitor
        finally:
            self._command(f"output {key} disable")


def desktop():
    if sys.platform == "darwin":
        return MacDesktop()
    if sys.platform == "win32":
        return MSSDesktop()
    if sys.platform.startswith("linux"):
        if os.environ.get("SWAYSOCK"):
            return SwayDesktop()
        if os.environ.get("XDG_SESSION_TYPE") == "wayland" or os.environ.get("WAYLAND_DISPLAY"):
            raise RuntimeError("This Wayland backend supports Sway. Use Sway, or log in to an X11 session.")
        if os.environ.get("DISPLAY"):
            return MSSDesktop()
    raise RuntimeError("No supported graphical desktop session is available.")


def choose_monitor(monitors: list[Monitor], key: str | None) -> Monitor:
    if not monitors:
        raise RuntimeError("No active displays were found.")
    if key is None:
        return next((monitor for monitor in monitors if monitor.primary), monitors[0])
    for monitor in monitors:
        if monitor.key.casefold() == key.casefold():
            return monitor
    raise RuntimeError(f"Display {key!r} is unavailable. Run 'trofeo-stream displays'.")
