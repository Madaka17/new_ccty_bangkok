#pragma once
// Procedural cartoon cat for the usage page. Pure: no Arduino headers, no state.
#include <stdint.h>
#include "canvas.h"

// Every animation repeats exactly every CAT_PERIOD_MS: all sine frequencies (0.25, 0.5, 1, 1.5, 2 Hz)
// and the overlay periods (0.5, 0.9, 2.4, 3.2 s blink) divide it. Callers may pass raw millis().
const uint32_t CAT_PERIOD_MS = 1440000u;

int moodIndex(const char* mood);   // 0..7 in Global Constraints order; unknown, empty or null gives 0 (happy)

struct CatPose {
    float bob;      // px, -6..6, vertical bounce (negative = up)
    float squash;   // -1..1, body squash for breathing and bounce
    float earTilt;  // -1 flat (sulk), 0 normal, +1 perked
    float tail;     // -1..1 tail position
    float sway;     // px horizontal shift (tired)
    float lookX;    // px pupil shift
    float lookY;    // px pupil shift, negative = up
    bool blink;
};

CatPose catPose(int stage, int mood, uint32_t tMs);
void drawCat(Canvas& c, int stage, int mood, uint32_t tMs);   // clears to black, then draws the whole scene
