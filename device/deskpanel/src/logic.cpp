#include "logic.h"
#include <math.h>
#include <stdio.h>
#include <string.h>

static const uint32_t STALE_S = 900;
static const uint32_t AUTO_MS = 30000;

// Touch calibration for the ESP32-2432S028R CYD, landscape (rotation 1). Raw XPT2046 values
// are uncalibrated and differ between boards: start from these, then check on the device with
// /status (it prints the last raw point, the mapped point and the tab). X_MIN/X_MAX is the raw
// range of the reading that feeds screen x (after the swap below); likewise Y.
const int TOUCH_X_MIN = 200;
const int TOUCH_X_MAX = 3700;
const int TOUCH_Y_MIN = 240;
const int TOUCH_Y_MAX = 3800;
const bool TOUCH_SWAP_XY = false;
const bool TOUCH_INVERT_X = false;
const bool TOUCH_INVERT_Y = false;

bool isStale(int32_t ageS, uint32_t sincePollS) {
    return (int64_t)ageS + (int64_t)sincePollS > (int64_t)STALE_S;
}

bool alarmOf(const DeskData& d, bool piReachable) {
    return !piReachable || !d.hasStatus || !d.ok;
}

bool pcOnline(const DeskData& d, uint32_t sincePollS) {
    return d.hasPc && (int64_t)d.pcAge + (int64_t)sincePollS <= (int64_t)PC_ONLINE_S;
}

int pctLevel(int pct) {
    if (pct < 70) return 0;
    if (pct < 90) return 1;
    return 2;
}

static bool sameWin(const Win& a, const Win& b) {
    return a.pct == b.pct && a.dow == b.dow && strcmp(a.reset, b.reset) == 0;
}

// Whole numbers as drawn; NAN only matches NAN.
static bool sameTemp(float a, float b) {
    if (isnan(a) || isnan(b)) return isnan(a) && isnan(b);
    return lroundf(a) == lroundf(b);
}

bool sameShown(const DeskData& a, const DeskData& b) {
    if (a.hasUsage != b.hasUsage || a.hasStatus != b.hasStatus ||
        a.hasPc != b.hasPc || a.hasPi != b.hasPi) return false;
    if (a.hasUsage) {
        if (!sameWin(a.h5, b.h5) || !sameWin(a.d7, b.d7)) return false;
        if (strcmp(a.pet, b.pet) != 0 || strcmp(a.usageHm, b.usageHm) != 0) return false;
        if (a.petStage != b.petStage || strcmp(a.petMood, b.petMood) != 0) return false;
    }
    if (a.hasStatus) {
        if (a.ok != b.ok || a.up != b.up || a.total != b.total || a.nItems != b.nItems) return false;
        for (int i = 0; i < a.nItems; i++) {
            if (a.items[i].ok != b.items[i].ok || strcmp(a.items[i].name, b.items[i].name) != 0) return false;
        }
        if (strcmp(a.statusHm, b.statusHm) != 0) return false;
    }
    if (a.hasPc) {
        if (!sameTemp(a.pcCpu, b.pcCpu) || !sameTemp(a.pcRam, b.pcRam)) return false;
        if (!sameTemp(a.pcRamUsedMb, b.pcRamUsedMb) || !sameTemp(a.pcRamTotalMb, b.pcRamTotalMb)) return false;
        if (!sameTemp(a.pcVram, b.pcVram) || !sameTemp(a.pcVramUsedMb, b.pcVramUsedMb)) return false;
        if (!sameTemp(a.pcVramTotalMb, b.pcVramTotalMb) || !sameTemp(a.pcTempC, b.pcTempC)) return false;
        if (!sameTemp(a.pcGpu, b.pcGpu)) return false;
    }
    if (a.hasPi) {
        char ua[24], ub[24];
        fmtUptime(a.uptimeS, ua, sizeof ua);
        fmtUptime(b.uptimeS, ub, sizeof ub);
        if (!sameTemp(a.tempC, b.tempC)) return false;
        if (lroundf(a.cpu) != lroundf(b.cpu) || lroundf(a.ram) != lroundf(b.ram)) return false;
        if (strcmp(ua, ub) != 0) return false;
    }
    return true;
}

int clampBrightness(int v) {
    if (v < 5) return 5;
    if (v > 100) return 100;
    return v;
}

// Linear map of v from [lo, hi] to [0, maxOut], clamped. hi < lo gives the reversed map.
static int scaleClamp(int v, int lo, int hi, int maxOut) {
    if (hi == lo) return 0;
    long t = (long)(v - lo) * maxOut / (hi - lo);
    if (t < 0) return 0;
    if (t > maxOut) return maxOut;
    return (int)t;
}

void rawToScreen(int rx, int ry, int& x, int& y) {
    int a = TOUCH_SWAP_XY ? ry : rx;   // the reading that feeds screen x
    int b = TOUCH_SWAP_XY ? rx : ry;   // the reading that feeds screen y
    x = scaleClamp(a, TOUCH_X_MIN, TOUCH_X_MAX, SCREEN_W - 1);
    y = scaleClamp(b, TOUCH_Y_MIN, TOUCH_Y_MAX, SCREEN_H - 1);
    if (TOUCH_INVERT_X) x = SCREEN_W - 1 - x;
    if (TOUCH_INVERT_Y) y = SCREEN_H - 1 - y;
}

int tabFromPoint(int x, int y) {
    if (x < 0 || x >= SCREEN_W || y < 0 || y >= TAB_BAR_H) return -1;
    return x * 3 / SCREEN_W;           // thirds: 0..106, 107..213, 214..319
}

void Pager::setPage(int p, uint32_t nowMs) {
    if (p < 0 || p > 2) return;
    page = p;
    lastChangeMs = nowMs;
}

// Alarm rising edge jumps to Status once. Otherwise, after 30 s with no page change, advance to
// the next page. A tap or web-remote change (setPage) restarts the 30 s.
void Pager::tick(uint32_t nowMs, bool alarm) {
    bool rising = alarm && !lastAlarm;
    lastAlarm = alarm;
    if (rising) {
        page = 1;
        lastChangeMs = nowMs;
        return;
    }
    // Signed elapsed time: correct across the millis() wrap, and a change stamped a
    // little after nowMs (a web request handled later in the same loop pass) reads
    // as "just changed", not as 49 days idle.
    if ((int32_t)(nowMs - lastChangeMs) < (int32_t)AUTO_MS) return;
    page = (page + 1) % 3;
    lastChangeMs = nowMs;
}
