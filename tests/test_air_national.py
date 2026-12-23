"""Nationwide PM2.5: every Thai station on the map and in the province ranking; status() stays Bangkok and nearby."""
import time
from datetime import datetime

import backend.water.air_service as air
from backend.core import thai_regions as t
from backend.water.air_service import BKK_TZ, province_ranking

NOW = int(datetime(2026, 11, 26, 14, 30, tzinfo=BKK_TZ).timestamp())  # feed times are Bangkok time; CI runs in UTC


def item(sid, lat, lng, pm25, province, ts_age=600):
    now = int(time.time())
    return air._item("pcd", sid, "สถานี", "อำเภอ", province, lat, lng, pm25, None, now - ts_age, now)


def test_province_ranking_is_the_mean_per_known_province_sorted_high_to_low():
    rows = province_ranking([
        {"province": "กรุงเทพมหานคร", "pm25": 20.0},
        {"province": "กรุงเทพมหานคร", "pm25": 30.0},
        {"province": "เชียงใหม่", "pm25": 50.0},
        {"province": "ชลบุรี", "pm25": 50.0},
        {"province": "Pattaya", "pm25": 90.0},  # not one of the 77: skipped
        {"province": "", "pm25": 90.0},
    ])
    assert rows == [
        {"province": "ชลบุรี", "region": t.EAST, "pm25": 50.0, "points": 1,
         "level": "unhealthy", "label": "เริ่มมีผลต่อสุขภาพ", "color": "#FF8C00"},
        {"province": "เชียงใหม่", "region": t.NORTH, "pm25": 50.0, "points": 1,
         "level": "unhealthy", "label": "เริ่มมีผลต่อสุขภาพ", "color": "#FF8C00"},
        {"province": "กรุงเทพมหานคร", "region": t.CENTRAL, "pm25": 25.0, "points": 2,
         "level": "good", "label": "ดี", "color": "#4CC74A"},
    ]


def test_load_air4thai_keeps_stations_anywhere_in_thailand_and_drops_the_rest(monkeypatch):
    def station(sid, lat, lng):
        return {"stationID": sid, "nameTH": "สถานี", "areaTH": "ตำบลศรีภูมิ,อำเภอเมืองเชียงใหม่,จังหวัดเชียงใหม่",
                "lat": str(lat), "long": str(lng),
                "AQILast": {"PM25": {"value": "23.5"}, "PM10": {"value": "40"},
                            "date": "2026-11-26", "time": "14:00"}}

    monkeypatch.setattr(air, "_get", lambda url, body=None: {"stations": []})
    feed = {"stations": [station("50t", 18.79, 98.98), station("99t", 30.0, 98.98)]}
    items = air._load_air4thai(NOW, skip_bma=False, feed=feed)
    assert [i["id"] for i in items] == ["pcd:50t"]
    assert items[0]["province"] == "เชียงใหม่"


def test_national_lists_every_station_while_status_keeps_bangkok_and_nearby(monkeypatch):
    bma = [air._item("bma", "12", "สถานี", "เขตบางรัก", "กรุงเทพมหานคร", 13.72, 100.52, 20.0, None,
                     int(time.time()) - 600, int(time.time()))]
    chiang_mai = item("50t", 18.79, 98.98, 40.0, "เชียงใหม่")
    monkeypatch.setattr(air, "_load_airbkk", lambda now: bma)
    monkeypatch.setattr(air, "_load_air4thai", lambda now, skip_bma, bma_items=None, feed=None: [chiang_mai])
    monkeypatch.setattr(air, "_get", lambda url, body=None: {"stations": []})
    svc = air.AirService()
    svc.refresh()

    status = svc.status()
    assert [i["id"] for i in status["items"]] == ["bma:12"]
    assert status["total"] == 1
    assert status["avg_pm25"] == 20.0
    assert status["counts"] == {"good": 1}
    assert status["sources"] == {"bma": {"label": "AirBKK (กทม.)", "count": 1},
                                 "pcd": {"label": "Air4Thai (คพ.)", "count": 0}}

    national = svc.national()
    assert set(national) == {"updated_at", "error", "total", "items", "provinces"}
    assert national["total"] == 2
    assert {i["id"] for i in national["items"]} == {"bma:12", "pcd:50t"}
    assert national["provinces"][0]["province"] == "เชียงใหม่"
    assert set(national["items"][0]) <= {"id", "name", "area", "province", "lat", "lng", "pm25", "level",
                                         "label", "color", "ts", "source_label", "pm25_1h", "pm25_1h_ts"}
