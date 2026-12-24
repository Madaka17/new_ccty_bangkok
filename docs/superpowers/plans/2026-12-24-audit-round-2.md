# Audit round 2 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Close every finding left open by the full audit, then check the whole site again until nothing fails.

**Architecture:** Small fixes in the existing modules. No new dependency, no new layer.

**Tech Stack:** FastAPI (Python 3.14), Flask (ENVIRO), React 18 + Vite + Vitest.

**Spec:** the audit findings 14 to 17 and the notes in `2026-12-24-full-audit-fixes.md`; its Global Constraints apply here too.

## Global Constraints

- Everything in Global Constraints of `docs/superpowers/plans/2026-12-24-full-audit-fixes.md`.
- Photo reports stay as the owner decided (629c9c9): published at once, never sent to the external model, whose terms forbid personal data. Do not change `USER_REPORT_AI_PHOTOS`.
- React behaviour must not change: a lint warning is never silenced by making an effect run more often than today.

## Review Focus

- A camera viewer who closes the page before the first picture must free the stream slot.
- A phone from 2020 (Safari 14, Chrome 87) must still run the built page after the Vite upgrade.
- A budget limit of 0 means no call at all.
- An operator's forced re-check still works when the hourly budget is used up.
- ENVIRO's admin page renders without the uptime percentage.

---

### Task 1: Backend and ENVIRO

**Files:** `backend/core/hourly_budget.py`, `backend/vision/{flood_cam,helmet,incident,violation,wrongway}_service.py`, `backend/api/bma.py`, `ENVIRO/server/routes/admin.py`, `ENVIRO/frontend/js/admin.js`, `launch/enviro/lock_accounts.py`, tests beside the existing ones.

- [ ] Step 1: `git cherry-pick -x e29c8c5` (from origin/fix/review-top3): `HourlyBudget.try_spend(now=None) -> bool`, used at each automatic call. Resolve conflicts to this branch's current code. Add a test: 40 threads against a limit of 5 get exactly 5 True.
- [ ] Step 2: cap open MJPEG streams of `/api/bma/stream/{camid}`: 12 in total and 3 per client IP (`BMA_STREAM_MAX`, `BMA_STREAM_PER_IP`), over the cap answers 503 `{"error": "too many viewers"}`. The slot is taken before the response starts and freed exactly once when the response ends, also when the client leaves before the first frame. `840be1f` on origin/fix/review-top3 has `StreamSlots` and `_SlotStreamingResponse` to reuse; do not bring its `LiveCache`, this branch already shares live frames. Use the same client IP helper as the access guard. Tests: the cap, the per-IP cap, release after a normal end, a cancel, and an early disconnect.
- [ ] Step 3: when the page gets that 503 it must show the snapshot or its existing "no picture" state, not a broken image. Check the callers of the stream URL in `web/src`; report what happens and change it only if it breaks.
- [ ] Step 4: ENVIRO `/api/admin/services`: delete `UPTIME_BASELINE` and `uptime_pct` (invented numbers); the page shows the real `process_uptime` only. Fix the tests and other readers of `uptime_pct`.
- [ ] Step 5: `lock_accounts.py` message: a replaced node key is always in `accounts.txt`.
- [ ] Step 6: the ruff hits: B904 (`ENVIRO/server/inputs.py`, `backend/api/weather.py`: `from None`), F841 and F401 under `launch/`, PLE2513 in `launch/yolo_status.py`. `water_service.py` B023: say whether the closure is ever used after its loop turn; bind `z` as a default argument only if it is.
- [ ] Step 7: both Python suites pass. Commit per step.

### Task 2: Web tools and lint

**Files:** `web/package.json`, `web/package-lock.json`, `web/vite.config.js`, the 15 files with an eslint warning.

