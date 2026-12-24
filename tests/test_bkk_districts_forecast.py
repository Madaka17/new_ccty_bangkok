"""District rain forecast: a forecast older than 12 h is not used, and a missing one is no figure, never 0."""
import time

from backend.water import bkk_districts as B


def _sources():
    return {"water": lambda: {"water": []}, "roads": lambda: {"wet": []}, "rain": lambda: [],
            "reports": lambda: [], "river": lambda: []}


def _boom(points):
    raise OSError("open-meteo down")


def _district(**kw):
    d = {"canals": {"overflow": 0, "high": 0, "rising": 0}, "river": {"below_bank": None, "outlook_over": False},
         "road_cm": 0, "rain24": 0, "rain_next24": None, "rain_3d": None, "reports": 0}
    return {**d, **kw}


def test_forecast_older_than_twelve_hours_is_not_used(monkeypatch, tmp_path):
    monkeypatch.setattr(B, "rain_forecast", _boom)
    o = B.BkkDistricts(str(tmp_path), _sources())
    o.forecast = {n: (120.0, 200.0) for n in B.middles()}
    o.forecast_at = time.time() - 13 * 3600
    o.refresh()
    assert all(d["rain_next24"] is None and d["rain_3d"] is None for d in o.data["districts"])
    assert o.data["totals"]["rain_next24_max"] is None


def test_recent_forecast_is_still_used(monkeypatch, tmp_path):
    monkeypatch.setattr(B, "rain_forecast", _boom)
    o = B.BkkDistricts(str(tmp_path), _sources())
    o.forecast = {n: (40.0, 60.0) for n in B.middles()}
    o.forecast_at = time.time() - 600
    o.refresh()
    assert {d["rain_next24"] for d in o.data["districts"]} == {40.0}


def test_missing_forecast_does_not_score_or_count_as_zero():
    s, why = B.score(_district(rain_next24=None, rain_3d=None))
    assert (s, why) == (0, [])
    assert B.score(_district(rain_next24=80.0))[0] == 15


def test_stale_road_sensors_are_no_data_not_zero(monkeypatch, tmp_path):
    monkeypatch.setattr(B, "rain_forecast", _boom)
    o = B.BkkDistricts(str(tmp_path), {**_sources(), "roads": lambda: {"wet": [], "stale": True, "total": 0}})
    o.refresh()
    assert o.data["totals"]["roads_wet"] is None
    assert all(d["roads"] is None and d["road_cm"] is None for d in o.data["districts"])


def test_ai_facts_say_when_road_sensor_data_is_missing(monkeypatch, tmp_path):
    monkeypatch.setattr(B, "rain_forecast", _boom)
    o = B.BkkDistricts(str(tmp_path), {**_sources(), "roads": lambda: {"wet": [], "stale": True, "total": 0}})
    o.refresh()
    seen = []
    monkeypatch.setattr(o, "_ask", lambda prompt, facts, schema, n: seen.append(facts) or {})
    monkeypatch.setattr(o, "_write_ai", lambda sig, build: build())
    o.analyse()
    assert seen and all(f["road_sensors"] == "ไม่มีข้อมูลเครื่องวัดน้ำบนถนน" for f in seen[0])
