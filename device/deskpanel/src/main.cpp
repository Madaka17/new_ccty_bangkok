// DeskPanel: ESP32-2432S028R "Cheap Yellow Display" showing Claude usage, BKK SmartStreet
// status and the gold price from the Pi's GET /desk. Drawing lives in pages.cpp.
#include <Arduino.h>
#include <HTTPClient.h>
#include <HTTPUpdateServer.h>
#include <SPI.h>
#include <TFT_eSPI.h>
#include <WebServer.h>
#include <WiFi.h>
#include <WiFiManager.h>
#include <XPT2046_Touchscreen.h>
#include "logic.h"
#include "model.h"
#include "pages.h"

namespace {

const char* FW_VERSION = "1.0.0";
const char* DESK_URL = "http://192.168.1.109:9101/desk";
const uint32_t POLL_MS = 10000;
const uint32_t HTTP_TIMEOUT_MS = 3000;
const int FAILS_TO_OFFLINE = 3;
const uint32_t PORTAL_TIMEOUT_S = 180;
const uint32_t WIFI_RECONNECT_MS = 60000;
const uint32_t WIFI_RESTART_MS = 300000;
const uint32_t TAP_DEBOUNCE_MS = 300;

const int PIN_LED_R = 4;
const int PIN_LED_G = 16;
const int PIN_LED_B = 17;

const int TOUCH_CLK = 25;
const int TOUCH_MISO = 39;
const int TOUCH_MOSI = 32;
const int TOUCH_CS = 33;
const int TOUCH_IRQ = 36;

TFT_eSPI tft;
XPT2046_Touchscreen touch(TOUCH_CS, TOUCH_IRQ);
WebServer server(80);
HTTPUpdateServer httpUpdater;
Pager pager;

DeskData live;       // last good poll; only replaced when a poll parses
DeskData incoming;   // parse target for each poll
bool piReachable = false;
int consecutiveFails = 0;
uint32_t dataSeq = 0;          // bumps on every successful poll
uint32_t lastOkMs = 0;         // millis() of the last successful poll
String lastPollResult = "none";
bool pollStarted = false;
uint32_t lastPollMs = 0;

bool wifiWasDown = false;
uint32_t wifiDownSinceMs = 0;
uint32_t wifiLastReconnectMs = 0;

bool touchWasDown = false;
uint32_t lastTapMs = 0;

struct Shown {
    bool valid;
    int page;
    bool pi;
    uint32_t seq;
    uint8_t stale;
};
Shown shown = {false, 0, false, 0, 0};

uint8_t staleMask(const DeskData& d, uint32_t sincePollS) {
    uint8_t m = 0;
    if (d.hasUsage && isStale(d.usageAge, sincePollS)) m |= 1;
    if (d.hasStatus && isStale(d.statusAge, sincePollS)) m |= 2;
    if (d.hasGold && isStale(d.goldAge, sincePollS)) m |= 4;
    return m;
}

void setLed(bool alarm) {
    digitalWrite(PIN_LED_R, alarm ? LOW : HIGH);
    digitalWrite(PIN_LED_G, HIGH);
    digitalWrite(PIN_LED_B, HIGH);
}

void handleRoot() {
    char buf[384];
    snprintf(buf, sizeof buf,
             "DeskPanel firmware %s\nIP: %s\nLast poll: %s\nPi reachable: %s\n"
             "Uptime: %lus\nFree heap: %u bytes\n",
             FW_VERSION, WiFi.localIP().toString().c_str(), lastPollResult.c_str(),
             piReachable ? "yes" : "no", (unsigned long)(millis() / 1000),
             (unsigned)ESP.getFreeHeap());
    server.send(200, "text/plain", buf);
}

void wifiWatchdog(uint32_t now) {
    if (WiFi.status() == WL_CONNECTED) {
        wifiWasDown = false;
        return;
    }
    if (!wifiWasDown) {
        wifiWasDown = true;
        wifiDownSinceMs = now;
        wifiLastReconnectMs = now;
        return;
    }
    uint32_t down = now - wifiDownSinceMs;  // unsigned: correct across millis() wrap
    if (down >= WIFI_RESTART_MS) ESP.restart();
    if ((uint32_t)(now - wifiLastReconnectMs) >= WIFI_RECONNECT_MS) {
        WiFi.reconnect();
        wifiLastReconnectMs = now;
    }
}

void pollDesk(uint32_t now) {
    pollStarted = true;
    lastPollMs = now;

    HTTPClient http;
    http.setConnectTimeout(HTTP_TIMEOUT_MS);
    http.setTimeout(HTTP_TIMEOUT_MS);
    bool ok = false;
    if (http.begin(DESK_URL)) {
        int code = http.GET();
        if (code == 200) {
            String body = http.getString();
            if (parseDesk(body.c_str(), body.length(), incoming)) {
                // Bump the redraw key only when what is drawn changes; *Age fields are ignored.
                if (!sameShown(live, incoming)) dataSeq++;
                live = incoming;   // whole copy only after a clean parse
                ok = true;
                lastPollResult = "ok";
            } else {
                lastPollResult = "bad JSON";
            }
        } else {
            lastPollResult = "HTTP " + String(code);
        }
        http.end();
    } else {
        lastPollResult = "connect failed";
    }

    if (ok) {
        piReachable = true;
        consecutiveFails = 0;
        lastOkMs = now;
    } else {
        consecutiveFails++;
        if (consecutiveFails >= FAILS_TO_OFFLINE) piReachable = false;
    }
}

void handleTouch(uint32_t now) {
    bool down = touch.touched();
    if (down && !touchWasDown && (uint32_t)(now - lastTapMs) >= TAP_DEBOUNCE_MS) {
        pager.onTap(now);
        lastTapMs = now;
    }
    touchWasDown = down;
}

void redrawIfChanged(uint32_t now) {
    uint32_t sincePollS = (uint32_t)(now - lastOkMs) / 1000;
    uint8_t stale = staleMask(live, sincePollS);
    if (shown.valid && shown.page == pager.page && shown.pi == piReachable &&
        shown.seq == dataSeq && shown.stale == stale) {
        return;
    }
    drawPage(tft, pager.page, live, sincePollS, piReachable);
    shown = {true, pager.page, piReachable, dataSeq, stale};
}

}  // namespace

