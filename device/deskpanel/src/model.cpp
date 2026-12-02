#include "model.h"
#include <ArduinoJson.h>
#include <math.h>
#include <stdio.h>
#include <string.h>

static const int MAX_ITEMS = 20;

// Copies src into dst (size n), always NUL-terminated and never overflowing. A null src gives "".
static void copyStr(char* dst, size_t n, const char* src) {
    if (n == 0) return;
    size_t i = 0;
    if (src) {
        for (; i + 1 < n && src[i]; i++) dst[i] = src[i];
    }
    dst[i] = '\0';
}

// A JSON number, or NAN when the key is missing or null (the panel shows "--" for NAN).
static float numOrNan(JsonVariantConst v) {
    return v.isNull() ? NAN : (float)(v | 0.0f);
}

static void parseWin(JsonObjectConst o, Win& w) {
    w.pct = o["pct"] | -1;
    copyStr(w.reset, sizeof w.reset, o["reset"] | "");
    w.dow = (int8_t)(o["dow"] | -1);
}

bool parseDesk(const char* json, size_t len, DeskData& out) {
    JsonDocument doc;
    if (deserializeJson(doc, json, len)) return false;

    out.hasUsage = out.hasStatus = out.hasPc = out.hasPi = false;
    JsonObjectConst root = doc.as<JsonObjectConst>();

    JsonObjectConst u = root["usage"].as<JsonObjectConst>();
    if (!u.isNull()) {
        out.hasUsage = true;
        parseWin(u["h5"].as<JsonObjectConst>(), out.h5);
        parseWin(u["d7"].as<JsonObjectConst>(), out.d7);
        copyStr(out.pet, sizeof out.pet, u["pet"] | "");
        copyStr(out.usageHm, sizeof out.usageHm, u["hm"] | "");
        out.usageAge = u["age_s"] | 0;
        int st = u["stage"] | -1;
        out.petStage = (int8_t)(st >= 0 && st <= 3 ? st : -1);
        copyStr(out.petMood, sizeof out.petMood, u["mood"] | "");
    }

    JsonObjectConst s = root["status"].as<JsonObjectConst>();
    if (!s.isNull()) {
        out.hasStatus = true;
        out.ok = s["ok"] | false;
        out.up = (uint8_t)(s["up"] | 0);
        out.total = (uint8_t)(s["total"] | 0);
        out.nItems = 0;
        JsonArrayConst items = s["items"].as<JsonArrayConst>();
        for (JsonVariantConst v : items) {
            if (out.nItems >= MAX_ITEMS) break;
            Item& it = out.items[out.nItems++];
            copyStr(it.name, sizeof it.name, v["name"] | "");
            it.ok = v["ok"] | false;
        }
        copyStr(out.statusHm, sizeof out.statusHm, s["hm"] | "");
        out.statusAge = s["age_s"] | 0;
    }

    JsonObjectConst c = root["pc"].as<JsonObjectConst>();
    if (!c.isNull()) {
        out.hasPc = true;
        out.pcAge = c["age_s"] | 0;
        out.pcCpu = numOrNan(c["cpu"]);
        out.pcRam = numOrNan(c["ram"]);
        out.pcRamUsedMb = numOrNan(c["ram_used_mb"]);
        out.pcRamTotalMb = numOrNan(c["ram_total_mb"]);
        out.pcVram = numOrNan(c["vram"]);
        out.pcVramUsedMb = numOrNan(c["vram_used_mb"]);
        out.pcVramTotalMb = numOrNan(c["vram_total_mb"]);
        out.pcTempC = numOrNan(c["temp_c"]);
        out.pcGpu = numOrNan(c["gpu"]);
    }

    JsonObjectConst p = root["pi"].as<JsonObjectConst>();
    if (!p.isNull()) {
        out.hasPi = true;
        out.tempC = p["temp_c"].isNull() ? NAN : (float)(p["temp_c"] | 0.0f);
        out.cpu = p["cpu"] | 0.0f;
        out.ram = p["ram"] | 0.0f;
        out.uptimeS = (uint32_t)(p["uptime_s"] | 0);
    }
    return true;
}

void fmtThousands(long v, char* buf, size_t n) {
    char digits[24];
    unsigned long mag = v < 0 ? 0UL - (unsigned long)v : (unsigned long)v;
    int len = snprintf(digits, sizeof digits, "%lu", mag);

    char out[32];
    size_t o = 0;
    if (v < 0) out[o++] = '-';
    int first = len % 3;
    if (first == 0) first = 3;
    for (int i = 0; i < len; i++) {
        if (i > 0 && i >= first && (i - first) % 3 == 0) out[o++] = ',';
        out[o++] = digits[i];
    }
    out[o] = '\0';
    copyStr(buf, n, out);
}

void fmtUptime(uint32_t s, char* buf, size_t n) {
    char out[24];
    if (s < 3600) {
        snprintf(out, sizeof out, "%um", (unsigned)(s / 60));
    } else if (s < 86400) {
        snprintf(out, sizeof out, "%uh", (unsigned)(s / 3600));
    } else {
        snprintf(out, sizeof out, "%ud %uh", (unsigned)(s / 86400), (unsigned)((s % 86400) / 3600));
    }
    copyStr(buf, n, out);
}
