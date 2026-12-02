# Desk Panel (ESP32 CYD, 3 pages) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** An ESP32 "Cheap Yellow Display" on the desk shows three pages (Claude usage, BKK SmartStreet status, gold price), all read from one JSON on the Pi.

**Architecture:** The Pi service `pistats` (:9101) gains `POST /usage` (the PC posts Claude usage with a shared token) and `GET /desk` (everything for the panel). Background threads on the Pi check services/sites every 60 s and gold every 300 s. The panel firmware polls `/desk` every 10 s and draws; pure parsing/paging logic is unit-tested on the host.

**Tech Stack:** Python 3 stdlib (Pi, must run on Python 3.11); Python + pytest (PC, `claude-monitor`); PlatformIO, Arduino-ESP32, TFT_eSPI, XPT2046_Touchscreen, ArduinoJson 7, WiFiManager (panel); PowerShell + System.Drawing (Thai label bitmaps).

**Spec:** `docs/superpowers/specs/2026-12-02-desk-panel-design.md` (in this worktree).

## Global Constraints

- BKK work happens only in worktree `E:\new_ccty_bangkok-deskpanel`, branch `feat/desk-panel`. Never touch `E:\new_ccty_bangkok` (production checkout). Stage exact paths only, never `git add -A` / `git add .`. Local commits only, no push.
- `claude-monitor` work happens in `C:\Users\user\Desktop\claude-monitor` on a new branch `feat/desk-push` from `main`. No push.
- Pi code: stdlib only, Python 3.11 compatible (no 3.12+ syntax). Tests: `python -m pytest -q tests/test_pistats.py tests/test_desk.py` from the worktree root.
- claude-monitor tests: `python -m pytest -q --ignore=tests/test_studio.py --ignore=tests/test_studio_panels.py --ignore=tests/test_studio_targets.py` (PySide6 is not installed).
- PlatformIO: `E:\new_ccty_bangkok\local\pio\.venv\Scripts\pio.exe` (not on PATH). Build: `<pio> run -d device/deskpanel -e cyd`. Host tests: `<pio> test -d device/deskpanel -e native`.
- Pi address `192.168.1.109`, port `9101`. Panel polls every 10 s. Pi checks status every 60 s, gold every 300 s. Tap = next page; 30 s without a tap = next page. Stale when data age > 900 s.
- Times shown are Bangkok time, UTC+7 (fixed offset, no zoneinfo needed).
- Never flash the panel, deploy to the Pi or restart the ClaudeMonitor service inside a task. Task 7 does that, after the user says yes.
- Never read or log `~/.claude/.credentials.json`.

## Review Focus

1. `POST /usage` with a wrong or missing token, a body over 4096 bytes, or bad JSON: answer 403 / 413 / 400 and keep the old usage (Task 2 test `test_post_usage_rejects`).
2. goldtraders.or.th down or returning odd JSON: keep the last good gold with a growing `age_s`, never crash the thread (Task 2 test `test_gold_failure_keeps_last`).
3. `docker` or `systemctl` missing, failing or timing out: those items count as down, the checker keeps running (Task 2 test `test_status_command_failure_marks_down`).
4. The Pi does not answer the panel (Wi-Fi drop, Pi reboot): panel shows `Pi offline`, LED red, keeps last values in grey, recovers by itself (Task 4 tests `test_alarm_when_unreachable`, `test_stale_after_900`).
5. The Pi is down while the PC posts: the SmallTV frame push is not affected, no exception leaves `tick`, retry at most once per 60 s (Task 3 test `test_desk_failure_does_not_break_tick`).

---

### Task 1: Pi desk logic (pure functions)

**Files:**
- Create: `device/pistats/desk.py`
- Test: `tests/test_desk.py` (load the module with `importlib.util.spec_from_file_location`, same as `tests/test_pistats.py`)

