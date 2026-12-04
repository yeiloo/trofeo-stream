"""Fit and zoom an image, then encode the native portrait scanout (RGB565 or baseline JPEG)."""

from __future__ import annotations

from dataclasses import dataclass
from io import BytesIO
import math
from typing import TYPE_CHECKING

import numpy as np
from PIL import Image

if TYPE_CHECKING:
    from .device import DisplayInfo

ZOOM_MIN = 0.25
ZOOM_MAX = 4.0


@dataclass(frozen=True)
class Rect:
    x: int
    y: int
    width: int
    height: int

    @property
    def box(self) -> tuple[int, int, int, int]:
        return self.x, self.y, self.x + self.width, self.y + self.height

    def contains(self, other: Rect) -> bool:
        x, y, right, bottom = self.box
        ox, oy, oright, obottom = other.box
        return other.width > 0 and other.height > 0 and x <= ox < oright <= right and y <= oy < obottom <= bottom


def logical_size(width: int, height: int, rotation: int) -> tuple[int, int]:
    return (height, width) if rotation in (90, 270) else (width, height)


def validate_zoom(zoom: float, unrestricted: bool) -> None:
    if not math.isfinite(zoom) or zoom <= 0:
        raise ValueError("Zoom must be finite and positive.")
    if not unrestricted and not ZOOM_MIN <= zoom <= ZOOM_MAX:
        raise ValueError(f"Zoom must be {ZOOM_MIN:g}–{ZOOM_MAX:g} unless --unlimited-zoom is set.")


def _axis(source: int, destination: int, fit: float, zoom: float) -> tuple[int, float, float]:
    drawn = min(destination, max(1, round(min(destination, source * fit * zoom))))
    span = min(source, max(1.0, drawn / fit / zoom))
    return drawn, (source - span) / 2, (source + span) / 2


def compose(image: Image.Image, size: tuple[int, int], zoom: float, fit: str) -> Image.Image:
    """Fit, zoom, and center an image on a black canvas of the panel's logical size."""
    width, height = size
    src_w, src_h = image.size
    ratios = (width / src_w, height / src_h)
    scale = min(ratios) if fit == "contain" else max(ratios)
    out_w, left, right = _axis(src_w, width, scale, zoom)
    out_h, top, bottom = _axis(src_h, height, scale, zoom)
    cropped = image.convert("RGB").resize((out_w, out_h), Image.Resampling.BILINEAR, box=(left, top, right, bottom))
    if (out_w, out_h) == size:
        return cropped
    canvas = Image.new("RGB", size)
    canvas.paste(cropped, ((width - out_w) // 2, (height - out_h) // 2))
    return canvas


def encode(logical: Image.Image, display: DisplayInfo, rotation: int) -> bytes:
    """Convert a logical RGB image to the panel's padded portrait RGB565 scanout."""
    if logical.size != logical_size(display.width, display.height, rotation):
        raise ValueError("The logical frame does not match the panel orientation.")
    rgb = np.asarray(logical.convert("RGB"), dtype=np.uint16)
    color = ((rgb[:, :, 0] >> 3) << 11) | ((rgb[:, :, 1] >> 2) << 5) | (rgb[:, :, 2] >> 3)
    native = np.zeros((display.width, display.stride), dtype="<u2")
    native[:, :display.height] = np.rot90(color, k=rotation // 90 - 1)
    return native.tobytes()


MAX_JPEG_BYTES = 512 * 1024
JPEG_MIN_QUALITY = 30
# np.rot90(logical, k) for k = rotation // 90 - 1, as Pillow transposes (k = 1 turns counter-clockwise).
_TRANSPOSE = {0: Image.Transpose.ROTATE_270, 90: None, 180: Image.Transpose.ROTATE_90,
              270: Image.Transpose.ROTATE_180}


def native_image(logical: Image.Image, display: DisplayInfo, rotation: int) -> Image.Image:
    """Rotate a logical RGB image into the portrait scanout, left-aligned on a black stride-wide canvas."""
    if logical.size != logical_size(display.width, display.height, rotation):
        raise ValueError("The logical frame does not match the panel orientation.")
    transpose = _TRANSPOSE[rotation]
    portrait = logical.convert("RGB") if transpose is None else logical.convert("RGB").transpose(transpose)
    canvas = Image.new("RGB", (display.stride, display.width))
    canvas.paste(portrait, (0, 0))
    return canvas


def encode_jpeg(logical: Image.Image, display: DisplayInfo, rotation: int, quality: int = 85) -> bytes:
    """Single-scan baseline 4:2:0 JPEG of the native scanout for FRAME_JPEG, at most 512 KiB.

    Pillow writes baseline, non-progressive JPEG without restart markers by default, which is what
    the firmware decoder accepts. Busy frames that exceed the limit are re-encoded at lower quality."""
    native = native_image(logical, display, rotation)
    while True:
        with BytesIO() as buffer:
            native.save(buffer, "JPEG", quality=quality, subsampling="4:2:0", optimize=False, progressive=False)
            data = buffer.getvalue()
        if len(data) <= MAX_JPEG_BYTES:
            return data
        if quality <= JPEG_MIN_QUALITY:
            raise ValueError(f"The frame does not fit in {MAX_JPEG_BYTES // 1024} KiB even at quality {quality}.")
        quality = max(JPEG_MIN_QUALITY, quality - 15)


def render(image: Image.Image, display: DisplayInfo, rotation: int, zoom: float, fit: str) -> bytes:
    size = logical_size(display.width, display.height, rotation)
    return encode(compose(image, size, zoom, fit), display, rotation)
