"""Hostile numbers, types and bodies answer 400 on every write route, never 500.

Each request uses a real login or the seeded node key, so it gets past auth and reaches the parser.
"""
import pytest

from server import db as dbmod

BIG = "1" + "0" * 400  # a JSON integer too large for a float
PROTO_KEY = "enviro-proto-01-demo-key"  # seeded demo key of PROTO-01 (db.REAL_NODES)


@pytest.fixture
def admin(client, make_user):
    username, password = make_user(username="boss", password="pw-12345", role="admin")
    token = client.post("/api/auth/login", json={"username": username, "password": password}).get_json()["token"]
    return {"Authorization": f"Bearer {token}"}


def _raw(client, method, url, raw, headers=None):
    return client.open(url, method=method, data=raw, content_type="application/json", headers=headers or {})


# --- admin numbers: range, NaN, Infinity, integers SQLite cannot store (item 3) ---

@pytest.mark.parametrize("url, raw", [
    ("/api/admin/test-alert", '{"level":1000000000000}'),
    ("/api/admin/test-alert", '{"level":10000000000000000000000000000000}'),
    ("/api/admin/test-alert", '{"level":Infinity}'),
    ("/api/admin/simulate-quake", '{"speed_multiplier":1e300}'),
    ("/api/admin/simulate-quake", '{"magnitude":Infinity}'),
])
def test_out_of_range_number_answers_400(client, admin, url, raw):
    resp = _raw(client, "POST", url, raw, admin)

    assert resp.status_code == 400
    assert resp.get_json()["error"] == "invalid_number"


# --- custom_epicenter must be an object with sane lat, lng, depth (item 4) ---

@pytest.mark.parametrize("raw", [
    '{"custom_epicenter":"x"}',
    '{"custom_epicenter":[1]}',
    '{"custom_epicenter":0}',
    '{"custom_epicenter":{"lat":91,"lng":100}}',
    '{"custom_epicenter":{"lat":13,"lng":181}}',
    '{"custom_epicenter":{"lat":13,"lng":100,"depth":1e200}}',
    '{"custom_epicenter":{"lat":13,"lng":100,"depth":-1}}',
    '{"custom_epicenter":{"lat":13,"lng":100,"depth":701}}',
    '{"custom_epicenter":{"lng":100}}',
    '{"custom_epicenter":{"lat":13}}',
])
def test_bad_custom_epicenter_answers_400(client, admin, raw):
    resp = _raw(client, "POST", "/api/admin/simulate-quake", raw, admin)

    assert resp.status_code == 400


def test_valid_custom_epicenter_is_accepted(client, admin):
    resp = client.post("/api/admin/simulate-quake",
                       json={"custom_epicenter": {"lat": 13.7, "lng": 100.5, "depth": 10}, "magnitude": 4.8},
                       headers=admin)

    assert resp.status_code == 200


# --- node location and edit: 1 followed by 400 zeros is an OverflowError (item 5) ---

@pytest.mark.parametrize("method, url", [
    ("PATCH", "/api/nodes/PROTO-01/location"),
    ("PATCH", "/api/nodes/PROTO-01"),
])
def test_huge_integer_location_answers_400(client, admin, method, url):
    resp = _raw(client, method, url, '{"lat":%s,"lng":1}' % BIG, admin)

    assert resp.status_code == 400


# --- telegram: non-string or unencodable fields answer 400 (item 7) ---

@pytest.mark.parametrize("body", [
    {"bot_token": 5},
    {"bot_token": ["x"]},
    {"chat_id": 12345},
    {"chat_id": {"a": 1}},
    {"bot_token": "\ud800", "chat_id": "1"},
])
def test_bad_telegram_field_answers_400(client, admin, body):
    resp = client.post("/api/admin/telegram", json=body, headers=admin)

    assert resp.status_code == 400


# --- levels: numbers and text of the wrong kind answer 400 (item 9) ---

@pytest.mark.parametrize("raw", [
    '{"mmi_min":Infinity}',
    '{"mmi_min":NaN}',
    '{"mmi_min":10000000000000000000000000000000}',
    '{"mmi_roman":["x"]}',
    '{"message":{"a":1}}',
    '{"message":"\\ud800"}',
])
def test_bad_level_value_answers_400(client, admin, raw):
    resp = _raw(client, "PATCH", "/api/levels/1", raw, admin)

    assert resp.status_code == 400


