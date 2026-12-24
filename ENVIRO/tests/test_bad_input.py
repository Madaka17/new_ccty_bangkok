"""Malformed request bodies answer 400, never 500.

Numbers that are not numbers (strings, NaN, Infinity) answer invalid_number. A JSON body that is
not an object answers invalid_body. The audit-log limit is clamped, never a crash or a huge read.
"""
import pytest

from server import db as dbmod


@pytest.fixture
def admin(client, make_user):
    username, password = make_user(username="boss", password="pw-12345", role="admin")
    token = client.post("/api/auth/login", json={"username": username, "password": password}).get_json()["token"]
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.parametrize("method, url", [
    ("POST", "/api/auth/login"),
    ("POST", "/api/admin/test-alert"),
    ("POST", "/api/admin/simulate-quake"),
    ("PATCH", "/api/nodes/PROTO-01"),
    ("PATCH", "/api/nodes/PROTO-01/location"),
])
def test_json_list_body_answers_400(client, admin, method, url):
    resp = client.open(url, method=method, json=[1], headers=admin)

    assert resp.status_code == 400
    assert resp.get_json()["error"] == "invalid_body"


@pytest.mark.parametrize("url, raw", [
    ("/api/admin/test-alert", '{"level":"x"}'),
    ("/api/admin/test-alert", '{"level":NaN}'),
    ("/api/admin/simulate-quake", '{"speed_multiplier":"x"}'),
    ("/api/admin/simulate-quake", '{"speed_multiplier":NaN}'),
    ("/api/admin/simulate-quake", '{"target_level":"x"}'),
    ("/api/admin/simulate-quake", '{"target_level":Infinity}'),
    ("/api/admin/simulate-quake", '{"magnitude":"x"}'),
    ("/api/admin/simulate-quake", '{"magnitude":NaN}'),
    ("/api/admin/simulate-quake", '{"custom_epicenter":{"lat":"x","lng":1}}'),
    ("/api/admin/simulate-quake", '{"custom_epicenter":{"lat":NaN,"lng":1}}'),
])
def test_bad_number_answers_invalid_number(client, admin, url, raw):
    resp = client.post(url, data=raw, content_type="application/json", headers=admin)

    assert resp.status_code == 400
    assert resp.get_json()["error"] == "invalid_number"


def test_empty_custom_epicenter_answers_400(client, admin):
    resp = client.post("/api/admin/simulate-quake", json={"custom_epicenter": {}}, headers=admin)

    assert resp.status_code == 400


def test_login_with_non_string_fields_answers_400_or_401(client):
    resp = client.post("/api/auth/login", json={"username": 1, "password": ["x"]})

    assert resp.status_code in (400, 401)


def test_audit_log_bad_limit_uses_default(client, admin):
    conn = dbmod.get_conn()
    for i in range(30):
        conn.execute("INSERT INTO audit_log(ts, username, action) VALUES (?,?,?)", (f"t{i}", "x", "x"))
    conn.commit()
    conn.close()

    resp = client.get("/api/admin/audit-log?limit=abc", headers=admin)

    assert resp.status_code == 200
    assert len(resp.get_json()) == 25


def test_audit_log_negative_limit_is_clamped(client, admin):
    conn = dbmod.get_conn()
    for i in range(250):
        conn.execute("INSERT INTO audit_log(ts, username, action) VALUES (?,?,?)", (f"t{i}", "x", "x"))
    conn.commit()
    conn.close()

    resp = client.get("/api/admin/audit-log?limit=-1", headers=admin)

    assert resp.status_code == 200
    assert 1 <= len(resp.get_json()) <= 200
