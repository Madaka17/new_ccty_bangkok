# Desk Panel: animated Byte the dragon — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Page 1 of the ESP32 desk panel shows Byte, the pixel dragon from claude-monitor, animated, in its real growth stage and mood (the same art the SmallTV used), instead of the text line `Byte: baby`.

**Architecture:** The PC already computes the pet stage and mood. It adds `mood` to the usage payload it posts to the Pi. The Pi validates it and passes `stage` and `mood` through `/desk`. The firmware embeds every dragon frame (4 stages × 8 moods, 181 frames, 20×20 cells, 4 bits per cell, about 36 KB) generated from `monitor/dragon.py`, and plays the frames for the current stage and mood at that mood's FPS.

**Tech Stack:** Python 3 (PC, Pi 3.11), PlatformIO + TFT_eSPI (ESP32 CYD).

**Spec:** user request 2026-12-02 ("เอา Byte: baby เป็นตัวการ์ตูน", chose "animated + mood"); parent spec `docs/superpowers/specs/2026-12-02-desk-panel-design.md`.

## Global Constraints

- Moods, exactly: `happy`, `hungry`, `sulk`, `sleep`, `tired`, `eat_commit`, `eat_prompt`, `evolve`. Stages: `egg`=0, `baby`=1, `teen`=2, `adult`=3.
- FPS per mood comes from `monitor.dragon.FPS`: happy 4, hungry 3, sulk 2, sleep 1, tired 2, eat_commit 6, eat_prompt 6, evolve 8.
- Dragon palette is `monitor.dragon.PALETTE` (16 colours); index 0 is transparent/background → draw it in the page background colour (black).
- Backward compatible: the Pi must still accept a payload without `mood` (old PC code), and the firmware must still work with a `/desk` without `stage`/`mood` (fall back to the text line).
- BKK work in worktree `E:\new_ccty_bangkok-deskpanel`, branch `feat/desk-panel`; claude-monitor work on branch `feat/desk-push`. Exact-path staging, local commits, no push.
- No flashing, no Pi deploy, no service restart inside a task; the controller does those after the user says yes.
- Tests: BKK Python `python -m pytest -q tests/test_pistats.py tests/test_desk.py`; claude-monitor `python -m pytest -q --ignore=tests/test_studio.py --ignore=tests/test_studio_panels.py --ignore=tests/test_studio_targets.py`; firmware `E:\new_ccty_bangkok\local\pio\.venv\Scripts\pio.exe test -d device/deskpanel -e native` and `... run -d device/deskpanel -e cyd`.

## Review Focus

1. Mood changes while usage does not (sleep at 22:00, hunger): the PC must still post, or the dragon shows the wrong mood for hours (Task 1 test `test_desk_posts_when_mood_changes`).
2. Unknown mood or stage string from the Pi (future moods): firmware falls back to `happy` of that stage, never crashes or reads past the frame table (Task 3 test `test_dragon_lookup_unknown_mood`).
3. Flicker: the animation must redraw only the dragon area, from an off-screen buffer, never the whole page (Task 3, review check).
4. Animation must keep running between 10 s polls and must not run while another page is shown (Task 3, review check).

---

### Task 1: PC sends the mood (claude-monitor)

**Files:** Modify `monitor/desk.py`, `monitor/service.py`; Test `tests/test_desk.py`.

**Interfaces:**
- `build_payload(usage, fetched_at, now, pet_name, pet_xp, mood: str | None = None) -> dict` — when `pet_xp` is not None, `pet` becomes `{"name", "stage", "mood"}` with `mood` included only when not None.
- `Monitor._post_desk(now)` computes the mood with `monitor.pet.mood(pet_copy, now, cfg, state)` and passes it.
- Posting rule changes from "new `fetched_at`" to "the payload without `age_s` differs from the last successfully posted one" (keep: 300 s refresh of an unchanged payload, 60 s throttle after a failure).

- [ ] Step 1: tests — `test_build_payload_includes_mood`; `test_desk_posts_when_mood_changes` (same fetched_at, mood happy→sleep → a new post); `test_desk_no_post_when_nothing_changed` (same payload within 300 s → no post). Run → FAIL.
- [ ] Step 2: implement; run the full suite → PASS.
- [ ] Step 3: commit `monitor/desk.py monitor/service.py tests/test_desk.py`, message `feat: send the pet mood to the desk panel`.

### Task 2: Pi validates and forwards stage and mood (BKK)

**Files:** Modify `device/pistats/desk.py`; Test `tests/test_desk.py`.

**Interfaces:**
- `MOODS` tuple (the 8 moods above). `validate_usage` accepts `pet` with an optional `mood` key (must be one of `MOODS`); everything else unchanged (old payloads still valid).
- `format_usage` output gains `"stage": 0..3 | None` (None when pet is null) and `"mood": str | None` (None when absent). `pet` text stays as is.

- [ ] Step 1: tests — mood accepted; bad mood rejected; payload without mood still valid; `format_usage` gives `stage 1, mood "sleep"` for baby/sleep and `stage None, mood None` for pet null. Run → FAIL.
- [ ] Step 2: implement; run → PASS.
- [ ] Step 3: commit `device/pistats/desk.py tests/test_desk.py`, message `feat(pistats): pass pet stage and mood to the desk panel`.

