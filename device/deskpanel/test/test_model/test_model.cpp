#include <unity.h>
#include "model.h"
#include <math.h>
#include <stdio.h>
#include <string.h>

// The /desk shape produced by device/pistats (Task 2): usage, status, pc, pi. No gold.
static const char* FULL =
    "{\"usage\": {\"h5\": {\"pct\": 7, \"reset\": \"21:30\"}, \"d7\": {\"pct\": 20, \"reset\": \"12:00\", \"dow\": 0},"
    " \"pet\": \"Byte: baby\", \"hm\": \"17:03\", \"age_s\": 30},"
    " \"status\": {\"ok\": true, \"up\": 16, \"total\": 16, \"items\": ["
    "{\"name\": \"production\", \"ok\": true},{\"name\": \"staging\", \"ok\": true},"
    "{\"name\": \"a\", \"ok\": true},{\"name\": \"b\", \"ok\": true},{\"name\": \"c\", \"ok\": true},"
    "{\"name\": \"d\", \"ok\": true},{\"name\": \"e\", \"ok\": true},{\"name\": \"f\", \"ok\": true},"
    "{\"name\": \"g\", \"ok\": true},{\"name\": \"h\", \"ok\": true},{\"name\": \"i\", \"ok\": true},"
    "{\"name\": \"j\", \"ok\": true},{\"name\": \"k\", \"ok\": true},{\"name\": \"l\", \"ok\": true},"
    "{\"name\": \"m\", \"ok\": true},{\"name\": \"n\", \"ok\": false}],"
    " \"hm\": \"17:03\", \"age_s\": 12},"
    " \"pc\": {\"cpu\": 12.5, \"ram\": 50.3, \"ram_used_mb\": 16486, \"ram_total_mb\": 32768,"
    " \"vram\": 43.0, \"vram_used_mb\": 4403, \"vram_total_mb\": 10240, \"temp_c\": 52.0, \"gpu\": 37.5, \"age_s\": 4},"
    " \"pi\": {\"temp_c\": 51.6, \"cpu\": 28.0, \"ram\": 46.1, \"uptime_s\": 68400}}";

void setUp() {}
void tearDown() {}

static DeskData parsed(const char* json, bool& ok) {
    DeskData d;
    memset(&d, 0, sizeof d);
    ok = parseDesk(json, strlen(json), d);
    return d;
}

void test_parse_full() {
    bool ok;
    DeskData d = parsed(FULL, ok);
    TEST_ASSERT_TRUE(ok);

    TEST_ASSERT_TRUE(d.hasUsage);
    TEST_ASSERT_EQUAL_INT(7, d.h5.pct);
    TEST_ASSERT_EQUAL_STRING("21:30", d.h5.reset);
    TEST_ASSERT_EQUAL_INT(20, d.d7.pct);
    TEST_ASSERT_EQUAL_STRING("12:00", d.d7.reset);
    TEST_ASSERT_EQUAL_INT(0, d.d7.dow);
    TEST_ASSERT_EQUAL_STRING("Byte: baby", d.pet);
    TEST_ASSERT_EQUAL_STRING("17:03", d.usageHm);
    TEST_ASSERT_EQUAL_INT(30, d.usageAge);

    TEST_ASSERT_TRUE(d.hasStatus);
    TEST_ASSERT_TRUE(d.ok);
    TEST_ASSERT_EQUAL_UINT8(16, d.up);
    TEST_ASSERT_EQUAL_UINT8(16, d.total);
    TEST_ASSERT_EQUAL_UINT8(16, d.nItems);
    TEST_ASSERT_EQUAL_STRING("production", d.items[0].name);
    TEST_ASSERT_TRUE(d.items[0].ok);
    TEST_ASSERT_EQUAL_STRING("17:03", d.statusHm);
    TEST_ASSERT_EQUAL_INT(12, d.statusAge);

    TEST_ASSERT_TRUE(d.hasPc);
    TEST_ASSERT_FLOAT_WITHIN(0.01, 12.5, d.pcCpu);
    TEST_ASSERT_FLOAT_WITHIN(0.01, 50.3, d.pcRam);
    TEST_ASSERT_FLOAT_WITHIN(0.01, 16486, d.pcRamUsedMb);
    TEST_ASSERT_FLOAT_WITHIN(0.01, 32768, d.pcRamTotalMb);
    TEST_ASSERT_FLOAT_WITHIN(0.01, 43.0, d.pcVram);
    TEST_ASSERT_FLOAT_WITHIN(0.01, 4403, d.pcVramUsedMb);
    TEST_ASSERT_FLOAT_WITHIN(0.01, 10240, d.pcVramTotalMb);
    TEST_ASSERT_FLOAT_WITHIN(0.01, 52.0, d.pcTempC);
    TEST_ASSERT_FLOAT_WITHIN(0.01, 37.5, d.pcGpu);
    TEST_ASSERT_EQUAL_INT32(4, d.pcAge);

    TEST_ASSERT_TRUE(d.hasPi);
    TEST_ASSERT_FLOAT_WITHIN(0.01, 51.6, d.tempC);
    TEST_ASSERT_FLOAT_WITHIN(0.01, 28.0, d.cpu);
    TEST_ASSERT_FLOAT_WITHIN(0.01, 46.1, d.ram);
    TEST_ASSERT_EQUAL_UINT32(68400, d.uptimeS);
}

