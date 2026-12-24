import json
import urllib.request
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

from backend.water import air_forecast
from backend.water.air_forecast import AirForecast, bkk_average, build, relabel

BKK = timezone(timedelta(hours=7))


def hourly(first, values):
    """Open-Meteo shaped hourly block: local time strings, one value per hour."""
    return {"hourly": {
        "time": [(first + timedelta(hours=i)).strftime("%Y-%m-%dT%H:00") for i in range(len(values))],
        "pm2_5": values,
    }}


def test_ratio_scales_to_stations():
    model = hourly(datetime(2026, 10, 17, 21), [20, 40])
    out = build(model, 30.0, datetime(2026, 10, 17, 21, 0))
    assert out["ratio"] == 1.5
    assert out["hours"][0]["pm25"] == 30.0
    assert out["hours"][1]["pm25"] == 60.0


def test_ratio_is_clamped():
    model = hourly(datetime(2026, 10, 17, 21), [10])
    out = build(model, 100.0, datetime(2026, 10, 17, 21, 0))
    assert out["ratio"] == 2.0


def test_no_station_average_keeps_model():
    model = hourly(datetime(2026, 10, 17, 21), [20, 40])
    out = build(model, None, datetime(2026, 10, 17, 21, 0))
    assert out["ratio"] == 1.0
    assert out["hours"][0]["pm25"] == 20.0


def test_days_are_labelled_and_banded():
    model = hourly(datetime(2026, 10, 17, 0), [10] * 24 + [30] * 24 + [80] * 24)
    out = build(model, None, datetime(2026, 10, 17, 0, 0))
    days = out["days"]
    assert [d["label"] for d in days] == ["วันนี้", "พรุ่งนี้", "มะรืนนี้"]
    assert [d["date"] for d in days] == ["2026-10-17", "2026-10-18", "2026-10-19"]
    assert [d["level"] for d in days] == ["very_good", "moderate", "very_unhealthy"]
    assert days[1]["label_th"] == "ปานกลาง"
    assert days[1]["mean"] == 30.0
    assert days[1]["max"] == 30.0


def test_past_hours_and_nulls_are_dropped():
    model = hourly(datetime(2026, 10, 17, 20), [5, None, 20])
    out = build(model, None, datetime(2026, 10, 17, 21, 0))
    assert len(out["hours"]) == 1
    assert out["hours"][0]["pm25"] == 20.0
    assert out["hours"][0]["t"] == int(datetime(2026, 10, 17, 22, tzinfo=BKK).timestamp())


def test_today_stays_after_its_hours_pass():
    # 22:00 on the 17th: the 06-21 values of today are past, but today keeps its stats
    values = [100 if h < 6 or h > 21 else 10 for h in range(24)] + [30] * 24
    model = hourly(datetime(2026, 10, 17, 0), values)
    out = build(model, None, datetime(2026, 10, 17, 22, 0))
    assert out["days"][0]["label"] == "วันนี้"
    assert out["days"][0]["mean"] == 10.0
    assert out["days"][0]["max"] == 10.0
    assert all(h["t"] >= int(datetime(2026, 10, 17, 22, tzinfo=BKK).timestamp()) for h in out["hours"])


def test_status_expires_after_six_hours():
    fc = AirForecast()
    fc.result = {"updated_at": 1000, "days": [], "hours": [], "ratio": 1.0}
    assert fc.status(now=1000 + 6 * 3600 - 1) is not None
    assert fc.status(now=1000 + 6 * 3600 + 1) is None


def test_bkk_average_ignores_other_provinces():
    items = [{"pm25": 20, "province": "กรุงเทพมหานคร"}, {"pm25": 40, "province": "กรุงเทพมหานคร"},
             {"pm25": 90, "province": "เชียงใหม่"}]
    assert bkk_average(items) == 30.0
    assert bkk_average([{"pm25": 90, "province": "เชียงใหม่"}]) is None
    assert bkk_average([]) is None


def test_retry_sooner_after_failure():
    fc = AirForecast()
    assert fc._delay(False) == 300
    assert fc._delay(True) == 3600


