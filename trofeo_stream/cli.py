"""Command-line entry point for local USB streaming."""

from __future__ import annotations

import argparse
from contextlib import nullcontext
import math
import subprocess
import sys
import time

from .desktop import Monitor, SwayDesktop, choose_monitor, desktop, mac_helper, run
from .engine import DEFAULT_ROTATION, ROTATIONS, Session, Settings, resolve_region
from .selector import select_region, zoom_controls
from .device import FLASH_GUIDE_URL, IDLE_TIMEOUT_MAX_MS, REFRESH_RATES, Display, DisplayInfo
from .video import Rect, logical_size, validate_zoom


def _rect(coords: list[int]) -> Rect:
    region = Rect(*coords)
    if region.width < 1 or region.height < 1:
        raise ValueError("Region width and height must be positive.")
    return region


def _stream(device, source, monitor, bounds, args) -> None:
    zoom = getattr(args, "zoom", 1.0)
    settings = Settings(args.rotate, args.fps, args.fit, zoom, getattr(args, "unlimited_zoom", False))
    session = Session(settings, frames=args.frames)
    session.on_disconnect = lambda error: print(f"Display disconnected ({error}). Waiting for it to return…",
                                                flush=True)
    session.on_device = lambda info: print("Display reconnected. Streaming again.", flush=True)
    if args.brightness is not None:
        session.set_brightness(args.brightness)
    print(f"Streaming {bounds.width}x{bounds.height} at ({bounds.x},{bounds.y}) to "
          f"{device.info.width}x{device.info.height} as {'JPEG' if device.info.jpeg else 'RGB565'}. "
          "Press Ctrl+C to stop.", flush=True)
    for line in notices(device.info):
        print(f"Note: {line}", flush=True)
    last_report = [time.monotonic(), 0]

    def report(stats) -> None:
        now = time.monotonic()
        if now - last_report[0] >= 2.0:
            print(f"{stats.frames} frames · {stats.fps:.1f} FPS", flush=True)
            last_report[:] = now, stats.frames

    session.on_frame = report
    controls = (zoom_controls(zoom, args.unlimited_zoom) if getattr(args, "live_zoom", False)
                else nullcontext(lambda: zoom))
    with controls as current_zoom:
        def poll(active: Session) -> bool:
            value = current_zoom()
            if value is None:
                return False
            if value != active.settings.zoom:
                active.update(zoom=value)
            return True

        session.poll = poll
        stats = session.pump(device, source, monitor, bounds)
    print(f"Sent {stats.frames} frames in {stats.elapsed:.2f} s.")


def notices(info: DisplayInfo) -> list[str]:
    text = {"no-jpeg": "this firmware has no hardware JPEG, so frames go out as RGB565 at a lower frame rate. "
                       f"Updating the firmware is recommended: {FLASH_GUIDE_URL}",
            "old-firmware": f"this firmware predates public API v1 (0.15). Updating is recommended: {FLASH_GUIDE_URL}"}
    return [text[key] for key in info.notices()]


def print_info(info: DisplayInfo) -> None:
    speed = {True: "high speed", False: "full speed", None: "unknown speed"}[info.high_speed]
    print(f"{info.firmware} · {info.width}x{info.height} · stride {info.stride} · USB {speed} · "
          f"capabilities 0x{info.capabilities:03X} · boot {'confirmed' if info.confirmed else 'unconfirmed'}")
    print(f"Backlight {info.brightness}%", end="")
    if info.refresh_hz is not None:
        pending = f" ({info.configured_refresh_hz} Hz after restart)" if info.refresh_pending else ""
        print(f" · refresh {info.refresh_hz} Hz{pending} · idle timeout {info.idle_timeout_ms} ms", end="")
    print()
    for line in notices(info):
        print(f"Note: {line}")


def settings(args) -> int:
    with Display() as device:
        if not device.info.configurable and (args.refresh or args.idle_timeout is not None):
            raise RuntimeError("This firmware has no saved settings. Update it first.")
        if args.idle_timeout is not None:
            device.set_idle_timeout(args.idle_timeout)
        if args.brightness is not None:
            device.set_brightness(args.brightness)
        restart = args.refresh is not None and device.set_refresh_rate(args.refresh)
        if restart and args.restart:
            print("Restarting the display to apply the refresh rate…", flush=True)
            device.restart()
            restart = False
        print_info(device.refresh_info())
    if restart:
        print("The new refresh rate applies after the display restarts (add --restart).")
    return 0


