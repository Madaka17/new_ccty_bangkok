"""PM2.5 / AQI for Bangkok and the surrounding provinces (status), and for all of Thailand (national).

Sources, both official and keyless:
- AirBKK (BMA Air Quality & Noise Management Division): the ~86 BMA stations.
- Air4Thai (Pollution Control Department): the PCD stations. Air4Thai also relays the BMA stations
  (ids "bkp{MeasIndex}t"); those are skipped while AirBKK has data, and used as the fallback when it has none.

`pm25` is the 24 h mean from both feeds: the Thai bands, colours, advice and ranking all use it.
`pm25_1h` is the latest hour from Air4Thai getHistoryData (for BMA stations, from the bkp id), with
`pm25_1h_ts` its time. Refreshed every 10 minutes. Each source keeps its last good snapshot, so one feed
failing never blanks the other.
"""
import json
import math
import threading
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from backend.core import thai_regions
from backend.core.log import get_logger
from backend.core.tls import extra_ca_context

log = get_logger("Air")

AIRBKK_URL = "https://stations.airbkk.com/api/web/data"
AIR4THAI_URL = "https://air4thai.pcd.go.th/services/getNewAQI_JSON.php"
AIR4THAI_HOURLY = "https://air4thai.pcd.go.th/forweb/getHistoryData.php"
REFRESH_SECONDS = 600
MAX_AGE_H = 6  # a station whose last reading is older than this is offline; drop it
BMA_TWIN_M = 300  # a PCD station this close to a BMA station is the same site (Air4Thai relays it)
BBOX = (13.3, 100.1, 14.3, 101.1)  # min lat, min lon, max lat, max lon
BKK_TZ = timezone(timedelta(hours=7))
HOURLY_MAX_AGE_H = 3  # an hourly value older than this is not "now"
BKK_1H_MIN_POINTS = 10  # fewer stations than this do not speak for the whole city

SOURCES = {"bma": "AirBKK (กทม.)", "pcd": "Air4Thai (คพ.)"}

# Thai AQI bands (PCD): colour id from the feed -> level used by the UI
LEVELS = {
    "1": {"level": "very_good", "label": "ดีมาก", "color": "#3BA0FF"},
    "2": {"level": "good", "label": "ดี", "color": "#4CC74A"},
    "3": {"level": "moderate", "label": "ปานกลาง", "color": "#FFD400"},
    "4": {"level": "unhealthy", "label": "เริ่มมีผลต่อสุขภาพ", "color": "#FF8C00"},
    "5": {"level": "very_unhealthy", "label": "มีผลต่อสุขภาพ", "color": "#E3272C"},
}
# PCD 2023 PM2.5 breakpoints: (conc lo, conc hi, index lo, index hi)
_TH_BP = [(0.0, 15.0, 0, 25), (15.1, 25.0, 26, 50), (25.1, 37.5, 51, 100), (37.6, 75.0, 101, 200), (75.1, 500.0, 201, 500)]