void test_parse_nulls() {
    bool ok;
    DeskData d = parsed("{\"usage\":null,\"status\":null,\"pc\":null,\"pi\":null}", ok);
    TEST_ASSERT_TRUE(ok);
    TEST_ASSERT_FALSE(d.hasUsage);
    TEST_ASSERT_FALSE(d.hasStatus);
    TEST_ASSERT_FALSE(d.hasPc);
    TEST_ASSERT_FALSE(d.hasPi);
}

void test_parse_pc_absent_is_no_pc() {
    // An older Pi without a pc key at all: the panel shows PC offline, nothing else changes.
    bool ok;
    DeskData d = parsed("{\"usage\": null}", ok);
    TEST_ASSERT_TRUE(ok);
    TEST_ASSERT_FALSE(d.hasPc);
}

// Null GPU fields (no nvidia-smi) and null RAM/VRAM become NAN, not zero.
void test_parse_pc_null_gpu_fields() {
    bool ok;
    DeskData d = parsed(
        "{\"pc\": {\"cpu\": 9.0, \"ram\": 40.0, \"ram_used_mb\": 8000, \"ram_total_mb\": 16000,"
        " \"vram\": null, \"vram_used_mb\": 0, \"vram_total_mb\": 0, \"temp_c\": null, \"gpu\": null, \"age_s\": 1}}", ok);
    TEST_ASSERT_TRUE(ok);
    TEST_ASSERT_TRUE(d.hasPc);
    TEST_ASSERT_FLOAT_WITHIN(0.01, 9.0, d.pcCpu);
    TEST_ASSERT_TRUE(isnan(d.pcVram));
    TEST_ASSERT_TRUE(isnan(d.pcTempC));
    TEST_ASSERT_TRUE(isnan(d.pcGpu));
    TEST_ASSERT_EQUAL_INT32(1, d.pcAge);
}

void test_parse_null_pct_and_temp() {
    bool ok;
    DeskData d = parsed(
        "{\"usage\": {\"h5\": {\"pct\": null, \"reset\": null}, \"d7\": {\"pct\": 3, \"reset\": \"09:00\", \"dow\": null},"
        " \"pet\": \"\", \"hm\": \"10:00\", \"age_s\": 1},"
        " \"pi\": {\"temp_c\": null, \"cpu\": 1.0, \"ram\": 2.0, \"uptime_s\": 5}}", ok);
    TEST_ASSERT_TRUE(ok);
    TEST_ASSERT_EQUAL_INT(-1, d.h5.pct);
    TEST_ASSERT_EQUAL_STRING("", d.h5.reset);
    TEST_ASSERT_EQUAL_INT(3, d.d7.pct);
    TEST_ASSERT_EQUAL_INT(-1, d.d7.dow);
    TEST_ASSERT_EQUAL_STRING("", d.pet);
    TEST_ASSERT_TRUE(d.hasPi);
    TEST_ASSERT_TRUE(isnan(d.tempC));
}

