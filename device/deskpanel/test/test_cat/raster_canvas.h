#pragma once
// Host-side Canvas for the native tests: exact coverage with 4x4 supersampling onto an RGB888 buffer.
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <vector>
#include "canvas.h"

class RasterCanvas : public Canvas {
public:
    static const int N = 100;
    uint8_t px[N * N * 3];   // RGB888, row-major
    int outside = 0;         // pixels that received coverage outside 0..N-1 (must stay 0)

    RasterCanvas() { clear(0); }
    int width() const override { return N; }
    int height() const override { return N; }

    void clear(uint16_t c) override {
        uint8_t r, g, b;
        unpack(c, r, g, b);
        for (int i = 0; i < N * N; i++) { px[i * 3] = r; px[i * 3 + 1] = g; px[i * 3 + 2] = b; }
    }

    void fillCircle(float x, float y, float r, uint16_t c) override {
        cover(x - r, y - r, x + r, y + r, c, [=](float sx, float sy) {
            return sq(sx - x) + sq(sy - y) <= r * r;
        });
    }

    void fillEllipse(float x, float y, float rx, float ry, uint16_t c) override {
        cover(x - rx, y - ry, x + rx, y + ry, c, [=](float sx, float sy) {
            return sq((sx - x) / rx) + sq((sy - y) / ry) <= 1.0f;
        });
    }

    void fillRoundRect(float x, float y, float w, float h, float r, uint16_t c) override {
        cover(x, y, x + w, y + h, c, [=](float sx, float sy) {
            float qx = clampf(sx, x + r, x + w - r), qy = clampf(sy, y + r, y + h - r);
            return sq(sx - qx) + sq(sy - qy) <= r * r;
        });
    }

    void fillTriangle(float x0, float y0, float x1, float y1, float x2, float y2, uint16_t c) override {
        float minx = fminf(x0, fminf(x1, x2)), maxx = fmaxf(x0, fmaxf(x1, x2));
        float miny = fminf(y0, fminf(y1, y2)), maxy = fmaxf(y0, fmaxf(y1, y2));
        cover(minx, miny, maxx, maxy, c, [=](float sx, float sy) {
            float d1 = edge(sx, sy, x0, y0, x1, y1), d2 = edge(sx, sy, x1, y1, x2, y2);
            float d3 = edge(sx, sy, x2, y2, x0, y0);
            bool neg = d1 < 0 || d2 < 0 || d3 < 0, pos = d1 > 0 || d2 > 0 || d3 > 0;
            return !(neg && pos);
        });
    }

    // Wide line with round caps (a capsule).
    void line(float x0, float y0, float x1, float y1, float w, uint16_t c) override {
        float h = w / 2;
        cover(fminf(x0, x1) - h, fminf(y0, y1) - h, fmaxf(x0, x1) + h, fmaxf(y0, y1) + h, c,
              [=](float sx, float sy) { return distSeg(sx, sy, x0, y0, x1, y1) <= h; });
    }

    // Writes this canvas as a binary PPM (P6).
    bool writePPM(const char* path) const {
        FILE* f = fopen(path, "wb");
        if (!f) return false;
        fprintf(f, "P6\n%d %d\n255\n", N, N);
        bool ok = fwrite(px, 1, sizeof px, f) == sizeof px;
        return fclose(f) == 0 && ok;
    }

    // Stored colour of one pixel, back as RGB565 (for tests).
    uint16_t sample(int x, int y) const {
        const uint8_t* p = &px[(y * N + x) * 3];
        return rgb565(p[0], p[1], p[2]);
    }

private:
    static float sq(float v) { return v * v; }
    static float clampf(float v, float lo, float hi) { return v < lo ? lo : (v > hi ? hi : v); }
    static float edge(float px_, float py_, float ax, float ay, float bx, float by) {
        return (bx - ax) * (py_ - ay) - (by - ay) * (px_ - ax);
    }
    static float distSeg(float px_, float py_, float ax, float ay, float bx, float by) {
        float dx = bx - ax, dy = by - ay;
        float len2 = dx * dx + dy * dy;
        float t = len2 > 0 ? ((px_ - ax) * dx + (py_ - ay) * dy) / len2 : 0;
        t = clampf(t, 0, 1);
        return sqrtf(sq(px_ - (ax + t * dx)) + sq(py_ - (ay + t * dy)));
    }
    static void unpack(uint16_t c, uint8_t& r, uint8_t& g, uint8_t& b) {
        r = (uint8_t)(((c >> 11) & 31) * 255 / 31);
        g = (uint8_t)(((c >> 5) & 63) * 255 / 63);
        b = (uint8_t)((c & 31) * 255 / 31);
    }

    // Coverage over the pixels touching the box, 4x4 samples per pixel, blended onto the buffer.
    template <class Inside>
    void cover(float x0, float y0, float x1, float y1, uint16_t c, Inside inside) {
        uint8_t sr, sg, sb;
        unpack(c, sr, sg, sb);
        int ix0 = (int)floorf(x0) - 1, iy0 = (int)floorf(y0) - 1;
        int ix1 = (int)ceilf(x1) + 1, iy1 = (int)ceilf(y1) + 1;
        for (int iy = iy0; iy <= iy1; iy++) {
            for (int ix = ix0; ix <= ix1; ix++) {
                int n = 0;
                for (int sy = 0; sy < 4; sy++)
                    for (int sx = 0; sx < 4; sx++)
                        if (inside(ix + (sx + 0.5f) / 4, iy + (sy + 0.5f) / 4)) n++;
                if (n == 0) continue;
                if (ix < 0 || iy < 0 || ix >= N || iy >= N) { outside++; continue; }
                float a = n / 16.0f;
                uint8_t* p = &px[(iy * N + ix) * 3];
                p[0] = (uint8_t)(p[0] + (sr - p[0]) * a + 0.5f);
                p[1] = (uint8_t)(p[1] + (sg - p[1]) * a + 0.5f);
                p[2] = (uint8_t)(p[2] + (sb - p[2]) * a + 0.5f);
            }
        }
    }
};

// Writes a grid of equally sized cells (row-major, cols per row) as one PPM, no gaps.
inline bool writeSheetPPM(const char* path, const RasterCanvas* cells, int cols, int rows) {
    const int W = cols * RasterCanvas::N, H = rows * RasterCanvas::N;
    std::vector<uint8_t> out((size_t)W * H * 3, 0);
    for (int r = 0; r < rows; r++)
        for (int c = 0; c < cols; c++) {
            const RasterCanvas& cell = cells[r * cols + c];
            for (int y = 0; y < RasterCanvas::N; y++)
                for (int x = 0; x < RasterCanvas::N; x++) {
                    const uint8_t* s = &cell.px[(y * RasterCanvas::N + x) * 3];
                    size_t di = ((size_t)(r * RasterCanvas::N + y) * W + (c * RasterCanvas::N + x)) * 3;
                    out[di] = s[0];
                    out[di + 1] = s[1];
                    out[di + 2] = s[2];
                }
        }
    FILE* f = fopen(path, "wb");
    if (!f) return false;
    fprintf(f, "P6\n%d %d\n255\n", W, H);
    bool ok = fwrite(out.data(), 1, out.size(), f) == out.size();
    return fclose(f) == 0 && ok;
}