**Interfaces:**
- Produces (all in `desk.py`):
  - `UNITS: tuple[tuple[str, str], ...]` = (unit, label): `("bkk-production","production"), ("bkk-enviro","enviro"), ("bkk-monitor-web","mon-web"), ("bkk-monitor-collector","mon-collect"), ("bkk-camera-status","camera"), ("line-bot","line-bot"), ("cloudflared","tunnel"), ("view-port-agent","viewport"), ("pistats","pistats")`
  - `CONTAINERS` = `("thai-ocr","ocr"), ("openplot-api","op-api"), ("openplot-web","op-web")`
  - `SITES` = `("https://bkksmartstreet.com","web"), ("https://bkksmartstreet.com/enviro","web-enviro"), ("https://ocr.bkksmartstreet.com","web-ocr"), ("https://openplot.bkksmartstreet.com","web-openplot")`
  - `TZ = timezone(timedelta(hours=7))`, `MAX_USAGE_BODY = 4096`
  - `parse_systemctl(text: str, units: list[str]) -> dict[str, bool]` — output of one `systemctl is-active u1 u2 ...` call, one line per unit in order; `"active"` is up; missing lines are down.
  - `parse_docker_ps(text: str) -> set[str]` — lines `"<name> <status>"` from `docker ps --format "{{.Names}} {{.Status}}"`; a name counts when its status starts with `Up`.
  - `site_ok(code: int | None) -> bool` — `code is not None and code < 400`.
  - `build_status(units: dict[str,bool], running: set[str], sites: dict[str,bool], at: datetime) -> dict` → `{"ok": bool, "up": int, "total": 16, "items": [{"name": label, "ok": bool}, ...], "hm": "HH:MM"}`; item order UNITS, CONTAINERS, SITES; a key missing from an input dict is down.
  - `parse_gold(data: dict) -> dict` → `{"buy": int, "sell": int, "change": int, "spot": float, "rate": float, "hm": "HH:MM"}` from `bL_BuyPrice`, `bL_SellPrice`, `priceChangeFromPrevDayLast`, `goldSpot`, `bahtPerUSD`, `asTime` (`"2026-12-02T16:51:00"`, already Bangkok time). Raises `ValueError` on a missing or non-numeric field.
  - `validate_usage(body: bytes) -> dict` — raises `ValueError` unless: len ≤ 4096; a JSON object with exactly keys `five_hour`, `seven_day`, `pet`, `age_s`; each window `{"pct": number 0..1000 or null, "resets_at": ISO-8601 string with offset or null}`; `pet` null or `{"name": str 1..16, "stage": "egg"|"baby"|"teen"|"adult"}`; `age_s` int 0..86400 (bool is not int). Returns the parsed dict.
  - `format_usage(posted: dict, age_s: int, now: datetime) -> dict` → `{"h5": {"pct": int|None, "reset": "HH:MM"|None}, "d7": {"pct": int|None, "reset": "HH:MM"|None, "dow": int|None}, "pet": "Byte: baby" | "", "hm": "HH:MM", "age_s": age_s}`. pct rounds half up (`6.5 → 7`). `dow` is 0=Sunday..6=Saturday in UTC+7 (`isoweekday() % 7`). `hm` = `now - age_s` in UTC+7.
  - `token_ok(header: str | None, expected: str) -> bool` — `hmac.compare_digest`; always False when `expected` is empty or header is None.

- [ ] **Step 1: Write failing tests** in `tests/test_desk.py`, at least:
  - `test_parse_systemctl`: `parse_systemctl("active\ninactive\n", ["a","b","c"]) == {"a": True, "b": False, "c": False}`
  - `test_parse_docker_ps`: `"thai-ocr Up 17 hours\nopenplot-api Exited (1) 2 min ago\n"` → `{"thai-ocr"}`
  - `test_site_ok`: 200, 301, 302 True; 404, 502, None False
  - `test_build_status_all_ok`: everything up → `ok True, up 16, total 16`, `items[0] == {"name":"production","ok":True}`, `items[-1]["name"] == "web-openplot"`, `hm == "17:03"` for `at = datetime(2026,12,2,10,3,tzinfo=timezone.utc)`
  - `test_build_status_missing_is_down`: empty `sites` → `ok False, up 12`
  - `test_parse_gold`: the sample from the spec (`bL_BuyPrice 58300.00` …) → `{"buy":58300,"sell":58500,"change":-50,"spot":3624.0,"rate":34.09,"hm":"16:51"}`
  - `test_parse_gold_bad`: `{}` and `{"bL_BuyPrice": "x", ...}` raise ValueError
  - `test_validate_usage_ok` and `test_validate_usage_rejects` (parametrized: 4097-byte body, `b"[]"`, extra key, pct 2000, pct `true`, stage `"dragon"`, `age_s` `-1`, resets_at `"tomorrow"`, `b"\xff"`)
  - `test_format_usage`: five_hour `{"pct": 6.5, "resets_at": "2026-12-02T14:30:00+00:00"}`, seven_day `{"pct": 20.0, "resets_at": "2026-12-06T05:00:00+00:00"}`, pet Byte/baby, age 30, now `2026-12-02T10:03:30Z` → `h5 == {"pct":7,"reset":"21:30"}`, `d7 == {"pct":20,"reset":"12:00","dow":0}` (Sunday), `pet == "Byte: baby"`, `hm == "17:03"`
  - `test_format_usage_nulls`: pct null and resets_at null → `None` values, pet null → `""`
  - `test_token_ok`: `("abc","abc")` True; `("abd","abc")`, `(None,"abc")`, `("","")` False
