# Audit Cleanup Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Fix the 15 findings of the 2026-12-16 code audit: 3 exposure/load problems, 5 bugs, and the duplicated or unused code.

**Architecture:** Bugs are fixed at their root with one test each. Duplicated code moves into one base class per family (`patrol_common.Patrol`, `water/ai_report.AiReporter`). Nothing a visitor sees changes, apart from the fixes named below.

**Tech Stack:** Python 3.14, FastAPI, sqlite3, pytest; React 18, Vite, vitest, eslint.

**Spec:** the audit findings, restated in each task.

## Global Constraints

- Work only in `D:\new_ccty_bangkok\.claude\worktrees\audit-cleanup` (branch `fix/audit-cleanup`). Never touch `D:\new_ccty_bangkok` itself: an AI worker runs from it.
- Never import the real `backend.services` or run `server.py`: both start camera threads and hit the BMA site. Tests stub it (see `services_stub` in `tests/test_api_micro_cache.py`).
- Run tests from PowerShell in the worktree with `$env:INSTANCE_DIR` and `$env:BMA_DATA_DIR` set to temp folders and `D:\new_ccty_bangkok\.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider`.
- The 15 failures in `tests/test_acer_watchdog.py` exist on `main`. Every other test passes and must keep passing.
- No new dependency. No API field, URL, log text, saved JSON key or database column changes unless a task says so.
- Match the surrounding style: long lines allowed, comments say why, English code, Thai user text.
- One commit per task, ending with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Do not push.

## Review Focus

- A chat message that arrives chunked (no Content-Length) and is small must still be answered. (Task 1)
- A second viewer of a camera nobody opened for hours must not get the hours-old frame as live. (Task 2)
- A scan thread that cannot start must not block later scans. (Task 2)
- Two unreadable AI replies in a row must not block the third flood report. (Task 3)
- AI token usage must stay counted under the module that asked, not under the new base class. (Tasks 4, 5)

---

### Task 1: Close the open stream URL and cap public request bodies

**Files:** Modify `backend/api/live_ai.py` (`video_feed`), `backend/core/access_guard.py` (`guard`, docstring). Test: `tests/test_access_guard.py`, create `tests/test_live_ai_stream.py`.

- [ ] **Step 1: Failing tests.**
  - `test_live_ai_stream.py`, with the router on a stub `backend.services` as in `test_api_micro_cache.py`, calling `asyncio.run(module.video_feed(...))` directly (the response is endless, do not iterate it): an unknown camid never calls `detector.start_stream`; a known camid that is not the current one calls it once with that camera's own `hls_url`; `"url" not in inspect.signature(module.video_feed).parameters`.
  - `test_access_guard.py`: give `_app()` a `POST /api/telemetry/view` and a `POST /api/chat-echo`-style route that returns the parsed JSON body. From `_visitor`: a telemetry body of `TELEMETRY_MAX_BODY + 1` bytes gives 413; a chunked body (pass a generator as `content`) over the limit gives 413 on `/api/chat` and on `/api/telemetry/view`; a small chunked JSON body gives 200 and reaches the handler unchanged.
- [ ] **Step 2: Run them, see them fail.**
- [ ] **Step 3: Implement.**
  - `video_feed(camid: str = None)`: drop `url` and the `elif url` branch. Switching to a camera in `cameras_data` stays.
  - `TELEMETRY_MAX_BODY = 2000` bytes. One async helper `_body_over(request, limit) -> bool`: True when Content-Length is over the limit; with no Content-Length, read `request.stream()` counting bytes, stop at the limit, else put the bytes in `request._body` so the route can read them (Starlette replays `_body`). Use it for untrusted POSTs to `/api/chat` and `/api/telemetry/`. `user-reports` keeps its own check, because that route counts its stream itself.
- [ ] **Step 4: Full suite passes.**
- [ ] **Step 5: Commit** `fix: visitors can no longer open any stream URL or post unbounded bodies`

### Task 2: BMA scanner and archive

**Files:** Modify `backend/bma/bma_service.py`, `backend/bma/bma_archive.py`, `backend/api/bma.py`. Test: create `tests/test_bma_live_shared.py`; extend `tests/test_bma_archive_period.py`, `tests/test_api_micro_cache.py`, `tests/test_small_fixes.py`.

**Interfaces:** Produces in `bma_service.py`: `count_vehicles(boxes) -> (cars, motos, trucks, dets)`, `traffic_level(total) -> str`, `LIVE_TTL = 2.0`, `LIVE_MAX_AGE = 10.0`.

- [ ] **Step 1: Failing tests.**
  - 5 threads calling `get_live_snapshot("1")` together cause 1 `session.fetch_snapshot`; a call after `LIVE_TTL` fetches again; while a refresh runs, a caller gets the old frame when it is younger than `LIVE_MAX_AGE` and waits for the new one when it is older; `annotate=True` and `False` do not share an answer; a failed fetch is also kept for `LIVE_TTL`.
  - `_run_scan_cycle` with `ThreadPoolExecutor` raising `RuntimeError` leaves `is_scanning` False; `start_scan` whose thread fails to start leaves `is_scanning` False.
  - `archive_and_reset` holds `db.lock` for the whole read-store-reset: monkeypatch `bma_archive._period_dt` with a spy that records `db.lock.locked()`, expect True.
  - Add `/api/bma/comparison?period=month` and `/api/bma/cycle` to `ROUTES`.
  - `count_vehicles` and `traffic_level`: 4 free, 5 and 12 moderate, 13 heavy; a person box is not counted.
