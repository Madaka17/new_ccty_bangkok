#include <unity.h>
#include "logic.h"
#include "model.h"
#include <string.h>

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

int main(int, char**) {
    UNITY_BEGIN();
    RUN_TEST(test_pct_level_thresholds);
    RUN_TEST(test_stale_after_900);
    RUN_TEST(test_alarm_when_unreachable);
    RUN_TEST(test_pager_tap_wraps);
    RUN_TEST(test_pager_auto_advance_30s);
    RUN_TEST(test_pager_alarm_jumps_to_status);
    RUN_TEST(test_pager_millis_wrap);
    RUN_TEST(test_pager_millis_wrap_not_yet);
    return UNITY_END();
}
