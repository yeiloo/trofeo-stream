#!/usr/bin/env python3
"""Real-display checks for Trofeo Stream 1.0. Only one process may use the display at a time.

  readback [--raw]      send a test frame through trofeo_stream and compare the scanout buffer
  readback --jpeg FILE  compare the scanout against a JPEG another sender just submitted (Swift app)
  fps [--seconds N]     send changing frames as fast as possible; count real panel flips (PING.val3)
  hold                  a HOLD frame survives 12 s; after a non-HOLD frame the status page returns
  reconnect             make the display re-attach over EP0 mid-stream; the session must resume

Every command prints one JSON line and exits non-zero when the check fails.
"""

from __future__ import annotations

import argparse
from contextlib import contextmanager
from io import BytesIO
import json
from pathlib import Path
import struct
import sys
import threading
import time

import numpy as np
from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from trofeo_stream.device import Display, DisplayInfo  # noqa: E402
from trofeo_stream.engine import Session, Settings  # noqa: E402
from trofeo_stream.video import Rect, encode, encode_jpeg, logical_size  # noqa: E402

SCANOUT_REGISTER = 0xD05001E0
ROTATION = Settings().native_rotation  # user-facing 0°


def pattern(size: tuple[int, int], index: int = 0) -> Image.Image:
    """Asymmetric test card: gradient, four coloured corners, moving bars, text."""
    width, height = size
    x = np.linspace(0, 255, width, dtype=np.float32)
    y = np.linspace(0, 255, height, dtype=np.float32)[:, None]
    rgb = np.stack([np.broadcast_to(x, (height, width)), np.broadcast_to(y, (height, width)),
                    np.full((height, width), (index * 7) % 256, np.float32)], axis=-1).astype(np.uint8)
    image = Image.fromarray(rgb)
    draw = ImageDraw.Draw(image)
    corner = min(width, height) // 5
    for (cx, cy), color in zip(((0, 0), (width - corner, 0), (0, height - corner), (width - corner, height - corner)),
                               ("red", "lime", "blue", "white")):
        draw.rectangle((cx, cy, cx + corner - 1, cy + corner - 1), fill=color)
    bar = (index * 24) % width
    draw.rectangle((bar, 0, bar + 40, height - 1), fill=(255, 128, 0))
    draw.text((corner + 20, corner + 20), f"Trofeo Stream 1.0  frame {index}", fill="black")
    return image


def scanout(device: Display) -> tuple[bytes, int]:
    host = device._dev
    address = struct.unpack("<I", host.read_memory(SCANOUT_REGISTER, 4))[0]
    return host.read_framebuffer(address), address