- [ ] Step 1: vite `^6.4.6`, vitest `^4.1.12`, eslint and @eslint/js `9.39.5`. No runtime dependency changes. Vite 6 keeps the old browser target; confirm `build.target` still resolves to `modules` (es2020, safari14).
- [ ] Step 2: `npm ci`, `npm audit` shows 0 vulnerabilities, `npm test`, `npm run build -- --outDir <scratch>` and `npm run dev` start.
- [ ] Step 3: `npx eslint .` shows 0 warnings with unchanged behaviour. `mapRef` is a ref: add it to the dependency lists. `chart` and `items`: memoise on `data`. Where adding the dependency would rerun the effect more often (`AiPage` ask, `YoloPage` cam, `BmaOverview` tick, `VideoSlot`), keep the list and use an `eslint-disable-next-line` with a one-line reason, unless the warning shows a real bug.
- [ ] Step 4: add `- run: npm run lint -- --max-warnings 0` to the web job in `.github/workflows/tests.yml`. Commit per step.

### Task 3: Wrong numbers and stale answers (traffic, bma)

Found by a second bug hunt; each one was reproduced with a probe. A failing test comes first for every step.

- [ ] Step 1: `backend/bma/bma_archive.py` `comparison()`: a partial current period is compared with the whole previous one (12 h into a day of equal traffic shows -50%). Compare like with like: totals of the previous period, overall and per road, count only cycles up to the same offset from the period start as the newest archived cycle of the current period, plus half a cycle of tolerance. With no current cycle (or no current row for a road) `current_total`, `current_volume`, `diff` and `diff_pct` are None, not 0 and -100%. The chart keeps whole periods. `prev_label` says the partial comparison, e.g. "เมื่อวาน ถึงเวลาเดียวกัน", "สัปดาห์ที่แล้ว ถึงเวลาเดียวกัน", "เดือนที่แล้ว ถึงเวลาเดียวกัน". `BmaComparison.jsx` shows None as its "no data yet" text. Tests: noon, just after midnight, a 31-day month against a 28-day one, a road missing today.
- [ ] Step 2: `backend/traffic/analytics_service.py` black spots: use the points `rsc_service` already loaded (deduplicated, previous and current year, `coarse` ones left out) instead of globbing every year file. Before they are ready the section answers as it does today without points. Check the page text about the years still holds.
- [ ] Step 3: `backend/traffic/area_roads.py` `analyse()`: `_lock` covers only the cache; one lock per (pcode, acode) covers `_build`, so a slow build blocks only its own area. The dict of locks must not grow without bound.
- [ ] Step 4: `backend/traffic/traffic_service.py`: a 200 answer that is not a vector tile (HTML) must not replace the good cached tile: decode before writing, and on failure take the existing stale path. **An empty tile is valid** (571 of 1,779 cached tiles are empty: sea and roadless areas) and stays accepted. When a refresh ends with `total_km == 0` while an earlier summary had roads, keep the earlier summary and its `updated_at` and set `online` False.
- [ ] Step 5: `backend/traffic/guidance_service.py`: AI text is kept with the corridor status it was written for and its time; it is applied only while the status is the same and it is younger than 2 x `AI_INTERVAL`. `ai_mode` says "template" when no card uses AI text.
- [ ] Step 6: `guidance_service.py`: vehicle totals and levels of BMA cameras are used only for cameras in `counted_cameras(...)`; the others still give the place name, with `total` and `level` None.
- [ ] Step 7: `backend/traffic/rsc_service.py`: one daemon loop rebuilds the camera risk every 6 h and 10 min after an error, with the years taken fresh on each run. A failed rebuild keeps the last good points and rows.
- [ ] Step 8: `backend/traffic/road_service.py`: gauge bands follow their published text: 80 is "น้ำมาก", 100 is "ล้นตลิ่ง". Rain and flood depth bands keep `<=`. Check that the other places that rate a gauge against its bank agree at exactly 80 and 100.
- [ ] Step 9: `/api/health`, `/api/bma/comparison` and `/api/bma/drive_d_status`: server paths and file names only for `access_guard.is_trusted(request)`; first check what the page and `launch/` read from them.
- [ ] Step 10: `bma_archive.write_live_snapshot`: road totals count only `counted_cameras(cams, now)`.
- [ ] Step 11: tile routes: answer 204 without a fetch or a file for z outside 0..19 (traffic: 5..12, as in `mapStyle.js`), for x or y outside 0..2^z - 1, and for a tile that does not touch the Thailand box (lat 5 to 21, lng 97 to 106, widened by 3 degrees) when z is above 6. Base tiles of z 0..6 stay open for the whole map view.
- [ ] Step 12: the whole `tests/` suite and `npm test` pass. Commit per step.

