# Remove the Claude and Gemini APIs Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** No server or pipeline code calls the Claude (`anthropic`) or Gemini (`google-genai`) API; the Qwen endpoint behind `LOCAL_LLM_*` / `VISION_LLM_*` is the only AI provider.

**Architecture:** Every module already asks Qwen through `backend/core/local_llm.py` first. This plan deletes the cloud branches after it. What happens without an AI provider stays the same: Thai templates for the write-ups, `pending` / `unchecked` rows for the patrols.

**Tech Stack:** Python 3.14, FastAPI, pytest, React (vitest, eslint).

**Spec:** The user's request of 2026-12-29: "ช่วยลบ api claude กับ api gemini ให้หน่อย เพราะไม่ได้ใช้" (remove the Claude API and the Gemini API, they are not used). There is no separate spec document.

## Global Constraints

- Branch `chore/remove-cloud-ai`, one commit per task, no push. Commit messages end with `Co-Authored-By: Claude Opus 5.6 <noreply@anthropic.com>`.
- Remove these settings from the code: `GEMINI_API_KEY`, `GOOGLE_API_KEY`, `GEMINI_MODEL`, `GEMINI_VISION_MODEL`, `GEMINI_VISION_FALLBACK`, `ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN`, `CLAUDE_VISION_MODEL`, `HELMET_AGENT`, `HELMET_AGENT_MODEL`, `VISION_AGENT`, `WRONGWAY_AGENT_MODEL`, `ROAD_AI_MODEL`, `FLOOD_AI_MODEL`.
- Keep the API value `agent=cloud` of `/api/helmet/*` and `/api/wrongway/*`: the web pages send it, and it means "ask the AI agent" (Qwen).
- Keep old `gemini` / `claude` values in the `source` column of `helmet_checks` and `wrongway_checks`. No database change.
- Do not touch: the Claude usage page of the desk panel (`device/`), old files in `docs/superpowers/`, the Claude Code notes in `docs/MIGRATE_MACHINE.md`, `.github/`.
- Existing comments that are still true stay as they are.
- Test environment: a venv outside the repository, installed as in `.github/workflows/tests.yml`. Run the whole suite before Task 1 and record the failures that exist already.

## Review Focus

1. A server whose `.env` still has `VISION_AGENT=cloud` or `HELMET_AGENT=cloud`: the setting is ignored and Qwen answers (Tasks 2 and 3).
2. A server whose `.env` still has a Gemini or Claude key and a blank `VISION_LLM_MODEL`: no provider and no cloud call (Task 2).
3. Qwen is off or fails: the write-ups use the template, and a suspected no-helmet or wrong-way check stays `pending` (existing tests, plus Task 1).
4. A clean install without the two SDKs: a package that only they pulled in, such as `httpx2` for FastAPI's `TestClient`, is still installed (Task 4).
5. Old `helmet_checks` rows with `source` = `gemini`: the list still returns them (Task 3).

---

### Task 1: Text write-ups use Qwen or the template

**Files:**
- Modify: `backend/traffic/guidance_service.py`, `backend/traffic/road_service.py`, `backend/water/flood_service.py`
- Test: `tests/test_guidance_ai_gate.py`, create `tests/test_ai_provider.py`

**Interfaces:**
- Produces: `_ask(prompt) -> (dict, str | None)` in the road and flood services, unchanged: `({}, None)` when `local_llm.default.enabled()` is False. `GuidanceService` has no `client` and no `_gemini`.

- [ ] **Step 1: Write the tests** in `tests/test_ai_provider.py`. Build the road and flood objects with `Class.__new__(Class)`, since `_ask` needs no state:
  - `test_road_ask_without_qwen_gives_nothing` and `test_flood_ask_without_qwen_gives_nothing`: set `GEMINI_API_KEY=k`, make `local_llm.default.enabled` return False, assert `_ask("p") == ({}, None)`.
  - `test_guidance_without_qwen_keeps_the_template`: `enabled` returns False and `chat` raises; after `_ai_refresh([item])`, `_ai_text == {}`.
  - `test_no_cloud_sdk_in_the_text_services`: the three source files contain none of `genai`, `gemini`, `anthropic` (case ignored).
