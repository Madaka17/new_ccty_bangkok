"""/api/admin/services reports the real process uptime only, never a made-up uptime percentage."""


def test_services_have_real_uptime_and_no_invented_percentage(client):
    rows = client.get("/api/admin/services").get_json()
    assert rows
    for row in rows:
        assert "uptime_pct" not in row
        assert row["process_uptime"]
