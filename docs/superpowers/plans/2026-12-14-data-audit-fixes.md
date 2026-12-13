# Data Audit Fixes Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Fix the wrong or misleading live data found by the 2026-12-14 audit against the upstream sources.

**Architecture:** Surgical fixes in the existing backend modules, each with pytest tests. One new module (`backend/bma/bma_camera_list.py`) refreshes the BMA camera list from bmatraffic's home page. One new helper (`backend/core/tls.py`) holds the shared SSL context with the bundled intermediate certificates.

**Tech Stack:** Python 3.14, FastAPI, SQLite, Pillow/OpenCV, pytest. Run tests with `.venv\Scripts\python -m pytest tests -q`.

**Spec:** the audit findings in `C:\Users\user\.claude\projects\C--Users-user\memory\bkk-data-audit-2026-12-14.md`. The decisions below were made by the user on 2026-12-14.

## Global Constraints

- A frozen camera is one that sends the same picture (same `_pixels_id`) for `FROZEN_AFTER = 3` scans in a row. It gets status `"frozen"`. It adds nothing to the counts, statistics or rankings. It counts again on its first new picture.
- The camera list refreshes from the live bmatraffic home page (`var locations = [...]`) once at start and then every 24 h. The refreshed list is saved in the instance data dir, never in `config/` (production runs `git pull`).
- Old data (bma_cycles, CSVs before today) is not changed.
- Code comments and docstrings are in plain English, in the style of the file. User-facing text is Thai.
- Each task ends with the full suite green: `.venv\Scripts\python -m pytest tests -q` (baseline 1251 passed).
- Work on branch `fix/data-audit`. Commit messages are Conventional Commits ending with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus

- The bmatraffic page answers with an error or parking page (few or no `locations` rows): the old list must stay in use, untouched.
- A camera is frozen, then sends a new picture: it must count again on that scan, with no restart.
- A camera removed from the source list keeps its old `bma_latest` row with status `online`: the row must be removed, or the analytics still count it.
- The server restarts: Longdo history and the frozen detection must not need any manual step.
- A Thai label with digits on a camera frame, on Linux with only the Noto Thai fonts: the digits must render (the bundled font is used).

---

### Task 1: Frozen cameras are not counted

**Files:**
- Modify: `backend/bma/bma_service.py` (`note_frame` / `process_camera` in `_run_scan_cycle`, `__init__`, the `online_cams` rule in the analytics method near line 509)
- Test: `tests/test_bma_frozen.py`

**Interfaces:**
- Produces: module constant `FROZEN_AFTER = 3`; `BmaScanner._same_frames: dict[str, int]` (camid -> identical frames in a row); a pure helper `frame_streak(prev_streak: int, is_new: bool) -> int` (0 when new, else prev + 1); a pure helper `counted_cameras(latest: list[dict], now_ts: int) -> list[dict]` holding the `online_cams` rule.

- [ ] **Step 1: Write the failing tests** in `tests/test_bma_frozen.py`:
  - `test_streak_counts_repeats_and_resets`: `frame_streak(0, False) == 1`, `frame_streak(2, False) == 3`, `frame_streak(5, True) == 0`.
  - `test_frozen_camera_not_counted`: `counted_cameras([{"camid": "1", "status": "frozen", "total": 30, "ts": now}, {"camid": "2", "status": "online", "total": 5, "ts": now}, {"camid": "3", "status": "offline", "total": 9, "ts": now}], now)` returns only camid `"2"`.
  - `test_recent_counted_camera_with_other_status_still_counts`: a row with status `"checking"`, total 4, ts now-60 is kept (the old 30-minute rule still holds for statuses other than frozen/offline).
  - `test_scan_marks_frozen_after_three_same_frames`: build a `BmaScanner` the way `tests/test_bma_yolo_off.py` / `test_bma_fetch_off.py` do (fake session returning the same JPEG bytes, fake detector returning 2 car boxes, fake db recording `update_camera_count` calls). Run the per-camera processing 4 times for one camera. Calls 1-3 record status `"online"` with cars=2 (the first frame compares with the saved one on disk: use a temp RAW_DIR with no file). From the call where the streak reaches 3, status is `"frozen"`, cars=0, detections=[], and the detector is not called. Then feed different bytes: status `"online"` again.
