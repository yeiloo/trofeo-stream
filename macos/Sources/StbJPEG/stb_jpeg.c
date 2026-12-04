// stb_image_write v1.19 (public domain, https://github.com/nothings/stb), used only for its JPEG writer.
#include <string.h>
#include "stb_jpeg.h"

#define STBI_WRITE_NO_STDIO
#define STB_IMAGE_WRITE_STATIC
#define STB_IMAGE_WRITE_IMPLEMENTATION
#include "stb_image_write.h"

typedef struct {
    uint8_t *out;
    size_t capacity;
    size_t length;
    int overflow;
} sink_t;

static void sink(void *context, void *data, int size) {
    sink_t *s = context;
    if (s->overflow || size < 0 || s->length + (size_t)size > s->capacity) {
        s->overflow = 1;
        return;
    }
    memcpy(s->out + s->length, data, (size_t)size);
    s->length += (size_t)size;
}

long trofeo_jpeg_encode(const uint8_t *rgba, int width, int height, int quality, uint8_t *out, size_t capacity) {
    sink_t s = {out, capacity, 0, 0};
    if (!stbi_write_jpg_to_func(sink, &s, width, height, 4, rgba, quality) || s.overflow) return -1;
    return (long)s.length;
}