def compare(actual: bytes, info: DisplayInfo, *, jpeg: bytes | None = None, raw: bytes | None = None) -> dict:
    if raw is not None:
        return {"exact": actual == raw, "differing_bytes": int(np.count_nonzero(
            np.frombuffer(actual, np.uint8) != np.frombuffer(raw, np.uint8)))}
    with Image.open(BytesIO(jpeg)) as image:
        image.draft("YCbCr", image.size)
        reference = np.asarray(image.convert("YCbCr"), dtype=np.int16)[:, :, 0]
    packed = np.frombuffer(actual, np.uint8).reshape(info.width, info.stride // 2, 4)
    luma = packed[:, :, (1, 3)].reshape(info.width, info.stride).astype(np.int16)
    error = np.abs(luma - reference)
    return {"mean_luma_error": round(float(error.mean()), 3), "max_luma_error": int(error.max())}


def readback(args) -> bool:
    with Display() as device:
        info = device.info
        if args.jpeg:
            result = compare(scanout(device)[0], info, jpeg=args.jpeg.read_bytes())
            result["source"] = str(args.jpeg)
            ok = result["mean_luma_error"] <= 2
        else:
            logical = pattern(logical_size(info.width, info.height, 0))
            if args.raw:
                payload = encode(logical, info, ROTATION)
                device._call("send_raw_frame", payload, wait_vsync=True, hold=True)
                time.sleep(0.05)
                result = compare(scanout(device)[0], info, raw=payload)
                ok = result["exact"]
            else:
                jpeg = encode_jpeg(logical, info, ROTATION, device.quality)
                device._call("send_jpeg_frame", jpeg, vsync=True, hold=True)
                time.sleep(0.05)
                result = compare(scanout(device)[0], info, jpeg=jpeg)
                result["jpeg_bytes"] = len(jpeg)
                ok = result["mean_luma_error"] <= 2
        device.send(pattern(logical_size(info.width, info.height, 0)), ROTATION, hold=False)
    print(json.dumps({"check": "readback", "format": "raw" if args.raw else "jpeg", "ok": ok, **result}))
    return ok


def fps(args) -> bool:
    with Display() as device:
        info = device.info
        if args.raw:
            device.info = info = DisplayInfo(*list(info.__dict__.values())[:6])  # drop capabilities: RGB565
        size = logical_size(info.width, info.height, 0)
        frames = [pattern(size, index) for index in range(24)]
        host = device._dev
        before = host.ping().val3
        sent, start = 0, time.perf_counter()
        while time.perf_counter() - start < args.seconds:
            device.send(frames[sent % len(frames)], ROTATION, hold=True)
            sent += 1
        elapsed = time.perf_counter() - start
        time.sleep(0.1)
        flips = (host.ping().val3 - before) & 0xFFFFFFFF
        config = host.get_config()
        device.send(frames[0], ROTATION, hold=False)
    result = {"check": "fps", "format": "raw" if args.raw else "jpeg", "refresh_hz": config.refresh_hz,
              "seconds": round(elapsed, 2), "sent": sent, "send_fps": round(sent / elapsed, 1),
              "panel_flips": None if args.raw else flips,
              "panel_fps": None if args.raw else round(flips / elapsed, 1)}
    ok = sent > 0 and (args.raw or flips >= sent * 0.95)
    print(json.dumps({**result, "ok": ok}))
    return ok


def hold(args) -> bool:
    with Display() as device:
        info = device.info
        timeout = (info.idle_timeout_ms or 5000) / 1000
        logical = pattern(logical_size(info.width, info.height, 0), 3)
        jpeg = encode_jpeg(logical, info, ROTATION, device.quality)
        device._call("send_jpeg_frame", jpeg, vsync=True, hold=True)
        time.sleep(args.still)
        held = compare(scanout(device)[0], info, jpeg=jpeg)
        device._call("send_jpeg_frame", jpeg, vsync=True, hold=False)
        time.sleep(timeout + 2)
        released = compare(scanout(device)[0], info, jpeg=jpeg)
    ok = held["mean_luma_error"] <= 2 and released["mean_luma_error"] > 10
    print(json.dumps({"check": "hold", "ok": ok, "still_seconds": args.still, "idle_timeout_s": timeout,
                      "after_hold": held, "after_release": released}))
    return ok


class SyntheticSource:
    def __init__(self):
        self.index = 0

    @contextmanager
    def capture(self, bounds, monitor):
        def grab():
            self.index += 1
            return pattern((bounds.width, bounds.height), self.index)
        yield grab


def reconnect(args) -> bool:
    from trofeo.open_protocol import request_usb_diag

    events: list[tuple[float, str]] = []
    start = time.monotonic()
    log = lambda name: events.append((round(time.monotonic() - start, 2), name))  # noqa: E731
    session = Session(Settings(fps=30))
    session.on_disconnect = lambda error: log(f"lost: {error}")
    session.on_device = lambda info: log("device")
    frames_at: dict[str, int] = {}
    counter = {"frames": 0}
    session.on_frame = lambda stats: counter.__setitem__("frames", stats.frames)
    with Display() as device:
        worker = threading.Thread(target=session.pump, args=(device, SyntheticSource(), None, Rect(0, 0, 1920, 462)))
        worker.start()
        time.sleep(2)
        frames_at["before"] = counter["frames"]
        host = device._dev
        try:
            request_usb_diag(host._dev, reattach=True)  # the display drops off the bus and comes back
            log("reattach requested")
        except Exception as exc:  # noqa: BLE001
            log(f"reattach request failed: {exc}")
        deadline = time.monotonic() + args.timeout
        while time.monotonic() < deadline and not any(name == "device" for _t, name in events):
            time.sleep(0.2)
        time.sleep(2)
        frames_at["after"] = counter["frames"]
        session.stop()
        worker.join(10)
    resumed = any(name == "device" for _t, name in events) and frames_at["after"] > frames_at["before"] + 20
    print(json.dumps({"check": "reconnect", "ok": resumed, "frames": frames_at, "events": events}))
    return resumed


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    p = commands.add_parser("readback")
    p.add_argument("--raw", action="store_true", help="RGB565 instead of JPEG")
    p.add_argument("--jpeg", type=Path, help="Compare against this JPEG without sending anything")
    p = commands.add_parser("fps")
    p.add_argument("--raw", action="store_true")
    p.add_argument("--seconds", type=float, default=8)
    p = commands.add_parser("hold")
    p.add_argument("--still", type=float, default=12)
    p = commands.add_parser("reconnect")
    p.add_argument("--timeout", type=float, default=20)
    args = parser.parse_args()
    return 0 if {"readback": readback, "fps": fps, "hold": hold, "reconnect": reconnect}[args.command](args) else 1


if __name__ == "__main__":
    raise SystemExit(main())