def _region(source, args) -> tuple[Monitor | None, Rect | None]:
    monitors = source.monitors()
    if args.rect:
        bounds = _rect(args.rect)
        return resolve_region(source, monitors, bounds, args.display), bounds
    chosen = choose_monitor(monitors, args.display)
    if isinstance(source, SwayDesktop) and args.display is None:
        return chosen, source.select()
    with source.capture(chosen.bounds, chosen) as grab:
        preview = grab()
    return chosen, select_region(preview, chosen.bounds)


def parser() -> argparse.ArgumentParser:
    cli = argparse.ArgumentParser(prog="trofeo-stream", description="Stream a desktop or screen region over USB.")
    commands = cli.add_subparsers(dest="command", required=True)
    commands.add_parser("info", help="Read the attached Trofeo display")
    config = commands.add_parser("settings", help="Show or change the display's saved settings")
    config.add_argument("--refresh", type=int, choices=REFRESH_RATES,
                        help="Panel refresh rate in Hz (48 suits full-screen mirroring); applies after a restart")
    config.add_argument("--idle-timeout", type=int, metavar="MS",
                        help=f"Return to the status page this long after streaming stops (0..{IDLE_TIMEOUT_MAX_MS}, "
                             "0 = never)")
    config.add_argument("--brightness", type=int, choices=range(101), metavar="0..100", help="Backlight")
    config.add_argument("--restart", action="store_true", help="Restart the display when a change needs it")
    commands.add_parser("displays", help="List active desktop outputs and their coordinates")
    commands.add_parser("mac-permission", help="Request macOS screen recording permission")
    commands.add_parser("gui", help="Open the desktop app (needs the 'gui' extra)")
    region = commands.add_parser("region", help="Select or specify a rectangle on the desktop")
    virtual = commands.add_parser("virtual", help="Stream a virtual extended display")
    for mode in (virtual, region):
        mode.add_argument("--display", help="Select an existing display key from 'displays'")
        mode.add_argument("--rotate", type=int, choices=ROTATIONS, default=DEFAULT_ROTATION,
                          help="Trofeo mounting angle in degrees (default: %(default)s, upright landscape "
                               "matching the firmware standby screen)")
        mode.add_argument("--fps", type=float, default=30, help="Maximum send rate (default: 30)")
        mode.add_argument("--fit", choices=("contain", "cover"), default="contain",
                          help="Fit the full image with black bars, or fill the panel with a center crop")
        mode.add_argument("--frames", type=int, help="Stop after this many frames")
        mode.add_argument("--brightness", type=int, choices=range(101), metavar="0..100", help="Set panel brightness")
    region.add_argument("--rect", type=int, nargs=4, metavar=("X", "Y", "W", "H"),
                        help="Use desktop coordinates and skip the graphical selector")
    region.add_argument("--zoom", type=float, default=1, help="Centered scale factor (default: 1)")
    region.add_argument("--unlimited-zoom", action="store_true", help="Accept any finite positive zoom")
    region.add_argument("--live-zoom", action="store_true", help="Show a live zoom and stop control window")
    return cli


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        if args.command == "info":
            with Display() as device:
                print_info(device.info)
            return 0
        if args.command == "settings":
            return settings(args)
        if args.command == "gui":
            from .gui import main as gui_main
            return gui_main()
        if args.command == "mac-permission":
            if sys.platform != "darwin":
                raise RuntimeError("This command is only available on macOS.")
            run(mac_helper(), "permission", timeout=60)
            return 0
        if args.command in {"region", "virtual"}:
            if not math.isfinite(args.fps) or not 0 < args.fps <= 60:
                raise ValueError("FPS must be greater than 0 and at most 60.")
            if args.frames is not None and args.frames < 1:
                raise ValueError("Frame count must be positive.")
        if args.command == "region":
            validate_zoom(args.zoom, args.unlimited_zoom)
            if args.rect:
                _rect(args.rect)
        source = desktop()
        if args.command == "displays":
            for monitor in source.monitors():
                bounds = monitor.bounds
                print(f"{monitor.key}\t{bounds.x},{bounds.y} {bounds.width}x{bounds.height}\t{monitor.label}")
            return 0
        with Display() as device:
            if args.command == "virtual":
                size = logical_size(device.info.width, device.info.height, args.rotate)
                with source.virtual(size, args.display) as monitor:
                    print(f"Extended display {monitor.key} · {monitor.bounds.width}x{monitor.bounds.height}", flush=True)
                    _stream(device, source, monitor, monitor.bounds, args)
            else:
                monitor, bounds = _region(source, args)
                if bounds is not None:
                    _stream(device, source, monitor, bounds, args)
        return 0
    except KeyboardInterrupt:
        print("\nStopped.")
        return 0
    except (RuntimeError, ValueError, OSError, subprocess.TimeoutExpired) as exc:
        print(f"trofeo-stream: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