- [ ] **Step 2: Run** `.venv\Scripts\python -m pytest tests/test_bma_frozen.py -v`. Expected: FAIL (names not defined).
- [ ] **Step 3: Implement.** `note_frame` returns whether the picture is new. Right after `note_frame`, update `self._same_frames[camid] = frame_streak(...)`. If the streak is `>= FROZEN_AFTER`: call `self.db.update_camera_count(cam, cars=0, motos=0, trucks=0, total=0, level='free', status='frozen', latency_ms=0.0, detections=[])` and return, before the flood watch, YOLO, helmet and wrong-way steps (still `save_raw_frame`). Move the `online_cams` expression into `counted_cameras`: a camera counts when status is `'online'`, or when status is not `'frozen'`/`'offline'` and total > 0 and ts > now_ts - 1800. Keep the site-down/frozen override that empties the list.
- [ ] **Step 4: Run** the new tests, then the full suite. Expected: PASS.
- [ ] **Step 5: Commit** `fix: frozen BMA cameras stop adding to the counts`.

### Task 2: Camera list refreshes from bmatraffic

**Files:**
- Create: `backend/bma/bma_camera_list.py`
- Modify: `backend/bma/bma_service.py` (`_load_cameras`, auto scan loop, new `refresh_camera_list`), `backend/bma/bma_db.py` (new `prune_latest`)
- Test: `tests/test_bma_camera_list.py`