- [ ] **Step 2: Run** `python -m pytest -q tests/test_desk.py` → FAIL (module missing)
- [ ] **Step 3: Implement `device/pistats/desk.py`** (stdlib only; `datetime.fromisoformat` handles the offsets on 3.11).
- [ ] **Step 4: Run** `python -m pytest -q tests/test_pistats.py tests/test_desk.py` → all PASS
- [ ] **Step 5: Commit** `git add device/pistats/desk.py tests/test_desk.py` then `git commit -m "feat(pistats): desk panel status, gold and usage helpers"`

### Task 2: Pi endpoints and background checks

**Files:**
- Modify: `device/pistats/pistats.py` (handler routes, new classes, `main`)
- Modify: `device/pistats/pistats.service` (add `EnvironmentFile=-/mnt/ssd/device/pistats/desk.env` under `[Service]`; update `Description` to mention `/desk`)
- Modify: `.gitignore` (add `device/pistats/desk.env`)
- Modify: `device/README.md` (short "Desk panel" section: endpoints, token file, JSON shape)
- Test: `tests/test_pistats.py` (add tests; keep the existing ones). `pistats.py` does `import desk`; the test inserts `device/pistats` into `sys.path` before loading it.

**Interfaces:**
- Consumes: everything from Task 1.
- Produces:
  - `class DeskState(clock=time.monotonic)`: `set_usage(posted: dict) -> None` (stores it with the receive time), `set_status(status: dict) -> None`, `set_gold(gold: dict) -> None`, `snapshot(now: datetime, pi: dict | None) -> dict`. Thread-safe (one lock).
  - `snapshot` returns `{"usage": format_usage(posted, posted["age_s"] + seconds since receive, now) | None, "status": {**status, "age_s": int} | None, "gold": {**gold, "age_s": int} | None, "pi": {"temp_c", "cpu", "ram", "uptime_s"} | None}`.
  - `check_status(run=subprocess.run, get_code=http_code, now=datetime.now) -> dict` — one `systemctl is-active` call with all units, one `docker ps --format "{{.Names}} {{.Status}}"` call, one `get_code(url)` per site; each subprocess call has `timeout=10`; any `OSError` / `subprocess.SubprocessError` makes that group all down. Returns `build_status(...)`.
  - `http_code(url: str, timeout: float = 8) -> int | None` — GET with a `urllib` opener whose redirect handler does not follow redirects, so 301/302 come back as the code; `HTTPError.code` is returned; network errors return None. Header `User-Agent: deskpanel/1.0`.
  - `fetch_gold(get_json=...) -> dict` — `parse_gold` of `https://www.goldtraders.or.th/api/GoldPrices/Latest`, timeout 10, same User-Agent.
  - `run_every(seconds: float, job: Callable[[], dict], store: Callable[[dict], None]) -> None` loop: call job, store on success, print and keep the old value on any exception, sleep.
  - Routes: `GET /desk` → 200 JSON `snapshot(...)` (pi from the existing `Sampler.latest()` when fresh, else None), `Cache-Control: no-store`. `POST /usage` → token from header `X-Desk-Token` vs env `DESK_TOKEN` (read once in `main`); 403 when `token_ok` is False; 413 when `Content-Length` > 4096 (do not read the body); 400 when `validate_usage` raises; 204 on success. `GET /stats` unchanged.
  - `make_handler(sampler, desk=None, token="")` keeps working with one argument for the old tests.

- [ ] **Step 1: Write failing tests** in `tests/test_pistats.py` (serve `ThreadingHTTPServer(("127.0.0.1", 0), make_handler(...))` in a thread; use `urllib.request`):
  - `test_desk_empty`: fresh `DeskState` → `GET /desk` 200 and `{"usage": None, "status": None, "gold": None, "pi": ...}` keys present
  - `test_post_usage_then_desk`: POST a valid body with the right token → 204; `/desk` usage `h5.pct` equals the posted value
  - `test_post_usage_rejects` (parametrized): no token → 403; wrong token → 403; server token `""` → 403; `Content-Length` 5000 → 413; body `b"{"` → 400; after all of them `/desk` usage is still the earlier good one
  - `test_snapshot_ages`: fake clock; `set_gold` at t=0, snapshot at t=120 → `gold.age_s == 120`; usage posted with `age_s` 30, snapshot 60 s later → `usage.age_s == 90`
  - `test_status_command_failure_marks_down`: `run` raising `FileNotFoundError` for docker and `subprocess.TimeoutExpired` for systemctl, `get_code` returning 200 → `up == 4`, `ok False`, no exception
  - `test_gold_failure_keeps_last`: `run_every`'s single iteration helper (factor the loop body into `run_once(job, store) -> bool`) with a job raising `ValueError` → returns False and `store` not called
