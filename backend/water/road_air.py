"""PM2.5 by main road in Bangkok, from the bkk-pm25-road app's method (forecastEngine.js).

Readings come from Air4Thai (Pollution Control Department) for the Bangkok stations. Open-Meteo's
air-quality model gives nine city zones that fill the gaps between stations. Each road is averaged
over its points, every 1 km: `now` is the hourly PM2.5, the other figures are 24 h means, and the
48 h forecast fades from the current 24 h mean back to the model. These are estimates, not readings.
"""
import bisect
import json
import math
import os
import threading
import time
from datetime import datetime, timedelta

import numpy as np

from backend.core.log import get_logger
from backend.water.air_service import AIR4THAI_HOURLY, AIR4THAI_URL, BKK_TZ, _get

log = get_logger("RoadAir")

ZONES = [(13.7563, 100.5018), (13.8280, 100.5610), (13.9130, 100.5980), (13.7650, 100.6430),
         (13.8150, 100.7450), (13.6850, 100.6480), (13.6950, 100.5250), (13.7380, 100.4650),
         (13.6450, 100.4150)]
AQ_URL = ("https://air-quality-api.open-meteo.com/v1/air-quality?latitude=" + ",".join(str(a) for a, _ in ZONES)
          + "&longitude=" + ",".join(str(b) for _, b in ZONES)
          + "&hourly=pm2_5&past_days=14&forecast_days=3&timezone=Asia%2FBangkok")
with open(os.path.join(os.path.dirname(__file__), "bangkok_roads.json"), encoding="utf-8") as f:
    ROADS = json.load(f)
REFRESH_SECONDS = 1800
RETRY_SECONDS = 300
MAX_AGE_SECONDS = 3 * 3600
TAU = 18  # hours for the forecast to fade back to the model


def _clean(v):
    """A PM2.5 reading in µg/m³, or NaN for a missing, zero or out-of-range value."""
    try:
        f = float(v)
    except (TypeError, ValueError):
        return np.nan
    return f if 0 < f < 500 else np.nan


def _r(x, nd):
    """A finite float rounded, or None: the JSON never holds NaN."""
    x = float(x)
    return round(x, nd) if math.isfinite(x) else None


def _km(lat1, lon1, lat2, lon2):
    """Great-circle distance in km; broadcasts over numpy arrays."""
    p1, p2 = np.radians(lat1), np.radians(lat2)
    h = np.sin((p2 - p1) / 2) ** 2 + np.cos(p1) * np.cos(p2) * np.sin(np.radians(lon2 - lon1) / 2) ** 2
    return 2 * 6371 * np.arcsin(np.sqrt(np.clip(h, 0, 1)))


def _unix(times, i):
    return int(datetime.strptime(times[i], "%Y-%m-%dT%H:%M").replace(tzinfo=BKK_TZ).timestamp())


def _bangkok(stations):
    """(id, name, lat, lng) of the Bangkok stations with a usable position."""
    out, seen = [], set()
    for s in stations:
        sid = str(s.get("stationID") or "")
        if sid in seen or ("กรุงเทพ" not in (s.get("areaTH") or "") and not sid.startswith("bkp")):
            continue
        try:
            lat, lng = float(s["lat"]), float(s["long"])
        except (KeyError, TypeError, ValueError):
            continue
        if math.isfinite(lat) and math.isfinite(lng):
            seen.add(sid)
            out.append((sid, s.get("nameTH") or "", lat, lng))
    return out


def _rolling24(values, need):
    """Trailing 24 h mean along the last axis; NaN where fewer than `need` hours have a value."""
    pad = np.full(values.shape[:-1] + (23,), np.nan)
    win = np.lib.stride_tricks.sliding_window_view(np.concatenate([pad, values], axis=-1), 24, axis=-1)
    ok = np.isfinite(win)
    n = ok.sum(-1)
    total = np.where(ok, win, 0.0).sum(-1)
    # counting, not nanmean: an all-NaN slice would warn
    return np.divide(total, n, out=np.full(n.shape, np.nan), where=n >= need)


def _mean(x, axis):
    ok = np.isfinite(x)
    n = ok.sum(axis)
    return np.divide(np.where(ok, x, 0.0).sum(axis), n, out=np.full(n.shape, np.nan), where=n > 0)


def _max(x, axis):
    m = np.where(np.isfinite(x), x, -np.inf).max(axis)
    return np.where(np.isfinite(m), m, np.nan)


def _shift(x, h):
    """x[:, t + h] for every t, NaN past the end."""
    out = np.full(x.shape, np.nan)
    out[:, :-h] = x[:, h:]
    return out


