#pragma once
// Drawing only: no networking in this module. main.cpp decides what to show and when.
#include <TFT_eSPI.h>
#include <stdint.h>
#include "model.h"

// Full-screen draw of one page (0 Claude usage, 1 BKK SmartStreet status, 2 PC stats), with the tab bar.
// sincePollS: seconds since the last successful poll (drives the STALE state).
// ip: shown small at the bottom of the status page (page 1), e.g. "http://192.168.1.50/".
void drawPage(TFT_eSPI& tft, int page, const DeskData& d, uint32_t sincePollS, bool piReachable,
              const char* ip);

// Boot splash shown once Wi-Fi is up: name, firmware version and the web remote address.
void drawSplash(TFT_eSPI& tft, const char* fw, const char* url);

// Plain two-line message, used for boot and the Wi-Fi setup portal.
void drawNotice(TFT_eSPI& tft, const char* line1, const char* line2);
