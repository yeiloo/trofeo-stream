#pragma once
#include <stddef.h>
#include <stdint.h>

/// Encode a tightly packed RGBA image (alpha ignored) as a baseline JPEG: 8-bit YCbCr, one scan,
/// 4:2:0 for quality <= 90, no restart interval. Returns the JPEG size, or -1 when it does not fit in
/// `capacity` bytes or encoding fails.
long trofeo_jpeg_encode(const uint8_t *rgba, int width, int height, int quality, uint8_t *out, size_t capacity);