- [ ] **Step 2: Run** `python -m pytest -q tests/test_pistats.py` → new tests FAIL
- [ ] **Step 3: Implement** in `pistats.py`; `main` starts the status thread (60 s) and the gold thread (300 s) as daemons and reads `DESK_TOKEN` from the environment (empty → `/usage` always 403, print one warning).
- [ ] **Step 4: Run** `python -m pytest -q tests/test_pistats.py tests/test_desk.py` → all PASS (no live run on Windows: the sampler needs `/proc`).
- [ ] **Step 5: Commit** exact paths: `device/pistats/pistats.py device/pistats/pistats.service .gitignore device/README.md tests/test_pistats.py`, message `feat(pistats): GET /desk and POST /usage for the desk panel`

### Task 3: PC posts Claude usage to the Pi (claude-monitor)

Work in `C:\Users\user\Desktop\claude-monitor`, first `git switch -c feat/desk-push`.

**Files:**
- Create: `monitor/desk.py`
- Modify: `monitor/service.py` (`tick` and `__init__`)
- Modify: `.gitignore` (add `desk.json`)
- Modify: `README.md` (one short section "Desk panel push": file `desk.json`, its two keys, off when the file is missing)
- Test: `tests/test_desk.py`

**Interfaces:**
- Consumes: `monitor.usage.Usage`/`Window`, `monitor.pet.STAGES`, `monitor.pet.stage_of`.
- Produces:
  - `@dataclass(frozen=True) class DeskSettings: url: str; token: str`
  - `class DeskError(Exception)`
  - `load_desk(path: Path) -> DeskSettings | None` — `desk.json` next to `config.json`: `{"url": "http://192.168.1.109:9101/usage", "token": "<hex>"}`. Missing file, bad JSON, url not starting with `http://`, or empty token → None (log one warning for a present-but-bad file). Settings live in their own file so the settings page never sees or drops the token.
  - `build_payload(usage: Usage, fetched_at: datetime, now: datetime, pet_name: str, pet_xp: int | None) -> dict` → `{"five_hour": {"pct": float|None, "resets_at": iso|None}, "seven_day": {...}, "pet": {"name": pet_name, "stage": STAGES[stage_of(pet_xp)]} or None when pet_xp is None, "age_s": int(max(0, (now - fetched_at).total_seconds()))}`
  - `post_usage(settings: DeskSettings, payload: dict, timeout: float = 3) -> None` — urllib POST JSON with header `X-Desk-Token`; any non-2xx or network error raises `DeskError`.
  - In `Monitor`: `self.desk_path = <config dir>/desk.json`, `self._desk_sent_for: datetime | None`, `self._desk_tried_at: datetime | None`; new method `_post_desk(now: datetime) -> None` called in `tick` right after `self._fetch(now)`, inside its own `try/except Exception` that only logs. It posts when the state has usage and `fetched_at != _desk_sent_for`, and not more than once per 60 s after a failure. Settings are re-read with `load_desk` on each attempt (file is tiny), so adding `desk.json` needs no restart.

- [ ] **Step 1: Write failing tests** in `tests/test_desk.py`:
  - `test_load_desk_missing_and_bad` (missing → None; `{"url":"ftp://x","token":"a"}` → None; `{"url":"http://h/usage","token":""}` → None; good → `DeskSettings`)
  - `test_build_payload`: Usage(5h 6.0 resets `2026-12-02T14:30:00+00:00`, 7d None/None), fetched 12 s before now, pet xp 40 → `five_hour == {"pct": 6.0, "resets_at": "2026-12-02T14:30:00+00:00"}`, `seven_day == {"pct": None, "resets_at": None}`, `pet == {"name": "Byte", "stage": "baby"}`, `age_s == 12`
  - `test_post_usage_sends_token`: local `http.server` on port 0 records headers/body → header `X-Desk-Token` equals the token, body parses to the payload
  - `test_post_usage_error`: server answers 403 → `DeskError`; closed port → `DeskError`
  - `test_desk_failure_does_not_break_tick`: build a `Monitor` the way existing service tests do (or monkeypatch `_fetch`, `push_frame`, `render`), make `post_usage` raise `DeskError` → `tick` returns, `push_frame` still called, a second tick 30 s later does not call `post_usage` again, one 61 s later does
  - `test_desk_posts_once_per_fetch`: same `fetched_at` over two ticks → one post