- [ ] **Step 2: Run them, see them fail.**
- [ ] **Step 3: Implement.**
  - `get_live_snapshot` keeps one slot (lock, time, value) per `(camid, annotate)`. Start times at `float("-inf")` and use `time.monotonic()`.
  - `/api/bma/stream/{camid}` calls `get_live_snapshot(camid)` instead of its own fetch and YOLO run.
  - `is_scanning = False` in a `finally`; a failed cycle is logged.
  - `archive_and_reset`: one `with self.db.lock`, one connection closed in `finally`. `_meta` and `_set_meta` take the same non-reentrant lock, so call them outside it.
  - Both counting loops and level rules use the two helpers.
  - Wrap the two routes in `cached_json` with keys `("bma/comparison", period)` and `("bma/cycle",)`.
  - Delete `stop_scan`, `generate_live_mjpeg`, `BmaScanner.archive_and_reset`, and `stop_event`, which nothing sets any more.
- [ ] **Step 4: Full suite passes.**
- [ ] **Step 5: Commit** `fix: one shared live fetch per BMA camera, no lost counts at the hourly reset`

### Task 3: Flood report queue, dam counts, small shared helpers

**Files:** Modify `backend/water/user_reports.py`, `backend/water/national_forecast.py`, `backend/core/local_llm.py`, `backend/traffic/flood_route.py`, `backend/traffic/near_traffic.py`, and each file holding `json.loads(text[text.find("{"):text.rfind("}") + 1])`. Test: `tests/test_user_reports.py`, `tests/test_national_forecast_dams.py`, `tests/test_geo.py`, create `tests/test_llm_json.py`.

**Interfaces:** Produces `local_llm.json_object(text) -> dict` (first `{` to last `}`, raises `ValueError`) and `national_forecast.dam_counts(dams) -> {"full_now": int, "full_in_7d": int}`.

- [ ] **Step 1: Failing tests.**
  - Three pending reports, the model answers `"no json"` for the first two and valid JSON for the third: one `_retry_pending()` publishes the third and leaves two pending. When `chat` raises, `_retry_pending()` asks once and stops. `create()` with an unreadable reply still returns status `pending`.
  - `dam_counts` for `full_day` values `0, 0, 3, None` is `{"full_now": 2, "full_in_7d": 1}`.
  - `json_object('x {"a": 1} y') == {"a": 1}`; `json_object("none")` raises `ValueError`.
- [ ] **Step 2: Run them, see them fail.**
- [ ] **Step 3: Implement.**
  - `_check` returns `"unreadable"` when the model answered but not with JSON; the row stays pending. `create` turns that into `pending`. The body of the retry loop moves to `_retry_pending()`, which stops only on `"pending"`.
  - Both prompts in `NationalForecast.analyse` take their dam counts from `dam_counts`. A dam already full is not counted in `full_in_7d`.
  - Replace the plain JSON copies with `json_object`. Leave `helmet_service`, `wrongway_service`, `violation_service` and `flood_cam_service`: they handle a missing object differently.
  - `flood_route.km` and `near_traffic.distance_km` become `from backend.core.geo import flat_km as ...`, same names, same results.
- [ ] **Step 4: Full suite passes.**
- [ ] **Step 5: Commit** `fix: one unreadable AI reply no longer blocks the flood reports behind it`

### Task 4: One base class for the four AI water reports

**Files:** Create `backend/water/ai_report.py`, `tests/test_ai_report.py`. Modify `province_flood.py`, `national_forecast.py`, `north_route.py`, `bkk_districts.py` in `backend/water/`.

**Interfaces:** Consumes `local_llm.json_object`. Produces:

```python
class AiReporter:
    first_wait: int          # seconds before the first refresh
    interval: int            # the module's REFRESH_SECONDS
    ai_max_age: int          # the module's AI_MAX_AGE
    facts_label = "ข้อมูล"     # province_flood: "ข้อมูลน้ำรายจังหวัด", bkk_districts: "ข้อมูลน้ำรายเขต"
    log = None               # the module's logger
    def _ask(self, system, facts, schema, max_tokens) -> dict
    def _write_ai(self, sig, build) -> None    # build() -> dict without model / generated_at / took_s
    def _state(self) -> dict                   # subclass: what _save writes, called with the lock held
    def _save(self) -> None
    def start(self) -> None                    # thread name: the class name
```

