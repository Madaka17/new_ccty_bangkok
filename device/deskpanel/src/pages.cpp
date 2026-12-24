#include "pages.h"
#include <Arduino.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "labels.h"
#include "logic.h"

// Layout is 320x240 landscape (rotation 1). Text uses Font 2 (ASCII only); numbers use Font 4.
// Rows 0..23 are the tab bar on every page. Page content starts below it.
namespace {

const int RIGHT_EDGE = 314;        // right edge of the bottom-right update-time corner
const int BAR_W = 170;
const int BAR_H = 12;
const uint16_t GREY = TFT_LIGHTGREY;
const char* TAB_NAMES[3] = {"Claude", "Status", "PC"};

uint16_t levelColor(int lvl) {
    if (lvl <= 0) return TFT_GREEN;
    if (lvl == 1) return TFT_YELLOW;
    return TFT_RED;
}

void drawText(TFT_eSPI& tft, int x, int y, const char* s, uint16_t c) {
    tft.setTextColor(c, TFT_BLACK);
    tft.drawString(s, x, y, 2);
}

void drawLabel(TFT_eSPI& tft, LabelId id, int x, int y, uint16_t c) {
    const Label& l = LABELS[id];
    tft.drawBitmap(x, y, l.bits, l.w, l.h, c);
}

// Big number in Font 4 with an optional small Font 2 unit whose baseline lines up with it.
void drawNum(TFT_eSPI& tft, int x, int y, const char* num, const char* unit, uint16_t c) {
    tft.setTextColor(c, TFT_BLACK);
    tft.drawString(num, x, y, 4);
    if (unit && unit[0]) {
        int tw = tft.textWidth(num, 4);
        tft.drawString(unit, x + tw + 2, y + 10, 2);
    }
}

// Tab bar: three equal tabs, Claude | Status | PC. The active tab is filled cyan.
void drawTabs(TFT_eSPI& tft, int page) {
    for (int t = 0; t < 3; t++) {
        // Same split as tabFromPoint (x * 3 / SCREEN_W): tab t starts at ceil(t * SCREEN_W / 3).
        int x0 = (t * SCREEN_W + 2) / 3;
        int w = ((t + 1) * SCREEN_W + 2) / 3 - x0;
        bool on = t == page;
        uint16_t fg = on ? TFT_BLACK : GREY;
        uint16_t bg = on ? TFT_CYAN : TFT_BLACK;
        if (on) tft.fillRect(x0, 0, w, TAB_BAR_H - 1, TFT_CYAN);
        tft.setTextColor(fg, bg);
        int tw = tft.textWidth(TAB_NAMES[t], 2);
        tft.drawString(TAB_NAMES[t], x0 + (w - tw) / 2, 4, 2);
    }
    tft.drawFastHLine(0, TAB_BAR_H - 1, SCREEN_W, TFT_DARKGREY);
}

// Bottom-right: update time. Bottom-left: STALE when the section is old.
void drawFooter(TFT_eSPI& tft, const char* hm, bool stale) {
    if (stale) drawText(tft, 6, 222, "STALE", TFT_YELLOW);
    if (!hm || !hm[0]) hm = "--";
    int tw = tft.textWidth(hm, 2);
    int x0 = RIGHT_EDGE - (LABELS[L_UPDATED].w + 4 + tw);
    drawLabel(tft, L_UPDATED, x0, 218, GREY);
    drawText(tft, x0 + LABELS[L_UPDATED].w + 4, 220, hm, GREY);
}

void drawBar(TFT_eSPI& tft, int x, int y, int pct, bool stale) {
    if (pct < 0) pct = 0;
    if (pct > 100) pct = 100;
    tft.drawRect(x, y, BAR_W, BAR_H, TFT_DARKGREY);
    tft.fillRect(x + 1, y + 1, BAR_W - 2, BAR_H - 2, TFT_BLACK);
    int fillW = pct * (BAR_W - 2) / 100;
    uint16_t c = stale ? GREY : levelColor(pctLevel(pct));
    if (fillW > 0) tft.fillRect(x + 1, y + 1, fillW, BAR_H - 2, c);
}

// ---- Page 0: Claude usage -------------------------------------------------

void drawPctRow(TFT_eSPI& tft, int y, const char* name, const Win& w, bool has, bool stale) {
    uint16_t c = stale ? GREY : TFT_WHITE;
    drawText(tft, 6, y + 4, name, TFT_CYAN);
    if (has && w.pct >= 0) {
        char num[8];
        snprintf(num, sizeof num, "%d", w.pct);
        drawBar(tft, 40, y + 8, w.pct, stale);
        drawNum(tft, 218, y, num, "%", c);
    } else {
        drawNum(tft, 218, y, "--", "", GREY);
    }
}

void pageUsage(TFT_eSPI& tft, const DeskData& d, bool stale) {
    uint16_t c = stale ? GREY : TFT_WHITE;
    char line[40];

    drawPctRow(tft, 30, "5h", d.h5, d.hasUsage, stale);
    if (d.hasUsage && d.h5.reset[0]) snprintf(line, sizeof line, "reset %s", d.h5.reset);
    else snprintf(line, sizeof line, "reset --");
    drawText(tft, 40, 56, line, c);

    drawPctRow(tft, 84, "7d", d.d7, d.hasUsage, stale);
    drawText(tft, 40, 110, "reset", c);
    int dx = 40 + tft.textWidth("reset ", 2);
    if (d.hasUsage && d.d7.dow >= 0 && d.d7.dow <= 6 && d.d7.reset[0]) {
        drawLabel(tft, (LabelId)(L_DOW_0 + d.d7.dow), dx, 108, c);
        drawText(tft, dx + LABELS[L_DOW_0 + d.d7.dow].w + 6, 110, d.d7.reset, c);
    } else {
        drawText(tft, dx, 110, "--", c);
    }

    // d.pet already carries the pet name and stage (e.g. "Byte: adult"); draw it as is.
    drawText(tft, 6, 160, (d.hasUsage && d.pet[0]) ? d.pet : "--", c);

    drawFooter(tft, d.hasUsage ? d.usageHm : "", stale);
}

// ---- Page 1: BKK SmartStreet status ---------------------------------------

void pageStatus(TFT_eSPI& tft, const DeskData& d, bool stale, bool piReachable, const char* ip) {
    if (!d.hasStatus) {
        drawNum(tft, 6, 24, "--", "", GREY);
        drawText(tft, 6, 56, "--", GREY);
    } else {
        bool allOk = d.ok;
        uint16_t hc = stale ? GREY : (allOk ? TFT_GREEN : TFT_RED);
        const char* word = allOk ? "ALL OK" : "DOWN";
        int shown = allOk ? d.up : (d.total > d.up ? d.total - d.up : 0);
        char num[8], unit[8];
        snprintf(num, sizeof num, "%d", shown);
        snprintf(unit, sizeof unit, "/%d", (int)d.total);
        drawText(tft, 6, 32, word, hc);
        drawNum(tft, 6 + tft.textWidth(word, 2) + 8, 24, num, unit, hc);

        int n = d.nItems;
        int half = (n + 1) / 2;
        for (int i = 0; i < n; i++) {
            int col = i < half ? 0 : 1;
            int row = col ? i - half : i;
            int x = 6 + col * 160;
            int y = 56 + row * 14;
            uint16_t dot = stale ? GREY : (d.items[i].ok ? TFT_GREEN : TFT_RED);
            tft.fillCircle(x + 4, y + 7, 4, dot);
            drawText(tft, x + 12, y, d.items[i].name, stale ? GREY : TFT_WHITE);
        }
    }

    if (!piReachable) {
        drawText(tft, 6, 200, "Pi offline", TFT_RED);
    } else if (!d.hasPi) {
        drawText(tft, 6, 200, "Pi --", GREY);
    } else {
        char temp[12], up[24], line[64];
        if (isnan(d.tempC)) snprintf(temp, sizeof temp, "--");
        else snprintf(temp, sizeof temp, "%dC", (int)lroundf(d.tempC));
        fmtUptime(d.uptimeS, up, sizeof up);
        snprintf(line, sizeof line, "Pi %s CPU %d%% RAM %d%% up %s", temp,
                 (int)lroundf(d.cpu), (int)lroundf(d.ram), up);
        drawText(tft, 6, 200, line, stale ? GREY : TFT_WHITE);
    }

    // Small muted IP for the web remote: bottom row, between the STALE label and the update time.
    if (ip && ip[0]) drawText(tft, 56, 222, ip, TFT_DARKGREY);

    drawFooter(tft, d.hasStatus ? d.statusHm : "", stale);
}

// ---- Page 2: PC (Windows) stats -------------------------------------------

// One percentage row: name, bar, number. NAN or offline shows "--" in grey.
void drawPcRow(TFT_eSPI& tft, int y, const char* name, float pct, bool online) {
    bool has = online && !isnan(pct);
    uint16_t c = online ? TFT_WHITE : GREY;
    drawText(tft, 6, y + 4, name, online ? TFT_CYAN : GREY);
    if (has) {
        int p = (int)lroundf(pct);
        char num[8];
        snprintf(num, sizeof num, "%d", p);
        drawBar(tft, 40, y + 8, p, false);
        drawNum(tft, 218, y, num, "%", c);
    } else {
        drawBar(tft, 40, y + 8, 0, true);
        drawNum(tft, 218, y, "--", "", GREY);
    }
}

// "used/total GB" under a RAM or VRAM bar. Values are MB from the PC.
void drawGbLine(TFT_eSPI& tft, int y, float usedMb, float totalMb, bool online) {
    if (!online || isnan(usedMb) || isnan(totalMb)) {
        drawText(tft, 40, y, "--", GREY);
        return;
    }
    char line[24];
    snprintf(line, sizeof line, "%.1f/%.1f GB", usedMb / 1024.0f, totalMb / 1024.0f);
    drawText(tft, 40, y, line, TFT_WHITE);
}

void pagePc(TFT_eSPI& tft, const DeskData& d, uint32_t sincePollS) {
    bool online = pcOnline(d, sincePollS);

    drawPcRow(tft, 32, "CPU", d.pcCpu, online);

    drawPcRow(tft, 70, "RAM", d.pcRam, online);
    drawGbLine(tft, 98, d.pcRamUsedMb, d.pcRamTotalMb, online);

    drawPcRow(tft, 122, "GPU", d.pcGpu, online);
    if (online && !isnan(d.pcTempC)) {
        char t[16];
        snprintf(t, sizeof t, "GPU temp %dC", (int)lroundf(d.pcTempC));
        drawText(tft, 40, 148, t, TFT_WHITE);
    } else {
        drawText(tft, 40, 148, online ? "GPU temp --" : "PC offline", GREY);
    }

    drawPcRow(tft, 160, "VRAM", d.pcVram, online);
    drawGbLine(tft, 188, d.pcVramUsedMb, d.pcVramTotalMb, online);
}

}  // namespace

