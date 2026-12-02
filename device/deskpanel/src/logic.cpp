#include "logic.h"
#include <math.h>
#include <stdio.h>
#include <string.h>

static const uint32_t STALE_S = 900;
static const uint32_t AUTO_MS = 30000;

bool isStale(int32_t ageS, uint32_t sincePollS) {
    return (int64_t)ageS + (int64_t)sincePollS > (int64_t)STALE_S;
}

bool alarmOf(const DeskData& d, bool piReachable) {
    return !piReachable || !d.hasStatus || !d.ok;
}

int pctLevel(int pct) {
    if (pct < 70) return 0;
    if (pct < 90) return 1;
    return 2;
}

static bool sameWin(const Win& a, const Win& b) {
    return a.pct == b.pct && a.dow == b.dow && strcmp(a.reset, b.reset) == 0;
}

static bool sameTemp(float a, float b) {
    if (isnan(a) || isnan(b)) return isnan(a) && isnan(b);
    return lroundf(a) == lroundf(b);
}

bool sameShown(const DeskData& a, const DeskData& b) {
    if (a.hasUsage != b.hasUsage || a.hasStatus != b.hasStatus ||
        a.hasGold != b.hasGold || a.hasPi != b.hasPi) return false;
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
    if (a.hasGold) {
        if (a.buy != b.buy || a.sell != b.sell || a.change != b.change) return false;
        if (lroundf(a.spot) != lroundf(b.spot)) return false;
        if (lroundf(a.rate * 100.0f) != lroundf(b.rate * 100.0f)) return false;
        if (strcmp(a.goldHm, b.goldHm) != 0) return false;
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

void Pager::setPage(int p, uint32_t nowMs) {
    if (p < 0 || p > 2) return;
    page = p;
    lastChangeMs = nowMs;
}

void Pager::onTap(uint32_t nowMs) {
    page = (page + 1) % 3;
    lastChangeMs = nowMs;
}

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
    page = alarm ? 1 : (page + 1) % 3;
    lastChangeMs = nowMs;
}