- [ ] **Step 2: Run** `python -m pytest -q tests/test_desk.py` → FAIL
- [ ] **Step 3: Implement** `monitor/desk.py` and the `service.py` hook.
- [ ] **Step 4: Run** the full claude-monitor suite (command in Global Constraints) → all PASS
- [ ] **Step 5: Commit** `git add monitor/desk.py monitor/service.py .gitignore README.md tests/test_desk.py`, message `feat: post Claude usage to the Pi for the desk panel`

### Task 4: Panel firmware project, data model and paging logic (host-tested)

**Files:**
- Create: `device/deskpanel/platformio.ini`
- Create: `device/deskpanel/src/model.h`, `device/deskpanel/src/model.cpp`
- Create: `device/deskpanel/src/logic.h`, `device/deskpanel/src/logic.cpp`
- Create: `device/deskpanel/src/main.cpp` (placeholder `setup`/`loop` so `cyd` builds; Task 6 replaces it)
- Test: `device/deskpanel/test/test_model/test_model.cpp`, `device/deskpanel/test/test_logic/test_logic.cpp` (Unity)

**platformio.ini:**
- `[env:cyd]`: `platform = espressif32@6.9.0`, `board = esp32dev`, `framework = arduino`, `monitor_speed = 115200`, `upload_port = COM4`, `lib_deps = bodmer/TFT_eSPI@2.5.43, bblanchon/ArduinoJson@7.4.3, tzapu/WiFiManager@2.0.17, paulstoffregen/XPT2046_Touchscreen` (pin the version the registry resolves), build_flags: `-D USER_SETUP_LOADED=1 -D ILI9341_2_DRIVER=1 -D TFT_WIDTH=240 -D TFT_HEIGHT=320 -D USE_HSPI_PORT=1 -D TFT_MISO=12 -D TFT_MOSI=13 -D TFT_SCLK=14 -D TFT_CS=15 -D TFT_DC=2 -D TFT_RST=-1 -D TFT_BL=21 -D TFT_BACKLIGHT_ON=HIGH -D SPI_FREQUENCY=55000000 -D SPI_READ_FREQUENCY=20000000 -D LOAD_GLCD=1 -D LOAD_FONT2=1 -D LOAD_FONT4=1 -D LOAD_FONT7=1 -D SMOOTH_FONT=0`
- `[env:native]`: `platform = native`, `lib_deps = bblanchon/ArduinoJson@7.4.3`, `build_src_filter = +<model.cpp> +<logic.cpp>`, `test_build_src = yes` (same as `device/smalltv/platformio.ini`)

**Interfaces (model.h / logic.h — no Arduino headers, so they build natively):**
```cpp
struct Win { int pct; char reset[6]; int8_t dow; };          // pct -1 = none, reset "" = none, dow -1 = none
struct Item { char name[16]; bool ok; };
struct DeskData {
  bool hasUsage; Win h5, d7; char pet[24]; char usageHm[6]; int32_t usageAge;
  bool hasStatus; bool ok; uint8_t up, total, nItems; Item items[20]; char statusHm[6]; int32_t statusAge;
  bool hasGold; long buy, sell, change; float spot, rate; char goldHm[6]; int32_t goldAge;
  bool hasPi; float tempC; float cpu, ram; uint32_t uptimeS;   // tempC NAN when null
};
bool parseDesk(const char* json, size_t len, DeskData& out);   // false on bad JSON; null sections → has* false; >20 items truncated
void fmtThousands(long v, char* buf, size_t n);                // 58300 → "58,300", -1250 → "-1,250"
void fmtUptime(uint32_t s, char* buf, size_t n);               // 2700 → "45m", 68400 → "19h", 273600 → "3d 4h"
bool isStale(int32_t ageS, uint32_t sincePollS);               // ageS + sincePollS > 900
bool alarmOf(const DeskData& d, bool piReachable);             // !piReachable || !d.hasStatus || !d.ok
struct Pager {                                                 // pages 0 usage, 1 status, 2 gold
  int page = 0; uint32_t lastChangeMs = 0; bool lastAlarm = false;
  void onTap(uint32_t nowMs);                                  // next page, wraps 2 → 0
  void tick(uint32_t nowMs, bool alarm);                       // alarm rising edge → page 1;
                                                               // idle ≥ 30000 ms → next page, or page 1 while alarm
};
```
Both `onTap` and every page change in `tick` set `lastChangeMs = nowMs`. Use `millis()`-wrap-safe subtraction (`nowMs - lastChangeMs`).