def test_valid_level_update_answers_200(client, admin):
    resp = client.patch("/api/levels/1", json={"message": "ทดสอบ"}, headers=admin)

    assert resp.status_code == 200


# --- node telemetry with the node's own key: a bad value drops only that value ---

def _proto_row():
    conn = dbmod.get_conn()
    row = conn.execute("SELECT temperature_c, battery_pct FROM real_nodes WHERE node_id='PROTO-01'").fetchone()
    conn.close()
    return row


@pytest.mark.parametrize("bad", ["NaN", "Infinity", "10000000000000000000000000000000", '"abc"'])
def test_bad_telemetry_field_is_dropped_and_good_field_kept(client, bad):
    conn = dbmod.get_conn()
    conn.execute("UPDATE real_nodes SET battery_pct=50 WHERE node_id='PROTO-01'")
    conn.commit()
    conn.close()

    resp = _raw(client, "POST", "/api/nodes/PROTO-01/telemetry",
                '{"temperature_c":25.5,"battery_pct":%s}' % bad, {"X-Node-Key": PROTO_KEY})

    assert resp.status_code == 200
    row = _proto_row()
    assert row["temperature_c"] == 25.5
    assert row["battery_pct"] == 50


def test_wave_with_one_bad_y_sample_keeps_buffers_equal_length(client):
    from server.routes import nodes

    with nodes._wave_lock:
        nodes._wave_buffers.clear()

    resp = _raw(client, "POST", "/api/nodes/PROTO-01/telemetry",
                '{"wave":{"x":[1,2],"y":[1,"abc"],"z":[1,2]}}', {"X-Node-Key": PROTO_KEY})

    assert resp.status_code == 200
    bufs = nodes._buffers_for("PROTO-01")
    assert len(bufs["x"]) == len(bufs["y"]) == len(bufs["z"]) == 1


def test_valid_telemetry_answers_200(client):
    resp = client.post("/api/nodes/PROTO-01/telemetry", json={"temperature_c": 25.5, "battery_pct": 80},
                       headers={"X-Node-Key": PROTO_KEY})

    assert resp.status_code == 200


def test_simulator_path_skips_bad_telemetry_numbers_without_raising(app):
    from server.routes import nodes

    public = nodes.apply_node_telemetry("PROTO-01", {"battery_pct": 1e300, "temperature_c": float("inf")})

    assert public is not None


# --- history backfill: bad year or month answers 400, and no network call (item 9) ---

@pytest.fixture
def fake_backfill(monkeypatch):
    from server import world_quakes

    calls = []

    def fake(year, month):
        calls.append((year, month))
        return {"total_fetched": 0}

    monkeypatch.setattr(world_quakes, "run_historical_backfill", fake)
    return calls


@pytest.mark.parametrize("raw", [
    '{"year":Infinity}',
    '{"year":NaN}',
    '{"year":10000000000000000000000000000000}',
    '{"year":"x"}',
    '{"year":2020,"month":Infinity}',
    '{"year":2020,"month":"x"}',
    '{"year":2020,"month":10000000000000000000000000000000}',
])
def test_bad_backfill_number_answers_400(client, admin, fake_backfill, raw):
    resp = _raw(client, "POST", "/api/compare/history/backfill", raw, admin)

    assert resp.status_code == 400
    assert fake_backfill == []


def test_valid_backfill_reaches_the_fetch(client, admin, fake_backfill):
    resp = client.post("/api/compare/history/backfill", json={"year": 2020, "month": 3}, headers=admin)

    assert resp.status_code == 200
    assert fake_backfill == [(2020, 3)]


# --- body that nests too deep to parse (item 8) ---

def test_deeply_nested_json_body_answers_400(client):
    # Deep enough for any stack: Python 3.14 stops at the real stack size, and a CI runner has 16 MB, not 8
    resp = _raw(client, "POST", "/api/admin/test-alert", "[" * 1_000_000)

    assert resp.status_code == 400
    assert resp.get_json()["error"] == "invalid_body"
