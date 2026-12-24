"""Air: a source with no usable station is an error that keeps the last good list; old stations drop out."""
import time

import pytest

from backend.water import air_service as air

NOW = int(time.time())


def _bma(sid="1", ts=None):
    return air._item("bma", sid, "สถานี", "เขต", "กรุงเทพมหานคร", 13.75, 100.5, 40.0, 50.0,
                     NOW if ts is None else ts, NOW, {})


def _down(url, body=None):
    return {"status": "error", "message": "maintenance"}


def test_airbkk_without_a_usable_station_raises(monkeypatch):
    monkeypatch.setattr(air, "_get", _down)
    with pytest.raises(RuntimeError):
        air._load_airbkk(NOW)


def test_air4thai_without_a_usable_station_raises(monkeypatch):
    monkeypatch.setattr(air, "_get", _down)
    with pytest.raises(RuntimeError):
        air._load_air4thai(NOW, skip_bma=False, feed={"stations": []})


def test_failed_refresh_keeps_the_last_good_list(monkeypatch):
    monkeypatch.setattr(air, "_get", _down)
    svc = air.AirService()
    svc.by_source = {"bma": [_bma()]}
    with pytest.raises(RuntimeError):
        svc.refresh()
    st = svc.status()
    assert st["error"] and [i["id"] for i in st["items"]] == ["bma:1"]


def test_stations_older_than_the_limit_drop_out_after_an_outage(monkeypatch):
    monkeypatch.setattr(air, "_get", _down)
    svc = air.AirService()
    old = _bma()
    old["ts"] = NOW - (air.MAX_AGE_H + 1) * 3600
    svc.by_source = {"bma": [old]}
    with pytest.raises(RuntimeError):
        svc.refresh()
    st = svc.status()
    assert (st["total"], st["items"], st["avg_pm25"]) == (0, [], None)
