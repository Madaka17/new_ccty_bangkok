#include <unity.h>
#include "logic.h"
#include "model.h"
#include <string.h>
#include <math.h>

void setUp() {}
void tearDown() {}

void test_stale_after_900() {
    TEST_ASSERT_FALSE(isStale(800, 100));
    TEST_ASSERT_TRUE(isStale(800, 101));
}

void test_alarm_when_unreachable() {
    DeskData d;
    memset(&d, 0, sizeof d);
    d.hasStatus = true;
    d.ok = true;
    TEST_ASSERT_TRUE(alarmOf(d, false));   // unreachable
    TEST_ASSERT_FALSE(alarmOf(d, true));   // reachable, ok
    d.hasStatus = false;
    TEST_ASSERT_TRUE(alarmOf(d, true));    // no status section
    d.hasStatus = true;
    d.ok = false;
    TEST_ASSERT_TRUE(alarmOf(d, true));    // status not ok
}

void test_pager_auto_advance() {
    Pager p;
    p.setPage(2, 0);
    p.tick(29999, false);                  // 29.999 s idle: the page stays
    TEST_ASSERT_EQUAL_INT(2, p.page);
    p.tick(30000, false);                  // 30 s idle: advance 2 -> 0
    TEST_ASSERT_EQUAL_INT(0, p.page);
    p.tick(59999, false);                  // 29.999 s since the advance
    TEST_ASSERT_EQUAL_INT(0, p.page);
    p.tick(60000, false);                  // 30 s since the advance: 0 -> 1
    TEST_ASSERT_EQUAL_INT(1, p.page);
}

// A tap (setPage) restarts the 30 s timer, so the advance comes 30 s after the tap, not earlier.
void test_pager_tap_restarts_timer() {
    Pager p;
    p.setPage(0, 0);
    p.tick(20000, false);
    p.setPage(2, 25000);                   // tap at 25 s
    p.tick(50000, false);                  // 25 s since the tap
    TEST_ASSERT_EQUAL_INT(2, p.page);
    p.tick(55000, false);                  // 30 s since the tap: advance 2 -> 0
    TEST_ASSERT_EQUAL_INT(0, p.page);
}

// Alarm rising edge jumps to Status once and restarts the timer. While the alarm stays on the
// rotation continues normally: there is no hold on Status.
void test_pager_alarm_jumps_once() {
    Pager p;
    p.setPage(2, 0);
    p.tick(100, false);
    p.tick(200, true);                     // rising edge
    TEST_ASSERT_EQUAL_INT(1, p.page);
    p.setPage(2, 300);                     // user taps the PC tab while the alarm is still on
    p.tick(30000, true);                   // only 29.7 s since the tap
    TEST_ASSERT_EQUAL_INT(2, p.page);
    p.tick(30300, true);                   // 30 s since the tap: advance, no hold on Status
    TEST_ASSERT_EQUAL_INT(0, p.page);
    p.tick(30500, false);                  // alarm clears
    p.tick(31000, true);                   // a new rising edge jumps to Status again
    TEST_ASSERT_EQUAL_INT(1, p.page);
}

void test_pct_level_thresholds() {
    TEST_ASSERT_EQUAL_INT(0, pctLevel(0));     // green
    TEST_ASSERT_EQUAL_INT(0, pctLevel(69));
    TEST_ASSERT_EQUAL_INT(1, pctLevel(70));    // yellow
    TEST_ASSERT_EQUAL_INT(1, pctLevel(89));
    TEST_ASSERT_EQUAL_INT(2, pctLevel(90));    // red
    TEST_ASSERT_EQUAL_INT(2, pctLevel(100));
}