- [ ] **Step 1: Write failing tests**:
  - `test_parse_full`: JSON with all four sections (use the `/desk` shape from Task 2: `usage.h5.pct 7`, `usage.d7.dow 0`, `status.items` 16 entries, `gold.buy 58300`, `pi.temp_c 51.6`) → fields filled
  - `test_parse_nulls`: `{"usage":null,"status":null,"gold":null,"pi":null}` → all `has*` false
  - `test_parse_null_pct_and_temp`: `h5.pct null` → `-1`; `pi.temp_c null` → `isnan`
  - `test_parse_bad_json`: `"{"` → false
  - `test_fmt_thousands` (58300, -50, 0, -1250, 1234567), `test_fmt_uptime` (values above)
  - `test_stale_after_900`: `isStale(800, 100)` false, `isStale(800, 101)` true
  - `test_alarm_when_unreachable`: unreachable → true; reachable with `ok` true → false; `hasStatus` false → true
  - `test_pager_tap_wraps`, `test_pager_auto_advance_30s` (29999 ms no change, 30000 ms next), `test_pager_alarm_jumps_to_status` (on page 2, alarm rises → page 1; tap → page 2; 30 s idle with alarm still on → page 1), `test_pager_millis_wrap` (`lastChangeMs = 0xFFFFF000`, now `0x00006000` → advanced)
- [ ] **Step 2: Run** `<pio> test -d device/deskpanel -e native` → FAIL
- [ ] **Step 3: Implement** `model.cpp` (ArduinoJson `JsonDocument`, `strlcpy`-style safe copies; write a local copy helper because `strlcpy` is missing on some hosts) and `logic.cpp`.
- [ ] **Step 4: Run** native tests → PASS; `<pio> run -d device/deskpanel -e cyd` → `SUCCESS`
- [ ] **Step 5: Commit** the five `src`/`test` files and `platformio.ini`, message `feat(deskpanel): firmware model and paging logic with host tests`

### Task 5: Thai label bitmaps

**Files:**
- Create: `device/deskpanel/tools/make_labels.ps1`
- Create (generated, committed): `device/deskpanel/src/labels.h`
- Create (generated, not committed, add to `.gitignore`): `device/deskpanel/tools/labels_preview.png`

**Why:** the screen fonts have no Thai, and Pillow here has no raqm, so it stacks Thai marks wrongly. GDI+ (`System.Drawing`) shapes Thai correctly on Windows.

**Interfaces:**
- Produces `labels.h`:
```cpp
struct Label { uint16_t w, h; const uint8_t* bits; };   // 1 bpp, rows padded to whole bytes, MSB = leftmost pixel (TFT_eSPI drawBitmap format)
enum LabelId { L_GOLD_TITLE, L_GOLD_BAR, L_BUY, L_SELL, L_TODAY, L_UPDATED,
               L_DOW_0, L_DOW_1, L_DOW_2, L_DOW_3, L_DOW_4, L_DOW_5, L_DOW_6, L_COUNT };
static const Label LABELS[L_COUNT] = {...};  // bitmap arrays are static const PROGMEM
```
- Texts: `ราคาทอง` (bold, 20 px), `ทองแท่ง 96.5%`, `รับซื้อ`, `ขายออก`, `วันนี้`, `อัปเดต`, and days `อา จ อ พ พฤ ศ ส` (Sunday first), all 16 px regular. Font `Tahoma`. Render with `TextRenderingHint.SingleBitPerPixelGridFit`, black on white, crop to ink bounds horizontally, keep a fixed height per size (so labels line up), pixel on = dark.
- The script writes `labels.h` with a "generated by tools/make_labels.ps1, do not edit" header and a preview PNG (all labels stacked, scaled 4x).

- [ ] **Step 1: Write the script**; run `powershell -NoProfile -ExecutionPolicy Bypass -File device/deskpanel/tools/make_labels.ps1`
- [ ] **Step 2: Check** the preview PNG: open it with the Read tool and confirm that in `รับซื้อ` and `วันนี้` the tone mark sits above the upper vowel, not on top of it. Report what you saw.
- [ ] **Step 3: Check** `<pio> run -d device/deskpanel -e cyd` still → `SUCCESS` with `#include "labels.h"` added to `main.cpp`
- [ ] **Step 4: Commit** `tools/make_labels.ps1`, `src/labels.h`, `src/main.cpp`, `.gitignore`, message `feat(deskpanel): Thai label bitmaps generated with GDI+`