- [ ] **Step 2: Run** `python -m pytest -q tests/test_ai_provider.py`. Expected: the source-file test fails.
- [ ] **Step 3: Remove the cloud code** from the three services: the SDK imports, `gemini_client`, `GEMINI_MODEL` / `AI_MODEL`, `_client`, `_gemini`, `_ai_client`, `self.client` and the branches after Qwen. `_ai_refresh` returns early when `local_llm.default.enabled()` is False; its mode stays `"qwen"`. Correct the docstrings and comments that name Gemini.
- [ ] **Step 4: Update** `tests/test_guidance_ai_gate.py`: drop the `_gemini` patch.
- [ ] **Step 5: Run** `python -m pytest -q tests/test_ai_provider.py tests/test_guidance_ai_gate.py`. Expected: PASS.
- [ ] **Step 6: Commit** `refactor(ai): text write-ups use Qwen only`.

### Task 2: Incident and live-violation checks use Qwen only

**Files:**
- Modify: `backend/vision/incident_service.py`, `backend/vision/violation_service.py`, the comment at `backend/services.py:122`
- Test: `tests/test_ai_provider.py`, `tests/test_small_fixes.py`

**Interfaces:**
- Produces: `IncidentManager._client() -> ("qwen", local_llm.vision)` when `local_llm.vision.enabled()`, else `(None, None)`. `.provider` and `.client` keep their names, because the patrols and the violation monitor read them.

- [ ] **Step 1: Write the tests:**
  - `test_vision_agent_setting_is_ignored`: `VISION_AGENT=cloud` in the environment, vision enabled, `_client() == ("qwen", local_llm.vision)`; also assert that `incident_service` has no attribute `VISION_AGENT`.
  - `test_cloud_keys_give_no_provider`: `GEMINI_API_KEY=k`, `ANTHROPIC_API_KEY=k`, vision disabled, `_client() == (None, None)`.
- [ ] **Step 2: Run** the two tests. Expected: FAIL.
- [ ] **Step 3: Remove the cloud code:** in `incident_service.py` the SDK imports, `VISION_AGENT`, `CLAUDE_MODEL`, `GEMINI_MODEL`, `_ask_claude`, the Gemini and Claude branches and imports that become unused (such as `base64`). The "no provider" log line names only `VISION_LLM_MODEL`. In `violation_service.py`, `_ask` becomes the one `look(...)` call. Correct the docstrings.
- [ ] **Step 4: Delete** `test_incident_blank_keys_mean_no_vision_provider` from `tests/test_small_fixes.py`; the new test replaces it. Remove its imports if they are now unused.
- [ ] **Step 5: Run** `python -m pytest -q tests/test_ai_provider.py tests/test_small_fixes.py tests/test_incident_budget.py tests/test_violation_helmet_budget.py tests/test_longdo_history.py`. Expected: PASS.
- [ ] **Step 6: Commit** `refactor(vision): incident and violation checks use Qwen only`.

### Task 3: Helmet and wrong-way patrols use Qwen only

**Files:**
- Modify: `backend/vision/patrol_common.py`, `backend/vision/helmet_service.py`, `backend/vision/wrongway_service.py`, the docstring at `backend/api/patrols.py:41`
- Test: `tests/test_patrol_common.py`, `tests/test_patrol_db_write_wait.py`

**Interfaces:**
- Consumes: `IncidentManager.provider` / `.client` from Task 2.
- Produces: `HelmetPatrol.provider() -> "qwen" | None` from `local_llm.vision.enabled()`. `Patrol._agent_model()` returns `local_llm.vision.model`, or None without a provider. `ask_cloud_vision` and the `gemini_model` properties no longer exist.

- [ ] **Step 1: Write the tests** in `tests/test_patrol_common.py`:
  - `test_helmet_ask_uses_qwen` and `test_wrongway_ask_uses_qwen`: with `local_llm.vision.look` faked, `_ask(b"jpg", "ctx")` returns its reply and passes a timeout of 40 seconds.
  - `test_helmet_agent_setting_is_ignored`: vision enabled, `provider() == "qwen"`, and the module has no attribute `HELMET_AGENT`.
  - `test_old_cloud_rows_are_still_listed`: insert a helmet row with source `gemini`; `recent()` returns it with that source.