static DeskData shownBase() {
    DeskData d;
    memset(&d, 0, sizeof d);
    d.hasUsage = true;
    d.h5.pct = 6; strcpy(d.h5.reset, "21:30"); d.h5.dow = -1;
    d.d7.pct = 20; strcpy(d.d7.reset, "12:00"); d.d7.dow = 0;
    strcpy(d.pet, "baby"); strcpy(d.usageHm, "17:03");
    d.usageAge = 30;
    d.hasStatus = true; d.ok = true; d.up = 2; d.total = 2; d.nItems = 2;
    strcpy(d.items[0].name, "production"); d.items[0].ok = true;
    strcpy(d.items[1].name, "line");       d.items[1].ok = true;
    strcpy(d.statusHm, "17:02"); d.statusAge = 40;
    d.hasPi = true; d.tempC = 50.2f; d.cpu = 28.1f; d.ram = 46.0f; d.uptimeS = 68400;
    d.hasPc = true; d.pcAge = 3;
    d.pcCpu = 12.4f; d.pcRam = 50.6f; d.pcRamUsedMb = 16486; d.pcRamTotalMb = 32768;
    d.pcVram = 43.0f; d.pcVramUsedMb = 4403; d.pcVramTotalMb = 10240;
    d.pcTempC = 52.0f; d.pcGpu = 37.0f;
    return d;
}

void test_same_ignores_ages() {
    DeskData a = shownBase();
    DeskData b = shownBase();
    b.usageAge = 100; b.statusAge = 5; b.pcAge = 9;
    TEST_ASSERT_TRUE(sameShown(a, b));
}

void test_same_detects_changes() {
    DeskData a = shownBase();
    DeskData b = shownBase(); b.h5.pct = 7;
    TEST_ASSERT_FALSE(sameShown(a, b));
    b = shownBase(); b.items[1].ok = false;
    TEST_ASSERT_FALSE(sameShown(a, b));
    b = shownBase(); b.hasPc = false;
    TEST_ASSERT_FALSE(sameShown(a, b));
    b = shownBase(); b.pcGpu = 80.0f;              // a GPU change redraws the PC page
    TEST_ASSERT_FALSE(sameShown(a, b));
    b = shownBase(); b.pcRamUsedMb = 20000;
    TEST_ASSERT_FALSE(sameShown(a, b));
    b = shownBase(); b.petStage = 2;               // a new growth stage redraws the cat
    TEST_ASSERT_FALSE(sameShown(a, b));
    b = shownBase(); strcpy(b.petMood, "sleep");   // so does a new mood
    TEST_ASSERT_FALSE(sameShown(a, b));
}

void test_same_uses_displayed_values_for_pi() {
    DeskData a = shownBase();
    DeskData b = shownBase(); b.uptimeS = 68410;   // still "19h" on screen
    TEST_ASSERT_TRUE(sameShown(a, b));
    b = shownBase(); b.uptimeS = 68400 + 3600;     // "20h"
    TEST_ASSERT_FALSE(sameShown(a, b));
    b = shownBase(); b.tempC = NAN; a.tempC = NAN;  // both missing: same
    TEST_ASSERT_TRUE(sameShown(a, b));
}

void test_pager_set_page() {
    Pager p;
    p.setPage(2, 500);
    TEST_ASSERT_EQUAL_INT(2, p.page);
    TEST_ASSERT_EQUAL_UINT32(500, p.lastChangeMs);
    p.setPage(3, 900);                        // out of range: ignored
    TEST_ASSERT_EQUAL_INT(2, p.page);
    TEST_ASSERT_EQUAL_UINT32(500, p.lastChangeMs);
    p.setPage(-1, 950);                       // out of range: ignored
    TEST_ASSERT_EQUAL_INT(2, p.page);
    TEST_ASSERT_EQUAL_UINT32(500, p.lastChangeMs);
}

void test_clamp_brightness() {
    TEST_ASSERT_EQUAL_INT(5, clampBrightness(-5));
    TEST_ASSERT_EQUAL_INT(5, clampBrightness(0));
    TEST_ASSERT_EQUAL_INT(50, clampBrightness(50));
    TEST_ASSERT_EQUAL_INT(100, clampBrightness(150));
}

