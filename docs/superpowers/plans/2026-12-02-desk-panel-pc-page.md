# Desk Panel: tabs instead of auto-rotation, page 3 = this PC's CPU/RAM/GPU — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The panel no longer changes page by itself every 30 s; three tabs at the top of the screen (Claude | Status | PC) select a page. Page 3 shows the Windows PC's CPU, RAM, GPU load, VRAM and GPU temperature instead of the gold price.

**Architecture:** The PC stats service `pcstats.py` (already serving `:9101/stats` on the PC) also pushes its stats to the Pi every 5 s (`POST /pc`, same shared token as `/usage`). The Pi keeps the latest and adds `pc` to `/desk`; it stops fetching gold. The panel still talks only to the Pi. The firmware draws a tab bar, maps a touch to a tab, drops the 30 s timer, and draws the PC page.

**Tech Stack:** Python stdlib (PC + Pi 3.11), PlatformIO + TFT_eSPI + XPT2046 (ESP32 CYD).

**Spec:** user request 2026-12-02: "อยากเปลี่ยนจาก 30 วิเปลี่ยนหน้าที เป็นกดเลือกหน้าเองได้; หน้า 3 เปลี่ยนเป็นการใช้งาน CPU RAM GPU ของเครื่องคอมนี้". Decisions: 3 tabs at the top; on an outage the panel still jumps to the status page once (rising edge) with the red LED, and the user can then switch away freely.

## Global Constraints

- Tabs, left to right: `Claude`, `Status`, `PC` (pages 0, 1, 2). Tab bar height 24 px at the top of the 320×240 landscape screen; the active tab is highlighted.
- No automatic page change except the alarm rising edge → page 1 (once). No 30 s idle advance.
- PC stats keys (from pcstats `/stats` today): `cpu`, `ram`, `ram_used_mb`, `ram_total_mb`, `vram`, `vram_used_mb`, `vram_total_mb`, `temp_c`, plus new `gpu` (GPU utilisation %, from nvidia-smi `utilization.gpu`). Any GPU value may be null.
- PC push: every 5 s to `http://192.168.1.109:9101/pc`, header `X-Desk-Token`; settings file `C:\Users\user\Tools\pcstats\desk.json` (`{"url": ..., "token": ...}`); missing file → no push. After a failure wait 30 s. Never log the token.
- Pi: `/desk` gains `"pc": {...stats, "age_s": int} | null`; PC data older than 30 s counts as offline on the panel (the PC is off at night: that is not an alarm).
- Gold is removed: no gold thread on the Pi, no `gold` in `/desk`, no gold page, gold Thai labels removed from `labels.h`.
- `GET /stats` on the PC stays exactly as it is (another display may read it).
- BKK worktree `E:\new_ccty_bangkok-deskpanel`, branch `feat/desk-panel`; exact-path staging; local commits; no push; no deploy/flash inside a task.
- Tests: BKK Python `python -m pytest -q tests/test_pistats.py tests/test_desk.py tests/test_pcstats.py`; firmware `E:\new_ccty_bangkok\local\pio\.venv\Scripts\pio.exe test -d device/deskpanel -e native` and `... run -d device/deskpanel -e cyd`.

## Review Focus

1. Touch calibration is unknown: a tap must map to the right tab even if the raw XPT2046 axes are swapped or inverted — keep the mapping in one pure function with named constants, and expose the last raw touch point on `/status` so it can be calibrated on the device (Task 3 test `test_tab_from_point`).
2. The PC is off or asleep: page 3 shows `PC offline` in grey, no alarm, no LED (Task 3 test `test_pc_offline_is_not_alarm`).
3. The Pi is down while pcstats pushes: `/stats` keeps serving, the push thread never dies and never spams the log (Task 1 test `test_push_failure_backs_off`).
4. A `POST /pc` with a wrong token, too big a body or bad values: 403/413/400, the last good stats kept (Task 2 test `test_post_pc_rejects`).

---

### Task 1: pcstats pushes to the Pi (BKK `device/pcstats`)

**Files:** Modify `device/pcstats/pcstats.py`; Test `tests/test_pcstats.py`; Modify `device/README.md` (PC service section: push + desk.json).

