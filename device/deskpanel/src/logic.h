#pragma once
#include <stdint.h>
#include "model.h"

// Screen geometry, landscape (rotation 1). The tab bar is the top TAB_BAR_H rows.
const int SCREEN_W = 320;
const int SCREEN_H = 240;
const int TAB_BAR_H = 24;
const uint32_t PC_ONLINE_S = 30;                               // PC data older than this is offline

bool isStale(int32_t ageS, uint32_t sincePollS);               // ageS + sincePollS > 900
bool alarmOf(const DeskData& d, bool piReachable);             // !piReachable || !d.hasStatus || !d.ok (PC not included)
bool pcOnline(const DeskData& d, uint32_t sincePollS);         // hasPc && pcAge + sincePollS <= 30
// 0 green <70, 1 yellow <90, 2 red >=90
int pctLevel(int pct);
bool sameShown(const DeskData& a, const DeskData& b);       // same drawn content; *Age fields ignored
int clampBrightness(int v);                                    // clamps to 5..100 (never fully dark from the web)

// Touch: raw XPT2046 reading → screen pixel. Calibration constants live in logic.cpp.
void rawToScreen(int rx, int ry, int& x, int& y);
// Screen point → tab 0 Claude, 1 Status, 2 PC; -1 outside the tab bar.
int tabFromPoint(int x, int y);

struct Pager {                                                 // pages 0 Claude, 1 Status, 2 PC
  int page = 0; uint32_t lastChangeMs = 0; bool lastAlarm = false;
  void setPage(int p, uint32_t nowMs);                         // 0..2 sets page; anything else ignored
  void tick(uint32_t nowMs, bool alarm);                       // alarm rising edge → page 1 once; 30 s idle → next page
};
