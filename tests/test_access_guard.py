"""Public-exposure guard: operator-only control endpoints, chat rate limit, forwarded-IP handling."""
from types import SimpleNamespace

import pytest
from fastapi import Body, FastAPI
from fastapi.testclient import TestClient

from backend.core import access_guard
from backend.core.access_guard import _FixedWindow, _is_trusted_ip, _Window, client_ip


def _req(peer, server="127.0.0.1", **headers):
    return SimpleNamespace(client=SimpleNamespace(host=peer), scope={"server": (server, 8000)},
                           headers={k.replace("_", "-"): v for k, v in headers.items()})


def test_trusted_networks():
    for ip in ("127.0.0.1", "192.168.1.20", "10.1.2.3"):
        assert _is_trusted_ip(ip)
    for ip in ("8.8.8.8", "203.0.113.5", "100.101.102.103", "not-an-ip", ""):
        assert not _is_trusted_ip(ip)


def test_direct_peer_ignores_forwarded_header():
    assert client_ip(_req("203.0.113.5", x_forwarded_for="127.0.0.1")) == "203.0.113.5"


def test_proxy_uses_forwarded_client():
    assert client_ip(_req("127.0.0.1", x_forwarded_for="203.0.113.5")) == "203.0.113.5"


def test_spoofed_forwarded_entry_is_not_trusted():
    # The local proxy appends the real client to whatever the client sent, so only the last entry is real
    assert client_ip(_req("127.0.0.1", x_forwarded_for="127.0.0.1, 203.0.113.5")) == "203.0.113.5"


def test_cloudflare_tunnel_uses_cf_connecting_ip():
    # cloudflared connects to 127.0.0.2; Cloudflare puts the visitor's address in CF-Connecting-IP
    r = _req("127.0.0.1", server="127.0.0.2", cf_connecting_ip="203.0.113.7", x_forwarded_for="127.0.0.1")
    assert client_ip(r) == "203.0.113.7"


def test_cloudflare_tunnel_without_header_is_not_trusted():
    ip = client_ip(_req("127.0.0.1", server="127.0.0.2"))
    assert not _is_trusted_ip(ip)


def test_local_proxy_ignores_spoofed_cf_connecting_ip():
    # Another local proxy connects to 127.0.0.1 and passes on any CF-Connecting-IP the visitor sent
    r = _req("127.0.0.1", cf_connecting_ip="127.0.0.1", x_forwarded_for="203.0.113.5")
    assert client_ip(r) == "203.0.113.5"


def test_window_limits_per_key():
    w = _Window(2, 60)
    assert w.allow("a") and w.allow("a")
    assert not w.allow("a")
    assert w.allow("b")


def test_window_zero_means_unlimited():
    w = _Window(0, 60)
    assert all(w.allow("a") for _ in range(100))


def _app():
    app = FastAPI()
    app.middleware("http")(access_guard.guard)

    @app.get("/")
    def page():
        from fastapi.responses import HTMLResponse
        return HTMLResponse("<html></html>")

    @app.get("/api/data")
    def data():
        return {"ok": True}

    @app.post("/api/ai/set_fps")
    def control():
        return {"ok": True}

    @app.post("/api/chat")
    def chat(payload: dict = Body(None)):
        return {"ok": True, "got": payload}

    @app.post("/api/telemetry/view")
    def telemetry_view(payload: dict = Body(None)):
        return {"ok": True, "got": payload}

    @app.post("/api/flood/parking/{sid}/full")
    def parking_full(sid: str):
        return {"ok": True}

    @app.post("/api/flood/parking/{sid}/other")
    def parking_other(sid: str):
        return {"ok": True}

    return app


def test_control_endpoint_blocked_for_strangers():
    # TestClient's peer is "testclient", which is not a trusted network
    assert TestClient(_app()).post("/api/ai/set_fps").status_code == 403


def test_control_endpoint_open_with_admin_token(monkeypatch):
    monkeypatch.setattr(access_guard, "ADMIN_TOKEN", "secret")
    r = TestClient(_app()).post("/api/ai/set_fps", headers={"X-Admin-Token": "secret"})
    assert r.status_code == 200


SAME_ORIGIN = {"Sec-Fetch-Site": "same-origin"}


