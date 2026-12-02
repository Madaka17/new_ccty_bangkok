#pragma once
// Firmware adapter: draws the cat's Canvas primitives into a TFT_eSprite. Smooth primitives
// blend against the sprite's own pixels (the default bg colour), so edges are anti-aliased
// against the black page. fillEllipse is not anti-aliased by TFT_eSPI; the cat uses it only
// for shading.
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
        int ri = (int)lroundf(r);
        if (ri > 0) s_.fillSmoothCircle((int)lroundf(x), (int)lroundf(y), ri, c);
    }

    void fillEllipse(float x, float y, float rx, float ry, uint16_t c) override {
        int rxi = (int)lroundf(rx), ryi = (int)lroundf(ry);
        if (rxi > 0 && ryi > 0) s_.fillEllipse((int)lroundf(x), (int)lroundf(y), rxi, ryi, c);
    }

    void fillRoundRect(float x, float y, float w, float h, float r, uint16_t c) override {
        int wi = (int)lroundf(w), hi = (int)lroundf(h);
        if (wi <= 0 || hi <= 0) return;
        int ri = (int)lroundf(r);
        int maxR = (wi < hi ? wi : hi) / 2;
        if (ri > maxR) ri = maxR;
        s_.fillSmoothRoundRect((int)lroundf(x), (int)lroundf(y), wi, hi, ri, c);
    }

    void fillTriangle(float x0, float y0, float x1, float y1, float x2, float y2, uint16_t c) override {
        s_.fillTriangle((int)lroundf(x0), (int)lroundf(y0), (int)lroundf(x1), (int)lroundf(y1),
                        (int)lroundf(x2), (int)lroundf(y2), c);
    }

    void line(float x0, float y0, float x1, float y1, float w, uint16_t c) override {
        s_.drawWideLine(x0, y0, x1, y1, w, c);
    }

private:
    TFT_eSprite& s_;
};