- [ ] **Step 2: Run** `python -m pytest -q tests/test_patrol_common.py`. Expected: the `HELMET_AGENT` test fails.
- [ ] **Step 3: Remove the cloud code:** `ask_cloud_vision`, `gemini_model`, `HELMET_MODEL`, `HELMET_AGENT`, both `FALLBACK_MODEL`, `AGENT_MODEL` and the Claude default in `_agent_model`. Both `_ask` methods make only the `look(...)` call. The messages at `helmet_service.py:379` and `wrongway_service.py:591` become `ไม่มีโมเดล AI (Qwen)`. Correct the docstrings.
- [ ] **Step 4: Update the old tests:** delete those that test only the cloud path (`FakeModels`, `_vision`, the fallback, overload, re-raise, Claude and `ask_cloud_vision` tests). Where a remaining test uses `"gemini"` or `"claude"` only as a provider name, use `"qwen"`.
- [ ] **Step 5: Run** `python -m pytest -q tests/test_patrol_common.py tests/test_patrol_db_write_wait.py tests/test_hourly_budget_atomic.py tests/test_yolo_off_callers.py`. Expected: PASS.
- [ ] **Step 6: Commit** `refactor(patrol): helmet and wrong-way checks use Qwen only`.

### Task 4: Remove the shared client, the packages and the settings

**Files:**
- Delete: `backend/core/gemini.py`, `tests/test_gemini_client.py`
- Modify: `backend/core/local_llm.py` (`note_cloud`), `tests/test_local_llm_usage.py`, `local/pipeline/collect_helmet_dataset.py`, `requirements.txt`, `constraints.txt`, `launch/test/start.bat`, `launch/{pi,pc,hpmint}/bkk-test.service`, `launch/ai_status.py`, `server.py:34`, `backend/core/access_guard.py:12`, `web/src/components/HelmetPage.jsx`, `web/src/components/WrongWayPage.jsx`, `README.md`, `docs/DEVELOPER.md`
- Test: `tests/test_ai_provider.py`

**Interfaces:**
- Consumes: Tasks 1 to 3 removed every caller of `gemini_client` and `note_cloud`.
- Produces: `make_vision() -> (str, Callable[[bytes], str])` in `collect_helmet_dataset.py` returns `("qwen", ask)` through `local_llm.vision.look`, or exits with a message that names `VISION_LLM_MODEL`.

- [ ] **Step 1: Replace** the source-file test of Task 1 with `test_no_cloud_ai_left`: no `.py` file in `backend/`, `launch/` or `local/pipeline/`, nor `server.py` or `requirements.txt`, contains `genai`, `gemini` or `anthropic` (case ignored). Allow only the old `source` values in the two table schema comments.
- [ ] **Step 2: Run** it. Expected: FAIL, with a list of files.
- [ ] **Step 3: Remove the Python code** listed above, with the two `note_cloud` tests.
- [ ] **Step 4: Check the packages.** In the test venv, read `Required-by` of every package that `anthropic` and `google-genai` require. Remove `anthropic` and `google-genai` from both files, and from `constraints.txt` the packages that nothing else needs. If the server or the tests import a package that only these two pulled in, add it to `requirements.txt` with its current pin.
- [ ] **Step 5: Clean the launch files:** remove the blank Gemini, Google and Anthropic key lines, and correct the count "these four lines" in `start.bat`. Keep the `*_LLM_MODEL` lines that switch AI off on the test server.
- [ ] **Step 6: Correct the web banners.** Helmet page: set `VISION_LLM_MODEL` in `.env`, or put `helmet_det.pt` in `weights`. Wrong-way page: set `VISION_LLM_MODEL` in `.env`.
- [ ] **Step 7: Correct the docs.** `README.md`: the diagram says `Qwen`, and the `GEMINI_API_KEY` line goes. `docs/DEVELOPER.md`: remove the cloud settings and state the order as Qwen, then the offline text. Keep the other settings in that block.
- [ ] **Step 8: Verify in a new venv** installed from the edited requirements, as CI does: `python -m pytest -q tests`. Expected: no failure that was not there before Task 1. In `web/`: `npm ci`, `npm test`, `npm run lint -- --max-warnings 0`, `npm run build`. Expected: all pass.
- [ ] **Step 9: Commit** `chore(ai): remove the Gemini and Claude SDKs, settings and docs`.

## After the merge (by the operator, on the server)

1. Check that `VISION_LLM_MODEL` or `LOCAL_LLM_MODEL` is set in the production `.env`. Without either, the default is `qwen3.5-4b` at `http://localhost:1234/v1`.
2. Delete the settings listed under Global Constraints from `.env`.
3. Revoke the old keys in Google AI Studio and the Claude Console.
4. Restart the server and check `launch\ai_status.bat`.