def _visitor(monkeypatch, tmp_path):
    """A browser from outside that has opened the page (so it holds the page-session cookie)."""
    monkeypatch.setattr(access_guard, "SESSION_SECRET_FILE", str(tmp_path / "secret"))
    monkeypatch.setattr(access_guard, "_secret", None)
    c = TestClient(_app())
    assert c.get("/").status_code == 200
    return c


def test_chat_rate_limited(monkeypatch, tmp_path):
    monkeypatch.setattr(access_guard, "chat_min", _Window(2, 60))
    monkeypatch.setattr(access_guard, "chat_day", _Window(100, 86400))
    c = _visitor(monkeypatch, tmp_path)
    codes = [c.post("/api/chat", json={}, headers=SAME_ORIGIN).status_code for _ in range(3)]
    assert codes == [200, 200, 429]


def test_chat_body_size_capped():
    r = TestClient(_app()).post("/api/chat", content=b"x" * (access_guard.CHAT_MAX_BODY + 1),
                                headers={"content-type": "application/json"})
    assert r.status_code == 413


@pytest.fixture
def no_rate_limit(monkeypatch):
    monkeypatch.setattr(access_guard, "chat_min", _Window(0, 60))
    monkeypatch.setattr(access_guard, "chat_day", _Window(0, 86400))
    monkeypatch.setattr(access_guard, "general_min", _Window(0, 60))
    monkeypatch.setattr(access_guard, "general_day", _FixedWindow(0, 86400))


def _chunked(total):
    # a generator body has no Content-Length, so the request goes out chunked
    yield b'{"pad":"'
    yield b"x" * (total - len(b'{"pad":""}') )
    yield b'"}'


def test_telemetry_body_size_capped(monkeypatch, tmp_path, no_rate_limit):
    c = _visitor(monkeypatch, tmp_path)
    r = c.post("/api/telemetry/view", content=b"x" * (access_guard.TELEMETRY_MAX_BODY + 1),
               headers={"content-type": "application/json", **SAME_ORIGIN})
    assert r.status_code == 413


def test_chunked_chat_body_over_limit_refused(monkeypatch, tmp_path, no_rate_limit):
    c = _visitor(monkeypatch, tmp_path)
    r = c.post("/api/chat", content=_chunked(access_guard.CHAT_MAX_BODY + 1),
               headers={"content-type": "application/json", **SAME_ORIGIN})
    assert r.status_code == 413


def test_chunked_flood_report_over_limit_refused(monkeypatch, tmp_path, no_rate_limit):
    c = _visitor(monkeypatch, tmp_path)
    monkeypatch.setattr(access_guard, "USER_REPORT_MAX_BODY", 1000)
    r = c.post("/api/flood/user-reports", content=_chunked(1001),
               headers={"content-type": "application/json", **SAME_ORIGIN})
    assert r.status_code == 413


def test_chunked_telemetry_body_over_limit_refused(monkeypatch, tmp_path, no_rate_limit):
    c = _visitor(monkeypatch, tmp_path)
    r = c.post("/api/telemetry/view", content=_chunked(access_guard.TELEMETRY_MAX_BODY + 1),
               headers={"content-type": "application/json", **SAME_ORIGIN})
    assert r.status_code == 413


def test_small_chunked_body_reaches_handler(monkeypatch, tmp_path, no_rate_limit):
    c = _visitor(monkeypatch, tmp_path)
    body = iter([b'{"a":', b'1}'])
    r = c.post("/api/telemetry/view", content=body,
               headers={"content-type": "application/json", **SAME_ORIGIN})
    assert r.status_code == 200
    assert r.json() == {"ok": True, "got": {"a": 1}}


def test_trusted_caller_body_not_capped(monkeypatch, no_rate_limit):
    monkeypatch.setattr(access_guard, "ADMIN_TOKEN", "secret")
    r = TestClient(_app()).post("/api/chat", content=_chunked(access_guard.CHAT_MAX_BODY + 1),
                                headers={"content-type": "application/json", "X-Admin-Token": "secret"})
    assert len(r.json()["got"]["pad"]) == access_guard.CHAT_MAX_BODY - 9   # the whole body reached the route
    assert r.status_code == 200


