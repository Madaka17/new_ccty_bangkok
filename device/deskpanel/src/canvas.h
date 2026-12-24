#pragma once
// Abstract drawing surface for the cat. Coordinates live in a 100x100 space, colours are RGB565.
// Circles, lines and pill-shaped rounded rects are anti-aliased against whatever is already drawn.
// Other rounded rects snap to whole pixels, and triangles are filled on whole-pixel vertices
// with 1 px anti-aliased edges (see the device adapter and the host raster canvas).
#include <stdint.h>

struct Canvas {
    virtual int width() const = 0;
    virtual int height() const = 0;
    virtual void clear(uint16_t c) = 0;
    virtual void fillCircle(float x, float y, float r, uint16_t c) = 0;
    virtual void fillRoundRect(float x, float y, float w, float h, float r, uint16_t c) = 0;
    virtual void fillTriangle(float x0, float y0, float x1, float y1, float x2, float y2, uint16_t c) = 0;
    virtual void line(float x0, float y0, float x1, float y1, float w, uint16_t c) = 0;
    virtual ~Canvas() {}
};

constexpr uint16_t rgb565(uint8_t r, uint8_t g, uint8_t b) {
    return (uint16_t)(((r & 0xF8) << 8) | ((g & 0xFC) << 3) | (b >> 3));
}
