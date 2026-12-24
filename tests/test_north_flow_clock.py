"""North flow read from the cache: a gauge is offline against the clock, and no live gauge is no data."""
import time

from backend.water import north_flow as N


def _gauge(code, ts, status="normal"):
    return {"code": code, "name": code, "province": "นครสวรรค์", "river": "chao_phraya", "status": status, "q": 500,
            "ts": ts, "pct": 40, "peak": None, "forecast": None, "change_24h": None}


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
