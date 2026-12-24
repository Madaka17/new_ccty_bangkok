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