### Task 6: Panel firmware: screen, touch, Wi-Fi, OTA

**Files:**
- Modify: `device/deskpanel/src/main.cpp` (Wi-Fi, HTTP, loop)
- Create: `device/deskpanel/src/pages.h`, `device/deskpanel/src/pages.cpp` (drawing only)
- Create: `device/deskpanel/README.md`

**Interfaces:**
- Consumes: `DeskData`, `parseDesk`, `fmtThousands`, `fmtUptime`, `isStale`, `alarmOf`, `Pager` (Task 4); `LABELS`, `LabelId` (Task 5).
- Produces: `void drawPage(TFT_eSPI& tft, int page, const DeskData& d, uint32_t sincePollS, bool piReachable);`

**Hardware (ESP32-2432S028R):** TFT on HSPI (pins in platformio.ini), `tft.setRotation(1)` (320x240 landscape). Touch XPT2046 on its own `SPIClass touchSPI(VSPI)`: CLK 25, MISO 39, MOSI 32, CS 33, IRQ 36. Any touch = tap (no calibration needed); a tap counts on the press edge with 300 ms debounce. RGB LED pins R 4, G 16, B 17, active LOW: red on while `alarmOf(...)`, all off otherwise.

**Behaviour:**
- WiFiManager `autoConnect("DeskPanel")` with a 180 s portal timeout, then restart. While the portal is open, draw "Wi-Fi setup: join DeskPanel".
- `WebServer` on :80: `/` plain-text status (fw version `1.0.0`, IP, last poll result, uptime, free heap); `HTTPUpdateServer` on `/update` (so `scripts/flash.py <ip> <bin>` from claude-monitor works).
- Poll `http://192.168.1.109:9101/desk` every 10 s with `HTTPClient`, timeout 3000 ms. Success: `parseDesk` into the live `DeskData`, `piReachable = true`, reset `sincePoll`. Failure: keep the old data, `piReachable = false` after 3 failures in a row (30 s).
- Wi-Fi watchdog: if `WiFi.status() != WL_CONNECTED` for 60 s, `WiFi.reconnect()`; after 5 min, `ESP.restart()`.
- Redraw only when the page, the data, `piReachable` or a stale flag changes (no flicker). Draw directly to the screen (no full-screen sprite: no PSRAM).
- Drawing per the mock-up in the spec: page dots top-right (`●○○`), Font 4 for headline numbers, Font 2 for lists. Page 1: two bars (green < 70, yellow < 90, red ≥ 90), `reset HH:MM`, 7d uses `L_DOW_n` + `HH:MM`, pet line, `L_UPDATED` + `usageHm`. Page 2: headline `ALL OK 16/16` green or `DOWN n/16` red; items in 2 columns with a green or red dot; `Pi 51C CPU 28% RAM 46% up 19h`; `Pi offline` in red when not reachable. Page 3: `L_GOLD_TITLE`, `L_GOLD_BAR`, `L_BUY`/`L_SELL` + `fmtThousands`, `L_TODAY` + up/down triangle (green up, red down) + change, `Spot $3,624  USD 34.09`, `L_UPDATED` + `goldHm`. Missing section → `--`. Stale section (`isStale(age, sincePollS)`) → values in grey and `STALE` bottom-left.

- [ ] **Step 1: Implement** `pages.cpp` and `main.cpp`
- [ ] **Step 2: Build** `<pio> run -d device/deskpanel -e cyd` → `SUCCESS`; report flash and RAM use from the build output
- [ ] **Step 3: Run** native tests again → PASS
- [ ] **Step 4: Write** `device/deskpanel/README.md`: what it shows, build/test commands, first flash over USB (`<pio> run -d device/deskpanel -e cyd -t upload`), later updates over Wi-Fi, Wi-Fi setup via AP `DeskPanel`, restore of the stock backup (command in the spec), the `/desk` dependency
- [ ] **Step 5: Commit** `src/main.cpp src/pages.h src/pages.cpp README.md`, message `feat(deskpanel): three-page firmware for the ESP32 CYD`

### Task 6b: Web remote on the panel (added 2026-12-02 at the user's request)

The user chose "a web page that controls the screen": open `http://<panel IP>/` from a phone or the PC, see the data of the three pages, switch page, set brightness, reboot.

