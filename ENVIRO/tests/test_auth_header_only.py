"""A login token is read from the Authorization header only, never from the ?token= query string.

A query-string token would leak into server logs, browser history and Referer headers.
"""


def test_token_in_query_string_is_ignored(client, make_user):
    username, password = make_user(username="boss", password="pw-12345", role="admin")
    token = client.post("/api/auth/login", json={"username": username, "password": password}).get_json()["token"]

    body = client.get(f"/api/auth/me?token={token}").get_json()

    assert body["role"] == "guest"


def test_token_in_header_still_works(client, make_user):
    username, password = make_user(username="boss", password="pw-12345", role="admin")
    token = client.post("/api/auth/login", json={"username": username, "password": password}).get_json()["token"]

    body = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"}).get_json()

    assert body["role"] == "admin"