def test_api_needs_page_session(monkeypatch, tmp_path):
    c = _visitor(monkeypatch, tmp_path)
    assert c.cookies.get(access_guard.SESSION_COOKIE)
    assert c.get("/api/data", headers=SAME_ORIGIN).status_code == 200
    # a script that fakes the browser header but never loaded the page
    bare = TestClient(_app())
    assert bare.get("/api/data", headers=SAME_ORIGIN).status_code == 403
    # a forged or expired cookie
    bare.cookies.set(access_guard.SESSION_COOKIE, "1.deadbeef")
    assert bare.get("/api/data", headers=SAME_ORIGIN).status_code == 403


def test_session_age_rejects_old_and_forged(monkeypatch, tmp_path):
    monkeypatch.setattr(access_guard, "SESSION_SECRET_FILE", str(tmp_path / "secret"))
    monkeypatch.setattr(access_guard, "_secret", None)
    good = f"1000.{access_guard._sign(1000)}"
    assert access_guard.session_age(good, now=1060) == 60
    assert access_guard.session_age(good, now=1000 + access_guard.SESSION_MAX_AGE + 1) is None
    assert access_guard.session_age("1000.0000", now=1060) is None
    assert access_guard.session_age(None) is None


def test_parking_full_is_public_and_rate_limited(monkeypatch, tmp_path):
    monkeypatch.setattr(access_guard, "parking_hour", _Window(2, 3600))
    c = _visitor(monkeypatch, tmp_path)
    codes = [c.post("/api/flood/parking/a/full", headers=SAME_ORIGIN).status_code for _ in range(3)]
    assert codes == [200, 200, 429]
    # only the exact "full" path is public
    assert c.post("/api/flood/parking/a/other", headers=SAME_ORIGIN).status_code == 403


def test_hashed_assets_are_cached_for_a_year(tmp_path):
    # Vite puts a content hash in every /assets/ file name, so a file never changes under its name:
    # Cloudflare and browsers can keep it, and only the no-cache page decides which files to load.
    from fastapi.staticfiles import StaticFiles
    (tmp_path / "index-abc123.js").write_text("console.log(1)", encoding="utf-8")
    app = _app()
    app.mount("/assets", StaticFiles(directory=str(tmp_path)), name="assets")
    client = TestClient(app)
    assert client.get("/assets/index-abc123.js").headers["cache-control"] == "public, max-age=31536000, immutable"
    assert client.get("/").headers["cache-control"] == "no-cache"
    assert "immutable" not in client.get("/api/data").headers.get("cache-control", "")


class _Clock:
    def __init__(self, now=1000.0):
        self.now = now

    def __call__(self):
        return self.now


def test_window_sweeps_at_most_once_a_minute(monkeypatch):
    clock = _Clock()
    w = _Window(10, 60, clock=clock)
    sweeps = []
    real = w._sweep
    monkeypatch.setattr(w, "_sweep", lambda now: (sweeps.append(now), real(now)))
    for i in range(access_guard.SWEEP_MIN_KEYS + 10):
        w.allow(f"ip{i}")
    for _ in range(500):
        w.allow("busy")          # a busy second with a big map: no sweep per call
    assert len(sweeps) <= 1
    clock.now += 61
    w.allow("later")             # a minute on: one sweep drops every stale key
    assert len(sweeps) <= 2
    assert set(w.hits) == {"later"}


def test_fixed_window_limits_and_resets():
    clock = _Clock()
    w = _FixedWindow(3, 86400, clock=clock)
    assert [w.allow("a") for _ in range(4)] == [True, True, True, False]
    assert w.allow("b")
    clock.now += 86400
    assert w.allow("a")


def test_fixed_window_keeps_constant_memory_per_key():
    w = _FixedWindow(100000, 86400)
    for _ in range(5000):
        w.allow("a")
    assert w.hits["a"][1] == 5000 and len(w.hits["a"]) == 2


def test_fixed_window_zero_means_unlimited():
    w = _FixedWindow(0, 86400)
    assert all(w.allow("a") for _ in range(10))
    assert w.hits == {}


def test_general_day_is_a_fixed_window():
    assert isinstance(access_guard.general_day, _FixedWindow)


class _FakeLog:
    def __init__(self):
        self.calls = []

    def record(self, kind, ip, path, method="GET", ua=""):
        self.calls.append((kind, ip, path, method, ua))


