import json
from datetime import datetime, timedelta, timezone

import pytest

from backend.water.road_air import MAX_AGE_SECONDS, RoadAir, build

BKK = timezone(timedelta(hours=7))
START = datetime(2026, 12, 1)  # Bangkok local time, first hour of the feeds
HOURS = 17 * 24  # 14 days back and 3 days ahead
NOW = datetime(2026, 12, 15, 12, tzinfo=BKK)
C = int((NOW.replace(tzinfo=None) - START).total_seconds() // 3600)  # index of the current hour
ROAD = {"id": "r1", "name": "Road 1", "section": "s", "district": "d",
        "points": [[13.70, 100.50], [13.80, 100.50]]}
AREA = "แขวงบางรัก เขตบางรัก, กรุงเทพฯ"


def _stations():
    return [
        {"stationID": "02t", "nameTH": "A", "areaTH": AREA, "lat": "13.74", "long": "100.51"},
        {"stationID": "03t", "nameTH": "B", "areaTH": AREA, "lat": "13.76", "long": "100.49"},
        {"stationID": "05t", "nameTH": "C", "areaTH": AREA, "lat": "13.72", "long": "100.52"},
    ]


def _flat(value):
    return {s["stationID"]: [value] * HOURS for s in _stations()}


def _aq(zone=20.0):
    times = [(START + timedelta(hours=i)).strftime("%Y-%m-%dT%H:00") for i in range(HOURS)]
    return [{"hourly": {"time": times, "pm2_5": [zone] * HOURS}} for _ in range(9)]


def _history(series):
    return [{"stationID": sid, "data": [
        {"DATETIMEDATA": (START + timedelta(hours=i)).strftime("%Y-%m-%d %H:%M:%S"), "PM25": v}
        for i, v in enumerate(vals)]} for sid, vals in series.items()]


def _run(series, zone=20.0, now=NOW):
    # every result must survive strict JSON: no NaN, no Infinity
    return json.loads(json.dumps(build(_stations(), _history(series), _aq(zone), [ROAD], now), allow_nan=False))


def test_flat_stations_and_zones_give_the_same_figure_everywhere():
    r = _run(_flat(30.0), zone=20.0)
    road = r["roads"][0]
    assert road["now"] == road["avg24"] == road["max24"] == road["yesterday"] == 30.0
    assert road["peak"]["pm25"] == 30.0
    assert road["chance"] == 0
    assert r["mae"] == 0.0
    assert len(road["hours"]) == 72


def test_errors_above_the_peak_threshold_give_full_chance():
    road = _run(_flat(40.0), zone=20.0)["roads"][0]
    assert road["chance"] == 100


def test_station_silent_for_five_hours_is_left_out():
    series = _flat(30.0)
    series["05t"] = [90.0] * HOURS
    for i in range(C - 4, C + 1):
        series["05t"][i] = None
    road = _run(series)["roads"][0]
    assert "C" not in [n["name"] for n in road["nearest"]]
    assert road["now"] == 30.0


def test_newest_hour_reported_by_one_of_three_moves_data_ts_back():
    series = _flat(30.0)
    series["03t"][C] = None
    series["05t"][C] = None
    r = _run(series)
    assert r["data_ts"] == int((NOW - timedelta(hours=1)).timestamp())


def test_zero_and_missing_history_do_not_lower_the_average():
    series = _flat(30.0)
    for vals in series.values():
        vals[C - 5] = 0.0
        vals[C - 6] = None
    assert _run(series)["roads"][0]["avg24"] == 30.0


def test_thirteen_hours_of_history_is_too_short_for_errors():
    series = {sid: [None] * HOURS for sid in ("02t", "03t", "05t")}
    for vals in series.values():
        for i in range(C - 12, C + 1):
            vals[i] = 30.0
    r = _run(series)
    assert r["mae"] is None
    assert r["roads"][0]["chance"] is None


def test_no_fresh_station_raises():
    series = _flat(30.0)
    for vals in series.values():
        for i in range(C - 3, C + 1):
            vals[i] = None
    with pytest.raises(ValueError):
        build(_stations(), _history(series), _aq(), [ROAD], NOW)


def test_status_is_none_before_first_read_and_when_too_old():
    fc = RoadAir()
    assert fc.status() is None
    fc.result = {"updated_at": 1000, "roads": []}
    assert fc.status(now=1000 + MAX_AGE_SECONDS - 1) is not None
    assert fc.status(now=1000 + MAX_AGE_SECONDS + 1) is None
