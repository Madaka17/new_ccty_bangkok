"""ThaiWater's road list: no answer raises, and a reading older than an hour (by its own time) is not counted or shown."""
import time
from datetime import datetime

import pytest

from backend.water import water_service as W


def _row(sid, cm, at):
    return {"id": sid, "station": {"id": sid, "station": "ซ.1", "latitude": 13.7, "longitude": 100.5},
            "geoCode": {"district": "วัฒนา"}, "measureValue": cm, "measureAt": at}


def _at(seconds_ago):
    """The feed's own wording: Bangkok local time, whatever the machine's TZ is."""
    return datetime.fromtimestamp(time.time() - seconds_ago, W.BKK_TZ).strftime("%Y-%m-%d %H:%M:%S")


OLD = 30 * 86400
SUMMARY = {"flooding": 1, "slight_flooding": 0, "normal": 3}


def _feed(monkeypatch, rows, summary=None):
    feed = {"meta": {"summary": summary or {}}, "data": rows}
    monkeypatch.setattr(W, "_get", lambda *a, **k: feed)


def test_answer_without_items_or_counts_is_no_data(monkeypatch):
    _feed(monkeypatch, [])
    with pytest.raises(RuntimeError):
        W._load_flood_roads()


def test_all_readings_old_without_counts_is_no_data(monkeypatch):
    _feed(monkeypatch, [_row("1", 15, _at(OLD))])
    with pytest.raises(RuntimeError):
        W._load_flood_roads()


def test_all_readings_old_with_summary_normal_is_no_data(monkeypatch):
    _feed(monkeypatch, [_row("1", 15, _at(OLD))], {"normal": 200})
    with pytest.raises(RuntimeError):
        W._load_flood_roads()


def test_old_summary_max_counts_as_a_reading(monkeypatch):
    feed_summary = {"normal": 200, "max": _row("9", 40, _at(OLD))}
    _feed(monkeypatch, [], feed_summary)
    with pytest.raises(RuntimeError):
        W._load_flood_roads()


def test_reading_older_than_an_hour_is_not_listed(monkeypatch):
    _feed(monkeypatch, [_row("1", 15, _at(600)), _row("2", 20, _at(3 * 3600))], SUMMARY)
    out = W._load_flood_roads()
    assert [i["id"] for i in out["items"]] == ["1"]


def test_reading_without_a_time_is_not_listed(monkeypatch):
    _feed(monkeypatch, [_row("3", 15, None), _row("4", 0, _at(60))], {"flooding": 0, "slight_flooding": 0, "normal": 1})
    assert W._load_flood_roads()["items"] == []


def test_mix_keeps_the_summary_counts_as_the_feed_gives_them(monkeypatch):
    _feed(monkeypatch, [_row("1", 15, _at(600)), _row("2", 20, _at(OLD))], SUMMARY)
    out = W._load_flood_roads()
    assert (out["flooding"], out["slight"], out["normal"]) == (1, 0, 3)
    assert [i["id"] for i in out["items"]] == ["1"]


def test_without_summary_counts_count_only_fresh_readings(monkeypatch):
    _feed(monkeypatch, [_row("1", 15, _at(600)), _row("2", 20, _at(OLD)), _row("3", 0, _at(600))])
    out = W._load_flood_roads()
    assert (out["flooding"], out["slight"], out["normal"]) == (1, 0, 1)
