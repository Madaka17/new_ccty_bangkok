"""ThaiWater's road list: no answer raises, and a reading older than an hour (by its own time) is not shown."""
import time

import pytest

from backend.water import water_service as W


def _row(sid, cm, at):
    return {"id": sid, "station": {"id": sid, "station": "ซ.1", "latitude": 13.7, "longitude": 100.5},
            "geoCode": {"district": "วัฒนา"}, "measureValue": cm, "measureAt": at}


def _at(seconds_ago):
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - seconds_ago))


def test_answer_without_items_or_counts_is_no_data(monkeypatch):
    monkeypatch.setattr(W, "_get", lambda *a, **k: {"meta": {"summary": {}}, "data": []})
    with pytest.raises(RuntimeError):
        W._load_flood_roads()


def test_reading_older_than_an_hour_is_not_listed(monkeypatch):
    feed = {"meta": {"summary": {"flooding": 1, "slight_flooding": 0, "normal": 3}},
            "data": [_row("1", 15, _at(600)), _row("2", 20, _at(3 * 3600))]}
    monkeypatch.setattr(W, "_get", lambda *a, **k: feed)
    out = W._load_flood_roads()
    assert [i["id"] for i in out["items"]] == ["1"]


def test_reading_without_a_time_is_not_listed(monkeypatch):
    feed = {"meta": {"summary": {"flooding": 0, "slight_flooding": 0, "normal": 1}}, "data": [_row("3", 15, None)]}
    monkeypatch.setattr(W, "_get", lambda *a, **k: feed)
    assert W._load_flood_roads()["items"] == []