def _spread(km, values):
    """Station values (S, K) onto points (P, S) by inverse distance -> (P, K).

    Uses the nearest 5 stations within 12 km, or the nearest 3 when none is that close.
    """
    order = np.argsort(km, axis=1)
    kmo = np.take_along_axis(km, order, 1)
    vo = np.isfinite(values)[order]  # (P, S, K)
    near = vo & (kmo <= 12)[:, :, None]
    use = np.where(near.any(1, keepdims=True), near & (np.cumsum(near, 1) <= 5), vo & (np.cumsum(vo, 1) <= 3))
    w = np.where(use, 1 / np.maximum(kmo, 0.25)[:, :, None] ** 2, 0.0)
    total = w.sum(1)
    num = (w * np.where(vo, values[order], 0.0)).sum(1)
    return np.divide(num, total, out=np.full(total.shape, np.nan), where=total > 0)


def _zone_mix(w, zone):
    """Weighted mean of the zones (w: N x 9, zone: 9 x T), skipping NaN; NaN where none is valid."""
    ok = np.isfinite(zone).astype(float)
    num = w @ np.where(ok > 0, zone, 0.0)
    den = w @ ok
    return np.divide(num, den, out=np.full(num.shape, np.nan), where=den > 0)


def _sample(points):
    """Points every 1 km along the road, both ends included."""
    pts = np.asarray(points, dtype=float)
    if len(pts) == 1:
        return pts
    seg = _km(pts[:-1, 0], pts[:-1, 1], pts[1:, 0], pts[1:, 1])
    cum = np.concatenate([[0.0], np.cumsum(seg)])
    d = np.arange(0.0, cum[-1], 1.0)
    out = np.column_stack([np.interp(d, cum, pts[:, 0]), np.interp(d, cum, pts[:, 1])])
    if len(d) and cum[-1] - d[-1] <= 0.05:  # a last step under 50 m is replaced by the end
        out[-1] = pts[-1]
    else:
        out = np.vstack([out, pts[-1]])
    return out


