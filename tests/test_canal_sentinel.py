"""A BMA canal gauge that reports -99 m is a dead gauge, not a reading (water_service.py _load_bma_canals)."""
import json
import time
import urllib.request

from backend.water import water_service


class _FakeResponse:
    def __init__(self, body):
        self._body = body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self):
        return self._body


def test_minus_99_reading_is_offline(monkeypatch):
    now_ms = int(time.time() * 1000)
    station = {"water_id": 26, "water_code": "WL.BKA.01", "wl_in": -99, "status": 1,
               "left_bank": 3.5, "right_bank": 3.5, "site_timestamp": f"/Date({now_ms})/",
               "latitude": 13.8, "longitude": 100.5, "water_shortname": "WL.BKA.01",
               "district_name": "บางเขน", "river_name": "คลองประปา"}
    body = json.dumps([station]).encode("utf-8")
    monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout=None: _FakeResponse(body))
    rows = water_service._load_bma_canals()
    assert len(rows) == 1
    assert rows[0]["level"] == "offline"
    assert rows[0]["msl"] is None
