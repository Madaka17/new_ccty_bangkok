import json
import math
from datetime import datetime, timedelta, timezone

import pytest

from backend.water import road_air
from backend.water.road_air import MAX_AGE_SECONDS, RoadAir, build

BKK = timezone(timedelta(hours=7))
START = datetime(2026, 12, 1)  # Bangkok local time, first hour of the feeds
HOURS = 17 * 24  # 14 days back and 3 days ahead
NOW = datetime(2026, 12, 15, 12, tzinfo=BKK)
C = int((NOW.replace(tzinfo=None) - START).total_seconds() // 3600)  # index of the current hour
KM_PER_DEG = 6371 * math.pi / 180  # latitude degrees per km on the great circle used by the module
ROAD = {"id": "r1", "name": "Road 1", "section": "s", "district": "d",
        "points": [[13.70, 100.50], [13.80, 100.50]]}
AREA = "แขวงบางรัก เขตบางรัก, กรุงเทพฯ"


def _lat(km_north):
    return str(13.70 + km_north / KM_PER_DEG)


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


def _build(series, stations=None, roads=(ROAD,), zone=20.0, now=NOW):
    # every result must survive strict JSON: no NaN, no Infinity
    out = build(stations or _stations(), _history(series), _aq(zone), list(roads), now)
    return json.loads(json.dumps(out, allow_nan=False))


def _run(series, zone=20.0, now=NOW):
    return _build(series, zone=zone, now=now)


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


def test_stations_with_different_values_weight_by_inverse_square_distance():
    # the road runs 1 km due north from (13.70, 100.50); the stations sit on the same meridian:
    # W 0.5 km south, E 2 km north, F 3 km north. Weights 1 / max(km, 0.25) ** 2.
    # At the south point: W 4, E 0.25, F 1/9 -> (30*4 + 60*0.25 + 90/9) / (4 + 0.25 + 1/9) = 33.248
    # At the north point: W 1/2.25, E 1, F 0.25 -> (30/2.25 + 60 + 90*0.25) / (1/2.25 + 1 + 0.25) = 56.557
    stations = [
        {"stationID": "02t", "nameTH": "W", "areaTH": AREA, "lat": _lat(-0.5), "long": "100.50"},
        {"stationID": "03t", "nameTH": "E", "areaTH": AREA, "lat": _lat(2), "long": "100.50"},
        {"stationID": "05t", "nameTH": "F", "areaTH": AREA, "lat": _lat(3), "long": "100.50"},
    ]
    series = {"02t": [30.0] * HOURS, "03t": [60.0] * HOURS, "05t": [90.0] * HOURS}
    road_n = {"id": "n", "name": "North", "section": "s", "district": "d",
              "points": [[13.70, 100.50], [float(_lat(1)), 100.50]]}
    road = _build(series, stations=stations, roads=[road_n])["roads"][0]
    assert road["now"] == pytest.approx(44.90, abs=0.05)
    assert road["avg24"] == pytest.approx(44.90, abs=0.05)
    assert road["max24"] == pytest.approx(56.56, abs=0.05)
    assert road["max24"] > road["avg24"]
    assert [n["name"] for n in road["nearest"]] == ["W", "E", "F"]


def test_forecast_fades_from_the_current_mean_back_to_the_model():
    # one station, zones flat at 30. Its last 24 h are 60, the 23 hours before them are 30, so the
    # station's 24 h mean is 60 now. Bias = mean(roll - 30) over the 331 usable hours before the
    # data hour = 345 / 331 = 1.0423 (the 23 transition hours sum to 345). base = 31.0423, dev = 28.9577.
    # Forecast at h = 18: base + dev * exp(-1) = 41.695.
    series = {"02t": [30.0] * HOURS}
    for i in range(C - 23, C + 1):
        series["02t"][i] = 60.0
    road = _build(series, stations=[_stations()[0]])["roads"][0]
    assert road["avg24"] == 60.0
    assert road["hours"][24 + 18]["pm25"] == pytest.approx(41.70, abs=0.1)


def test_station_in_main_feed_but_not_in_history_is_ignored():
    with_ghost = _stations() + [
        {"stationID": "09t", "nameTH": "Z", "areaTH": AREA, "lat": "13.70", "long": "100.50"}]
    assert _build(_flat(30.0), stations=with_ghost) == _build(_flat(30.0))


def test_duplicate_station_id_in_main_feed_counts_once():
    dup = {"stationID": "02t", "nameTH": "X", "areaTH": AREA, "lat": "13.90", "long": "100.90"}
    assert _build(_flat(30.0), stations=_stations() + [dup]) == _build(_flat(30.0))


def test_empty_open_meteo_answer_raises():
    aq = [{"hourly": {"time": _aq()[0]["hourly"]["time"], "pm2_5": [None] * HOURS}} for _ in range(9)]
    with pytest.raises(ValueError):
        build(_stations(), _history(_flat(30.0)), aq, [ROAD], NOW)


class _FixedNow(datetime):
    @classmethod
    def now(cls, tz=None):
        return NOW.astimezone(tz) if tz else NOW


def test_failed_or_empty_refresh_keeps_the_last_good_result(monkeypatch):
    monkeypatch.setattr(road_air, "ROADS", [ROAD])
    monkeypatch.setattr(road_air, "datetime", _FixedNow)
    stations, hist, aq = _stations(), _history(_flat(30.0)), _aq()

    def feed(aq_value=aq, fail=False):
        def fake_get(url, body=None):
            if fail:
                raise OSError("offline")
            if url == road_air.AQ_URL:
                return aq_value
            if url.startswith(road_air.AIR4THAI_HOURLY):
                return {"stations": hist}
            return {"stations": stations}
        return fake_get

    r = RoadAir()
    monkeypatch.setattr(road_air, "_get", feed())
    r.refresh()
    good = r.status(now=NOW.timestamp())
    assert good is not None

    monkeypatch.setattr(road_air, "_get", feed(fail=True))
    with pytest.raises(OSError):
        r.refresh()
    assert r.status(now=NOW.timestamp()) is good

    empty = [{"hourly": {"time": aq[0]["hourly"]["time"], "pm2_5": [None] * HOURS}} for _ in range(9)]
    monkeypatch.setattr(road_air, "_get", feed(aq_value=empty))
    with pytest.raises(ValueError):
        r.refresh()
    assert r.status(now=NOW.timestamp()) is good
