"""
Road flooding in Bangkok, from the BMA Department of Drainage and Sewerage sensor network.

weather.bangkok.go.th/flood is a map of ~250 water-level sensors sitting on the roads and in the
road tunnels of Bangkok. Its own map calls /Flood/PageMap/GetData?id=0, which answers with the
whole network in one JSON document, so this module polls that every POLL_SECONDS, normalises it
and keeps the last good answer on disk (the site is occasionally unreachable).

What a station reports is the depth of water over the road surface in centimetres, every 5 minutes.
The thresholds are the ones the BMA map itself draws with:

        <= 5 cm   ปกติ (normal)          the sensor is wet but the road is passable
     5 - 10 cm    น้ำท่วมเล็กน้อย         slight flooding
        > 10 cm   น้ำท่วม                 flooding
     no reading   ขัดข้อง                 sensor offline / stale

Each poll is also kept in a short in-memory history per station, so the dashboard can say whether
the water is still rising, and an AI analyst (the Qwen model behind LOCAL_LLM_*, else Gemini, else a
Thai template) turns the numbers into a readable situation report every AI_INTERVAL: severity, what is
happening, which spots matter and what to do.

Served by /api/flood/*.

Coverage note: these are the 50 districts of Bangkok only. Nonthaburi, Pathum Thani, Samut Prakan
and the rest of the metropolitan area have no equivalent public sensor feed, so the map shows
nothing for them - not "no flooding".
"""
import json
from backend.core.atomic_file import write_json_atomic
import os
import re
import threading
import time
import urllib.request
from collections import deque
from datetime import datetime, timedelta, timezone

try:
    from google.genai import types as genai_types
except Exception:  # pragma: no cover - the analyst falls back to a Thai template
    genai_types = None

from backend.core import local_llm
from backend.core.gemini import gemini_client
from backend.core.instance import DATA_DIR   # cache / db root: instances/production, or instances/test for the test server
from backend.core.log import get_logger

log = get_logger("Flood")
CACHE_FILE = os.path.join(DATA_DIR, "cache", "flood_roads.json")
SOURCE_URL = "https://weather.bangkok.go.th/Flood/PageMap/GetData?id=0"
SOURCE_PAGE = "https://weather.bangkok.go.th/flood"
USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/124.0.0.0 Safari/537.36")
BKK_TZ = timezone(timedelta(hours=7))

POLL_SECONDS = 300          # the sensors themselves report every 5 minutes
TIMEOUT = 25
STALE_MINUTES = 60          # a station whose last reading is older than this counts as offline
SLIGHT_CM = 5.0             # > this = slight flooding
FLOOD_CM = 10.0             # > this = flooding

AI_MODEL = os.getenv("FLOOD_AI_MODEL", os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite"))
AI_INTERVAL = int(os.getenv("FLOOD_AI_SECONDS", "360"))   # seconds between AI situation reports
HISTORY_KEEP = 36            # readings per station (~3 hours at one per 5 minutes)
TREND_WINDOW_S = 1500        # compare against the reading ~25 minutes back
TREND_CM = 2.0               # change below this is "steady"

# The report's shape, for the local model's structured output (same fields the prompt asks for)
AI_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["severity", "headline", "detail", "hotspots", "advice", "outlook"],
    "properties": {
        "severity": {"type": "string", "enum": ["normal", "watch", "alert"]},
        "headline": {"type": "string"},
        "detail": {"type": "string"},
        "hotspots": {"type": "array", "items": {"type": "object", "additionalProperties": False,
                                                 "required": ["where", "note"],
                                                 "properties": {"where": {"type": "string"}, "note": {"type": "string"}}}},
        "advice": {"type": "array", "items": {"type": "string"}},
        "outlook": {"type": "string"},
    },
}