**Interfaces:**
- nvidia-smi query gains `utilization.gpu`; the stats dict gains `"gpu": float | None`. Existing keys unchanged.
- `load_push(path: Path) -> tuple[str, str] | None` (url must start with `http://`, token non-empty; else None).
- `push_once(url: str, token: str, stats: dict, post=...) -> bool` — POST JSON, timeout 3 s; any error → False (no raise).
- A daemon thread: every 5 s push the latest stats; after a failure sleep 30 s; one log line per state change (ok → failing, failing → ok), never per attempt.

- [ ] Tests first: `test_parse_nvidia_gpu_util`, `test_load_push_missing_and_bad`, `test_push_once_sends_token` (local http.server), `test_push_failure_backs_off` (fake clock/sleep: after a failure the next attempt is 30 s later; log called once). RED → implement → GREEN.
- [ ] Commit exact paths, `feat(pcstats): push PC stats to the Pi for the desk panel`.

### Task 2: Pi accepts `/pc`, drops gold (BKK `device/pistats`)

**Files:** Modify `device/pistats/desk.py`, `device/pistats/pistats.py`, `device/README.md`; Tests `tests/test_desk.py`, `tests/test_pistats.py`.

**Interfaces:**
- `validate_pc(body: bytes) -> dict` — ≤ 1024 bytes; JSON object with exactly the 9 keys in Global Constraints; each a number (not bool) or null; every number must be within 0..1e7 (MB values are large; percentages are not range-checked tighter, the panel clamps bars to 0..100); returns the dict.
- `DeskState.set_pc(stats)`; `snapshot` returns `"pc": {**stats, "age_s": int} | None` and no `gold`.
- `POST /pc`: same token, 413/400/204 rules as `/usage`.
- Remove `fetch_gold`, the gold thread, `parse_gold` and their tests.

- [ ] Tests first (`test_validate_pc_ok/rejects`, `test_post_pc_then_desk`, `test_post_pc_rejects`, `test_desk_has_no_gold`). RED → implement → GREEN.
- [ ] Commit exact paths, `feat(pistats): PC stats on /desk, drop gold`.

### Task 3: Firmware tabs + PC page (BKK `device/deskpanel`)

**Files:** `src/logic.h/.cpp` (Pager: no idle advance; `int tabFromPoint(int x, int y)` → 0..2 inside the bar, -1 outside; `bool pcOnline(const DeskData&, uint32_t sincePollS)` → age ≤ 30 s), `src/touch_map.h` or inside logic (`void rawToScreen(int rx, int ry, int& x, int& y)` with named constants `TOUCH_X_MIN/MAX`, `TOUCH_Y_MIN/MAX`, `TOUCH_SWAP_XY`, `TOUCH_INVERT_X/Y`), `src/model.h/.cpp` (parse `pc`, drop gold), `src/pages.cpp` (tab bar on every page; page 2 = PC: CPU bar, RAM bar + `16.1/31.9 GB`, GPU bar, VRAM bar + `4.3/10.0 GB`, GPU temp; `PC offline` grey when not online; the cat page and status page move down by the tab bar height), `src/main.cpp` (tap → `tabFromPoint(rawToScreen(...))`; ignore taps outside the bar; `/status` shows the last raw and mapped touch point), `src/remote.cpp` (web page: PC section instead of gold; buttons named Claude/Status/PC), `tools/make_labels.ps1` + regenerated `src/labels.h` (gold labels removed; keep `อัปเดต` and the day names), tests in `test/test_logic`, `test/test_model`, `README.md`.

- [ ] Tests first: `test_pager_no_auto_advance` (60 s idle → same page), `test_pager_alarm_jumps_once` (rising edge → page 1; user switches to 2 while alarm stays on → stays 2), `test_tab_from_point` (x 0..106 → 0, 107..213 → 1, 214..319 → 2 for y < 24; y ≥ 24 → -1), `test_raw_to_screen_corners`, `test_pc_offline_is_not_alarm`, `test_parse_pc` (null pc → hasPc false; null GPU fields → NAN/-1). RED → implement → GREEN.
- [ ] Build `cyd` SUCCESS, flash < 95%. Update README.
- [ ] Commit exact paths, `feat(deskpanel): tab bar and PC stats page, no auto rotation`.
