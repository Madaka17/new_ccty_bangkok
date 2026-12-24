"""GET /api/water/map: the pinned answer, and one broken source leaves the other sources' points on the map.

backend.api.water is imported under a stub backend.services: the real one starts camera threads."""
import copy
import importlib
import json
import sys
import types
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.core import response_cache


@pytest.fixture(autouse=True)
def fresh_cache(monkeypatch):
    monkeypatch.setattr(response_cache, "_cache", response_cache.ResponseCache())


@pytest.fixture(scope="module", autouse=True)
def services_stub():
    """Same stub as test_api_micro_cache.py: the router binds to it, and the modules it imported are dropped afterwards."""
    before = set(sys.modules)
    stub = types.ModuleType("backend.services")
    stub.__getattr__ = lambda attr: MagicMock(name=attr)
    with pytest.MonkeyPatch.context() as mp:
        mp.setitem(sys.modules, "backend.services", stub)
        yield stub
    for name in set(sys.modules) - before:
        if name.startswith("backend.api."):
            sys.modules.pop(name, None)


METRO = {
    "water": [{"id": "w1", "kind": "river", "name": "Metro gauge", "district": "", "province": "กรุงเทพมหานคร",
               "lat": 13.70, "lng": 100.50, "ts": 1700000000, "status": "normal"}],
    "rain": [{"id": "r1", "kind": "rain", "name": "Metro rain", "district": "", "province": "กรุงเทพมหานคร",
              "lat": 13.80, "lng": 100.60, "ts": 1700000000, "status": "light"}],
    "dams": [{"id": "dam-metro", "kind": "dam", "name": "Metro dam", "district": "", "province": "P1",
              "lat": 13.0, "lng": 100.0, "ts": None, "status": "normal"}],
}
GAUGES = [
    {"name": "Gauge A", "amphoe": "A1", "province": "P1", "lat": 14.0, "lng": 100.0, "ts": 1700000000, "level": 5,
     "msl": 10.0, "bank": 11.0, "station_id": "S1", "pct": 55, "river": "Chao Phraya"},
    # within 0.001 degrees of the metro gauge: skipped
    {"name": "Gauge beside metro", "amphoe": "M", "province": "P0", "lat": 13.7004, "lng": 100.5002, "ts": 1700000000,
     "level": 3, "msl": 1.0, "bank": 2.0, "station_id": "S9", "pct": 10, "river": "Metro River"},
    # level 9 is not in the status table: offline
    {"name": "Gauge C", "amphoe": "C1", "province": "P3", "lat": 14.2, "lng": 100.2, "ts": 1700000050, "level": 9,
     "msl": None, "bank": None, "pct": None, "river": "R3"},
]
SENSORS = [
    {"id": "s1", "short_name": "Sukhumvit", "name": "Sukhumvit 71", "road": "Sukhumvit", "district": "Watthana",
     "lat": 13.73, "lng": 100.56, "ts": 1700000100, "status": "ok", "level_cm": 12, "max_cm": 40, "trend_th": "ขึ้น",
     "kind": "camera"},
    # no coordinates: skipped
    {"id": "s2", "short_name": "No coords", "name": "No coords", "road": "X", "district": "", "lat": None, "lng": None,
     "ts": 1700000100, "status": "ok", "level_cm": 0, "max_cm": 40, "trend_th": "", "kind": "camera"},
]
HDMS_NATIONAL = [
    {"id": "hd1", "lat": 14.10, "lng": 100.10, "place": "Route 1 km 50", "title": "น้ำท่วม", "amphoe": "Bang Pa-in",
     "province": "Ayutthaya", "ts": 1700000200, "active": True, "depth_cm": 30, "closure": "ปิด", "relief": "", "depot": "DOH"},
]
HDMS_STATUS = [
    {"id": "hd2", "lat": 13.5, "lng": 100.3, "place": None, "title": "Flood B", "amphoe": None,
     "province": "Samut Sakhon", "ts": 1700000300, "active": False, "depth_cm": None, "closure": None,
     "relief": "ผ่านได้", "depot": "DOH"},
    {"id": "hd3", "lat": None, "lng": None, "place": "no coords", "title": "x", "amphoe": "", "province": "",
     "ts": None, "active": True, "depth_cm": None, "closure": None, "relief": None, "depot": ""},
]
FLOODS = {"items": [
    # beside highway ticket hd1 (under 0.003 degrees): dropped
    {"id": "ld0", "lat": 14.1005, "lng": 100.1005, "place": "Beside ticket", "ts": 1700000390, "active": True,
     "description": "", "credit": None, "contributor": "x"},
    {"id": "ld1", "lat": 13.90, "lng": 100.90, "place": "Soi X", "ts": 1700000400, "active": True,
     "description": "น้ำขัง", "credit": None, "contributor": "Someone"},
    {"id": "ld2", "lat": 13.95, "lng": 100.95, "place": "Soi Y", "ts": 1700000500, "active": False,
     "description": "", "credit": "", "contributor": None},
]}
TRAFFY = {"items": [
    {"id": "t1", "lat": "13.75", "lng": "100.52", "address": "ซอย 1", "district": "บางนา", "ts": "1700000600",
     "text": "น้ำท่วม", "depth": "30 ซม", "photo": "p.jpg", "url": "u", "state": "กำลังดำเนินการ"},
]}
USERS = {"items": [
    {"id": "u1", "lat": 13.6, "lng": 100.6, "note": "", "ts": 1700000700, "ai_note": "ai", "depth_th": "ลึก",
     "photo": None, "ai_level_th": ""},
]}
BMA = {"items": [
    {"id": "b1", "title": "น้ำท่วม ถนน", "lat": 13.76, "lng": 100.5, "ts": 1700000800, "desc": "d"},
    {"id": "b2", "title": "no position", "lat": None, "lng": None, "ts": 1700000801, "desc": ""},
]}
JS100 = {"items": [{"text": "ข่าว น้ำ", "ts": 1700000900}, {"text": "ข่าวสอง", "ts": None}]}
RAIN = [
    # within 0.001 degrees of the metro rain gauge: skipped
    {"name": "Metro rain near", "amphoe": "x", "province": "P", "lat": 13.8002, "lng": 100.6001, "ts": 1,
     "rain_24h": 1.0, "rain_1h": 0.0},
    {"name": "Rain 2", "amphoe": "A", "province": "P", "lat": 13.9, "lng": 100.7, "ts": 1700001000,
     "rain_24h": 12.0, "rain_1h": 1.0},
]
DAMS = [
    {"name": "Dam A", "lat": 15.0, "lng": 100.0, "storage_pct": 95, "storage": 100, "max_storage": 105, "inflow": 5,
     "released": 3, "date": "2026-12-15"},
    {"name": "Dam B", "lat": 15.5, "lng": 100.5, "storage_pct": None, "storage": None, "max_storage": None,
     "inflow": None, "released": None, "date": None},
]

