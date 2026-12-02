#pragma once
// Firmware adapter: draws the cat's Canvas primitives into a TFT_eSprite. The geometry rules
// mirror test/test_cat/raster_canvas.h, so the host preview matches the panel:
//  - circles and lines use TFT_eSPI's float anti-aliased wedge line. Its AA ramp adds 0.5 px to
//    the radius, so we pass radius - 0.5 to keep the nominal size. Radii and half-widths are
//    at least 0.5 px.
//  - pill-shaped rounded rects are a capsule along the long axis (float, anti-aliased).
//  - other rounded rects snap to whole pixels (fillSmoothRoundRect takes integers only).
//  - triangles are fillTriangle on whole-pixel vertices (not anti-aliased) plus 1 px anti-aliased
//    edge strokes, so the visible edges are smooth.
#include <Arduino.h>
#include <TFT_eSPI.h>
#include "canvas.h"

class SpriteCanvas : public Canvas {
public:
    explicit SpriteCanvas(TFT_eSprite& s) : s_(s) {}
    int width() const override { return s_.width(); }
    int height() const override { return s_.height(); }

    void clear(uint16_t c) override { s_.fillSprite(c); }

    void fillCircle(float x, float y, float r, uint16_t c) override {
        float R = fmaxf(r, 0.5f);
        s_.drawSpot(x, y, R - 0.5f, c);
    }

    void fillRoundRect(float x, float y, float w, float h, float r, uint16_t c) override {
        float mn = fminf(w, h);
        if (r >= mn / 2 - 1.0f) {
            if (w >= h) line(x + mn / 2, y + h / 2, x + w - mn / 2, y + h / 2, mn, c);
            else line(x + w / 2, y + mn / 2, x + w / 2, y + h - mn / 2, mn, c);
            return;
        }
        int X0 = (int)roundf(x), Y0 = (int)roundf(y);
        int X1 = (int)roundf(x + w), Y1 = (int)roundf(y + h);
        if (X1 <= X0 || Y1 <= Y0) return;
        int R = (int)roundf(r);
        int maxR = (X1 - X0 < Y1 - Y0 ? X1 - X0 : Y1 - Y0) / 2;
        if (R > maxR) R = maxR;
        s_.fillSmoothRoundRect(X0, Y0, X1 - X0, Y1 - Y0, R, c);
    }

    void fillTriangle(float x0, float y0, float x1, float y1, float x2, float y2, uint16_t c) override {
        float ax = roundf(x0), ay = roundf(y0), bx = roundf(x1), by = roundf(y1), cx = roundf(x2), cy = roundf(y2);
        s_.fillTriangle((int)ax, (int)ay, (int)bx, (int)by, (int)cx, (int)cy, c);
        line(ax, ay, bx, by, 1.0f, c);
        line(bx, by, cx, cy, 1.0f, c);
        line(cx, cy, ax, ay, 1.0f, c);
    }

    void line(float x0, float y0, float x1, float y1, float w, uint16_t c) override {
        float h = fmaxf(w / 2, 0.5f);
        s_.drawWedgeLine(x0, y0, x1, y1, h - 0.5f, h - 0.5f, c);
    }

private:
    TFT_eSprite& s_;
};
