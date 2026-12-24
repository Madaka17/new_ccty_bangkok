"""Water summary and chat: a failed flood-road load is no data, never a dry road network."""
import time

from backend.agents import chat_context as cc
from backend.agents import chat_offline as co
from backend.water import water_service as W

ROADS_OK = {"flooding": 0, "slight": 0, "normal": 5, "items": []}


def _zone(watch="green"):
    return {"id": "bkk_1", "name": "กรุงเทพฯ", "areas": "บางนา", "watch": watch, "alert": watch, "rain_24h": 0,
            "rain_6h": 0, "prob_24h": 0, "gust_max": 0, "storm_at": None, "lat": 13.7, "lng": 100.5}


def _w(roads, weather):
    return {"updated_at": int(time.time()), "flood_roads": roads, "river": [], "canals": [], "weather": weather}


def test_failed_flood_road_load_is_none_and_named_in_errors(monkeypatch):
    def down(*a, **k):
        raise OSError("down")
    monkeypatch.setattr(W, "_load_flood_roads", down)
    monkeypatch.setattr(W, "_load_river", lambda: [])
    for name in ("_load_canals", "_load_tide", "_load_rain_warnings", "_load_official_stations"):
        monkeypatch.setattr(W, name, lambda: [])
    monkeypatch.setattr(W._cache, "get", down)
    s = W._build_summary()
    assert s["flood_roads"] is None and "flood_roads" in s["errors"]


def test_no_road_data_is_not_called_normal():
    text = co._flood_reply(_w(None, [_zone()]))
    assert "ยังไม่มีข้อมูล" in text and "สถานการณ์ปกติ" not in text and "ท่วม 0 จุด" not in text


def test_normal_only_when_rain_zones_and_roads_are_both_there():
    assert "สถานการณ์ปกติ" in co._flood_reply(_w(ROADS_OK, [_zone()]))
    assert "สถานการณ์ปกติ" not in co._flood_reply(_w(ROADS_OK, []))
    assert "สถานการณ์ปกติ" not in co._flood_reply(_w(None, []))


def test_water_context_without_road_data_says_no_data():
    text = "\n".join(cc.water_context(_w(None, [_zone()])))
    assert "เซ็นเซอร์น้ำท่วมถนน กทม.: ยังไม่มีข้อมูล" in text and "ท่วม 0 จุด" not in text
