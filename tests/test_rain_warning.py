"""_load_rain_warnings keeps the last 24 h answer while ThaiWater answers 500 near the top of the hour.

_get is monkeypatched on water_service; no network."""
import time

import pytest

from backend.water import water_service as ws

PROV = next(iter(ws.METRO_PROVINCES.values()))
GOOD = {"data": {"area": [{"province": PROV, "amphoe": "ดินแดง", "sumRainfall": 95,
                           "name": "ฝนตกหนัก", "latestRainfallDatetime": "2026-12-17 10:05:00"}]}}


def _fake_get(warning_answer):
    """Forecast call returns nothing; the warning call returns warning_answer or raises it."""
    def fake(path, **kw):
        if path == "/v2/summary/rainfall-24hr-forecast":
            return {"data": []}
        if isinstance(warning_answer, Exception):
            raise warning_answer
        return warning_answer
    return fake


@pytest.fixture(autouse=True)
def fresh_store(monkeypatch):
    monkeypatch.setattr(ws, "_rain_24h", {"at": 0, "data": {}}, raising=False)


def _observed(rows):
    return [r for r in rows if r["kind"] == "observed"]


def test_good_then_failing_keeps_observed_row(monkeypatch):
    monkeypatch.setattr(ws, "_get", _fake_get(GOOD))
    assert _observed(ws._load_rain_warnings())[0]["mm"] == 95

    monkeypatch.setattr(ws, "_get", _fake_get(RuntimeError("HTTP 500")))
    rows = _observed(ws._load_rain_warnings())
    assert len(rows) == 1 and rows[0]["mm"] == 95 and rows[0]["district"] == "ดินแดง"


def test_stored_answer_older_than_keep_gives_no_observed_rows(monkeypatch):
    stale = {"at": time.time() - ws.RAIN_24H_KEEP - 10, "data": GOOD}
    monkeypatch.setattr(ws, "_rain_24h", stale)
    monkeypatch.setattr(ws, "_get", _fake_get(RuntimeError("HTTP 500")))
    assert _observed(ws._load_rain_warnings()) == []


def test_failure_with_nothing_stored_gives_no_observed_rows_and_no_exception(monkeypatch):
    monkeypatch.setattr(ws, "_get", _fake_get(RuntimeError("HTTP 500")))
    assert _observed(ws._load_rain_warnings()) == []