def _num(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return None if f < 0 else f


def _pm25_band(v):
    """Thai PM2.5 AQI bands (µg/m³, 24 h): 0-15 / 15.1-25 / 25.1-37.5 / 37.6-75 / >75."""
    if v is None:
        return None
    if v <= 15:
        return "1"
    if v <= 25:
        return "2"
    if v <= 37.5:
        return "3"
    if v <= 75:
        return "4"
    return "5"


def _pm25_aqi(v):
    c = round(v, 1)
    for lo, hi, ilo, ihi in _TH_BP:
        if c <= hi:
            return round((ihi - ilo) / (hi - lo) * (max(c, lo) - lo) + ilo)
    return 500


def _parse_local(s):
    """'YYYY-MM-DD HH:MM[:SS]' in Bangkok time -> epoch seconds."""
    try:
        return int(datetime.strptime(str(s)[:16], "%Y-%m-%d %H:%M").replace(tzinfo=BKK_TZ).timestamp())
    except (TypeError, ValueError):
        return None


def _get(url, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method="POST" if data else "GET",
                                 headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json",
                                          "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30, context=extra_ca_context()) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _item(source, sid, name, area, province, lat, lon, pm25, pm10, ts, now, extra=None):
    """One station in the shape the UI and chat read; None if it is outside Thailand or offline."""
    if pm25 is None or ts is None or lat is None or lon is None:
        return None
    if not thai_regions.in_thailand(lat, lon):
        return None
    if not (-3600 <= now - ts <= MAX_AGE_H * 3600):
        return None
    lv = LEVELS[_pm25_band(pm25)]
    aqi = _pm25_aqi(pm25)
    it = {
        "id": f"{source}:{sid}",
        "source": source,
        "source_label": SOURCES[source],
        "name": (name or "").strip(),
        "area": (area or "").strip(),
        "province": thai_regions.normalize(province) or (province or "").strip(),
        "lat": lat, "lng": lon,
        "pm25": round(pm25, 1),
        "pm25_aqi": aqi,
        "aqi": aqi,
        "aqi_param": "PM25",
        "pm10": round(pm10, 1) if pm10 is not None else None,
        "level": lv["level"], "label": lv["label"], "color": lv["color"],
        "ts": ts,
    }
    if extra:
        it.update(extra)
    return it


def _load_airbkk(now):
    raw = _get(AIRBKK_URL, {"message": "Request data"})
    rows = raw.get("message") if isinstance(raw, dict) else raw
    items = []
    for r in rows if isinstance(rows, list) else []:
        it = _item("bma", r.get("MeasIndex"), r.get("Area"), r.get("District"), "กรุงเทพมหานคร",
                   _num(r.get("Lat")), _num(r.get("Long")), _num(r.get("PM2.5")), _num(r.get("PM10")),
                   _parse_local(r.get("DateTime")), now,
                   {"station_type": "ริมถนน" if str(r.get("Type")) == "11" else "พื้นที่ทั่วไป"})
        if it:
            items.append(it)
    if not items:
        raise RuntimeError("AirBKK: no usable station")
    return items


def _metres(lat1, lon1, lat2, lon2):
    """Great-circle distance in metres between two points."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * 6371000 * math.asin(math.sqrt(h))


def _is_bma_twin(lat, lon, bma_items):
    """True when a PCD station sits within BMA_TWIN_M of a BMA station: the same site, counted once."""
    return any(_metres(lat, lon, b["lat"], b["lng"]) <= BMA_TWIN_M for b in bma_items or [])


def _hourly(ids, now):
    """Latest hourly row (PM25 > 0) per Air4Thai station id, one request for all ids; {} on error.
    One id Air4Thai does not know fails the whole request, so pass only ids from its main feed."""
    if not ids:
        return {}
    hourly = {}
    since = datetime.fromtimestamp(now - MAX_AGE_H * 3600, BKK_TZ)
    today = datetime.fromtimestamp(now, BKK_TZ)
    q = (f"stationID={','.join(ids)}&param=PM25,PM10&type=hr"
         f"&sdate={since:%Y-%m-%d}&edate={today:%Y-%m-%d}&stime={since:%H}&etime=23")
    try:
        for st in _get(f"{AIR4THAI_HOURLY}?{q}").get("stations") or []:
            rows = [r for r in st.get("data") or [] if (r.get("PM25") or 0) > 0]  # 0 / null = sensor gap
            if rows:
                hourly[st["stationID"]] = rows[-1]
    except Exception as e:
        log.warning(f"Air4Thai hourly failed, using 24 h means: {e}")
        return {}
    return hourly


def _with_hourly(items, hourly):
    """BMA items with the latest hour from Air4Thai (relayed as bkp{MeasIndex}t). New dicts: published items stay as they are."""
    out = []
    for it in items:
        base = {k: v for k, v in it.items() if k not in ("pm25_1h", "pm25_1h_ts")}
        base["pm25_24h"] = it["pm25"]
        hr = hourly.get(f"bkp{it['id'].split(':')[1]}t")
        if hr:
            base.update(pm25_1h=_num(hr.get("PM25")), pm25_1h_ts=_parse_local(hr.get("DATETIMEDATA")))
        out.append(base)
    return out


def bkk_1h(items, now):
    """Mean of the latest hour over Bangkok stations whose hour is recent enough; None when they are too few."""
    fresh = [i for i in items if i.get("province") == "กรุงเทพมหานคร" and i.get("pm25_1h") is not None
             and i.get("pm25_1h_ts") is not None and now - i["pm25_1h_ts"] <= HOURLY_MAX_AGE_H * 3600]
    if len(fresh) < BKK_1H_MIN_POINTS:
        return None
    return {"pm25": round(sum(i["pm25_1h"] for i in fresh) / len(fresh), 1), "points": len(fresh),
            "ts": max(i["pm25_1h_ts"] for i in fresh)}


def _load_air4thai(now, skip_bma, bma_items=None, feed=None):
    data = feed or _get(AIR4THAI_URL)
    stations = []
    for s in data.get("stations") or []:
        if skip_bma and str(s.get("stationID") or "").startswith("bkp"):
            continue
        try:
            lat, lon = float(s["lat"]), float(s["long"])
        except (KeyError, TypeError, ValueError):
            continue
        if thai_regions.in_thailand(lat, lon):
            if skip_bma and _is_bma_twin(lat, lon, bma_items):
                continue
            stations.append((s, lat, lon))
    if not stations:
        raise RuntimeError("Air4Thai: no usable station")

    hourly = _hourly([s["stationID"] for s, _, _ in stations], now)
    items = []
    for s, lat, lon in stations:
        last = s.get("AQILast") or {}
        pm24 = _num((last.get("PM25") or {}).get("value"))
        hr = hourly.get(s["stationID"])
        extra = {"pm25_24h": pm24}
        if hr:
            hr_pm25, pm10, ts = _num(hr.get("PM25")), _num(hr.get("PM10")), _parse_local(hr.get("DATETIMEDATA"))
            extra.update({"pm25_1h": hr_pm25, "pm25_1h_ts": ts})
        else:
            pm10 = _num((last.get("PM10") or {}).get("value"))
            ts = _parse_local(f"{last.get('date')} {last.get('time')}")
        area = (s.get("areaTH") or "").split(",")
        it = _item("pcd", s.get("stationID"), s.get("nameTH"), area[0], area[-1], lat, lon, pm24, pm10, ts, now,
                   extra)  # no 24 h mean: dropped, one hour must not pass for a day
        if it:
            items.append(it)
    if not items:
        raise RuntimeError("Air4Thai: no usable station")
    return items


def _in_box(it):
    """In Bangkok and the provinces next to it: the area status() and the alerts speak for."""
    return BBOX[0] <= it["lat"] <= BBOX[2] and BBOX[1] <= it["lng"] <= BBOX[3]


NATIONAL_FIELDS = ("id", "name", "area", "province", "lat", "lng", "pm25", "level", "label", "color", "ts",
                   "source_label", "pm25_1h", "pm25_1h_ts")


def province_ranking(items):
    """One row per known province (one of the 77): the mean of its stations' 24 h means, highest first."""
    groups = {}
    for it in items:
        if thai_regions.region_of(it.get("province")):
            groups.setdefault(it["province"], []).append(it["pm25"])
    rows = []
    for province, vals in groups.items():
        pm25 = round(sum(vals) / len(vals), 1)
        lv = LEVELS[_pm25_band(pm25)]
        rows.append({"province": province, "region": thai_regions.region_of(province), "pm25": pm25,
                     "points": len(vals), "level": lv["level"], "label": lv["label"], "color": lv["color"]})
    return sorted(rows, key=lambda r: (-r["pm25"], r["province"]))


class AirService:
    def __init__(self):
        self.lock = threading.Lock()
        self.by_source = {}  # source -> last good list of items, all of Thailand
        self.items = []  # Bangkok and nearby, sorted: status() and the alerts
        self.wide = []  # all of Thailand, sorted: national()
        self.updated_at = None
        self.source_ts = None
        self.error = None
        self.thread = threading.Thread(target=self._loop, daemon=True)

    def start(self):
        self.thread.start()

    def refresh(self):
        now = int(time.time())
        errors = []
        with self.lock:
            by_source = dict(self.by_source)
        try:
            by_source["bma"] = _load_airbkk(now)
        except Exception as e:
            errors.append(f"AirBKK: {e}")
        feed = {}
        try:
            feed = _get(AIR4THAI_URL)
            by_source["pcd"] = _load_air4thai(now, skip_bma=bool(by_source.get("bma")),
                                              bma_items=by_source.get("bma"), feed=feed)
        except Exception as e:
            errors.append(f"Air4Thai: {e}")
        if by_source.get("bma"):
            relayed = {s.get("stationID") for s in feed.get("stations") or []}
            ids = [f"bkp{it['id'].split(':')[1]}t" for it in by_source["bma"]]
            by_source["bma"] = _with_hourly(by_source["bma"], _hourly([i for i in ids if i in relayed], now))

        # a station older than MAX_AGE_H is dropped here too, so the last good list cannot outlive its readings
        by_source = {k: [i for i in v if now - i["ts"] <= MAX_AGE_H * 3600] for k, v in by_source.items()}
        wide = sorted((it for src in by_source.values() for it in src), key=lambda i: -i["pm25"])
        items = [i for i in wide if _in_box(i)]
        latest = max((i["ts"] for i in items), default=None)
        with self.lock:
            self.by_source = by_source
            self.items = items
            self.wide = wide
            self.updated_at = now
            self.source_ts = latest
            self.error = "; ".join(errors) or None
        counts = ", ".join(f"{k} {sum(map(_in_box, v))}" for k, v in by_source.items())
        log.info(f"{len(items)} stations ({counts}), max PM2.5 {items[0]['pm25'] if items else '-'} µg/m³, "
                 f"{len(wide)} nationwide")
        if len(errors) == len(SOURCES):
            raise RuntimeError(self.error)

    def _loop(self):
        while True:
            try:
                self.refresh()
            except Exception as e:
                with self.lock:
                    self.error = str(e)
                log.warning(f"refresh error: {e}")
            time.sleep(REFRESH_SECONDS)

    def status(self):
        with self.lock:
            items = list(self.items)
            counts = {}
            for it in items:
                counts[it["level"]] = counts.get(it["level"], 0) + 1
            sources = {k: {"label": SOURCES[k], "count": sum(map(_in_box, v))} for k, v in self.by_source.items()}
            avg = round(sum(i["pm25"] for i in items) / len(items), 1) if items else None
            return {"updated_at": self.updated_at, "source_ts": self.source_ts, "error": self.error,
                    "total": len(items), "avg_pm25": avg, "bkk_1h": bkk_1h(items, int(time.time())),
                    "counts": counts, "sources": sources, "items": items}

    def national(self):
        with self.lock:
            wide = list(self.wide)
            updated_at, error = self.updated_at, self.error
        items = [{k: it[k] for k in NATIONAL_FIELDS if k in it} for it in wide]
        return {"updated_at": updated_at, "error": error, "total": len(items), "items": items,
                "provinces": province_ranking(items)}


air = AirService()