**Files:**
- Modify: `device/deskpanel/src/logic.h`, `device/deskpanel/src/logic.cpp` (`Pager::setPage`)
- Modify: `device/deskpanel/test/test_logic/test_logic.cpp`
- Create: `device/deskpanel/src/remote.h`, `device/deskpanel/src/remote.cpp` (HTTP routes + the HTML page as a PROGMEM string)
- Modify: `device/deskpanel/src/main.cpp` (call the remote setup; keep the last good `/desk` body; brightness)
- Modify: `device/deskpanel/README.md` (section "Web remote")

**Interfaces:**
- `void Pager::setPage(int page, uint32_t nowMs);` — page 0..2 sets `page` and `lastChangeMs = nowMs`; anything else is ignored.
- `int clampBrightness(int v);` in logic — clamps to 5..100 (never fully dark from the web, so the panel can't look dead).
- `void remoteBegin(WebServer& server, RemoteHooks& hooks);` where `struct RemoteHooks` holds function pointers or `std::function`s the routes call: `getStateJson(String& out)`, `setPage(int)`, `nextPage()`, `prevPage()`, `setBrightness(int)`, `reboot()`. remote.cpp owns no app state.
- Routes (port 80, no auth, same LAN policy as `/update`):
  - `GET /` → the HTML page (≤ 8 KB, inline CSS/JS, no external assets, works on a phone). Shows the three sections (usage, status list with green/red dots, gold), which page the panel shows, Pi reachable/offline, alarm, fw, IP, uptime. Buttons: page 1/2/3, prev, next; brightness slider; reboot (JS `confirm()` first). Polls `/api/state` every 5 s.
  - `GET /api/state` → JSON `{"page":0,"brightness":80,"pi_reachable":true,"alarm":false,"fw":"1.1.0","ip":"…","uptime_s":123,"free_heap":…,"since_poll_s":4,"desk":<last good /desk JSON object, or null>}`.
  - `POST /api/page?n=0..2` or `POST /api/page?dir=next|prev` → 204; bad value → 400. The panel redraws at once.
  - `POST /api/brightness?v=0..100` → 204 (value clamped); bad value → 400. Saved in NVS (`Preferences`, namespace `desk`, key `bri`) and restored at boot; default 80.
  - `POST /api/reboot` → 204, then restart after 500 ms.
  - The Task 6 plain-text status moves from `/` to `/status`. `/update` unchanged.
- Backlight: TFT_BL (GPIO 21) driven by LEDC PWM (core 2.x `ledcSetup`/`ledcAttachPin`/`ledcWrite`, 5 kHz, 8 bit) after `tft.init()`.
- Firmware version becomes `1.1.0`.

- [ ] **Step 1: Write failing native tests** `test_pager_set_page` (setPage(2, t) → page 2, lastChangeMs t; setPage(3, t2) and setPage(-1, t2) ignored) and `test_clamp_brightness` (-5→5, 0→5, 50→50, 150→100)
- [ ] **Step 2: Run** native tests → FAIL; implement; → PASS
- [ ] **Step 3: Implement** remote.h/.cpp and wire main.cpp; build `cyd` → SUCCESS; report RAM/flash
- [ ] **Step 4: Update README**, commit exact paths, message `feat(deskpanel): web remote to view data, switch page, set brightness`

### Task 7: Deploy and check on the real hardware (controller only, after the user says yes)

Not for a subagent. Ask the user before each of a, b, c.

- [ ] **a. Pi:** make a 32-byte hex token; `scp` `desk.py`, `pistats.py`, `pistats.service` to `/mnt/ssd/device/pistats/`; write `desk.env` (`DESK_TOKEN=<token>`, mode 600); install the unit (sudo via the askpass method in memory `raspberry-pi-bkk`), `systemctl daemon-reload`, `restart pistats`. Check: `curl :9101/stats` unchanged; `curl :9101/desk` shows status 16 items and gold within 5 min.
- [ ] **b. PC:** write `C:\Users\user\Desktop\claude-monitor\desk.json` with the url and token; restart the ClaudeMonitor service once (CLAUDE.md steps) so it loads the Task 3 code; expect `/desk` usage within one fetch interval.
- [ ] **c. Panel:** flash over USB on COM4; join Wi-Fi via AP `DeskPanel` from the phone; the user joins Wi-Fi from the phone; check all three pages, tap paging, the 30 s rotation and LED off while all is OK. Do not stop production services to test the alarm; Task 4 tests cover the alarm path.
- [ ] **d.** If colors look inverted, add `-D TFT_INVERSION_ON=1` (or swap to `ILI9341_DRIVER`) and re-flash over Wi-Fi.
- [ ] **e.** Update memory and the BKK `device/README.md` table with the panel IP.