def test_labels_move_after_midnight():
    # built at 23:30 on the 13th, read at 00:10 on the 14th
    model = hourly(datetime(2026, 12, 13, 0), [10] * 24 + [20] * 24 + [30] * 24)
    result = build(model, None, datetime(2026, 12, 13, 23, 30))
    out = relabel(result, date(2026, 12, 14))
    assert [d["date"] for d in out["days"]] == ["2026-12-14", "2026-12-15"]
    assert [d["label"] for d in out["days"]] == ["วันนี้", "พรุ่งนี้"]
    # the cached result is not changed
    assert [d["label"] for d in result["days"]] == ["วันนี้", "พรุ่งนี้", "มะรืนนี้"]


def test_ratio_uses_the_24h_mean_of_the_model_not_the_current_hour():
    # strong daily cycle: 50 at 08-19, 10 otherwise, so the 24 h mean is 30 and the peak hour is 50
    cycle = [50 if 8 <= h <= 19 else 10 for h in range(24)]
    model = hourly(datetime(2026, 10, 16, 0), cycle * 3)
    out = build(model, 30.0, datetime(2026, 10, 17, 12, 0))
    assert out["ratio"] == 1.0


def test_yesterday_is_not_in_days_or_hours():
    model = hourly(datetime(2026, 10, 16, 0), [90] * 24 + [10] * 24 + [20] * 24 + [30] * 24)
    out = build(model, None, datetime(2026, 10, 17, 12, 0))
    assert [d["date"] for d in out["days"]] == ["2026-10-17", "2026-10-18", "2026-10-19"]
    assert all(h["t"] >= int(datetime(2026, 10, 17, 12, tzinfo=BKK).timestamp()) for h in out["hours"])


class _FakeAir:
    def __init__(self, items, updated_at=None):
        self.items = items
        self.updated = updated_at

    def status(self):
        return {"items": self.items, "updated_at": self.updated}


class _FakeReply:
    def __init__(self, body):
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self):
        return self.body


def _now_model(value):
    # 25 hours of hourly values ending at the current Bangkok hour, so the 24 h model mean is `value`
    now = datetime.now(BKK).replace(minute=0, second=0, microsecond=0, tzinfo=None)
    return json.dumps(hourly(now - timedelta(hours=25), [value] * 49)).encode()


def test_refresh_reports_whether_outlook_is_scaled(monkeypatch):
    body = _now_model(20)
    monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout: _FakeReply(body))
    fc = AirForecast()

    monkeypatch.setattr(air_forecast, "air", _FakeAir([{"pm25": 90, "province": "เชียงใหม่"}]))
    assert fc.refresh() is False
    assert fc.result["ratio"] == 1.0

    monkeypatch.setattr(air_forecast, "air", _FakeAir([
        {"pm25": 20, "province": "กรุงเทพมหานคร"}, {"pm25": 40, "province": "กรุงเทพมหานคร"}]))
    assert fc.refresh() is True
    assert fc.result["ratio"] == 1.5


def test_wait_for_stations_returns_once_station_data_arrives(monkeypatch):
    fake_air = _FakeAir([], updated_at=None)
    slept = []

    def sleep(s):
        slept.append(s)
        if len(slept) == 3:
            fake_air.updated = 123

    monkeypatch.setattr(air_forecast, "air", fake_air)
    monkeypatch.setattr(air_forecast, "time", SimpleNamespace(sleep=sleep, monotonic=lambda: 0.0))
    AirForecast()._wait_for_stations()
    assert slept == [1, 1, 1]


def test_wait_for_stations_gives_up_at_deadline(monkeypatch):
    clock = {"t": 1000.0}
    slept = []

    def sleep(s):
        slept.append(s)
        clock["t"] += s

    monkeypatch.setattr(air_forecast, "air", _FakeAir([], updated_at=None))
    monkeypatch.setattr(air_forecast, "time", SimpleNamespace(sleep=sleep, monotonic=lambda: clock["t"]))
    AirForecast()._wait_for_stations()
    assert len(slept) == air_forecast.STATION_WAIT_SECONDS
