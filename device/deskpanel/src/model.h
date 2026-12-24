#pragma once
#include <stddef.h>
#include <stdint.h>

struct Win { int pct; char reset[6]; int8_t dow; };          // pct -1 = none, reset "" = none, dow -1 = none
struct Item { char name[16]; bool ok; };
struct DeskData {
  bool hasUsage; Win h5, d7; char pet[24]; char usageHm[6]; int32_t usageAge;
  int8_t petStage;        // usage.stage 0..3, -1 when absent or null (older Pi output)
  char petMood[12];       // usage.mood, "" when absent or null
  bool hasStatus; bool ok; uint8_t up, total, nItems; Item items[20]; char statusHm[6]; int32_t statusAge;
  bool hasPi; float tempC; float cpu, ram; uint32_t uptimeS;   // tempC NAN when null
  // PC (Windows) stats from /desk "pc". Every number is NAN when null; pcAge is the Pi's age_s.
  bool hasPc; int32_t pcAge;
  float pcCpu, pcRam, pcRamUsedMb, pcRamTotalMb;
  float pcVram, pcVramUsedMb, pcVramTotalMb, pcTempC, pcGpu;
};

bool parseDesk(const char* json, size_t len, DeskData& out);   // false on bad JSON; null sections → has* false; >20 items truncated
void fmtThousands(long v, char* buf, size_t n);                // 58300 → "58,300", -1250 → "-1,250"
void fmtUptime(uint32_t s, char* buf, size_t n);               // 2700 → "45m", 68400 → "19h", 273600 → "3d 4h"