def build(stations, history, aq, roads, now):
    """The figures for each road. `now` is an aware datetime. Raises ValueError with no fresh station."""
    cur = now.astimezone(BKK_TZ).replace(tzinfo=None, minute=0, second=0, microsecond=0)
    times = aq[0]["hourly"]["time"]
    c = bisect.bisect_right(times, cur.strftime("%Y-%m-%dT%H:%M")) - 1

    bkk = _bangkok(stations)
    index = {t: i for i, t in enumerate(times)}
    by_id = {str(h.get("stationID")): h.get("data") or [] for h in history}
    hourly = np.full((len(bkk), len(times)), np.nan)
    for j, (sid, _, _, _) in enumerate(bkk):
        for row in by_id.get(sid, []):
            i = index.get(str(row.get("DATETIMEDATA") or "")[:13].replace(" ", "T") + ":00")
            if i is not None:
                hourly[j, i] = _clean(row.get("PM25"))
    hourly[:, c + 1:] = np.nan
    roll = _rolling24(hourly, 12)

    # the data hour: the newest of the last 4 hours that at least 60% of the fresh stations reported
    lo = max(0, c - 3)
    fresh = np.isfinite(hourly[:, lo:c + 1]).any(1)
    if not fresh.any():
        raise ValueError("no station reported in the last 4 hours")
    rep = np.isfinite(hourly[fresh, lo:c + 1]).sum(0)
    enough = np.flatnonzero(rep >= 0.6 * fresh.sum())
    a = lo + (enough[-1] if len(enough) else len(rep) - 1 - int(np.argmax(rep[::-1])))

    win = hourly[:, a - 3:a + 1]
    k = np.where(np.isfinite(win), np.arange(4), -1).max(1)
    last = np.where(k >= 0, win[np.arange(len(bkk)), np.maximum(k, 0)], np.nan)
    last24 = np.where(np.isfinite(roll[:, a]), roll[:, a], roll[:, a - 1])
    keep = np.isfinite(last) & np.isfinite(last24)
    bkk = [b for b, ok in zip(bkk, keep) if ok]
    hourly, roll, last, last24 = hourly[keep], roll[keep], last[keep], last24[keep]
    lat = np.array([b[2] for b in bkk])
    lng = np.array([b[3] for b in bkk])

    zone = np.array([[_clean(v) for v in z["hourly"]["pm2_5"]] for z in aq])
    zone_roll = _rolling24(zone, 18)
    # an empty Open-Meteo answer must not replace the last good result with nulls
    if not np.isfinite(zone_roll[:, a]).any():
        raise ValueError("Open-Meteo has no PM2.5 at the data hour")
    zlat = np.array([z[0] for z in ZONES])
    zlng = np.array([z[1] for z in ZONES])
    wz = 1 / np.maximum(_km(lat[:, None], lng[:, None], zlat[None], zlng[None]), 0.5) ** 2
    zone_st = _zone_mix(wz, zone_roll)
    diff = roll[:, :a] - zone_st[:, :a]
    bias = float(_mean(diff.ravel(), 0))
    if not math.isfinite(bias):
        raise ValueError("cannot compute the station-zone bias")
    base = zone_st + bias

    # past forecast errors: forecast each origin hour 1..24 h on, score the highest value
    past = roll.copy()
    past[:, a:] = np.nan
    best_obs = np.full(past.shape, -np.inf)
    best_fc = np.full(past.shape, -np.inf)
    count = np.zeros(past.shape, dtype=int)
    for h in range(1, 25):
        fo = _shift(past, h)
        fc = _shift(base, h) + (past - base) * math.exp(-h / TAU)
        ok = np.isfinite(fo) & np.isfinite(fc) & np.isfinite(past) & np.isfinite(base)
        best_obs = np.where(ok, np.maximum(best_obs, fo), best_obs)
        best_fc = np.where(ok, np.maximum(best_fc, fc), best_fc)
        count += ok
    good = count >= 18
    errors = best_obs[good] - best_fc[good]
    mae = round(float(np.abs(errors).mean()), 1) if len(errors) >= 10 else None

    out_roads = []
    for road in roads:
        pts = _sample(road["points"])
        plat, plng = pts[:, 0:1], pts[:, 1:2]
        km_st = _km(plat, plng, lat[None], lng[None])  # (P, S)
        wp = 1 / np.maximum(_km(plat, plng, zlat[None], zlng[None]), 0.5) ** 2
        base_pt = _zone_mix(wp, zone_roll) + bias  # (P, T)
        now_pt = _spread(km_st, last[:, None])[:, 0]
        p24 = _spread(km_st, last24[:, None])[:, 0]
        past_pt = _spread(km_st, roll[:, a - 24:a])  # (P, 24)
        dev = p24 - base_pt[:, a]
        fc = np.maximum(2.0, base_pt[:, a:a + 48] + dev[:, None] * np.exp(-np.arange(48) / TAU))
        road_fc = _mean(fc, 0)
        road_past = _mean(past_pt, 0)
        head = road_fc[:24]
        h_peak = int(np.argmax(np.where(np.isfinite(head), head, -np.inf)))
        peak = head[h_peak]
        dmin = km_st.min(0)
        chance = None
        if mae is not None and np.isfinite(peak):
            chance = int(round(100 * np.mean(errors > 37.5 - peak)))
        out_roads.append({
            "id": road["id"], "name": road["name"], "section": road["section"], "district": road["district"],
            "now": _r(_mean(now_pt, 0), 1),
            "avg24": _r(road_fc[0], 1),
            "max24": _r(_max(fc[:, 0], 0), 1),
            "yesterday": _r(road_past[0], 1),
            "peak": {"t": _unix(times, a + h_peak), "pm25": _r(peak, 1)},
            "chance": chance,
            "hours": [{"t": _unix(times, a - 24 + k), "pm25": _r(road_past[k], 1)} for k in range(24)]
                     + [{"t": _unix(times, a + h), "pm25": _r(road_fc[h], 1)} for h in range(48)],
            "nearest": [{"name": bkk[j][1], "km": _r(dmin[j], 2), "pm25": _r(last24[j], 1)}
                        for j in np.argsort(dmin)[:3]],
        })

    return {"updated_at": int(now.timestamp()), "data_ts": _unix(times, a), "stations": len(bkk),
            "mae": mae, "roads": out_roads}


class RoadAir:
    def __init__(self):
        self.lock = threading.Lock()
        self.result = None
        self.thread = threading.Thread(target=self._loop, daemon=True)

    def start(self):
        self.thread.start()

    def refresh(self):
        now = datetime.now(BKK_TZ)
        stations = _get(AIR4THAI_URL).get("stations") or []
        ids = ",".join(sid for sid, _, _, _ in _bangkok(stations))
        since = now - timedelta(days=14)
        history = _get(f"{AIR4THAI_HOURLY}?stationID={ids}&param=PM25&type=hr"
                       f"&sdate={since:%Y-%m-%d}&edate={now:%Y-%m-%d}&stime=00&etime=23").get("stations") or []
        result = build(stations, history, _get(AQ_URL), ROADS, now)
        with self.lock:
            self.result = result
        log.info(f"{len(result['roads'])} roads from {result['stations']} stations")

    def _loop(self):
        while True:
            try:
                self.refresh()
                delay = REFRESH_SECONDS
            except Exception as e:
                delay = RETRY_SECONDS
                log.warning(f"refresh error: {e}")
            time.sleep(delay)

    def status(self, now=time.time):
        with self.lock:
            r = self.result
        if r is None:
            return None
        t = now() if callable(now) else now
        if t - r["updated_at"] > MAX_AGE_SECONDS:
            return None
        return r


road_air = RoadAir()
