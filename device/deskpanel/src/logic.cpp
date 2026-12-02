#include "logic.h"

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
    // Wrap-safe elapsed time: unsigned subtraction is correct across millis() wrap.
    if ((uint32_t)(nowMs - lastChangeMs) < AUTO_MS) return;
    page = alarm ? 1 : (page + 1) % 3;
    lastChangeMs = nowMs;
}