void test_parse_stage_mood() {
    bool ok;
    DeskData d = parsed(
        "{\"usage\": {\"h5\": {\"pct\": 1, \"reset\": \"\"}, \"d7\": {\"pct\": 2, \"reset\": \"\"}, \"pet\": \"Byte: baby\","
        " \"hm\": \"10:00\", \"age_s\": 1, \"stage\": 1, \"mood\": \"sleep\"}}", ok);
    TEST_ASSERT_TRUE(ok);
    TEST_ASSERT_EQUAL_INT8(1, d.petStage);
    TEST_ASSERT_EQUAL_STRING("sleep", d.petMood);

    DeskData n = parsed("{\"usage\": {\"pet\": \"Byte: baby\", \"stage\": null, \"mood\": null}}", ok);
    TEST_ASSERT_TRUE(ok);
    TEST_ASSERT_EQUAL_INT8(-1, n.petStage);
    TEST_ASSERT_EQUAL_STRING("", n.petMood);

    // Older Pi output has neither key: the text line still works and the cat has no stage.
    DeskData o = parsed("{\"usage\": {\"pet\": \"Byte: baby\", \"hm\": \"10:00\", \"age_s\": 1}}", ok);
    TEST_ASSERT_TRUE(ok);
    TEST_ASSERT_EQUAL_INT8(-1, o.petStage);
    TEST_ASSERT_EQUAL_STRING("", o.petMood);
    TEST_ASSERT_EQUAL_STRING("Byte: baby", o.pet);
}

void test_parse_bad_json() {
    bool ok;
    parsed("{", ok);
    TEST_ASSERT_FALSE(ok);
}

void test_parse_truncates_items_to_20() {
    // 25 items in, 20 kept, nItems reports what was stored.
    char buf[2048];
    size_t n = 0;
    n += snprintf(buf + n, sizeof buf - n, "{\"status\": {\"ok\": true, \"up\": 25, \"total\": 25, \"items\": [");
    for (int i = 0; i < 25; i++) n += snprintf(buf + n, sizeof buf - n, "%s{\"name\": \"s%d\", \"ok\": true}", i ? "," : "", i);
    snprintf(buf + n, sizeof buf - n, "], \"hm\": \"1:00\", \"age_s\": 0}}");
    bool ok;
    DeskData d = parsed(buf, ok);
    TEST_ASSERT_TRUE(ok);
    TEST_ASSERT_EQUAL_UINT8(20, d.nItems);
}

void test_fmt_thousands() {
    char b[16];
    fmtThousands(58300, b, sizeof b);  TEST_ASSERT_EQUAL_STRING("58,300", b);
    fmtThousands(-50, b, sizeof b);    TEST_ASSERT_EQUAL_STRING("-50", b);
    fmtThousands(0, b, sizeof b);      TEST_ASSERT_EQUAL_STRING("0", b);
    fmtThousands(-1250, b, sizeof b);  TEST_ASSERT_EQUAL_STRING("-1,250", b);
    fmtThousands(1234567, b, sizeof b); TEST_ASSERT_EQUAL_STRING("1,234,567", b);
}

void test_fmt_uptime() {
    char b[16];
    fmtUptime(2700, b, sizeof b);    TEST_ASSERT_EQUAL_STRING("45m", b);
    fmtUptime(68400, b, sizeof b);   TEST_ASSERT_EQUAL_STRING("19h", b);
    fmtUptime(273600, b, sizeof b);  TEST_ASSERT_EQUAL_STRING("3d 4h", b);
}

void test_fmt_uptime_fits_small_buffer() {
    char b[4];
    fmtUptime(273600, b, sizeof b);  // must truncate, never overflow
    TEST_ASSERT_EQUAL_UINT32(3, strlen(b));
}

int main(int, char**) {
    UNITY_BEGIN();
    RUN_TEST(test_parse_full);
    RUN_TEST(test_parse_nulls);
    RUN_TEST(test_parse_pc_absent_is_no_pc);
    RUN_TEST(test_parse_pc_null_gpu_fields);
    RUN_TEST(test_parse_null_pct_and_temp);
    RUN_TEST(test_parse_stage_mood);
    RUN_TEST(test_parse_bad_json);
    RUN_TEST(test_parse_truncates_items_to_20);
    RUN_TEST(test_fmt_thousands);
    RUN_TEST(test_fmt_uptime);
    RUN_TEST(test_fmt_uptime_fits_small_buffer);
    return UNITY_END();
}
