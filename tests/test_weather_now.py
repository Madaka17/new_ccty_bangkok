import time

import pytest

from backend.water import weather_now


def _entry(at=None):
    at = time.time() if at is None else at
    return {
        "time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(at)),
        "data": {
            "instant": {"details": {"air_temperature": 21.5, "relative_humidity": 80, "wind_speed": 9.2}},
            "next_1_hours": {"summary": {"symbol_code": "clearsky_day"}, "details": {"precipitation_amount": 0}},
        },
    }


def _place(monkeypatch, series, fetched_at=None):
    monkeypatch.setattr(weather_now, "_place", lambda lat, lng: (13.76, 100.5))
    monkeypatch.setattr(weather_now, "_series", lambda lat, lng: series)
    monkeypatch.setattr(weather_now, "_cache", {(13.76, 100.5): (time.time() if fetched_at is None else fetched_at, series)})


def test_get_reports_wind_speed_and_temp(monkeypatch):
    _place(monkeypatch, [_entry(time.time() - 1800)])
    out = weather_now.get()
    assert out["wind_speed"] == 9.2
    assert out["temp"] == 21.5


def test_get_is_no_data_when_no_entry_is_for_this_hour(monkeypatch):
    _place(monkeypatch, [_entry(time.time() - 5 * 86400)])
    with pytest.raises(RuntimeError):
        weather_now.get()


def test_get_is_no_data_when_the_series_was_fetched_over_six_hours_ago(monkeypatch):
    _place(monkeypatch, [_entry(time.time() - 1800)], fetched_at=time.time() - 7 * 3600)
    with pytest.raises(RuntimeError):
        weather_now.get()


def test_get_updated_at_is_the_fetch_time(monkeypatch):
    fetched = time.time() - 600
    _place(monkeypatch, [_entry(time.time() - 1800)], fetched_at=fetched)
    assert weather_now.get()["updated_at"] == int(fetched)


def test_outlook_is_no_data_when_out_of_date(monkeypatch):
    _place(monkeypatch, [_entry(time.time() - 1800)], fetched_at=time.time() - 7 * 3600)
    with pytest.raises(RuntimeError):
        weather_now.outlook()