PINNED = {
    "water": [
        METRO["water"][0],
        {"id": "river-th-S1", "kind": "river", "name": "Gauge A", "district": "A1", "province": "P1", "lat": 14.0,
         "lng": 100.0, "ts": 1700000000, "status": "overflow", "msl": 10.0, "bank": 11.0, "diff_bank": 1.0,
         "storage_pct": 55, "river": "Chao Phraya"},
        {"id": "river-th-Gauge C", "kind": "river", "name": "Gauge C", "district": "C1", "province": "P3", "lat": 14.2,
         "lng": 100.2, "ts": 1700000050, "status": "offline", "msl": None, "bank": None, "diff_bank": None,
         "storage_pct": None, "river": "R3"},
    ],
    "rain": [
        METRO["rain"][0],
        {"id": "rain-th-13.9-100.7", "kind": "rain", "name": "Rain 2", "district": "A", "province": "P", "lat": 13.9,
         "lng": 100.7, "ts": 1700001000, "status": "heavy", "rain_24h": 12.0, "rain_1h": 1.0},
    ],
    "dams": [
        {"id": "dam-Dam A", "kind": "dam", "name": "Dam A", "district": "", "province": "P2", "lat": 15.0, "lng": 100.0,
         "ts": None, "status": "high", "storage_pct": 95, "storage": 100, "max_storage": 105, "inflow": 5, "released": 3,
         "date": "2026-12-15"},
        {"id": "dam-Dam B", "kind": "dam", "name": "Dam B", "district": "", "province": "P2", "lat": 15.5, "lng": 100.5,
         "ts": None, "status": "low", "storage_pct": None, "storage": None, "max_storage": None, "inflow": None,
         "released": None, "date": None},
    ],
    "roads_text": [
        {"text": "ข่าว น้ำ", "ts": 1700000900, "source": "JS100"},
        {"text": "ข่าวสอง", "ts": None, "source": "JS100"},
    ],
    "roads": [
        {"id": "sensor-s1", "kind": "sensor", "name": "Sukhumvit", "road": "Sukhumvit", "district": "Watthana",
         "province": "กรุงเทพมหานคร", "lat": 13.73, "lng": 100.56, "ts": 1700000100, "status": "ok", "depth_cm": 12,
         "max_cm": 40, "trend": "ขึ้น", "sensor_kind": "camera"},
        {"id": "ld1", "kind": "report", "name": "Soi X", "district": "Amphoe2", "province": "P2", "lat": 13.90,
         "lng": 100.90, "ts": 1700000400, "status": "report", "description": "น้ำขัง", "credit": "Someone"},
        {"id": "ld2", "kind": "report", "name": "Soi Y", "district": "Amphoe2", "province": "P2", "lat": 13.95,
         "lng": 100.95, "ts": 1700000500, "status": "report_ended", "description": "", "credit": "Longdo Traffic"},
        {"id": "hd1", "kind": "hdms", "name": "Route 1 km 50", "district": "Bang Pa-in", "province": "Ayutthaya",
         "lat": 14.10, "lng": 100.10, "ts": 1700000200, "status": "hdms", "depth_cm": 30,
         "description": "น้ำท่วม · ปิด", "credit": "DOH"},
        {"id": "hd2", "kind": "hdms", "name": "Flood B", "district": "", "province": "Samut Sakhon", "lat": 13.5,
         "lng": 100.3, "ts": 1700000300, "status": "hdms_ended", "depth_cm": None, "description": "Flood B · ผ่านได้",
         "credit": "DOH"},
        {"id": "traffy-t1", "kind": "traffy", "name": "ซอย 1", "district": "บางนา", "province": "กรุงเทพมหานคร",
         "lat": 13.75, "lng": 100.52, "ts": 1700000600, "status": "people", "description": "น้ำท่วม", "depth_text": "30 ซม",
         "photo": "p.jpg", "url": "u", "state": "กำลังดำเนินการ", "credit": "Traffy Fondue"},
        {"id": "user-u1", "kind": "user", "name": "คนแจ้งน้ำท่วม", "district": "Amphoe2", "province": "P2", "lat": 13.6,
         "lng": 100.6, "ts": 1700000700, "status": "people", "description": "ai", "depth_text": "ลึก", "photo": None,
         "state": "", "credit": "แจ้งผ่านเว็บนี้"},
        {"id": "bma-b1", "kind": "bma", "name": "น้ำท่วม ถนน", "district": "", "province": "กรุงเทพมหานคร", "lat": 13.76,
         "lng": 100.5, "ts": 1700000800, "status": "people", "description": "d", "credit": "ศูนย์จราจร กทม."},
    ],
}


