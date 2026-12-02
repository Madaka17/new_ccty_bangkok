#pragma once
#include <stdint.h>
#include "model.h"

bool isStale(int32_t ageS, uint32_t sincePollS);               // ageS + sincePollS > 900
bool alarmOf(const DeskData& d, bool piReachable);             // !piReachable || !d.hasStatus || !d.ok
int pctLevel(int pct);
bool sameShown(const DeskData& a, const DeskData& b);       // same drawn content; *Age fields ignored                                         // 0 green <70, 1 yellow <90, 2 red >=90

struct Pager {                                                 // pages 0 usage, 1 status, 2 gold
  int page = 0; uint32_t lastChangeMs = 0; bool lastAlarm = false;
  void onTap(uint32_t nowMs);                                  // next page, wraps 2 → 0
  void tick(uint32_t nowMs, bool alarm);                       // alarm rising edge → page 1;
                                                               // idle ≥ 30000 ms → next page, or page 1 while alarm
};