// Tab bar: 24 px high, three tabs split at x 107 and 214 (x * 3 / 320).
void test_tab_from_point() {
    TEST_ASSERT_EQUAL_INT(0, tabFromPoint(0, 0));
    TEST_ASSERT_EQUAL_INT(0, tabFromPoint(106, 10));
    TEST_ASSERT_EQUAL_INT(1, tabFromPoint(107, 10));
    TEST_ASSERT_EQUAL_INT(1, tabFromPoint(213, 10));
    TEST_ASSERT_EQUAL_INT(2, tabFromPoint(214, 10));
    TEST_ASSERT_EQUAL_INT(2, tabFromPoint(319, 23));
    TEST_ASSERT_EQUAL_INT(-1, tabFromPoint(100, 24));   // just below the bar
    TEST_ASSERT_EQUAL_INT(-1, tabFromPoint(100, 120));
    TEST_ASSERT_EQUAL_INT(-1, tabFromPoint(-1, 10));    // off the screen
    TEST_ASSERT_EQUAL_INT(-1, tabFromPoint(320, 10));
    TEST_ASSERT_EQUAL_INT(-1, tabFromPoint(100, -1));
}

// Raw XPT2046 corners map to the screen corners with the default calibration.
void test_raw_to_screen_corners() {
    int x, y;
    rawToScreen(200, 240, x, y);   TEST_ASSERT_EQUAL_INT(0, x);   TEST_ASSERT_EQUAL_INT(0, y);
    rawToScreen(3700, 3800, x, y); TEST_ASSERT_EQUAL_INT(319, x); TEST_ASSERT_EQUAL_INT(239, y);
    rawToScreen(0, 0, x, y);       TEST_ASSERT_EQUAL_INT(0, x);   TEST_ASSERT_EQUAL_INT(0, y);
    rawToScreen(4095, 4095, x, y); TEST_ASSERT_EQUAL_INT(319, x); TEST_ASSERT_EQUAL_INT(239, y);
}

void test_pc_online_window() {
    DeskData d = shownBase();
    d.pcAge = 30;
    TEST_ASSERT_TRUE(pcOnline(d, 0));      // 30 s old: still online
    TEST_ASSERT_FALSE(pcOnline(d, 1));     // 31 s counting time since the poll
    d.pcAge = 0;
    TEST_ASSERT_TRUE(pcOnline(d, 30));
    d.hasPc = false;
    TEST_ASSERT_FALSE(pcOnline(d, 0));     // no PC section at all
}

// The PC being off (no push for minutes) is not an alarm: no red LED, no jump to Status.
void test_pc_offline_is_not_alarm() {
    DeskData d = shownBase();
    d.hasPc = true; d.pcAge = 3600;
    TEST_ASSERT_FALSE(pcOnline(d, 0));
    TEST_ASSERT_FALSE(alarmOf(d, true));
}

int main(int, char**) {
    UNITY_BEGIN();
    RUN_TEST(test_pct_level_thresholds);
    RUN_TEST(test_same_ignores_ages);
    RUN_TEST(test_same_detects_changes);
    RUN_TEST(test_same_uses_displayed_values_for_pi);
    RUN_TEST(test_stale_after_900);
    RUN_TEST(test_alarm_when_unreachable);
    RUN_TEST(test_pager_auto_advance);
    RUN_TEST(test_pager_tap_restarts_timer);
    RUN_TEST(test_pager_alarm_jumps_once);
    RUN_TEST(test_pager_set_page);
    RUN_TEST(test_clamp_brightness);
    RUN_TEST(test_tab_from_point);
    RUN_TEST(test_raw_to_screen_corners);
    RUN_TEST(test_pc_online_window);
    RUN_TEST(test_pc_offline_is_not_alarm);
    return UNITY_END();
}