### Task 3: Firmware draws a cute cartoon cat (BKK)

**Changed 2026-12-02 at the user's request:** not the pixel dragon. A cute, round cartoon **cat** with smooth anti-aliased lines ("LINE sticker" look), about 100×100 px, drawn procedurally at runtime (no frame tables, near-zero flash). Same 4 stages and 8 moods. Stage 0 (`egg`) is a cardboard box with the kitten's ears and eyes peeking out. Original design only: no existing character's look.

**Files:**
- Create: `device/deskpanel/src/canvas.h` — abstract drawing surface: `struct Canvas { virtual int width() const = 0; virtual int height() const = 0; virtual void clear(uint16_t c) = 0; virtual void fillCircle(float x, float y, float r, uint16_t c) = 0; virtual void fillEllipse(float x, float y, float rx, float ry, uint16_t c) = 0; virtual void fillRoundRect(float x, float y, float w, float h, float r, uint16_t c) = 0; virtual void fillTriangle(float x0, float y0, float x1, float y1, float x2, float y2, uint16_t c) = 0; virtual void line(float x0, float y0, float x1, float y1, float w, uint16_t c) = 0; virtual ~Canvas() {} };` (RGB565 colours; all shapes anti-aliased against what is already drawn).
- Create: `device/deskpanel/src/cat.h`, `cat.cpp` — pure, no Arduino headers:
  - `int moodIndex(const char* mood)` → 0..7 in the Global Constraints order; unknown/empty → 0 (`happy`).
  - `struct CatPose { float bob; float squash; float earTilt; float tail; bool blink; ... }` and `CatPose catPose(int stage, int mood, uint32_t tMs)` — all motion is a function of time (sin/cos), so it is testable and needs no state.
  - `void drawCat(Canvas& c, int stage, int mood, uint32_t tMs)` — draws the whole 100×100 scene (clears to the page background first). Stage scales the cat (baby small and round, teen bigger with longer tail, adult with a collar and bell). Moods: happy (bounce, ^ ^ eyes, tail wag, blush), hungry (empty bowl + fish thought bubble, looking up), sulk (turned away, ears flat, pout), sleep (curled, closed eyes, floating Z z), tired (half-closed eyes, sweat drop, slow sway), eat_commit (nibbling a green block), eat_prompt (nibbling an orange star), evolve (sparkles around, glow). Stage outside 0..3 → clamp.
- Create: `device/deskpanel/src/sprite_canvas.h` — firmware adapter over `TFT_eSprite` (uses `fillSmoothCircle`, `fillSmoothRoundRect`, `drawWideLine`, `fillTriangle`, ellipse via `fillEllipse`), firmware only.
- Create: `device/deskpanel/test/test_cat/raster_canvas.h` — host adapter: software rasteriser with 4×4 supersampling, `bool writePPM(const char* path)`.
- Create: `device/deskpanel/test/test_cat/test_cat.cpp` — tests plus a preview: renders every stage × mood at t = 0, 250, 500 ms into a contact sheet `device/deskpanel/tools/cat_preview.ppm` (gitignored).
- Create: `device/deskpanel/tools/ppm_to_png.py` (Pillow; converts the sheet to `tools/cat_preview.png`, gitignored, scaled 2×).
- Modify: `src/model.h/.cpp` (parse `usage.stage` → `int8_t petStage` (-1 none), `usage.mood` → `char petMood[12]`), `src/logic.cpp` (`sameShown` includes them), `src/pages.cpp` (page 1: room for a 100×100 cat, lower right; numbers stay readable, nothing below Font 2), `src/main.cpp` (one 100×100 `TFT_eSprite`, 20 KB; redraw the cat every 100 ms only while page 0 is shown, `pushSprite` only — never a full-page redraw), `platformio.ini` (native `build_src_filter` gains `+<cat.cpp>`), `.gitignore`, `README.md`.
- Test: `test/test_model/test_model.cpp` (stage/mood parse).

- [ ] Step 1: native tests — `test_mood_index` (all 8 names → 0..7; `"dance"`, `""` → 0), `test_pose_is_periodic_and_bounded` (bob within ±6 px for every mood over 0..10 s), `test_draw_stays_inside` (RasterCanvas records any write outside 0..99 → none for all stage × mood × 3 times), `test_draw_changes_with_mood` (happy vs sleep at t=0 differ in >5% of pixels), `test_parse_stage_mood`. Run → FAIL; implement → PASS.
- [ ] Step 2: run the preview, convert to PNG, open it with the Read tool and describe each stage × mood honestly (cute? readable at 100 px? anything ugly or broken?). Iterate on the drawing until it looks good. Report what you changed.
- [ ] Step 3: firmware adapter + page 1 layout + timer; build `cyd` → SUCCESS; report flash and RAM.
- [ ] Step 4: commit the files above, message `feat(deskpanel): cute animated cat on the usage page`.