# Depth over the road -> what a vehicle can do, checked in order: under 10 cm, under 20 cm, up to 30 cm, deeper.
# Starting values, to be tuned with the drainage experts. The advice comes from here, never from the AI.
VEHICLE_RULES = (
    (lambda cm: cm < 10, "passable", "ผ่านได้ตามปกติ"),
    (lambda cm: cm < 20, "careful", "มอเตอร์ไซค์ระวัง รถเก๋งผ่านช้าๆ"),
    (lambda cm: cm <= 30, "no_car", "รถเก๋งไม่ควรผ่าน"),
    (lambda cm: True, "avoid", "ควรเลี่ยงทุกประเภท"),
)
SOURCE_NAME = "สำนักการระบายน้ำ กทม."
_NUM = re.compile(r"\d+(?:\.\d+)?")
_CLOCK = re.compile(r"(?<![\d:])(\d{1,2}):(\d{2})(?::\d{2})?(?!\d)")
_THAI_DIGITS = str.maketrans("๐๑๒๓๔๕๖๗๘๙", "0123456789")


def vehicle_advice(cm):
    """(code, Thai advice) for a depth over the road in cm, from VEHICLE_RULES."""
    return next((code, text) for test, code, text in VEHICLE_RULES if test(cm or 0))


def unsupported_numbers(texts, *sources):
    """Numbers in the AI's texts that appear in none of the sources (the facts it was given, the prompt).
    A source number also allows its rounding, so 12.6 in the facts lets the AI write 13."""
    given, text = (" ".join(t).translate(_THAI_DIGITS) for t in (sources, texts))
    # A clock time is one value: 12:45 in the facts backs "12:45" and "12.45 น.", never a depth of 45 cm
    clock = lambda m: float(f"{m[1]}.{m[2]}")
    allowed = {clock(m) for m in _CLOCK.finditer(given)}
    clocks = set(allowed)
    given, text = _CLOCK.sub(" ", given), _CLOCK.sub(lambda m: " " if clock(m) in clocks else m[0], text)
    for n in _NUM.findall(given):
        allowed |= {float(n), float(round(float(n))), float(int(float(n)))}
    said = {float(n) for n in _NUM.findall(text)}
    return sorted(said - allowed)


STATUS_TH = {"flood": "น้ำท่วม", "slight": "น้ำท่วมเล็กน้อย", "normal": "ปกติ", "offline": "เครื่องวัดขัดข้อง"}
TREND_TH = {"rising": "กำลังเพิ่มขึ้น", "falling": "กำลังลดลง", "steady": "ทรงตัว"}
STATUS_EN = {"flood": "flooding", "slight": "slight flooding", "normal": "normal", "offline": "offline"}
_DOTNET_DATE = re.compile(r"/Date\((-?\d+)\)/")
_THAI_DATE = re.compile(r"(\d{1,2})/(\d{1,2})/(\d{4})\s+(\d{1,2}):(\d{2})")


def _epoch(value):
    """BMA sends '/Date(1790077800000)/', '2026-09-22T18:45:00' or, since Oct 2026, '07/10/2569 21:30'
    (Buddhist year). All are Bangkok time."""
    if not value:
        return None
    m = _DOTNET_DATE.search(str(value))
    if m:
        return int(m.group(1)) // 1000
    m = _THAI_DATE.fullmatch(str(value).strip())
    if m:
        d, mo, y, h, mi = map(int, m.groups())
        try:
            return int(datetime(y - 543 if y > 2400 else y, mo, d, h, mi, tzinfo=BKK_TZ).timestamp())
        except ValueError:
            return None
    try:
        return int(datetime.fromisoformat(str(value)).replace(tzinfo=BKK_TZ).timestamp())
    except ValueError:
        return None


def _is_live(ts, now=None):
    """A reading is live while it is at most STALE_MINUTES old by the clock; no timestamp is not live, and one
    more than an hour in the future is not trusted either."""
    return bool(ts) and -3600 <= (time.time() if now is None else now) - ts <= STALE_MINUTES * 60


