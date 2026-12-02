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

void test_pager_tap_wraps() {
    Pager p;
    p.onTap(1000);  TEST_ASSERT_EQUAL_INT(1, p.page);
    p.onTap(2000);  TEST_ASSERT_EQUAL_INT(2, p.page);
    p.onTap(3000);  TEST_ASSERT_EQUAL_INT(0, p.page);
}

void test_pager_auto_advance_30s() {
    Pager p;
    p.tick(29999, false);  TEST_ASSERT_EQUAL_INT(0, p.page);
    p.tick(30000, false);  TEST_ASSERT_EQUAL_INT(1, p.page);
}

void test_pager_alarm_jumps_to_status() {
    Pager p;
    p.onTap(0);  p.onTap(0);                  // now on page 2
    TEST_ASSERT_EQUAL_INT(2, p.page);
    p.tick(100, false);
    p.tick(200, true);                        // rising edge
    TEST_ASSERT_EQUAL_INT(1, p.page);
    p.onTap(300);                             // tap while alarm still on
    TEST_ASSERT_EQUAL_INT(2, p.page);
    p.tick(300 + 30000, true);                // 30 s idle, alarm still on
    TEST_ASSERT_EQUAL_INT(1, p.page);
}

void test_pager_millis_wrap() {
    // lastChangeMs sits just before the uint32 wrap. 0xFFFFF000 -> 0x00007000 is
    // 0x1000 + 0x7000 = 0x8000 = 32768 ms, which is >= 30000, so the page advances.
    Pager p;
    p.lastChangeMs = 0xFFFFF000u;
    p.tick(0x00007000u, false);
    TEST_ASSERT_EQUAL_INT(1, p.page);
}

void test_pager_millis_wrap_not_yet() {
    // 0xFFFFF000 -> 0x00006000 is 0x1000 + 0x6000 = 0x7000 = 28672 ms, under 30000: no advance.
    Pager p;
    p.lastChangeMs = 0xFFFFF000u;
    p.tick(0x00006000u, false);
    TEST_ASSERT_EQUAL_INT(0, p.page);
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
    d.hasGold = true; d.buy = 58300; d.sell = 58500; d.change = -50;
    d.spot = 3624.4f; d.rate = 34.09f; strcpy(d.goldHm, "16:51"); d.goldAge = 50;
    d.hasPi = true; d.tempC = 50.2f; d.cpu = 28.1f; d.ram = 46.0f; d.uptimeS = 68400;
    return d;
}

void test_same_ignores_ages() {
    DeskData a = shownBase();
    DeskData b = shownBase();
    b.usageAge = 100; b.statusAge = 5; b.goldAge = 9;
    TEST_ASSERT_TRUE(sameShown(a, b));
}

void test_same_detects_changes() {
    DeskData a = shownBase();
    DeskData b = shownBase(); b.h5.pct = 7;
    TEST_ASSERT_FALSE(sameShown(a, b));
    b = shownBase(); b.items[1].ok = false;
    TEST_ASSERT_FALSE(sameShown(a, b));
    b = shownBase(); b.buy = 58301;
    TEST_ASSERT_FALSE(sameShown(a, b));
    b = shownBase(); strcpy(b.goldHm, "16:52");
    TEST_ASSERT_FALSE(sameShown(a, b));
    b = shownBase(); b.hasGold = false;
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

// loop() reads millis() once, then a web request sets the page with a later
// millis(). tick() with the earlier time must not count that as 30 s idle.
void test_pager_change_stamped_after_tick_time() {
    Pager p;
    p.setPage(0, 10005);
    p.tick(10000, false);
    TEST_ASSERT_EQUAL_INT(0, p.page);
    p.tick(40004, false);                     // 29 999 ms after the change
    TEST_ASSERT_EQUAL_INT(0, p.page);
    p.tick(40005, false);                     // 30 000 ms after the change
    TEST_ASSERT_EQUAL_INT(1, p.page);
}

void test_clamp_brightness() {
    TEST_ASSERT_EQUAL_INT(5, clampBrightness(-5));
    TEST_ASSERT_EQUAL_INT(5, clampBrightness(0));
    TEST_ASSERT_EQUAL_INT(50, clampBrightness(50));
    TEST_ASSERT_EQUAL_INT(100, clampBrightness(150));
}

int main(int, char**) {
    UNITY_BEGIN();
    RUN_TEST(test_pct_level_thresholds);
    RUN_TEST(test_same_ignores_ages);
    RUN_TEST(test_same_detects_changes);
    RUN_TEST(test_same_uses_displayed_values_for_pi);
    RUN_TEST(test_stale_after_900);
    RUN_TEST(test_alarm_when_unreachable);
    RUN_TEST(test_pager_tap_wraps);
    RUN_TEST(test_pager_auto_advance_30s);
    RUN_TEST(test_pager_alarm_jumps_to_status);
    RUN_TEST(test_pager_millis_wrap);
    RUN_TEST(test_pager_millis_wrap_not_yet);
    RUN_TEST(test_pager_set_page);
    RUN_TEST(test_pager_change_stamped_after_tick_time);
    RUN_TEST(test_clamp_brightness);
    return UNITY_END();
}
