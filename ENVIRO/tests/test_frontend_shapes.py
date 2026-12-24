"""The request bodies the page itself sends keep working on the write routes.

Shapes taken from ENVIRO/frontend/js: admin.js (simulate, telegram), boot.js (historical scenarios).
Nothing here calls the page's custom_epicenter or PATCH /api/levels, because the page has no such caller.
"""
import pytest

from server import db as dbmod


@pytest.fixture
def admin(client, make_user):
    username, password = make_user(username="boss", password="pw-12345", role="admin")
    token = client.post("/api/auth/login", json={"username": username, "password": password}).get_json()["token"]
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def fault_id():
    conn = dbmod.get_conn()
    row = conn.execute("SELECT id FROM fault_lines ORDER BY id LIMIT 1").fetchone()
    conn.close()
    return str(row["id"])


def test_page_simulate_by_fault_answers_200(client, admin, fault_id):
    resp = client.post("/api/admin/simulate-quake",
                       json={"epicenter_key": fault_id, "magnitude": 4.8, "speed_multiplier": 1.0}, headers=admin)

    assert resp.status_code == 200


def test_page_historical_scenario_answers_200(client, admin):
    resp = client.post("/api/admin/simulate-quake",
                       json={"historical_event": "myanmar_2025", "speed_multiplier": 1.0}, headers=admin)

    assert resp.status_code == 200


def test_page_telegram_save_with_empty_fields_answers_200(client, admin):
    resp = client.post("/api/admin/telegram", json={"bot_token": "", "chat_id": "", "enabled": False}, headers=admin)

    assert resp.status_code == 200


@pytest.mark.parametrize("custom", [
    {"lat": "13.7", "lng": "100.5", "depth": "10"},  # numeric strings worked at 503ab2b (float("13.7"))
    {"lat": 13.7, "lng": 100.5},
])
def test_custom_epicenter_with_numbers_or_numeric_strings_answers_200(client, admin, custom):
    resp = client.post("/api/admin/simulate-quake", json={"custom_epicenter": custom, "magnitude": "4.8"}, headers=admin)

    assert resp.status_code == 200


@pytest.mark.parametrize("body", [{"custom_epicenter": None}, {"custom_epicenter": {}}])
def test_custom_epicenter_null_or_empty_still_answers_400_as_before(client, admin, body):
    # 503ab2b: null and {} both fell through to the fault lookup and answered 400 unknown_epicenter
    resp = client.post("/api/admin/simulate-quake", json=body, headers=admin)

    assert resp.status_code == 400


def test_levels_patch_with_numeric_string_answers_200(client, admin):
    resp = client.patch("/api/levels/1", json={"mmi_min": "3", "message": "ทดสอบ"}, headers=admin)

    assert resp.status_code == 200