def _num(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


class FloodRoads:
    def __init__(self):
        self.lock = threading.Lock()
        self.items = []
        self.updated_at = None      # when we last fetched
        self.feed_time = None       # newest sensor reading in the feed
        self.error = None
        self._history = {}          # code -> deque[(ts, level_cm)] for the rising / falling arrow
        self.analysis = None        # last AI (or template) situation report
        self._ai_sig, self._ai_at, self._ai_client = None, 0.0, None
        self._load_cache()

    # ------------------------------------------------------------ persistence
    def _load_cache(self):
        try:
            with open(CACHE_FILE, "r", encoding="utf-8") as f:
                d = json.load(f)
            self.items = d.get("items", [])
            self.updated_at = d.get("updated_at")
            self.feed_time = d.get("feed_time")
        except (OSError, ValueError):
            pass

    def _save_cache(self):
        try:
            os.makedirs(os.path.dirname(CACHE_FILE), exist_ok=True)
            write_json_atomic(CACHE_FILE, {"items": self.items, "updated_at": self.updated_at, "feed_time": self.feed_time},
                              ensure_ascii=False)
        except OSError as e:
            log.warning(f"cache save failed: {e}")

    # ------------------------------------------------------------ fetch
    def _fetch(self):
        req = urllib.request.Request(
            f"{SOURCE_URL}&_={int(time.time() * 1000)}",
            headers={"User-Agent": USER_AGENT, "Referer": SOURCE_PAGE, "Accept": "application/json, */*",
                     "Accept-Language": "th,en;q=0.8", "X-Requested-With": "XMLHttpRequest",
                     "Cache-Control": "no-cache"})
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            return json.loads(resp.read().decode("utf-8", "ignore"))

    @staticmethod
    def _status(row, level, ts):
        """Sensor health first, then the BMA depth thresholds."""
        if row.get("status") == 0 or (row.get("chkStatustxt") or "").strip().startswith("ขัดข้อง"):
            return "offline"
        if level is None or not _is_live(ts):
            return "offline"
        if level > FLOOD_CM:
            return "flood"
        if level > SLIGHT_CM:
            return "slight"
        return "normal"

    def _record(self, code, ts, level):
        if ts is None or level is None:
            return
        h = self._history.setdefault(code, deque(maxlen=HISTORY_KEEP))
        if h and h[-1][0] == ts:
            return      # the sensor has not reported since the last poll
        h.append((ts, level))

    def _trend(self, code, level, ts):
        """(label, delta_cm) against the reading ~TREND_WINDOW_S ago, or (None, None) when too new."""
        h = self._history.get(code)
        if not h or level is None or ts is None:
            return None, None
        past = None
        for t, v in h:
            if ts - t >= TREND_WINDOW_S:
                past = v
            else:
                break
        if past is None:
            if len(h) < 2:
                return None, None
            past = h[0][1]
        delta = round(level - past, 1)
        if delta >= TREND_CM:
            return "rising", delta
        if delta <= -TREND_CM:
            return "falling", delta
        return "steady", delta

    def refresh(self):
        data = self._fetch()
        # Since Oct 2026 the station rows (dtTbl) carry no position and only a Thai time; the position and the
        # start / stop / peak of the flood come in floodTbl, one row per station code
        extra = {r["flood_code"]: r for r in data.get("floodTbl") or [] if r.get("flood_code")}
        rows = [{**extra.get(r.get("flood_code"), {}), **{k: v for k, v in r.items() if v is not None}}
                for r in data.get("dtTbl") or []]
        if not rows:
            raise RuntimeError("no stations in feed")

        def stamp(r):
            return _epoch(r.get("site_timestamp") or r.get("site_timestatmpTH"))

        stamps = [t for t in map(stamp, rows) if t]
        newest = max(stamps) if stamps else None
        items, seen = [], set()
        for r in rows:
            code = r.get("flood_code")
            key = (code, r.get("tunnel_sub_name"))
            if not code or key in seen:
                continue     # the feed repeats a few stations across its tables
            seen.add(key)
            lat, lng = _num(r.get("latitude")), _num(r.get("longitude"))
            if not lat or not lng:
                continue
            level = _num(r.get("flood"))
            ts = stamp(r)
            status = self._status(r, level, ts)
            if status != "offline":
                self._record(code, ts, level)
            trend, delta = self._trend(code, level, ts)
            items.append({
                "id": r.get("flood_id"),
                "code": code,
                "name": r.get("flood_name") or r.get("flood_shortname") or code,
                "short_name": r.get("flood_shortname") or r.get("flood_name") or code,
                "name_en": r.get("flood_name_en"),
                "road": r.get("road_name"),
                "district": r.get("districtName"),
                "lat": lat, "lng": lng,
                "level_cm": level,
                "status": status,
                "status_th": STATUS_TH[status],
                "status_en": STATUS_EN[status],
                "ts": ts,
                "ts_th": r.get("site_timestatmpTH"),
                "started": r.get("flood_startTH"),
                "stopped": r.get("flood_stopTH"),
                "max_cm": _num(r.get("flood_max")),
                "max_time": r.get("flood_max_time"),
                # typesite 1 = road surface, 2 = road tunnel (which reports an inbound and an outbound side)
                "kind": "tunnel" if r.get("typesite") == 2 else "road",
                "side": r.get("tunnel_sub_name"),
                "trend": trend,
                "trend_th": TREND_TH.get(trend),
                "delta_cm": delta,
            })
        items.sort(key=lambda x: (-(x["level_cm"] or 0), x["name"]))
        with self.lock:
            self.items = items
            self.updated_at = int(time.time())
            self.feed_time = newest
            self.error = None
        self._save_cache()
        return len(items)

    def _loop(self):
        while True:
            try:
                self.refresh()
            except Exception as e:  # noqa: BLE001 - one bad poll must not kill the thread
                with self.lock:
                    self.error = str(e)[:200]
                log.warning(f"refresh failed: {e}")
            time.sleep(POLL_SECONDS)

    def _ai_loop(self):
        """A fresh situation report every AI_INTERVAL (start to start), on its own clock from the poll."""
        while True:
            t0 = time.time()
            if self.items:
                try:
                    self._analyse(force=True)
                except Exception as e:  # noqa: BLE001 - the report must never kill the thread
                    log.warning(f"analysis failed: {e}")
            time.sleep(max(5.0, AI_INTERVAL - (time.time() - t0)) if self.items else 10.0)

    def start(self):
        threading.Thread(target=self._loop, daemon=True, name="flood-roads").start()
        threading.Thread(target=self._ai_loop, daemon=True, name="flood-roads-ai").start()

    # ------------------------------------------------------------ AI analysis
    def _client(self):
        if self._ai_client is not None:
            return self._ai_client
        client = gemini_client()
        if client is not None:  # never cache None: a key set later must still work
            self._ai_client = client
        return client

    def _facts(self):
        """The numbers the report is written from - no prose, no guessing."""
        items, _ = self._current()
        with self.lock:
            feed_time = self.feed_time
        wet = [i for i in items if i["status"] in ("flood", "slight")]
        rising = [i for i in wet if i["trend"] == "rising"]
        counts = {k: sum(1 for i in items if i["status"] == k) for k in STATUS_TH}
        districts = {}
        for i in wet:
            d = districts.setdefault(i["district"] or "-", {"district": i["district"] or "-", "points": 0, "max_cm": 0.0})
            d["points"] += 1
            d["max_cm"] = max(d["max_cm"], i["level_cm"] or 0)
        return {
            "time": datetime.fromtimestamp(feed_time, BKK_TZ).strftime("%H:%M") if feed_time else None,
            "sensors_total": len(items),
            "counts": counts,
            "points": [{"where": i["short_name"], "road": i["road"], "district": i["district"],
                        "level_cm": i["level_cm"], "trend": i["trend"], "change_cm": i["delta_cm"],
                        "since": i["started"], "max_cm": i["max_cm"],
                        "advice": vehicle_advice(i["level_cm"])[0], "advice_th": vehicle_advice(i["level_cm"])[1],
                        "tunnel": i["kind"] == "tunnel"} for i in wet[:25]],
            "rising_count": len(rising),
            "districts": sorted(districts.values(), key=lambda d: -d["max_cm"])[:12],
            "deepest_cm": wet[0]["level_cm"] if wet else 0,
        }

    def _template(self, f):
        """Deterministic Thai report, used when there is no Gemini key or the call fails."""
        c, pts = f["counts"], f["points"]
        wet = c.get("flood", 0) + c.get("slight", 0)
        if not f["sensors_total"]:
            # no live station: the report must not read as "no flooding"
            return {"severity": None, "headline": "ยังไม่มีข้อมูลเครื่องวัดน้ำบนถนน", "detail": "ยังบอกไม่ได้ว่าถนนไหนน้ำขัง",
                    "hotspots": [], "advice": [], "outlook": "", "source": "template"}
        if not wet:
            return {
                "severity": "normal",
                "headline": f"ไม่มีจุดน้ำท่วมขังในขณะนี้ จุดวัด {c.get('normal', 0)} จุดอ่านค่าไม่เกิน {int(SLIGHT_CM)} ซม.",
                "detail": ("เครื่องวัดขัดข้อง %d จุด ซึ่งไม่ได้แปลว่าบริเวณนั้นไม่ท่วม" % c["offline"]) if c.get("offline") else
                          "เซ็นเซอร์ทุกจุดส่งข้อมูลครบ",
                "hotspots": [], "advice": [], "outlook": "", "source": "template",
            }
        worst = pts[0]
        sev = "alert" if c.get("flood", 0) >= 5 or f["deepest_cm"] >= 20 else "watch"
        rising = f["rising_count"]
        return {
            "severity": sev,
            "headline": f"น้ำท่วมขัง {wet} จุด ลึกสุด {worst['level_cm']} ซม. ที่{worst['where']}"
                        + (f" เขต{worst['district']}" if worst.get("district") else ""),
            "detail": f"ท่วมเกิน {int(FLOOD_CM)} ซม. {c.get('flood', 0)} จุด, ท่วมเล็กน้อย {c.get('slight', 0)} จุด"
                      + (f" · ระดับยังเพิ่มขึ้น {rising} จุด" if rising else " · ระดับทรงตัวหรือลดลงทุกจุด"),
            "hotspots": [{"where": p["where"], "note": f"{p['level_cm']} ซม."
                          + (f" {TREND_TH.get(p['trend'])}" if p.get("trend") else "")} for p in pts[:5]],
            "advice": [f"{p['where']}: {p['advice_th']}" for p in pts[:3] if p["advice"] != "passable"]
                      + ["เผื่อเวลาเดินทางและตรวจเส้นทางก่อนออกจากบ้าน"],
            "outlook": "", "source": "template",
        }

    def _ask(self, prompt):
        """(reply, source): the Qwen model behind LOCAL_LLM_* when it is set, else Gemini; ({}, None) with neither."""
        if local_llm.default.enabled():
            text = local_llm.default.chat([{"role": "user", "content": prompt}], max_tokens=1200, temperature=0.2,
                                          json_schema=AI_SCHEMA)
            return local_llm.json_object(text), local_llm.default.model
        client = self._client()
        if client is None:
            return {}, None
        resp = client.models.generate_content(
            model=AI_MODEL, contents=prompt,
            config=genai_types.GenerateContentConfig(temperature=0.2, max_output_tokens=1200,
                                                     response_mime_type="application/json"))
        local_llm.note_cloud(AI_MODEL, resp)
        return json.loads(resp.text or "{}"), AI_MODEL

    def _analyse(self, force=False):
        """Write the situation report (_ai_loop forces one every AI_INTERVAL). Without force, an unchanged
        picture younger than AI_INTERVAL keeps the previous report."""
        f = self._facts()
        sig = json.dumps([f["counts"], [(p["where"], p["level_cm"], p["trend"]) for p in f["points"]]],
                         ensure_ascii=False)
        now = time.time()
        base = self._template(f)
        if not force and sig == self._ai_sig and self.analysis and now - self._ai_at < AI_INTERVAL:
            return self.analysis
        if not f["sensors_total"]:
            # No station in the feed: nothing for the model to read, and the template says so
            with self.lock:
                self.analysis = {**base, "facts": f, "updated_at": int(now)}
            self._ai_sig, self._ai_at = sig, now
            return self.analysis
        prompt = (
            "คุณคือนักวิเคราะห์สถานการณ์น้ำท่วมขังของศูนย์ควบคุมจราจรกรุงเทพมหานคร "
            "ข้างล่างคือค่าที่อ่านได้สดจากเซ็นเซอร์วัดระดับน้ำบนผิวถนนของสำนักการระบายน้ำ กทม. "
            f"(level_cm = ความลึกของน้ำบนผิวถนนหน่วยเซนติเมตร, เกิน {int(FLOOD_CM)} ซม. ถือว่าน้ำท่วม, "
            f"{int(SLIGHT_CM)}-{int(FLOOD_CM)} ซม. ท่วมเล็กน้อย, trend = แนวโน้มเทียบ 25 นาทีก่อน)\n"
            "เขียนบทวิเคราะห์ภาษาไทยจากตัวเลขที่ให้เท่านั้น ห้ามแต่งชื่อถนน จุด หรือตัวเลขที่ไม่มีในข้อมูล "
            "ห้ามพยากรณ์ฝนหรืออ้างข้อมูลที่ไม่ได้ให้มา "
            "คำแนะนำว่ารถแบบไหนผ่านได้ ให้ใช้ตาม advice_th ของแต่ละจุดเท่านั้น ห้ามตั้งเกณฑ์ความลึกเอง\n"
            "ตอบเป็น JSON object เท่านั้น:\n"
            '{"severity":"normal|watch|alert",'
            '"headline":"<1 ประโยค สรุปภาพรวมตอนนี้ ไม่เกิน 30 คำ>",'
            '"detail":"<1-2 ประโยค อธิบายว่ากระจุกอยู่โซนไหน ระดับกำลังขึ้นหรือลง>",'
            '"hotspots":[{"where":"<ชื่อจุดตามข้อมูล>","note":"<เหตุผลสั้น ๆ ว่าทำไมจุดนี้ต้องจับตา ไม่เกิน 15 คำ>"}],'
            '"advice":["<คำแนะนำผู้ใช้รถใช้ถนน สั้น เจาะจงจุดจริง 2-4 ข้อ>"],'
            '"outlook":"<1 ประโยค แนวโน้มระยะสั้นจาก trend เท่านั้น>"}\n'
            "severity: normal = ไม่มีจุดท่วม, watch = มีจุดท่วมแต่ไม่ลึกและไม่เพิ่ม, alert = ลึกเกิน 20 ซม. "
            "หรือมีหลายจุดที่ระดับกำลังเพิ่ม · hotspots ไม่เกิน 5 จุด เรียงตามความสำคัญ\n"
            "ถ้า counts.offline มากกว่า 0 ให้ระบุใน detail ว่ามีเครื่องวัดกี่จุดที่ไม่ส่งค่า และย้ำว่าไม่ได้แปลว่าบริเวณนั้นไม่ท่วม\n"
            "ถ้าไม่มีจุดท่วมเลย ให้ hotspots เป็น [] และ advice เป็น [] ห้ามเขียนคำแนะนำทั่วไปที่ไม่เกี่ยวกับน้ำท่วม "
            "ห้ามอ้างช่วงเวลา สภาพอากาศ หรือฝน เพราะไม่มีในข้อมูล\n\n"
            + local_llm.PLAIN_THAI.strip() + "\n\n"
            + json.dumps(f, ensure_ascii=False)
        )
        out = dict(base)
        try:
            d, source = self._ask(prompt)
            if isinstance(d, dict) and d.get("headline"):
                out = {
                    "severity": d.get("severity") if d.get("severity") in ("normal", "watch", "alert") else base["severity"],
                    "headline": str(d["headline"]).strip(),
                    "detail": str(d.get("detail") or "").strip(),
                    "hotspots": [{"where": str(h.get("where") or "").strip(), "note": str(h.get("note") or "").strip()}
                                 for h in (d.get("hotspots") or []) if isinstance(h, dict) and h.get("where")][:5],
                    "advice": [str(a).strip() for a in (d.get("advice") or []) if str(a).strip()][:4],
                    "outlook": str(d.get("outlook") or "").strip(),
                    "source": source,
                }
                texts = [out["headline"], out["detail"], out["outlook"], *out["advice"],
                         *(h["where"] + " " + h["note"] for h in out["hotspots"])]
                bad = unsupported_numbers(texts, prompt)   # the prompt holds the facts and every threshold it names
                if bad:
                    log.info(f"AI analysis has numbers not in the data {bad[:5]}, using template")
                    out = dict(base)
        except Exception as e:  # noqa: BLE001
            log.warning(f"AI analysis failed, using template: {str(e)[:140]}")
        with self.lock:
            self.analysis = {**out, "facts": f, "updated_at": int(now)}
        self._ai_sig, self._ai_at = sig, now
        return self.analysis

    def report(self):
        with self.lock:
            a = self.analysis
        if a and not self._current()[1] and (a.get("facts") or {}).get("sensors_total") != 0:   # a no-data report is written again once a sensor is back
            return {**a, "feed_time": self.feed_time}
        try:
            return {**self._analyse(force=True), "feed_time": self.feed_time}
        except Exception as e:  # noqa: BLE001
            return {"severity": None, "headline": "ยังไม่มีข้อมูลพอจะวิเคราะห์", "detail": str(e)[:160],
                    "hotspots": [], "advice": [], "outlook": "", "source": "none", "feed_time": self.feed_time}

    # ------------------------------------------------------------ api
    def _current(self):
        """(stations, stale): every station with its status read against the clock now, however it was loaded
        (fresh poll, disk cache or kept after a failed poll). No live station: an empty list and stale True."""
        with self.lock:
            items = list(self.items)
        now = time.time()
        items = [it if _is_live(it["ts"], now) or it["status"] == "offline" else
                 {**it, "status": "offline", "status_th": STATUS_TH["offline"], "status_en": STATUS_EN["offline"],
                  "trend": None, "trend_th": None, "delta_cm": None} for it in items]
        if not any(it["status"] != "offline" for it in items):
            return [], True
        return items, False

    def status(self, min_cm=None):
        """Everything the flood layer needs in one call: counts, the wet stations, the district roll-up."""
        items, stale = self._current()
        with self.lock:
            updated, feed_time, error = self.updated_at, self.feed_time, self.error
        counts = {k: 0 for k in STATUS_TH}
        districts = {}
        for it in items:
            counts[it["status"]] = counts.get(it["status"], 0) + 1
            if it["status"] in ("flood", "slight"):
                d = districts.setdefault(it["district"] or "-", {"district": it["district"] or "-", "flood": 0,
                                                                 "slight": 0, "max_cm": 0.0})
                d[it["status"]] += 1
                d["max_cm"] = max(d["max_cm"], it["level_cm"] or 0)
        wet = [it for it in items if it["status"] in ("flood", "slight")]
        if min_cm is not None:
            wet = [it for it in wet if (it["level_cm"] or 0) >= min_cm]
        return {
            "updated_at": updated, "feed_time": feed_time, "poll_seconds": POLL_SECONDS, "error": error,
            "source": SOURCE_PAGE, "source_name": "สำนักการระบายน้ำ กรุงเทพมหานคร",
            "thresholds": {"slight_cm": SLIGHT_CM, "flood_cm": FLOOD_CM},
            "total": len(items), "stale": stale, "counts": counts,
            "wet": wet,
            "districts": sorted(districts.values(), key=lambda d: (-d["flood"], -d["max_cm"])),
        }

    def stations(self, status=None, district=None, kind=None, limit=400):
        items, _ = self._current()
        if status:
            items = [i for i in items if i["status"] == status]
        if district:
            items = [i for i in items if (i["district"] or "") == district]
        if kind:
            items = [i for i in items if i["kind"] == kind]
        return {"updated_at": self.updated_at, "feed_time": self.feed_time, "total": len(items),
                "items": items[:limit]}

    def roads(self, limit=60):
        """One row per road: the worst station on it, so the page can list 'which roads are flooded'."""
        items, _ = self._current()
        by_road = {}
        for it in items:
            if it["status"] not in ("flood", "slight"):
                continue
            name = it["road"] or it["name"]
            r = by_road.get(name)
            if r is None or (it["level_cm"] or 0) > (r["level_cm"] or 0):
                by_road[name] = {"road": name, "district": it["district"], "level_cm": it["level_cm"],
                                 "status": it["status"], "status_th": it["status_th"], "at": it["short_name"],
                                 "lat": it["lat"], "lng": it["lng"], "ts": it["ts"], "ts_th": it["ts_th"],
                                 "started": it["started"], "max_cm": it["max_cm"], "trend": it.get("trend"),
                                 "trend_th": it.get("trend_th"), "delta_cm": it.get("delta_cm"), "points": 0}
            by_road[name]["points"] += 1
        out = sorted(by_road.values(), key=lambda r: -(r["level_cm"] or 0))
        return {"updated_at": self.updated_at, "feed_time": self.feed_time, "total": len(out), "items": out[:limit]}

    def notices(self, limit=30):
        """One plain-Thai notice per flooded road, always in the same order: what, where, when, what to do,
        then the source and the reading time. Built from the sensor numbers and VEHICLE_RULES only (no AI)."""
        items = []
        for r in self.roads(limit)["items"]:
            code, action = vehicle_advice(r["level_cm"])
            at = datetime.fromtimestamp(r["ts"], BKK_TZ).strftime("%H:%M") if r["ts"] else None
            trend = {"rising": " ระดับกำลังเพิ่มขึ้น", "falling": " ระดับกำลังลดลง"}.get(r.get("trend"), "")
            items.append({
                "road": r["road"], "district": r["district"], "level_cm": r["level_cm"], "advice": code,
                "lat": r["lat"], "lng": r["lng"], "ts": r["ts"],
                "what": f"น้ำท่วมขังประมาณ {round(r['level_cm'] or 0)} ซม.{trend}",
                "where": r["at"] + (f" เขต{r['district']}" if r["district"] else ""),
                "when": f"ท่วมตั้งแต่ {r['started']}" if r.get("started") else (f"วัดได้เมื่อ {at} น." if at else ""),
                "action": action,
                "source": SOURCE_NAME + (f" · อัปเดต {at} น." if at else ""),
            })
        items_now, stale = self._current()
        with self.lock:
            error = self.error
        # sensors 0 = no live station (feed down or stale): the page must not read that as "no flooding"
        return {"updated_at": self.updated_at, "feed_time": self.feed_time, "sensors": len(items_now), "stale": stale,
                "error": error,
                "total": len(items), "items": items}


flood_roads = FloodRoads()