def _answer(value):
    """A source's healthy answer: a fresh copy of `value` on every call, whatever the arguments."""
    return lambda *args, **kwargs: copy.deepcopy(value)


def _boom(*args, **kwargs):
    raise RuntimeError("boom")


def _sources(m):
    """One row per source: (log name, owner, method, healthy answer, a text that is in the answer only while it works)."""
    return [
        ("national gauges", m.province_flood, "gauges", _answer(GAUGES), "river-th-S1"),
        ("road sensors", m.flood_roads, "stations", _answer({"items": SENSORS}), "sensor-s1"),
        ("highway tickets", m.hdms_floods, "national", _answer(HDMS_NATIONAL), '"hd1"'),
        ("highway tickets", m.hdms_floods, "status", _answer({"items": HDMS_STATUS}), '"hd2"'),
        ("Longdo reports", m.incidents, "floods", _answer(FLOODS), '"ld1"'),
        ("Traffy reports", m.traffy_reports, "water_status", _answer(TRAFFY), '"traffy-t1"'),
        ("people's reports", m.user_reports, "recent", _answer(USERS), '"user-u1"'),
        ("BMA flood reports", m.bma_feed, "get", _answer(BMA), '"bma-b1"'),
        ("JS100 text", m.js100_floods, "status", _answer(JS100), "ข่าว น้ำ"),
        ("national rain gauges", m.province_flood, "rain_points", _answer(RAIN), "rain-th-13.9-100.7"),
        ("national dams", m.province_flood, "dams", _answer(DAMS), '"dam-Dam A"'),
    ]


