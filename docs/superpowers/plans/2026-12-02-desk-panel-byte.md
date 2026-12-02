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

### Task 3: Firmware plays the dragon (BKK)

**Files:**
- Create: `device/deskpanel/tools/make_dragon.py` (run with the claude-monitor path as its argument; imports `monitor.dragon` from there; writes `src/dragon_frames.h`)
- Create (generated, committed): `device/deskpanel/src/dragon_frames.h`
- Create: `device/deskpanel/src/dragon.h`, `device/deskpanel/src/dragon.cpp` (pure lookup, host-tested)
- Modify: `src/model.h`, `src/model.cpp` (parse `usage.stage`, `usage.mood`), `src/logic.cpp` (`sameShown` includes stage and mood), `src/pages.cpp` (page 1 layout: room for the dragon), `src/main.cpp` (animation timer), `platformio.ini` (`build_src_filter` of native gains `+<dragon.cpp>`), `README.md`
- Test: `test/test_model/test_model.cpp`, new `test/test_dragon/test_dragon.cpp`

**Interfaces:**
- `dragon_frames.h`: `DRAGON_PALETTE[16]` (RGB565, index 0 unused), `DRAGON_FRAMES[]` (all frames, 200 bytes each: 20 rows × 10 bytes, high nibble = left cell), `struct DragonAnim { uint16_t first; uint8_t count; uint8_t fps; }`, `DRAGON_ANIMS[4][8]` in the mood order above. Generated with `frames(stage, mood, prev_stage=max(0, stage-1))` and `fps(mood)`; header says "generated by tools/make_dragon.py, do not edit".
- `int moodIndex(const char* mood)` → 0..7, or 0 (`happy`) for unknown/empty.
- `const DragonAnim* dragonAnim(int stage, int mood)` → nullptr when stage is outside 0..3; mood outside 0..7 treated as 0.
- `uint8_t dragonCell(uint16_t frame, int row, int col)` → 0..15.
- `DeskData` gains `int8_t petStage` (-1 none) and `char petMood[12]`.
- Drawing: scale 4 → 80×80 px, into a `TFT_eSprite` of 80×80 (16-bit, 12.8 KB) then `pushSprite`, only while page 0 is shown; frame index advances every `1000 / fps` ms; when `petStage < 0` show the old text line instead. Keep the `pet` text as a small caption under or beside the dragon. Page 1 numbers must stay readable: place the dragon where the existing layout has room (lower right), shrink nothing below Font 2.

- [ ] Step 1: write the generator; run it; check frame count 181 and header size.
- [ ] Step 2: native tests — `test_dragon_lookup` (stage 1 happy → count 4, fps 4; stage 3 happy → count 9), `test_dragon_lookup_unknown_mood` (`moodIndex("dance") == 0`, `dragonAnim(5, 0) == nullptr`, `dragonAnim(1, 99)` == stage 1 happy), `test_dragon_cell_nibbles` (first frame cell values match the generator's first two cells, written into the test as literals), `test_parse_stage_mood` (model: stage 1, mood "sleep"; missing → -1 and ""). Run → FAIL; implement → PASS.
- [ ] Step 3: firmware drawing + timer; build `cyd` → SUCCESS; report flash use (must stay under 95% of the app slot).
- [ ] Step 4: commit the files above, message `feat(deskpanel): animated Byte the dragon on the usage page`.