- [ ] **Step 1: Failing tests** on a small subclass: the same `sig` inside `ai_max_age` does not call `build`; model off sets `ai_error` to `ยังไม่ได้ตั้งค่าโมเดล AI (LOCAL_LLM_MODEL)`; a `build` that raises keeps the old `ai`, sets `ai_error` and clears `ai_running`; success stores `model`, `generated_at`, `took_s`, the sig, and saves; `_ask` passes `caller=` the subclass's module; `self.ai` may be `None`.
- [ ] **Step 2: Run them, see them fail.**
- [ ] **Step 3: Implement the base class, then move the four classes onto it.** Delete their `_loop`, `_save`, `start` and the shared part of `analyse`. Signatures, prompts, schemas, token limits, saved file keys and `status()` stay exactly as they are.
- [ ] **Step 4: Full suite passes.**
- [ ] **Step 5: Commit** `refactor: the four AI water reports share one base class`

### Task 5: One base class for the helmet and wrong-way patrols

**Files:** Modify `backend/vision/patrol_common.py`, `helmet_service.py`, `wrongway_service.py`. Test: extend `tests/test_patrol_common.py`, `tests/test_yolo_off_callers.py`.

**Interfaces:** Produces `patrol_common.Patrol` with: `_init_db`, `_db`, `_insert`, `_update`, `_paused`, `_budget_ok`, `_agent_reason`, `_note_agent_error(msg, now)`, `_worker`, `_row`, `_decorate`, `_reply_json(text) -> dict` (`{}` when there is no object), `_camera(camid, row)`, `_fresh_snapshot(camid)`, `_resume_pending`, `reanalyse_pending`, `recent`, the shared fields of `status`, the per-camera counts of `cameras`, `_cleanup_loop`. Subclass attributes: `table`, `api`, `bad_verdict`, `verdict_th`, `log`, `_switched_off = False`.

- [ ] **Step 1: Tests first.** Characterise before moving: for both patrols on a temp database, pin the full output of `recent()`, `status()`, `cameras()` and `_row()` for a few rows, and `agent_error` after a 429 and after a 402. These pass before and after. New and failing: the wrong-way `_resume_pending` asks nothing while YOLO is off, like the helmet one (make one pass callable as `_resume_once()`).
- [ ] **Step 2: Run them:** the characterisation passes, the new one fails.
- [ ] **Step 3: Move the shared methods.** Keep in each module what differs: `observe`, `_analyse`, verdict rules, archive labels, model loading. Keep module constants where tests patch them (`ARCHIVE_DIR`, `CACHE_DIR`, `HELMET_MODEL`, `AGENT_MODEL`, `FALLBACK_MODEL`, `COOLDOWN`). `WrongWayPatrol` sets `_switched_off` in `__init__`, `load_models` and `unload_models`.
- [ ] **Step 4: Full suite passes.**
- [ ] **Step 5: Commit** `refactor: helmet and wrong-way patrols share one base class`

### Task 6: Split the water map by source

**Files:** Modify `backend/api/water.py`. Test: create `tests/test_water_map.py`.

- [ ] **Step 1: Tests first.** With the router on a stub `backend.services` and fake sources of one or two items each, pin the whole `/api/water/map` answer (passes before and after). New and failing: when one source raises (try `flood_roads`, `incidents`, `traffy_reports` in turn), the answer is 200 and still has the other sources' points.
- [ ] **Step 2: Run them:** the pinned answer passes, the new one fails.
- [ ] **Step 3: Implement.** One private function per source returning its list of points. A helper `_part(name, fn)` logs a failure and returns `[]`. `water_map` only puts the parts together. `water_service.get_map()` failing still gives 503. The order of the points stays.
- [ ] **Step 4: Full suite passes.**
- [ ] **Step 5: Commit** `refactor: one function per water map source, and one broken source no longer empties the map`

### Task 7: Unused code and web indentation

**Files:** Modify `backend/agents/chat_offline.py`, `backend/bma/bma_events.py`, `backend/core/alert_service.py`, `backend/traffic/rsc_service.py`, `backend/vision/itic_frames.py`, `backend/vision/yolo_detector.py`, `launch/security_check/live.py`, `web/src/lib/api.js`; indentation of `web/src/App.jsx` and `web/src/components/{YoloPage,VideoSlot,AiPage,CityWindow}.jsx`.

- [ ] **Step 1: Delete**, after grepping the whole tree for each name: `ACCIDENT_WORDS`, `TRAFFIC_WORDS`, `DETAIL_TIMEOUT`, `BMA_EVENT_HOURS`, `fetch_radius_points`, `last_round`, `font_title`, `stop_stream`, `ever_client`, `fetchRscPoints`. In `fetchLongdoCameras`, drop the direct call to `traffic.longdo.com`: the server already caches that list and has its own fallback. Keep the fallback to `fetchCameras()`.
- [ ] **Step 2: Commit** `chore: remove unused code`
- [ ] **Step 3: Re-indent** the five files only, with the eslint already installed: from `web/`, `npx eslint --fix --rule '{"indent":["error",2,{"SwitchCase":1}]}' <files>`. `git diff -w --stat` must be empty for them.
- [ ] **Step 4:** `npx vitest run` gives 187 passed, `npx eslint .` is clean, `npx vite build --outDir <temp folder>` succeeds, the Python suite passes.
- [ ] **Step 5: Commit** `style: fix the indentation of five web files`