### Task 4: Missing or old data must never read as "safe" (water, air, weather)

Rule for every step: no data and old data are shown as "ยังไม่มีข้อมูล" / neutral, never as 0, green or "ปกติ". A failing test comes first for every step.

- [ ] Step 1: `backend/water/flood_service.py`: a reading is stale against the clock, not against the newest reading of the feed, and this is judged when `status()` and `notices()` are read, so items from the disk cache or kept after failed polls go offline too. When no sensor is live, `total` / `sensors` are 0 and the answer carries `stale: true`; counts never list an offline sensor as normal. Check every reader of `status()` and `notices()` (home page, water page, `RoadFloodNotices.jsx`, map layers, alerts, risk, AI prompts) and make each say "no data" then.
- [ ] Step 2: no live sensor counts as "not checked": `flood_route.sensor_spots` raises, so `gather` names the source in `missing`; `cityChecks.waterCheck` falls back to ThaiWater's roads when the BMA `total` is 0 and returns neutral / unknown for flooded roads when neither source has data, while river, rain and storm warnings still show; `flood_agent` says the sensors have no data instead of "0 จุด".
- [ ] Step 3: `backend/water/water_service.py`: a failed flood-road load gives `flood_roads: None`. `chat_offline._flood_reply` and `chat_context` then say there is no data, and "สถานการณ์ปกติ" appears only when the rain zones and the road data are both there. Check `_zone_watch`, `get_map`, `analytics_service`, `web/src` and every other reader for None.
- [ ] Step 4: `backend/water/weather_now.py`: `get()` raises when no entry is at or after `now - 3600`, or when the series was fetched more than 6 h ago; `updated_at` is the fetch time. `outlook()` raises on the same condition. Check that the callers show "no data" on an error.
- [ ] Step 5: `backend/water/province_flood.py` and `national_forecast.py`: an answer without water level rows (province) or without large dams (national) raises before anything is replaced, so the last good picture and its `updated_at` stay and `error` is set.
- [ ] Step 6: `backend/water/north_flow.py`: a station is offline against the clock; with no station online `_headline` is neutral with "ยังไม่มีข้อมูล". Check the page handles tone `neutral`.
- [ ] Step 7: `backend/water/air_service.py`: both loaders raise when the source gives no usable station; items older than `MAX_AGE_H` are dropped when the lists are built, also after an outage.
- [ ] Step 8: `backend/water/bkk_districts.py`: a rain forecast older than 12 h is not used; `rain_next24` and `rain_3d` are None then, the score ignores them, and the page and the AI facts show no figure rather than 0.
- [ ] Step 9: `backend/agents/chat_context.py`: a dam without `storage_pct` leaves the percentage out; `build_context` failing must give the offline answer, not an HTTP error.
- [ ] Step 10: the whole `tests/` suite, `npm test` and the build pass. Commit per step.

### Task 5: Cameras and map

- [ ] Step 1: `backend/vision/vehicle_tracker.py` `update()`: when `frame_t` is earlier than the last one (the stream was reopened and its video clock restarted), forget tracks, passes, flow and the start time, and start ByteTrack again, before the frame is counted. Totals already counted stay. A step back of under 1 s (frame order jitter) does nothing. Test with the probe from the bug hunt: 600 s, then 1 s.
- [ ] Step 2: `backend/vision/yolo_detector.py` `_read_stream`: a failed read right after an open (no good frame since) goes through `fail(...)`, so the camera reads offline and retries wait longer; a failed read after good frames keeps today's quick reconnect. Check `live_streams` / `count_workers` for the same loop.
- [ ] Step 3: `backend/vision/patrol_common.py`: `_resume_pending` survives an exception of `_resume_once` (log and go on). `_worker`: the `_update` in its error path must not end the thread either. Look at the other endless loops in `backend/vision` and `backend/bma` for the same weakness and list them in the report.
- [ ] Step 4: `web/src/components/MapPage.jsx` camera markers: rebuild only when a camera's id, place, risk level or active state changed, so an open popup stays open over the 60 s refresh. The click handlers must still see the newest camera data.
- [ ] Step 5: the whole `tests/` suite, `npm test` and the build pass. Commit per step.