void drawPage(TFT_eSPI& tft, int page, const DeskData& d, uint32_t sincePollS, bool piReachable,
              const char* ip) {
    tft.fillScreen(TFT_BLACK);
    drawTabs(tft, page);
    if (page == 0) {
        pageUsage(tft, d, d.hasUsage && isStale(d.usageAge, sincePollS));
    } else if (page == 1) {
        pageStatus(tft, d, d.hasStatus && isStale(d.statusAge, sincePollS), piReachable, ip);
    } else {
        pagePc(tft, d, sincePollS);
    }
}

void drawSplash(TFT_eSPI& tft, const char* fw, const char* url) {
    char ver[32];
    snprintf(ver, sizeof ver, "firmware %s", fw);
    tft.fillScreen(TFT_BLACK);
    tft.setTextColor(TFT_CYAN, TFT_BLACK);
    tft.drawCentreString("DeskPanel", 160, 60, 4);
    tft.setTextColor(TFT_LIGHTGREY, TFT_BLACK);
    tft.drawCentreString(ver, 160, 110, 2);
    tft.setTextColor(TFT_WHITE, TFT_BLACK);
    tft.drawCentreString(url, 160, 150, 4);
}

void drawNotice(TFT_eSPI& tft, const char* line1, const char* line2) {
    tft.fillScreen(TFT_BLACK);
    tft.setTextColor(TFT_WHITE, TFT_BLACK);
    tft.drawCentreString(line1, 160, 100, 2);
    if (line2 && line2[0]) tft.drawCentreString(line2, 160, 124, 2);
}