@pytest.fixture
def water(monkeypatch):
    m = importlib.import_module("backend.api.water")
    app = FastAPI()
    app.include_router(m.router)
    rows = _sources(m)
    for _, owner, method, healthy, _ in rows:
        monkeypatch.setattr(owner, method, healthy, raising=False)
    monkeypatch.setattr(m.water_service, "get_map", _answer(METRO))
    monkeypatch.setattr(m.water_service, "_rain_level", lambda rain_24h: "heavy")
    monkeypatch.setattr(m.area_traffic, "locate", lambda lat, lng: ("P2", "Amphoe2"))
    return m, TestClient(app), rows


def test_pinned_answer(water):
    _, client, _ = water
    resp = client.get("/api/water/map")
    assert resp.status_code == 200
    assert resp.json() == PINNED


def test_empty_national_dams_keep_the_metro_dams(water, monkeypatch):
    m, client, _ = water
    monkeypatch.setattr(m.province_flood, "dams", _answer([]), raising=False)
    assert client.get("/api/water/map").json()["dams"] == METRO["dams"]


def test_metro_failure_answers_503(water, monkeypatch):
    m, client, _ = water
    monkeypatch.setattr(m.water_service, "get_map", _boom)
    resp = client.get("/api/water/map")
    assert resp.status_code == 503
    assert resp.json() == {"error": "boom"}


LABELS = ["national gauges", "road sensors", "highway tickets", "Longdo reports", "Traffy reports",
          "people's reports", "BMA flood reports", "JS100 text", "national rain gauges", "national dams"]


@pytest.mark.parametrize("label", LABELS)
def test_one_broken_source_leaves_the_other_points(water, monkeypatch, capsys, label):
    _, client, rows = water
    owner, method = next((o, mt) for name, o, mt, _, _ in rows if name == label)
    monkeypatch.setattr(owner, method, _boom, raising=False)
    resp = client.get("/api/water/map")
    assert resp.status_code == 200
    text = json.dumps(resp.json(), ensure_ascii=False)
    for name, _, _, _, marker in rows:
        assert (marker in text) == (name != label), name
    assert label in capsys.readouterr().out


def test_water_map_is_gzipped_and_built_once_per_ttl(water, monkeypatch):
    m, client, _ = water
    calls = []
    healthy = _answer(METRO)
    monkeypatch.setattr(m.water_service, "get_map", lambda *a, **k: (calls.append(1), healthy())[1])
    first = client.get("/api/water/map", headers={"Accept-Encoding": "gzip"})
    second = client.get("/api/water/map", headers={"Accept-Encoding": "gzip"})
    assert first.headers["content-encoding"] == "gzip"
    assert first.json() == second.json() == PINNED
    assert len(calls) == 1
