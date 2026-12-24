"""North flow read from the cache: a gauge is offline against the clock, and no live gauge is no data."""
import time

from backend.water import north_flow as N


def _gauge(code, ts, status="normal"):
    return {"code": code, "name": code, "province": "นครสวรรค์", "river": "chao_phraya", "status": status, "q": 500,
            "ts": ts, "level_ts": ts, "qmax": 3000, "pct": 40, "peak": None, "forecast": None, "change_24h": None}


def _cached(monkeypatch, *stations):
    data = {"stations": list(stations), "alerts": [], "headline": {"tone": "green", "label": "ปกติ", "text": "x"},
            "bangkok": None, "data_time": time.time()}
    monkeypatch.setattr(N.ws._cache, "get", lambda key, ttl, fn: (data, False))
    return N.get_outlook()


def test_gauge_read_over_an_hour_ago_is_offline_though_cached_normal(monkeypatch):
    out = _cached(monkeypatch, _gauge("C.2", time.time() - (N.STALE_H + 1) * N.HOUR))
    assert out["stations"][0]["status"] == "offline" and out["stations"][0]["q"] is None
    assert (out["headline"]["tone"], "ยังไม่มีข้อมูล" in out["headline"]["text"]) == ("neutral", True)


def test_ten_minute_old_gauge_is_still_live(monkeypatch):
    out = _cached(monkeypatch, _gauge("C.2", time.time() - 600))
    assert out["stations"][0]["status"] == "normal"
    assert out["headline"]["tone"] == "green"


def _over(ts, level_ts, **kw):
    """A gauge over its bank: discharge at 'ts', water level at 'level_ts' (the two halves age separately)."""
    return {**_gauge("C.2", ts, status="overflow"), "q": 2000, "qmax": 1900, "pct": 105.0, "change_24h": None, "peak": None,
            "forecast": None, "latest10": {"t": ts, "q": 2000, "h": 1, "change_10m": 0, "change_1h": 0},
            "level_ts": level_ts, "msl": 12.0, "bank": 11.5, "ground": 9.0, "below_bank": -0.5, "level_pct": 110.0, **kw}


def test_fresh_level_keeps_the_overflow_alert_when_discharge_is_30_hours_old(monkeypatch):
    now = time.time()
    out = _cached(monkeypatch, _over(now - 30 * 3600, now - 600))
    s = out["stations"][0]
    assert s["status"] == "overflow" and s["msl"] == 12.0 and s["below_bank"] == -0.5
    assert s["q"] is None and s["pct"] is None and s["latest10"] is None
    assert any(a["code"] == "C.2" and a["tone"] == "red" for a in out["alerts"])
    assert out["headline"]["tone"] == "red"


def test_fresh_discharge_with_an_old_level_drops_the_level_only(monkeypatch):
    now = time.time()
    out = _cached(monkeypatch, _over(now - 600, now - 30 * 3600))
    s = out["stations"][0]
    assert s["q"] == 2000 and s["msl"] is None and s["below_bank"] is None and s["level_pct"] is None
    assert s["status"] == "overflow"        # still over the bank by discharge (pct 105)


def test_both_halves_old_is_offline_with_no_numbers(monkeypatch):
    now = time.time()
    out = _cached(monkeypatch, _over(now - 30 * 3600, now - 30 * 3600))
    s = out["stations"][0]
    assert s["status"] == "offline"
    assert all(s[k] is None for k in ("q", "pct", "msl", "below_bank", "level_pct", "latest10", "peak", "forecast"))
    assert not any(a["code"] == "C.2" for a in out["alerts"])


def test_cache_without_level_ts_does_not_crash(monkeypatch):
    old_cache = {k: v for k, v in _over(time.time() - 600, 0).items() if k != "level_ts"}
    out = _cached(monkeypatch, old_cache)
    s = out["stations"][0]
    assert s["q"] == 2000 and s["msl"] is None and s["below_bank"] is None


def test_live_discharge_without_qmax_or_a_live_level_keeps_q(monkeypatch):
    now = time.time()
    g = {**_gauge("C.2", now - 600, status="normal"), "qmax": None, "level_ts": now - 30 * 3600,
         "msl": 12.0, "below_bank": -0.5, "level_pct": 110.0}
    out = _cached(monkeypatch, g)
    s = out["stations"][0]
    assert s["q"] == 500
    assert s["msl"] is None and s["below_bank"] is None and s["level_pct"] is None


def test_a_routed_time_already_past_is_never_a_negative_hour(monkeypatch):
    read = time.time() - 4 * N.HOUR
    peak = {"t": read + 2 * N.HOUR, "q": 2900, "in_h": 2, "pct": 96.0, "status": "high", "high_at": read + N.HOUR}
    out = _cached(monkeypatch, {**_gauge("C.2", read), "peak": peak})
    assert out["stations"][0]["peak"]["in_h"] == 0
    text = out["alerts"][0]["text"]
    assert "น้ำมากในอีก ไม่ถึง 1 ชม." in text and "-" not in text
