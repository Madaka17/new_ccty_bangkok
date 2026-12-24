"""PM2.5 outlook for Bangkok, three days ahead.

Open-Meteo's air-quality model gives hourly PM2.5 for the city. The model runs high or low, so each
hour is scaled by the ratio of the station average (a 24 h mean) to the model's 24 h mean up to now
(clamped to 0.5-2.0).
Refreshed hourly. On error the last good outlook is kept. At start it waits briefly for the station
first load, and an outlook that is not scaled to the stations is retried sooner.
"""
import json
import threading
import time
import urllib.request
from datetime import date, datetime, timedelta, timezone

from backend.water.air_service import LEVELS, _pm25_band, air
from backend.core.log import get_logger

log = get_logger("AirForecast")

FORECAST_URL = ("https://air-quality-api.open-meteo.com/v1/air-quality?latitude=13.75&longitude=100.52"
                "&hourly=pm2_5&timezone=Asia%2FBangkok&forecast_days=3&past_days=1")
REFRESH_SECONDS = 3600
RETRY_SECONDS = 300       # after a failed or unscaled refresh
STATION_WAIT_SECONDS = 60  # at start, how long to wait for the first station load
MAX_AGE_SECONDS = 6 * 3600  # an older outlook is hidden, not shown as today
BKK_TZ = timezone(timedelta(hours=7))
DAY_LABELS = ["วันนี้", "พรุ่งนี้", "มะรืนนี้"]
DAY_HOURS = range(6, 22)  # 06:00 to 21:00 local


def _local(s):
    """Open-Meteo local time string ('YYYY-MM-DDTHH:MM') as a naive datetime."""
    return datetime.strptime(s[:16], "%Y-%m-%dT%H:%M")


def build(model, station_avg, now):
    """Turn an Open-Meteo air-quality reply into the outlook. `now` is Bangkok local time."""
    if now.tzinfo is not None:
        now = now.astimezone(BKK_TZ).replace(tzinfo=None)
    current = now.replace(minute=0, second=0, microsecond=0)

    times = model["hourly"]["time"]
    values = model["hourly"]["pm2_5"]
    pairs = [(_local(t), v) for t, v in zip(times, values)]

    # the model's mean over the 24 hours ending now, so it is compared with a 24 h station mean
    window = [v for when, v in pairs if current - timedelta(hours=24) < when <= current and v is not None]
    model_mean = sum(window) / len(window) if window else None

    if station_avg is None or not model_mean:
        ratio = 1.0
    else:
        ratio = min(2.0, max(0.5, station_avg / model_mean))

    hours = []  # future hours only
    adjusted = []  # every hour with data, so a day's stats hold after its hours pass
    for when, v in pairs:
        if v is None:
            continue
        adj = round(v * ratio, 1)
        adjusted.append((when, adj))
        if when >= current:
            hours.append({"t": int(when.replace(tzinfo=BKK_TZ).timestamp()), "pm25": adj})

    days = []
    today = now.date()
    for i, label in enumerate(DAY_LABELS):
        day = today + timedelta(days=i)
        vals = [adj for when, adj in adjusted
                if when.date() == day and when.hour in DAY_HOURS]
        if not vals:
            continue
        mean = sum(vals) / len(vals)
        band = LEVELS[_pm25_band(mean)]
        days.append({
            "date": day.isoformat(),
            "label": label,
            "mean": round(mean, 1),
            "max": round(max(vals), 1),
            "level": band["level"],
            "label_th": band["label"],
            "color": band["color"],
        })

    return {"updated_at": int(time.time()), "ratio": round(ratio, 3), "hours": hours, "days": days}


def relabel(result, today):
    """Copy of a cached outlook for the date `today`: past days dropped, labels counted from today.

    The cached result is built hourly, so after midnight its "today" can be yesterday.
    The input is left unchanged.
    """
    days = []
    for d in result["days"]:
        offset = (date.fromisoformat(d["date"]) - today).days
        if 0 <= offset < len(DAY_LABELS):
            days.append({**d, "label": DAY_LABELS[offset]})
    return {**result, "days": days}


def bkk_average(items):
    """Mean PM2.5 of the Bangkok stations (same set as the page headline), or None."""
    vals = [i["pm25"] for i in items if i.get("province") == "กรุงเทพมหานคร" and i.get("pm25") is not None]
    return round(sum(vals) / len(vals), 1) if vals else None


class AirForecast:
    def __init__(self):
        self.lock = threading.Lock()
        self.result = None
        self.thread = threading.Thread(target=self._loop, daemon=True)

    def start(self):
        self.thread.start()

    def refresh(self):
        req = urllib.request.Request(FORECAST_URL, headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=30) as resp:
            model = json.loads(resp.read().decode("utf-8"))
        try:
            station_avg = bkk_average(air.status()["items"])
        except Exception as e:
            log.info(f"station average unavailable, using model only: {e}")
            station_avg = None
        result = build(model, station_avg, datetime.now(BKK_TZ))
        with self.lock:
            self.result = result
        log.info(f"{len(result['days'])} days, ratio {result['ratio']}")
        return station_avg is not None

    def _delay(self, ok):
        return REFRESH_SECONDS if ok else RETRY_SECONDS

    def _wait_for_stations(self):
        """Give the station thread a moment to load, so the first outlook is scaled."""
        deadline = time.monotonic() + STATION_WAIT_SECONDS
        while air.status()["updated_at"] is None and time.monotonic() < deadline:
            time.sleep(1)

    def _loop(self):
        self._wait_for_stations()
        while True:
            try:
                ok = self.refresh()
            except Exception as e:
                ok = False
                log.warning(f"refresh error: {e}")
            time.sleep(self._delay(ok))

    def status(self, now=time.time):
        with self.lock:
            r = self.result
        if r is None:
            return None
        t = now() if callable(now) else now
        if t - r["updated_at"] > MAX_AGE_SECONDS:
            return None
        return relabel(r, datetime.now(BKK_TZ).date())


air_forecast = AirForecast()