void setup() {
    pinMode(PIN_LED_R, OUTPUT);
    pinMode(PIN_LED_G, OUTPUT);
    pinMode(PIN_LED_B, OUTPUT);
    setLed(false);

    tft.init();
    tft.setRotation(1);
    tft.fillScreen(TFT_BLACK);

    // SPIClass::begin() returns early once the bus is up, so the touch pin map must come first.
    // touch.begin() then calls SPI.begin() with default pins, which is a no-op here.
    SPI.begin(TOUCH_CLK, TOUCH_MISO, TOUCH_MOSI, TOUCH_CS);
    touch.begin();

    drawNotice(tft, "Connecting to Wi-Fi", "");

    WiFiManager wm;
    wm.setConfigPortalTimeout(PORTAL_TIMEOUT_S);
    wm.setAPCallback([](WiFiManager*) {
        drawNotice(tft, "Wi-Fi setup: join DeskPanel", "then open 192.168.4.1");
    });
    if (!wm.autoConnect("DeskPanel")) {
        drawNotice(tft, "Wi-Fi setup timed out", "restarting");
        delay(2000);
        ESP.restart();
    }

    httpUpdater.setup(&server);            // POST /update: multipart OTA for scripts/flash.py
    server.on("/", HTTP_GET, handleRoot);
    server.begin();
}

void loop() {
    uint32_t now = millis();

    server.handleClient();
    wifiWatchdog(now);

    if (!pollStarted || (uint32_t)(now - lastPollMs) >= POLL_MS) pollDesk(now);

    handleTouch(now);
    bool alarm = alarmOf(live, piReachable);
    pager.tick(now, alarm);
    setLed(alarm);
    redrawIfChanged(now);
}
