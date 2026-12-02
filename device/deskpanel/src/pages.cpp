#include "pages.h"
#include <Arduino.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "labels.h"
#include "logic.h"

// Layout is 320x240 landscape (rotation 1). Text uses Font 2 (ASCII only); numbers use Font 4.
namespace {

const int RIGHT_EDGE = 314;        // right edge of the bottom-right update-time corner
const int BAR_W = 170;
const int BAR_H = 12;
const uint16_t GREY = TFT_LIGHTGREY;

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

void drawDots(TFT_eSPI& tft, int page) {
    for (int i = 0; i < 3; i++) {
        int cx = 286 + i * 14;
        if (i == page) tft.fillCircle(cx, 12, 4, TFT_WHITE);
        else tft.drawCircle(cx, 12, 4, TFT_DARKGREY);
    }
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

    drawPctRow(tft, 36, "5h", d.h5, d.hasUsage, stale);
    if (d.hasUsage && d.h5.reset[0]) snprintf(line, sizeof line, "reset %s", d.h5.reset);
    else snprintf(line, sizeof line, "reset --");
    drawText(tft, 40, 62, line, c);

    drawPctRow(tft, 96, "7d", d.d7, d.hasUsage, stale);
    drawText(tft, 40, 122, "reset", c);
    int dx = 40 + tft.textWidth("reset ", 2);
    if (d.hasUsage && d.d7.dow >= 0 && d.d7.dow <= 6 && d.d7.reset[0]) {
        drawLabel(tft, (LabelId)(L_DOW_0 + d.d7.dow), dx, 120, c);
        drawText(tft, dx + LABELS[L_DOW_0 + d.d7.dow].w + 6, 122, d.d7.reset, c);
    } else {
        drawText(tft, dx, 122, "--", c);
    }

    // d.pet already carries the pet name and stage (e.g. "Byte: adult"); draw it as is.
    drawText(tft, 6, 160, (d.hasUsage && d.pet[0]) ? d.pet : "--", c);

    drawFooter(tft, d.hasUsage ? d.usageHm : "", stale);
}

// ---- Page 1: BKK SmartStreet status ---------------------------------------

void pageStatus(TFT_eSPI& tft, const DeskData& d, bool stale, bool piReachable, const char* ip) {
    if (!d.hasStatus) {
        drawNum(tft, 6, 18, "--", "", GREY);
        drawText(tft, 6, 50, "--", GREY);
    } else {
        bool allOk = d.ok;
        uint16_t hc = stale ? GREY : (allOk ? TFT_GREEN : TFT_RED);
        const char* word = allOk ? "ALL OK" : "DOWN";
        int shown = allOk ? d.up : (d.total > d.up ? d.total - d.up : 0);
        char num[8], unit[8];
        snprintf(num, sizeof num, "%d", shown);
        snprintf(unit, sizeof unit, "/%d", (int)d.total);
        drawText(tft, 6, 26, word, hc);
        drawNum(tft, 6 + tft.textWidth(word, 2) + 8, 18, num, unit, hc);

        int n = d.nItems;
        int half = (n + 1) / 2;
        for (int i = 0; i < n; i++) {
            int col = i < half ? 0 : 1;
            int row = col ? i - half : i;
            int x = 6 + col * 160;
            int y = 50 + row * 14;
            uint16_t dot = stale ? GREY : (d.items[i].ok ? TFT_GREEN : TFT_RED);
            tft.fillCircle(x + 4, y + 7, 4, dot);
            drawText(tft, x + 12, y, d.items[i].name, stale ? GREY : TFT_WHITE);
        }
    }

    if (!piReachable) {
        drawText(tft, 6, 196, "Pi offline", TFT_RED);
    } else if (!d.hasPi) {
        drawText(tft, 6, 196, "Pi --", GREY);
    } else {
        char temp[12], up[24], line[64];
        if (isnan(d.tempC)) snprintf(temp, sizeof temp, "--");
        else snprintf(temp, sizeof temp, "%dC", (int)lroundf(d.tempC));
        fmtUptime(d.uptimeS, up, sizeof up);
        snprintf(line, sizeof line, "Pi %s CPU %d%% RAM %d%% up %s", temp,
                 (int)lroundf(d.cpu), (int)lroundf(d.ram), up);
        drawText(tft, 6, 196, line, stale ? GREY : TFT_WHITE);
    }

    // Small muted IP for the web remote: bottom row, between the STALE label and the update time.
    if (ip && ip[0]) drawText(tft, 56, 222, ip, TFT_DARKGREY);

    drawFooter(tft, d.hasStatus ? d.statusHm : "", stale);
}

// ---- Page 2: gold ----------------------------------------------------------

void pageGold(TFT_eSPI& tft, const DeskData& d, bool stale) {
    uint16_t c = stale ? GREY : TFT_WHITE;
    char val[24];

    drawLabel(tft, L_GOLD_TITLE, 6, 4, TFT_YELLOW);
    drawLabel(tft, L_GOLD_BAR, 6, 26, c);
    drawText(tft, 6 + LABELS[L_GOLD_BAR].w + 6, 29, "96.5%", c);

    if (d.hasGold) fmtThousands(d.buy, val, sizeof val);
    else snprintf(val, sizeof val, "--");
    drawLabel(tft, L_BUY, 6, 72, c);
    drawNum(tft, 76, 68, val, "", c);

    if (d.hasGold) fmtThousands(d.sell, val, sizeof val);
    else snprintf(val, sizeof val, "--");
    drawLabel(tft, L_SELL, 6, 102, c);
    drawNum(tft, 76, 98, val, "", c);

    drawLabel(tft, L_TODAY, 6, 134, c);
    if (d.hasGold) {
        bool up = d.change >= 0;
        uint16_t tc = stale ? GREY : (up ? TFT_GREEN : TFT_RED);
        if (up) tft.fillTriangle(40, 144, 50, 144, 45, 136, tc);
        else tft.fillTriangle(40, 136, 50, 136, 45, 144, tc);
        fmtThousands(labs(d.change), val, sizeof val);
        drawText(tft, 56, 138, val, tc);
    } else {
        drawText(tft, 40, 138, "--", GREY);
    }

    char line[48];
    if (d.hasGold) {
        char spot[24];
        fmtThousands(lroundf(d.spot), spot, sizeof spot);
        snprintf(line, sizeof line, "Spot $%s  USD %.2f", spot, d.rate);
    } else {
        snprintf(line, sizeof line, "Spot --  USD --");
    }
    drawText(tft, 6, 170, line, c);

    drawFooter(tft, d.hasGold ? d.goldHm : "", stale);
}

}  // namespace

void drawPage(TFT_eSPI& tft, int page, const DeskData& d, uint32_t sincePollS, bool piReachable,
              const char* ip) {
    tft.fillScreen(TFT_BLACK);
    drawDots(tft, page);
    if (page == 0) {
        drawText(tft, 6, 4, "CLAUDE USAGE", TFT_CYAN);
        pageUsage(tft, d, d.hasUsage && isStale(d.usageAge, sincePollS));
    } else if (page == 1) {
        drawText(tft, 6, 4, "BKK SMARTSTREET", TFT_CYAN);
        pageStatus(tft, d, d.hasStatus && isStale(d.statusAge, sincePollS), piReachable, ip);
    } else {
        pageGold(tft, d, d.hasGold && isStale(d.goldAge, sincePollS));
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