def _guard_client(monkeypatch, ip):
    fake = _FakeLog()
    monkeypatch.setattr(access_guard.security_log, "log", fake)
    app = FastAPI()
    app.middleware("http")(access_guard.guard)

    @app.get("/api/ping")
    def ping():
        return {"ok": True}

    @app.post("/api/ping")
    def ping_post():
        return {"ok": True}

    return TestClient(app, client=(ip, 1234)), fake


def test_probe_path_recorded_and_404(monkeypatch):
    c, fake = _guard_client(monkeypatch, "203.0.113.9")
    r = c.get("/.env", headers={"user-agent": "scanner/1"})
    assert r.status_code == 404
    assert fake.calls == [("probe", "203.0.113.9", "/.env", "GET", "scanner/1")]


def test_probe_from_trusted_not_recorded(monkeypatch):
    c, fake = _guard_client(monkeypatch, "127.0.0.1")
    c.get("/.env")
    assert fake.calls == []


def test_app_routes_are_not_probes():
    for p in ("/", "/map", "/water", "/assets/index-abc.js", "/api/traffic/summary", "/enviro/", "/admin-guide"):
        assert not access_guard.is_probe(p)
    for p in ("/.env", "/wp-login.php", "/.git/HEAD", "/phpmyadmin/", "/admin", "/cgi-bin/x", "/db.sql"):
        assert access_guard.is_probe(p)


def test_session_denial_recorded_as_no_session(monkeypatch):
    monkeypatch.setattr(access_guard, "API_SESSION", True)
    c, fake = _guard_client(monkeypatch, "203.0.113.9")
    r = c.get("/api/ping", headers={"sec-fetch-site": "same-origin"})
    assert r.status_code == 403
    assert [k[0] for k in fake.calls] == ["no_session"]


def test_control_denial_recorded(monkeypatch):
    c, fake = _guard_client(monkeypatch, "203.0.113.9")
    r = c.post("/api/ping")
    assert r.status_code == 403
    assert [k[0] for k in fake.calls] == ["control_denied"]


def test_self_check_token_changes_per_window_and_accepts_previous(monkeypatch):
    monkeypatch.setattr(access_guard, "_secret", b"k" * 32)
    t = 1_000_000.0
    a = access_guard.self_check_token(t)
    assert len(a) == 32 and a == access_guard.self_check_token(t + 1)
    assert a != access_guard.self_check_token(t + access_guard.SELF_CHECK_WINDOW)
    monkeypatch.setattr(access_guard.time, "time", lambda: t + access_guard.SELF_CHECK_WINDOW)
    req = SimpleNamespace(headers={access_guard.SELF_CHECK_HEADER: a})
    assert access_guard._is_self_check(req)          # previous window still accepted
    monkeypatch.setattr(access_guard.time, "time", lambda: t + 2 * access_guard.SELF_CHECK_WINDOW)
    assert not access_guard._is_self_check(req)      # two windows old
    assert not access_guard._is_self_check(SimpleNamespace(headers={}))


def test_self_check_request_still_blocked_but_recorded_as_self_check(monkeypatch):
    monkeypatch.setattr(access_guard, "_secret", b"k" * 32)
    c, fake = _guard_client(monkeypatch, "203.0.113.9")
    r = c.get("/.env", headers={"user-agent": "chk/1",
                                access_guard.SELF_CHECK_HEADER: access_guard.self_check_token()})
    assert r.status_code == 404
    assert [x[0] for x in fake.calls] == ["self_check"]


def test_bad_self_check_header_records_real_kind(monkeypatch):
    monkeypatch.setattr(access_guard, "_secret", b"k" * 32)
    c, fake = _guard_client(monkeypatch, "203.0.113.9")
    r = c.get("/.env", headers={access_guard.SELF_CHECK_HEADER: "0" * 32})
    assert r.status_code == 404
    assert [x[0] for x in fake.calls] == ["probe"]


def test_upload_dropped_mid_stream_is_refused_quietly():
    import asyncio
    from starlette.requests import ClientDisconnect

    class _Dropped:
        headers = {}

        async def stream(self):
            yield b"partial"
            raise ClientDisconnect()

    assert asyncio.run(access_guard._body_over(_Dropped(), 1000)) is True


def test_empty_chunked_body_reaches_handler(monkeypatch, tmp_path, no_rate_limit):
    c = _visitor(monkeypatch, tmp_path)
    r = c.post("/api/telemetry/view", content=iter([]),
               headers={"content-type": "application/json", **SAME_ORIGIN})
    assert r.status_code == 200
    assert r.json() == {"ok": True, "got": None}


