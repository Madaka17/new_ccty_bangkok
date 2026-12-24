#include <unity.h>
#include <math.h>
#include <stdio.h>
#include <string.h>
#include "cat.h"
#include "raster_canvas.h"

void setUp() {}
void tearDown() {}

static const char* MOODS[8] = {"happy", "hungry", "sulk", "sleep", "tired", "eat_commit", "eat_prompt", "evolve"};

void test_mood_index() {
    for (int i = 0; i < 8; i++) TEST_ASSERT_EQUAL_INT(i, moodIndex(MOODS[i]));
    TEST_ASSERT_EQUAL_INT(0, moodIndex("dance"));
    TEST_ASSERT_EQUAL_INT(0, moodIndex(""));
    TEST_ASSERT_EQUAL_INT(0, moodIndex(nullptr));
}

void test_pose_is_periodic_and_bounded() {
    for (int m = 0; m < 8; m++) {
        for (uint32_t t = 0; t <= 10000; t += 97) {
            CatPose p = catPose(1, m, t);
            TEST_ASSERT_TRUE(fabsf(p.bob) <= 6.0f);
            TEST_ASSERT_FLOAT_WITHIN(0.001f, p.bob, catPose(1, m, t + 4000).bob);
        }
    }
}

void test_draw_stays_inside() {
    const uint32_t times[3] = {0, 250, 500};
    for (int s = 0; s <= 3; s++)
        for (int m = 0; m < 8; m++)
            for (int k = 0; k < 3; k++) {
                RasterCanvas rc;
                drawCat(rc, s, m, times[k]);
                char msg[80];
                snprintf(msg, sizeof msg, "stage %d mood %d t %u wrote outside 0..99", s, m, (unsigned)times[k]);
                TEST_ASSERT_EQUAL_INT_MESSAGE(0, rc.outside, msg);
            }
}

void test_draw_changes_with_mood() {
    RasterCanvas a, b;
    drawCat(a, 1, 0, 0);   // happy
    drawCat(b, 1, 3, 0);   // sleep
    int diff = 0;
    for (int y = 0; y < 100; y++)
        for (int x = 0; x < 100; x++)
            if (a.sample(x, y) != b.sample(x, y)) diff++;
    TEST_ASSERT_GREATER_THAN(500, diff);   // more than 5% of 10000 pixels
}

void test_draw_clamps_stage() {
    RasterCanvas a, b, c, d;
    drawCat(a, 9, 0, 0);
    drawCat(b, 3, 0, 0);
    drawCat(c, -4, 0, 0);
    drawCat(d, 0, 0, 0);
    TEST_ASSERT_EQUAL_MEMORY(b.px, a.px, sizeof a.px);
    TEST_ASSERT_EQUAL_MEMORY(d.px, c.px, sizeof c.px);
}

// Every mood must look alive: over 4 s, at least 3% of the 100x100 pixels change against t = 0.
// Printed per mood so the report can show the measured motion.
void test_every_mood_visibly_moves() {
    const int THRESH = 300;   // 3% of 10000 pixels
    int best[4][8];
    for (int s = 0; s <= 3; s++)
        for (int m = 0; m < 8; m++) {
            RasterCanvas base;
            drawCat(base, s, m, 0);
            int b = 0;
            for (uint32_t t = 100; t <= 4000; t += 100) {
                RasterCanvas f;
                drawCat(f, s, m, t);
                int diff = 0;
                for (int i = 0; i < RasterCanvas::N * RasterCanvas::N; i++)
                    if (memcmp(&base.px[i * 3], &f.px[i * 3], 3) != 0) diff++;
                if (diff > b) b = diff;
            }
            best[s][m] = b;
        }
    // Measured motion table for the review notes (tools/cat_motion.txt, gitignored).
    if (FILE* f = fopen("tools/cat_motion.txt", "w")) {
        for (int s = 0; s <= 3; s++)
            for (int m = 0; m < 8; m++)
                fprintf(f, "stage %d mood %d max_changed_px %d (%.1f%%)\n", s, m, best[s][m], best[s][m] / 100.0);
        fclose(f);
    }
    for (int s = 0; s <= 3; s++)
        for (int m = 0; m < 8; m++) {
            char msg[96];
            snprintf(msg, sizeof msg, "stage %d mood %d changes only %d px in 4 s", s, m, best[s][m]);
            TEST_ASSERT_GREATER_OR_EQUAL_MESSAGE(THRESH, best[s][m], msg);
        }
}