**Interfaces:**
- Produces in `bma_camera_list.py`:
  - `MIN_CAMERAS = 300`, `REFRESH_SECONDS = 86400`, `BKK_BOX = (13.4, 100.2, 14.2, 101.0)` (lat min, lng min, lat max, lng max)
  - `parse_locations(html: str) -> list[dict]`: rows of `var locations = [ ... ];` read with `ast.literal_eval`. Row fields: `[camid, title, title_en, road, direction, lat, lng, ip, icon]`. Output keys: `camid` (str), `title`, `road` (the row's road, or the title when the road is `""`/`"-"`), `direction` (or `""` when `"-"`), `latitude`, `longitude` (float or None), `ip_camera`. The first row wins for a repeated camid. No `locations` block gives `[]`.
  - `valid_coord(lat, lng) -> bool`: inside `BKK_BOX`.
  - `merge_cameras(old: list[dict], fresh: list[dict]) -> list[dict] | None`: `None` when `len(fresh) < MIN_CAMERAS`. Otherwise one camera per fresh camid, in fresh order. A camid already in `old` keeps its old fields (`camera_code`, `short_title`, `district`, `province`, `organization`), with `title`, `road`, `direction`, `ip_camera` from fresh. Coordinates: fresh if valid, else old if valid, else those of another fresh camera with the same title and valid coordinates, else `None`/`None`. A new camid gets `camera_code` from a leading code in its title (regex `^([A-Z]{1,3}\d?(?:-[A-Z0-9]+){1,4})\s`, else `""`), `short_title` = title, `district` = the district of the nearest old camera within 1.5 km (else `""`), `province` `"กรุงเทพมหานคร"`, `organization` `"สำนักการจราจรและขนส่ง (สจส.) กทม."`.
- Produces in `bma_db.py`: `BmaDatabase.prune_latest(keep: set[str]) -> int`: deletes `bma_latest` rows whose camid is not in `keep`; returns the number deleted.
- Produces in `bma_service.py`: `LIVE_CAMERAS_FILE = os.path.join(<instance DATA_DIR>, "cameras_bma.json")` (use `backend.core.instance.DATA_DIR`); `BmaScanner.refresh_camera_list() -> bool`.

- [ ] **Step 1: Write the failing tests** in `tests/test_bma_camera_list.py` (build a small HTML string with `var locations = [ ... ];`; for merge tests make `fresh` of 300+ rows with a helper):
  - `test_parse_reads_rows_and_dashes`: 2 rows, one with road `"-"` and direction `"-"`; check `road == title`, `direction == ""`, floats, `camid` is str.
  - `test_parse_without_block_is_empty`: `parse_locations("<html></html>") == []`.
  - `test_merge_refuses_short_list`: `merge_cameras(old, fresh[:10]) is None`.
  - `test_merge_drops_removed_and_adds_new`: old has camid "A", fresh lacks "A" and has new "N": result has no "A"; "N" has province `"กรุงเทพมหานคร"` and the district of the nearest old camera.
  - `test_merge_keeps_old_fields`: an old camid keeps `camera_code` and `district`, takes the fresh `ip_camera`.
  - `test_bad_longitude_borrows_twin`: fresh row camid "1712", title "แนวถนนพระราม 4/4", lat 13.73237, lng 13.73237, plus "1713" with the same title at (13.73233, 100.53033): "1712" gets (13.73233, 100.53033).
  - `test_bad_coordinate_without_twin_is_none`: lat/lng `None`.
  - `test_camera_code_from_title`: `"TF1-BE-01 ถนนกัลปพฤกษ์"` -> `"TF1-BE-01"`; `"แยกบ้านแขก"` -> `""`.
  - `test_prune_latest_removes_gone_cameras`: temp `BmaDatabase` with rows "A", "B"; `prune_latest({"A"}) == 1`; only "A" remains.
  - `test_refresh_updates_list_in_place`: a scanner stub whose `cameras` list object is held by another reference; after `refresh_camera_list()` with a monkeypatched page fetch, the other reference sees the new list, `LIVE_CAMERAS_FILE` (monkeypatched to tmp) holds `{"total", "source", "updated_at", "items"}`, and `prune_latest` was called with the new camids. With a page that parses to 5 rows, it returns False and nothing changes.
- [ ] **Step 2: Run** `.venv\Scripts\python -m pytest tests/test_bma_camera_list.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement.** `_load_cameras` reads `LIVE_CAMERAS_FILE` when it exists, else `config/cameras_bma.json`. `refresh_camera_list` fetches `bma_site.base()` with `requests.get(..., headers={"User-Agent": bma_site.USER_AGENT}, timeout=30)`, merges, and on success: writes the file with `write_json_atomic`, replaces the list in place under `self.lock` (`self.cameras[:] = merged`, because `FloodCamWatch` and others hold the same list), sets `total_cameras`, calls `self.db.prune_latest(...)`, and logs the counts added and removed. Any exception is logged and returns False. The auto scan loop calls it when `fetch_enabled` and at least `REFRESH_SECONDS` have passed since the last try (first try at the first loop pass).
- [ ] **Step 4: Run** the new tests and the full suite. Expected: PASS.
- [ ] **Step 5: Commit** `feat: BMA camera list refreshes daily from bmatraffic`.

### Task 3: Hourly cycle goes to the day it counted

**Files:**
- Modify: `backend/bma/bma_archive.py` (`archive_and_reset`)
- Test: `tests/test_bma_archive_period.py`

**Interfaces:**
- Produces: `_period_dt(start: int | None, end: int, cycle_seconds: int) -> datetime`: the local time halfway between `max(start or 0, end - cycle_seconds)` and `end`.

- [ ] **Step 1: Write the failing tests:** `test_cycle_ending_after_midnight_is_previous_day` (start 2026-12-13 23:00:01, end 2026-12-14 00:00:01, 3600 -> date 2026-12-13); `test_long_gap_uses_last_cycle_length` (start 4 days earlier, end 2026-12-13 21:00:01 -> 2026-12-13 20:30:01); `test_archive_rows_use_period_date` (temp archiver like the existing archive tests: one camera with acc_scans, cycle_started 23:00:01, monkeypatch `time.time` to 00:00:01 next day; the `bma_cycles` row has `date` of the earlier day and `daily/<earlier day>/summary.csv` exists).
- [ ] **Step 2: Run** and expect FAIL.
- [ ] **Step 3: Implement.** In `archive_and_reset` use `key_dt = _period_dt(start, now, self.cycle_seconds)` for `date/week/month`, `write_cycle_files` and `write_period_files`. The `bma_archives` id and `date_str` keep the end time.
- [ ] **Step 4: Run** the tests and the full suite. Expected: PASS.
- [ ] **Step 5: Commit** `fix: an hourly cycle is filed under the day it counted`.

### Task 4: Dead canal readings and stale gauges

**Files:**
- Modify: `backend/water/water_service.py` (`_load_bma_canals`), `backend/traffic/road_service.py` (`_gauges`)
- Test: `tests/test_canal_sentinel.py`, `tests/test_road_service.py`

**Interfaces:**
- Produces: `BMA_NO_READING_M = -90.0` in `water_service.py`: a `wl_in` at or below it is no reading.

- [ ] **Step 1: Write the failing tests:** `test_minus_99_reading_is_offline` (monkeypatch `urllib.request.urlopen` in `water_service` to return one station `{"water_id": 26, "water_code": "WL.BKA.01", "wl_in": -99, "status": 1, "left_bank": 3.5, "right_bank": 3.5, "site_timestamp": "/Date(<now ms>)/", "latitude": 13.8, "longitude": 100.5, ...}`; the row has `level == "offline"` and `msl is None`); `test_road_skips_stale_and_offline_gauges` in `tests/test_road_service.py` (a fake water summary with a river gauge `stale=True, level="stale"`, a canal `level="offline"` and a fresh river gauge: `_gauges()` returns only the fresh one).
- [ ] **Step 2: Run** and expect FAIL.
- [ ] **Step 3: Implement.** In `_load_bma_canals`, set `wl = None` when `wl <= BMA_NO_READING_M` (then the existing rule marks it offline). In `_gauges`, skip a gauge with `g.get("stale")` or `g.get("level") in ("offline", "stale")`.
- [ ] **Step 4: Run** the tests and the full suite. Expected: PASS.
- [ ] **Step 5: Commit** `fix: dead canal readings and stale gauges stay out of the risk`.

### Task 5: Air4Thai through the missing Let's Encrypt intermediates

**Files:**
- Create: `backend/core/tls.py`, `config/certs/lets_encrypt_yr1.pem`, `config/certs/isrg_root_yr_cross_x1.pem` (copy from `C:\Users\user\AppData\Local\Temp\claude\s\159288489539\scratchpad\`)
- Modify: `backend/vision/world_cameras.py` (`_ssl_context` uses the helper), `backend/water/air_service.py` (`_get`)
- Test: `tests/test_tls_context.py`

**Interfaces:**
- Produces: `backend.core.tls.extra_ca_context() -> ssl.SSLContext` (system store plus every `.pem` in `config/certs`, built once), `EXTRA_CA_DIR`.

- [ ] **Step 1: Write the failing tests:** `test_context_holds_bundled_intermediates` (`extra_ca_context().get_ca_certs()` has subjects with commonName `YR1` and `Root YR`, and the Certum one already in the folder); `test_air_get_uses_extra_ca_context` (monkeypatch `air_service.urllib.request.urlopen` to capture the `context` keyword; it is the object `extra_ca_context()` returns).
- [ ] **Step 2: Run** and expect FAIL.
- [ ] **Step 3: Implement.** Move the body of `world_cameras._ssl_context` into `tls.extra_ca_context`; `world_cameras._ssl_context` returns it. `air_service._get` passes `context=extra_ca_context()` to `urlopen`. Update the comment above `EXTRA_CA_DIR`: Air4Thai sends a Sectigo chain for a Let's Encrypt YR1 leaf, and Root YR is cross-signed by ISRG Root X1.
- [ ] **Step 4: Run** the tests and the full suite. Expected: PASS.
- [ ] **Step 5: Commit** `fix: Air4Thai loads through the bundled YR1 intermediates`.

### Task 6: A full dam raises flood risk only when it is filling or it rains

**Files:**
- Modify: `backend/water/national_forecast.py` (`day_index`, `reasons`, `build_provinces`)
- Test: `tests/test_national_forecast_risk.py`

**Interfaces:**
- Produces: `FILLING_NET_PCT = 1.0` (net inflow, % of normal storage per day); `filling(dam: dict) -> bool` = `dam["net"] >= FILLING_NET_PCT / 100 * dam["normal"]`; `wet(p: dict, d: int) -> bool` = rain of the 3 days up to day d `>= RAIN_FULL_3D / 2`, or `p["counts"].get("rising", 0) >= 2`.

- [ ] **Step 1: Write the failing tests:**
  - `test_full_dam_in_dry_weather_does_not_raise_risk`: a Chiang Mai-like province (`now="watch"`, one dam `pct=102.6`, `days=[102.6]*7`, `net=0.08`, `normal=265`, `medium_full=3`, rain7 all 0, no rising, basins {"ping"}), and `dams` with the same dam in basin "ping". `build_provinces` gives `score < 50`; `why` has neither `"เขื่อนใหญ่เต็มแล้ว"` nor `"เขื่อนต้นน้ำในลุ่มน้ำเดียวกันจะเต็ม"`.
  - `test_filling_full_dam_still_raises_risk`: same with `net=5.0` (1.9%/day): dam factor counts and `"เขื่อนใหญ่เต็มแล้ว"` is in `why`.
  - `test_full_dam_with_heavy_rain_counts`: `net=0.08` but rain7 `[40, 40, 0, ...]`: dam factor counts on day 2.
- [ ] **Step 2: Run** and expect FAIL.
- [ ] **Step 3: Implement.** In `day_index`, the dam factor uses only dams where `filling(x) or wet(p, d)`. In `build_provinces`, `full_basins` holds only dams that are filling. In `reasons`, the dam reasons consider only filling dams, or every dam when the province is wet on any day.
- [ ] **Step 4: Run** the tests, `tests/test_national_forecast_dams.py` and the full suite. Expected: PASS.
- [ ] **Step 5: Commit** `fix: a full dam in dry weather no longer marks a province high risk`.

### Task 7: Longdo incident history keeps 24 hours

**Files:**
- Modify: `backend/vision/incident_service.py` (`IncidentManager.__init__`, the refresh that calls `_settle_incidents`)
- Test: `tests/test_longdo_history.py`

**Interfaces:**
- Produces: `merge_recent(old: list[dict], new: list[dict], active_ids: set[str], now: float, hours: int = 24) -> list[dict]`: by id, `new` wins over `old`; drops items with `cleared_ts < now - hours*3600` and items whose id is in `active_ids`; sorted by `cleared_ts` newest first. `IncidentManager.recent_file = os.path.join(snapshot_dir, "longdo_recent.json")`.

- [ ] **Step 1: Write the failing tests:** `test_merge_keeps_events_gone_from_feed`, `test_merge_drops_older_than_24h`, `test_merge_new_copy_wins`, `test_merge_drops_events_active_again`; `test_history_survives_restart` (an `IncidentManager` with tmp `snapshot_dir`, a fed refresh as in `tests/test_longdo_cleared.py` with one ended event; a second refresh whose feed no longer has it still lists it in `recent_longdo()`; a new `IncidentManager` on the same dir lists it too).
- [ ] **Step 2: Run** and expect FAIL.
- [ ] **Step 3: Implement.** After `_settle_incidents`, `recent = merge_recent(self.longdo_recent, recent, {i["id"] for i in everywhere}, now)`; store it and write it with `write_json_atomic(self.recent_file, recent, ensure_ascii=False)` (ignore write errors with a warning). `__init__` loads the file when present, keeping only items inside 24 h.
- [ ] **Step 4: Run** the tests and the full suite. Expected: PASS.
- [ ] **Step 5: Commit** `fix: incident history keeps the last 24 hours across feed pages and restarts`.

### Task 8: Camera frame labels render digits on Linux

**Files:**
- Create: `config/fonts/Sarabun-Regular.ttf`, `config/fonts/OFL.txt` (copy from `C:\Users\user\AppData\Local\Temp\claude\s\159288489539\scratchpad\font\`)
- Modify: `backend/core/instance.py` (`THAI_FONTS`, new `BUNDLED_THAI_FONT`), `backend/core/stale_stamp.py` (`_font` uses `instance.thai_font()`, drop `FONT_CANDIDATES`)
- Test: `tests/test_thai_font.py`

**Interfaces:**
- Produces: `BUNDLED_THAI_FONT = os.path.join(BASE_DIR, "config", "fonts", "Sarabun-Regular.ttf")`, placed in `THAI_FONTS` after the Windows and macOS fonts and before NotoSansThai.

- [ ] **Step 1: Write the failing tests:** `test_bundled_font_exists_and_has_digits` (Pillow `ImageFont.truetype(BUNDLED_THAI_FONT, 14)`; the masks of `"0"` and `"ร"` are non-empty and the glyph of `"0"` differs from the glyph of an unassigned code point such as `"\uffff"`); `test_bundled_font_comes_before_noto` (index in `THAI_FONTS`); `test_linux_picks_bundled_font` (monkeypatch `os.path.exists` so only `BUNDLED_THAI_FONT` and the Noto path exist: `thai_font() == BUNDLED_THAI_FONT`); `test_stale_stamp_uses_thai_font` (monkeypatch `instance.thai_font` to return the bundled path; `stale_stamp._font(20)` loads that file).
- [ ] **Step 2: Run** and expect FAIL.
- [ ] **Step 3: Implement** the constant, the order and the `stale_stamp` change.
- [ ] **Step 4: Run** the tests and the full suite. Expected: PASS.
- [ ] **Step 5: Commit** `fix: bundled Sarabun font draws digits on camera frames on Linux`.

### Task 9: PM2.5 outlook labels follow the clock

**Files:**
- Modify: `backend/water/air_forecast.py` (`AirForecast.status`)
- Test: `tests/test_air_forecast.py`

**Interfaces:**
- Produces: `relabel(result: dict, today: date) -> dict`: a copy where `days` holds only days with `date >= today`, labelled `DAY_LABELS[(date - today).days]`.

- [ ] **Step 1: Write the failing test** `test_labels_move_after_midnight`: a result built for 2026-12-13 (days 12-13, 12-14, 12-15); `relabel(result, date(2026, 12, 14))["days"]` has 2 days, `"2026-12-14"` labelled `"วันนี้"` and `"2026-12-15"` labelled `"พรุ่งนี้"`.
- [ ] **Step 2: Run** and expect FAIL.
- [ ] **Step 3: Implement** `relabel`; `status()` returns `relabel(r, datetime.now(BKK_TZ).date())` when it returns a result.
- [ ] **Step 4: Run** the tests and the full suite. Expected: PASS.
- [ ] **Step 5: Commit** `fix: PM2.5 outlook calls the right day today after midnight`.

### Task 10: Merge and deploy (controller, not a subagent)

- [ ] Full suite green on `fix/data-audit`. Merge it into `main` (fast-forward). Push `main` to `origin` (GitHub).
- [ ] Production pulls from origin: on the Acer run `cd /mnt/ssd/new_ccty_bangkok && git pull --ff-only` as user2 (key `newbox_ed25519`). Restarting `bkk-production` needs sudo: give the user the exact command `sudo systemctl restart bkk-production`.
- [ ] After the restart, check from the PC: `/api/health`, `/api/air/stations` (sources include Air4Thai, no `error`), `/api/bma/cameras` (frozen cameras have status `frozen` after ~10 min, total cameras ~441 after the refresh), `/api/water/map` (WL.BKA.01 offline), `/api/flood/forecast` after its next refresh (Chiang Mai below 50).