def test_publish_user_report_is_operator_only():
    app = _app()

    @app.post("/api/flood/user-reports/{rid}/publish")
    def publish(rid: str):
        return {"ok": True}

    r = TestClient(app).post("/api/flood/user-reports/abc/publish")
    assert r.status_code == 403
    assert "ok" not in r.text


@pytest.mark.parametrize("origin", ["https://evil.example", "null", "http://192.168.1.109.evil.example:8000"])
def test_a_write_from_another_website_is_refused_even_on_the_lan(monkeypatch, origin):
    c, fake = _guard_client(monkeypatch, "192.168.1.50")
    r = c.post("/api/ping", headers={"Host": "192.168.1.109:8000", "Origin": origin})
    assert r.status_code == 403
    assert fake.calls[0][0] == "cross_site"


def test_own_page_scripts_and_allowed_origins_may_write_from_the_lan(monkeypatch):
    c, _ = _guard_client(monkeypatch, "192.168.1.50")
    host = {"Host": "192.168.1.109:8000"}
    assert c.post("/api/ping", headers={**host, "Origin": "http://192.168.1.109:8000"}).status_code == 200
    assert c.post("/api/ping", headers=host).status_code == 200      # curl and scripts send no Origin
    monkeypatch.setattr(access_guard, "ALLOWED_ORIGINS", {"https://panel.example"})
    assert c.post("/api/ping", headers={**host, "Origin": "https://panel.example"}).status_code == 200


def test_rate_key_groups_ipv6_by_64():
    key = access_guard.rate_key
    assert key("2001:db8:1:2::1") == key("2001:db8:1:2:ffff::9")
    assert key("2001:db8:1:2::1") != key("2001:db8:1:3::1")
    assert key("203.0.113.5") != key("203.0.113.6")
    assert key("::ffff:203.0.113.5") == "203.0.113.5"
    assert key("cloudflare") == "cloudflare"


def test_one_ipv6_block_shares_the_chat_limit(monkeypatch, tmp_path):
    c = _visitor(monkeypatch, tmp_path)
    monkeypatch.setattr(access_guard, "chat_min", _Window(1, 60))
    ips = iter(["2001:db8::1", "2001:db8::2", "2001:db8:0:1::1"])
    monkeypatch.setattr(access_guard, "client_ip", lambda request: ip)
    codes = []
    for ip in ips:
        codes.append(c.post("/api/chat", json={}, headers=SAME_ORIGIN).status_code)
    assert codes == [200, 429, 200]


@pytest.mark.parametrize("host, status", [
    ("evil.example:8000", 403),             # DNS rebinding: the attacker's own name, pointed at this server
    ("192.168.1.109.evil.example", 403), ("evil.example.", 403), ("[bad", 403),
    ("192.168.1.109:8000", 200), ("[fd00::1]:8000", 200), ("localhost:8000", 200), ("vexila:8000", 200),
    ("bkk.local:8000", 200), ("bkksmartstreet.com", 200)])
def test_lan_address_is_trusted_only_under_an_own_host_name(host, status):
    c = TestClient(_app(), client=("192.168.1.50", 1234))
    assert c.post("/api/ai/set_fps", headers={"Host": host, "Origin": f"http://{host}"}).status_code == status


def test_allowed_hosts_adds_a_name(monkeypatch):
    monkeypatch.setattr(access_guard, "OWN_HOSTS", {"cam.example.org"})
    c = TestClient(_app(), client=("192.168.1.50", 1234))
    assert c.post("/api/ai/set_fps", headers={"Host": "cam.example.org:8000"}).status_code == 200


def test_non_ascii_admin_token_is_refused_not_an_error(monkeypatch):
    monkeypatch.setattr(access_guard, "ADMIN_TOKEN", "secret")
    r = TestClient(_app()).post("/api/ai/set_fps", headers={b"X-Admin-Token": b"\xe9"})
    assert r.status_code == 403


def test_chat_body_of_a_long_conversation_is_allowed(monkeypatch, tmp_path, no_rate_limit):
    c = _visitor(monkeypatch, tmp_path)
    r = c.post("/api/chat", content=_chunked(20000), headers={"content-type": "application/json", **SAME_ORIGIN})
    assert r.status_code == 200