// Every animation period (whole milliseconds) must divide CAT_PERIOD_MS, or a day of uptime would
// make the motion jump. 1.5 Hz (2/3 s) is checked as three periods being a whole number of 2 s.
void test_periods_divide_cat_period() {
    const uint32_t periods[] = {500, 900, 1000, 2000, 2400, 3000, 3200, 4000};
    for (uint32_t p : periods) TEST_ASSERT_EQUAL_UINT32_MESSAGE(0, CAT_PERIOD_MS % p, "period does not divide");
    TEST_ASSERT_EQUAL_UINT32_MESSAGE(0, (3 * CAT_PERIOD_MS) % 2000u, "2/3 s period does not divide");
}

// A day of uptime must not change the animation: t and t + CAT_PERIOD_MS look the same.
void test_period_repeats_exactly() {
    const uint32_t times[4] = {0, 333, 2500, 77777};
    for (int m = 0; m < 8; m++)
        for (int k = 0; k < 4; k++) {
            uint32_t t = times[k];
            CatPose a = catPose(1, m, t), b = catPose(1, m, t + CAT_PERIOD_MS);
            TEST_ASSERT_FLOAT_WITHIN(1e-6f, a.bob, b.bob);
            TEST_ASSERT_FLOAT_WITHIN(1e-6f, a.squash, b.squash);
            TEST_ASSERT_FLOAT_WITHIN(1e-6f, a.earTilt, b.earTilt);
            TEST_ASSERT_FLOAT_WITHIN(1e-6f, a.tail, b.tail);
            TEST_ASSERT_FLOAT_WITHIN(1e-6f, a.sway, b.sway);
            TEST_ASSERT_FLOAT_WITHIN(1e-6f, a.lookX, b.lookX);
            TEST_ASSERT_FLOAT_WITHIN(1e-6f, a.lookY, b.lookY);
            TEST_ASSERT_EQUAL(a.blink, b.blink);

            RasterCanvas ra, rb;
            drawCat(ra, 3, m, t);
            drawCat(rb, 3, m, t + CAT_PERIOD_MS);
            TEST_ASSERT_EQUAL_MEMORY(ra.px, rb.px, sizeof ra.px);
        }
}

// Contact sheet: 3 time blocks (t = 0, 250, 500 ms) of 4 stage rows x 8 mood columns.
void test_preview_sheet() {
    static RasterCanvas cells[3][4][8];
    const uint32_t times[3] = {0, 250, 500};
    for (int k = 0; k < 3; k++)
        for (int s = 0; s < 4; s++)
            for (int m = 0; m < 8; m++) drawCat(cells[k][s][m], s, m, times[k]);
    TEST_ASSERT_TRUE(writeSheetPPM("tools/cat_preview.ppm", &cells[0][0][0], 8, 12));
}

int main(int, char**) {
    UNITY_BEGIN();
    RUN_TEST(test_mood_index);
    RUN_TEST(test_pose_is_periodic_and_bounded);
    RUN_TEST(test_draw_stays_inside);
    RUN_TEST(test_draw_changes_with_mood);
    RUN_TEST(test_draw_clamps_stage);
    RUN_TEST(test_every_mood_visibly_moves);
    RUN_TEST(test_periods_divide_cat_period);
    RUN_TEST(test_period_repeats_exactly);
    RUN_TEST(test_preview_sheet);
    return UNITY_END();
}
