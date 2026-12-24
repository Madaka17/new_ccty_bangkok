import time
from datetime import datetime

import backend.water.air_service as air
from backend.water.air_service import BKK_TZ

NOW = int(datetime(2026, 11, 26, 14, 30, tzinfo=BKK_TZ).timestamp())


def bma_item(sid, pm25=20.0):
    return air._item("bma", sid, "สถานี", "เขต", "กรุงเทพมหานคร", 13.75, 100.5, pm25, None, int(time.time()) - 600,
                     int(time.time()))


def test_hourly_takes_latest_positive_row_in_one_request(monkeypatch):
    calls = []

    def _get(url, body=None):
        calls.append(url)
        return {"stations": [{"stationID": "bkp1t", "data": [
            {"PM25": 30, "PM10": 40, "DATETIMEDATA": "2026-11-26 13:00"},
            {"PM25": 35.5, "PM10": 41, "DATETIMEDATA": "2026-11-26 14:00"},
            {"PM25": 0, "PM10": 0, "DATETIMEDATA": "2026-11-26 14:30"}]}]}

    monkeypatch.setattr(air, "_get", _get)
    out = air._hourly(["bkp1t", "bkp2t"], NOW)
    assert len(calls) == 1
    assert "stationID=bkp1t,bkp2t" in calls[0]
    assert out["bkp1t"]["PM25"] == 35.5
    assert "bkp2t" not in out


def test_hourly_without_ids_makes_no_request(monkeypatch):
    def _get(*a, **k):
        raise AssertionError("no request expected")

    monkeypatch.setattr(air, "_get", _get)
    assert air._hourly([], NOW) == {}


def test_hourly_error_is_empty(monkeypatch):
    def _get(*a, **k):
        raise OSError("down")

    monkeypatch.setattr(air, "_get", _get)
    assert air._hourly(["bkp1t"], NOW) == {}


def test_bkk_1h_is_mean_of_fresh_bangkok_hours(monkeypatch):
    monkeypatch.setattr(air, "BKK_1H_MIN_POINTS", 2)
    items = [
        {"province": "กรุงเทพมหานคร", "pm25": 20, "pm25_1h": 30.0, "pm25_1h_ts": NOW - 600},
        {"province": "กรุงเทพมหานคร", "pm25": 20, "pm25_1h": 31.0, "pm25_1h_ts": NOW - 3600},
        {"province": "กรุงเทพมหานคร", "pm25": 20, "pm25_1h": 90.0, "pm25_1h_ts": NOW - 3 * 3600 - 1},
        {"province": "เชียงใหม่", "pm25": 20, "pm25_1h": 90.0, "pm25_1h_ts": NOW - 60},
        {"province": "กรุงเทพมหานคร", "pm25": 20},
    ]
    assert air.bkk_1h(items, NOW) == {"pm25": 30.5, "points": 2, "ts": NOW - 600}


def test_bkk_1h_none_without_fresh_hours():
    assert air.bkk_1h([{"province": "กรุงเทพมหานคร", "pm25": 20}], NOW) is None
    assert air.bkk_1h([], NOW) is None


def test_bkk_1h_needs_enough_stations():
    hour = {"province": "กรุงเทพมหานคร", "pm25_1h": 48.0, "pm25_1h_ts": NOW - 600}
    assert air.bkk_1h([hour] * (air.BKK_1H_MIN_POINTS - 1), NOW) is None
    assert air.bkk_1h([hour] * air.BKK_1H_MIN_POINTS, NOW)["points"] == air.BKK_1H_MIN_POINTS


def test_refresh_gives_bma_items_their_hourly_value_in_new_dicts(monkeypatch):
    bma = [bma_item("12"), bma_item("13")]
    monkeypatch.setattr(air, "_load_airbkk", lambda now: bma)
    monkeypatch.setattr(air, "_load_air4thai", lambda now, skip_bma, bma_items=None, feed=None: [])
    requested = []

    def _get(url, body=None):
        if url == air.AIR4THAI_URL:
            return {"stations": [{"stationID": "bkp12t"}, {"stationID": "bkp14t"}]}
        requested.append(url)
        return {"stations": [{"stationID": "bkp12t", "data": [
            {"PM25": 41.0, "PM10": 50, "DATETIMEDATA": "2026-11-26 14:00"}]}]}

    monkeypatch.setattr(air, "_get", _get)
    svc = air.AirService()
    svc.refresh()
    assert len(requested) == 1
    # Air4Thai does not relay 13, and one unknown id fails the whole request
    assert "stationID=bkp12t&" in requested[0]
    by_id = {i["id"]: i for i in svc.items}
    assert by_id["bma:12"]["pm25"] == 20.0
    assert by_id["bma:12"]["pm25_24h"] == 20.0
    assert by_id["bma:12"]["pm25_1h"] == 41.0
    assert by_id["bma:12"]["pm25_1h_ts"] == air._parse_local("2026-11-26 14:00")
    assert "pm25_1h" not in by_id["bma:13"]
    assert "pm25_1h" not in bma[0]


def test_failed_hourly_keeps_items_and_drops_old_hour(monkeypatch):
    monkeypatch.setattr(air, "_load_airbkk", lambda now: [bma_item("12")])
    pcd = air._item("pcd", "50t", "จุฬา", "เขต", "กรุงเทพมหานคร", 13.75, 100.5, 25.0, None, int(time.time()),
                    int(time.time()))
    monkeypatch.setattr(air, "_load_air4thai", lambda now, skip_bma, bma_items=None, feed=None: [pcd])
    monkeypatch.setattr(air, "_get", lambda url, body=None: {"stations": [{"stationID": "bkp12t", "data": [
        {"PM25": 41.0, "PM10": 50, "DATETIMEDATA": "2026-11-26 14:00"}]}]})
    svc = air.AirService()
    svc.refresh()
    assert next(i for i in svc.items if i["id"] == "bma:12")["pm25_1h"] == 41.0

    def _down(url, body=None):
        raise OSError("down")

    monkeypatch.setattr(air, "_get", _down)
    svc.refresh()
    assert sorted(i["id"] for i in svc.items) == ["bma:12", "pcd:50t"]
    bma = next(i for i in svc.items if i["id"] == "bma:12")
    assert "pm25_1h" not in bma
