// DeskPanel: ESP32-2432S028R "Cheap Yellow Display" showing Claude usage, BKK SmartStreet
// status and the PC (Windows) stats from the Pi's GET /desk. Drawing lives in pages.cpp.
#include <Arduino.h>
#include <HTTPClient.h>
#include <HTTPUpdateServer.h>
#include <Preferences.h>
#include <SPI.h>
#include <TFT_eSPI.h>
#include <WebServer.h>
#include <WiFi.h>
#include <WiFiManager.h>
#include <XPT2046_Touchscreen.h>
#include <string.h>
#include "cat.h"
#include "logic.h"
#include "model.h"
#include "pages.h"
#include "remote.h"
#include "sprite_canvas.h"

namespace {

const char* FW_VERSION = "1.1.1";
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

const int BL_CHANNEL = 0;          // LEDC channel for the backlight (TFT_BL = GPIO 21)
const uint32_t BL_FREQ_HZ = 5000;
const int BL_DEFAULT = 80;
const uint32_t REBOOT_DELAY_MS = 500;

// Cat sprite, lower right of the usage page. 100 px wide, 94 tall: rows 122..215 sit below the
// 7d Font 4 number (about y 84..110) and above the footer text at y 218. Tab bar is rows 0..23.
const int CAT_X = 214;
const int CAT_Y = 122;
const int CAT_H = 94;
const uint32_t CAT_FRAME_MS = 100;

TFT_eSPI tft;
TFT_eSprite catSprite(&tft);
bool catOk = false;                // false if the 20 KB sprite could not be allocated
uint32_t lastCatMs = 0;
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
String lastDeskBody;           // raw body of the last successful poll, served as "desk" in /api/state
String lastPollResult = "none";
int brightness = BL_DEFAULT;   // 5..100 percent, saved in NVS
bool rebootPending = false;
uint32_t rebootAtMs = 0;
bool pollStarted = false;
uint32_t lastPollMs = 0;

bool wifiWasDown = false;
uint32_t wifiDownSinceMs = 0;
uint32_t wifiLastReconnectMs = 0;

bool touchWasDown = false;
uint32_t lastTapMs = 0;
bool touchSeen = false;        // a touch has happened since boot
int lastRawX = 0, lastRawY = 0;  // last touch, raw XPT2046 reading
int lastX = 0, lastY = 0;        // the same touch mapped to screen pixels
int lastTab = -1;                // its tab, -1 when outside the tab bar

struct Shown {
    bool valid;
    int page;
    bool pi;
    uint32_t seq;
    uint8_t stale;
};
Shown shown = {false, 0, false, 0, 0};
char shownUrl[32] = "";        // URL drawn on the status page; part of the redraw key

void applyBrightness(int percent) {
    brightness = percent;
    ledcWrite(BL_CHANNEL, percent * 255 / 100);
}

void saveBrightness(int percent) {
    Preferences prefs;
    prefs.begin("desk", false);
    prefs.putInt("bri", percent);
    prefs.end();
}

int loadBrightness() {
    Preferences prefs;
    prefs.begin("desk", true);
    int v = prefs.getInt("bri", BL_DEFAULT);
    prefs.end();
    return clampBrightness(v);
}

uint8_t staleMask(const DeskData& d, uint32_t sincePollS) {
    uint8_t m = 0;
    if (d.hasUsage && isStale(d.usageAge, sincePollS)) m |= 1;
    if (d.hasStatus && isStale(d.statusAge, sincePollS)) m |= 2;
    if (!pcOnline(d, sincePollS)) m |= 4;   // PC offline: the page redraws when it goes offline
    return m;
}

void setLed(bool alarm) {
    digitalWrite(PIN_LED_R, alarm ? LOW : HIGH);
    digitalWrite(PIN_LED_G, HIGH);
    digitalWrite(PIN_LED_B, HIGH);
}

void handleStatus() {
    char touchLine[96];
    if (!touchSeen) snprintf(touchLine, sizeof touchLine, "none yet");
    else snprintf(touchLine, sizeof touchLine, "raw %d,%d -> screen %d,%d tab %d",
                  lastRawX, lastRawY, lastX, lastY, lastTab);
    char buf[512];
    snprintf(buf, sizeof buf,
             "DeskPanel firmware %s\nIP: %s\nLast poll: %s\nPi reachable: %s\n"
             "Uptime: %lus\nFree heap: %u bytes\nLast touch: %s\n",
             FW_VERSION, WiFi.localIP().toString().c_str(), lastPollResult.c_str(),
             piReachable ? "yes" : "no", (unsigned long)(millis() / 1000),
             (unsigned)ESP.getFreeHeap(), touchLine);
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
                lastDeskBody = body;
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

// A tap on the tab bar switches page. Taps anywhere else do nothing. The last touch (raw and
// mapped) is kept for /status so the calibration constants can be checked on the device.
void handleTouch(uint32_t now) {
    bool down = touch.touched();
    if (down && !touchWasDown && (uint32_t)(now - lastTapMs) >= TAP_DEBOUNCE_MS) {
        TS_Point p = touch.getPoint();
        int sx, sy;
        rawToScreen(p.x, p.y, sx, sy);
        int tab = tabFromPoint(sx, sy);
        touchSeen = true;
        lastRawX = p.x; lastRawY = p.y;
        lastX = sx; lastY = sy;
        lastTab = tab;
        if (tab >= 0) pager.setPage(tab, now);
        lastTapMs = now;
    }
    touchWasDown = down;
}

// The URL changes only on a new Wi-Fi address (reconnect), so it is part of the redraw key.
void currentUrl(char* buf, size_t n) {
    snprintf(buf, n, "http://%s/", WiFi.localIP().toString().c_str());
}

void redrawIfChanged(uint32_t now) {
    uint32_t sincePollS = (uint32_t)(now - lastOkMs) / 1000;
    uint8_t stale = staleMask(live, sincePollS);
    char url[sizeof shownUrl];
    currentUrl(url, sizeof url);
    if (shown.valid && shown.page == pager.page && shown.pi == piReachable &&
        shown.seq == dataSeq && shown.stale == stale && strcmp(shownUrl, url) == 0) {
        return;
    }
    drawPage(tft, pager.page, live, sincePollS, piReachable, url);
    shown = {true, pager.page, piReachable, dataSeq, stale};
    lastCatMs = now - CAT_FRAME_MS;   // the cat is drawn in this same loop pass, not up to 100 ms later
    strcpy(shownUrl, url);
}

// Cat animation: only on the usage page, only when the Pi sent a stage. Pushes the sprite
// every CAT_FRAME_MS; the rest of the page is never redrawn for it.
void drawCatFrame(uint32_t now) {
    if (!catOk || pager.page != 0 || !live.hasUsage || live.petStage < 0) return;
    if ((uint32_t)(now - lastCatMs) < CAT_FRAME_MS) return;
    lastCatMs = now;
    SpriteCanvas sc(catSprite);
    drawCat(sc, live.petStage, moodIndex(live.petMood), now % CAT_PERIOD_MS);
    catSprite.pushSprite(CAT_X, CAT_Y);
}

// /api/state body: the scalar fields, then the last good /desk body verbatim (already JSON).
void buildStateJson(String& out, uint32_t now) {
    char head[384];
    snprintf(head, sizeof head,
             "{\"page\":%d,\"brightness\":%d,\"pi_reachable\":%s,\"alarm\":%s,\"fw\":\"%s\","
             "\"ip\":\"%s\",\"uptime_s\":%lu,\"free_heap\":%u,\"since_poll_s\":%lu,\"desk\":",
             pager.page, brightness, piReachable ? "true" : "false",
             alarmOf(live, piReachable) ? "true" : "false", FW_VERSION,
             WiFi.localIP().toString().c_str(), (unsigned long)(now / 1000),
             (unsigned)ESP.getFreeHeap(), (unsigned long)((uint32_t)(now - lastOkMs) / 1000));
    out = head;
    out += lastDeskBody.length() ? lastDeskBody : String("null");
    out += "}";
}

void setupRemote() {
    RemoteHooks rh;
    rh.getStateJson = [](String& out) { buildStateJson(out, millis()); };
    rh.setPage = [](int n) {
        uint32_t now = millis();
        pager.setPage(n, now);
        redrawIfChanged(now);   // redraw at once, not on the next loop pass
    };
    rh.nextPage = []() {
        uint32_t now = millis();
        pager.setPage((pager.page + 1) % 3, now);
        redrawIfChanged(now);
    };
    rh.prevPage = []() {
        uint32_t now = millis();
        pager.setPage((pager.page + 2) % 3, now);
        redrawIfChanged(now);
    };
    rh.setBrightness = [](int v) {
        applyBrightness(v);
        saveBrightness(v);
    };
    rh.reboot = []() {
        rebootAtMs = millis() + REBOOT_DELAY_MS;
        rebootPending = true;
    };
    remoteBegin(server, rh);
}

}  // namespace

void setup() {
    lastDeskBody.reserve(2048);             // reserve once to limit heap fragmentation over uptime
    lastPollResult.reserve(24);
    pinMode(PIN_LED_R, OUTPUT);
    pinMode(PIN_LED_G, OUTPUT);
    pinMode(PIN_LED_B, OUTPUT);
    setLed(false);

    tft.init();                             // TFT_eSPI switches the backlight on here
    ledcSetup(BL_CHANNEL, BL_FREQ_HZ, 8);   // then LEDC takes over GPIO 21 for dimming
    ledcAttachPin(TFT_BL, BL_CHANNEL);
    applyBrightness(loadBrightness());
    tft.setRotation(1);
    tft.fillScreen(TFT_BLACK);

    catSprite.setColorDepth(16);
    catOk = catSprite.createSprite(100, CAT_H) != nullptr;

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
    server.on("/status", HTTP_GET, handleStatus);
    setupRemote();                         // GET /, /api/state, POST /api/page|brightness|reboot
    server.begin();

    // Show the address so the user can open the web remote; the first page follows the splash.
    char url[sizeof shownUrl];
    currentUrl(url, sizeof url);
    drawSplash(tft, FW_VERSION, url);
    delay(5000);
}

void loop() {
    uint32_t now = millis();

    server.handleClient();
    if (rebootPending && (int32_t)(now - rebootAtMs) >= 0) ESP.restart();
    wifiWatchdog(now);

    if (!pollStarted || (uint32_t)(now - lastPollMs) >= POLL_MS) pollDesk(now);

    handleTouch(now);
    bool alarm = alarmOf(live, piReachable);
    pager.tick(now, alarm);
    setLed(alarm);
    redrawIfChanged(now);
    drawCatFrame(now);
}
