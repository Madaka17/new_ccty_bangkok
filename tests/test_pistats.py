"""Pure-function tests for device/pistats/pistats.py (the Pi stats service for the desk display)."""
import http.client
import importlib.util
import json
import subprocess
from unittest.mock import patch
import sys
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

_DIR = Path(__file__).resolve().parents[1] / "device" / "pistats"
sys.path.insert(0, str(_DIR))  # pistats.py does a plain "import desk", as it does on the Pi
_PATH = _DIR / "pistats.py"
_spec = importlib.util.spec_from_file_location("pistats", _PATH)
pistats = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pistats)

parse_proc_stat = pistats.parse_proc_stat
cpu_percent = pistats.cpu_percent
parse_meminfo = pistats.parse_meminfo
estimate_watts = pistats.estimate_watts

STAT = "cpu  100 0 100 700 100 0 0 0 0 0\ncpu0 1 2 3 4 5 6 7 8 9 10\n"
MEM = "MemTotal:        8000000 kB\nMemFree:  100 kB\nMemAvailable:    6000000 kB\n"


def test_parse_proc_stat():
    assert parse_proc_stat(STAT) == (800, 1000)


def test_cpu_percent_basic():
    assert cpu_percent((800, 1000), (850, 1100)) == 50.0


def test_cpu_percent_counter_reset():
    # Pi rebooted: counters restart lower than the previous sample.
    assert cpu_percent((800, 1000), (10, 20)) == 0.0


def test_cpu_percent_no_change():
    assert cpu_percent((800, 1000), (800, 1000)) == 0.0


def test_parse_meminfo():
    assert parse_meminfo(MEM) == (1953, 7812)


def test_estimate_watts_idle():
    assert estimate_watts(0) == 6.0


def test_estimate_watts_full():
    assert estimate_watts(100) == 25.0


def test_estimate_watts_clamps():
    assert estimate_watts(250) == 25.0


def test_is_fresh_recent_sample():
    assert pistats.is_fresh(100.0, 104.9) is True


def test_is_fresh_old_sample():
    # Sampler thread stalled: the screen must not show frozen numbers as live.
    assert pistats.is_fresh(100.0, 105.1) is False


def test_is_fresh_never_sampled():
    assert pistats.is_fresh(None, 1.0) is False


def test_parse_proc_stat_ignores_guest_time():
    # guest and guest_nice are already counted inside user and nice; adding them again inflates total.
    stat = "cpu  100 0 100 700 100 0 0 0 50 25\n"
    assert parse_proc_stat(stat) == (800, 1000)


PI_TEMP = "/sys/class/thermal/thermal_zone0/temp"


class FakeProc:
    def __init__(self, temp="48200\n"):
        self.stat = "cpu  100 0 100 700 100 0 0 0 0 0\n"
        self.temp = temp

    def __call__(self, path):
        if path == "/proc/stat":
            return self.stat
        if path == "/proc/meminfo":
            return MEM
        if path == "/proc/uptime":
            return "123.45 456.78\n"
        if path.endswith("thermal_zone0/temp"):
            if self.temp is None:
                raise OSError("no sensor")
            return self.temp
        raise AssertionError(path)


def test_sampler_sample_builds_stats(monkeypatch):
    monkeypatch.setattr(pistats, "TEMP_PATH", PI_TEMP)   # a PC has its CPU sensor in another zone
    proc = FakeProc()
    sampler = pistats.Sampler(read=proc, clock=lambda: 50.0)
    proc.stat = "cpu  150 0 150 750 100 0 0 0 0 0\n"   # +100 busy, +50 idle
    sampler.sample()
    stats, ts = sampler.latest()
    assert ts == 50.0
    assert stats["cpu"] == 66.7
    assert stats["ram_used_mb"] == 1953 and stats["ram_total_mb"] == 7812
    assert stats["temp_c"] == 48.2
    assert stats["uptime_s"] == 123
    assert stats["watts"] == estimate_watts(66.7)


def test_sampler_temp_unreadable_is_null_not_zero(monkeypatch):
    monkeypatch.setattr(pistats, "TEMP_PATH", PI_TEMP)
    sampler = pistats.Sampler(read=FakeProc(temp=None), clock=lambda: 1.0)
    sampler.sample()
    assert sampler.latest()[0]["temp_c"] is None


class StubSampler:
    def __init__(self, ts):
        self.ts = ts

    def latest(self):
        return {"cpu": 1.0}, self.ts


def _serve(sampler):
    import threading
    from http.server import ThreadingHTTPServer
    server = ThreadingHTTPServer(("127.0.0.1", 0), pistats.make_handler(sampler))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def _get(server, path):
    import urllib.error
    import urllib.request
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{server.server_address[1]}{path}", timeout=5) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, b""


def test_stats_handler_serves_fresh_json():
    import json
    import time
    server = _serve(StubSampler(time.monotonic()))
    try:
        code, body = _get(server, "/stats")
        assert code == 200 and json.loads(body) == {"cpu": 1.0}
    finally:
        server.shutdown()


def test_stats_handler_503_when_stale():
    import time
    server = _serve(StubSampler(time.monotonic() - 60))
    try:
        assert _get(server, "/stats")[0] == 503
    finally:
        server.shutdown()


def test_stats_handler_404_elsewhere():
    import time
    server = _serve(StubSampler(time.monotonic()))
    try:
        assert _get(server, "/")[0] == 404
    finally:
        server.shutdown()


def test_handler_has_socket_timeout():
    # A client that connects and sends nothing must not hold a thread forever.
    assert pistats.make_handler(StubSampler(None)).timeout == 5


# ---- desk panel: GET /desk, POST /usage and /pc, background checks ----

DeskState = pistats.DeskState
check_status = pistats.check_status
run_once = pistats.run_once
http_code = pistats.http_code
AT = datetime(2026, 12, 2, 10, 0, tzinfo=timezone.utc)
TOKEN = "s3cret-token"
GOOD_USAGE = {
    "five_hour": {"pct": 42, "resets_at": "2026-12-02T12:00:00+00:00"},
    "seven_day": {"pct": 10, "resets_at": None},
    "pet": None,
    "age_s": 0,
}


class FakeClock:
    def __init__(self, t=0.0):
        self.t = t

    def __call__(self):
        return self.t


class FullSampler:
    def __init__(self, ts):
        self.ts = ts

    def latest(self):
        return {"cpu": 1.0, "ram": 25.0, "temp_c": 48.2, "uptime_s": 9}, self.ts


def _serve_desk(sampler, desk_state, token=TOKEN):
    server = ThreadingHTTPServer(("127.0.0.1", 0), pistats.make_handler(sampler, desk_state, token))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def _raw(server, method, path, body=None, headers=None, content_length=None):
    """Send a request with http.client so a body can be withheld and Content-Length lied about."""
    conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=5)
    try:
        conn.putrequest(method, path, skip_accept_encoding=True)
        if content_length is not None:
            conn.putheader("Content-Length", str(content_length))
        elif body is not None:
            conn.putheader("Content-Length", str(len(body)))
        for name, value in (headers or {}).items():
            conn.putheader(name, value)
        conn.endheaders()
        if body is not None:
            conn.send(body)
        resp = conn.getresponse()
        return resp.status, resp.read()
    finally:
        conn.close()


def test_desk_empty():
    server = _serve_desk(FullSampler(None), DeskState())
    try:
        code, body = _raw(server, "GET", "/desk")
        assert code == 200
        data = json.loads(body)
        assert data["usage"] is None and data["status"] is None and data["pc"] is None
        assert "pi" in data and data["pi"] is None
    finally:
        server.shutdown()


def test_desk_pi_from_fresh_sampler():
    server = _serve_desk(FullSampler(time.monotonic()), DeskState())
    try:
        data = json.loads(_raw(server, "GET", "/desk")[1])
        assert data["pi"] == {"temp_c": 48.2, "cpu": 1.0, "ram": 25.0, "uptime_s": 9}
    finally:
        server.shutdown()


def test_post_usage_then_desk():
    server = _serve_desk(FullSampler(None), DeskState())
    try:
        assert _raw(server, "POST", "/usage", json.dumps(GOOD_USAGE).encode(),
                    {"X-Desk-Token": TOKEN})[0] == 204
        data = json.loads(_raw(server, "GET", "/desk")[1])
        assert data["usage"]["h5"]["pct"] == 42
    finally:
        server.shutdown()


REJECT_CASES = [
    pytest.param({}, b"", None, 403, id="no-token"),
    pytest.param({"X-Desk-Token": "wrong"}, b"", None, 403, id="wrong-token"),
    pytest.param({"X-Desk-Token": ""}, b"", None, 403, id="empty-token-header"),
    pytest.param({"X-Desk-Token": TOKEN}, b"", 5000, 413, id="too-large"),
    pytest.param({"X-Desk-Token": TOKEN}, b"", -1, 400, id="negative-length"),
    pytest.param({"X-Desk-Token": TOKEN}, b"", "abc", 400, id="non-integer-length"),
    pytest.param({"X-Desk-Token": TOKEN}, b"{", None, 400, id="bad-json"),
]


@pytest.mark.parametrize("headers, body, content_length, expected", REJECT_CASES)
def test_post_usage_rejects(headers, body, content_length, expected):
    server = _serve_desk(FullSampler(None), DeskState())
    try:
        # Good first post, then the rejected one must not replace it.
        assert _raw(server, "POST", "/usage", json.dumps(GOOD_USAGE).encode(),
                    {"X-Desk-Token": TOKEN})[0] == 204
        code, _ = _raw(server, "POST", "/usage", body, headers, content_length=content_length)
        assert code == expected
        data = json.loads(_raw(server, "GET", "/desk")[1])
        assert data["usage"]["h5"]["pct"] == 42
    finally:
        server.shutdown()


GOOD_PC = {
    "cpu": 42.0, "ram": 50.0, "ram_used_mb": 8000, "ram_total_mb": 16000,
    "vram": 10.0, "vram_used_mb": 800, "vram_total_mb": 8000, "temp_c": 61, "gpu": 30,
}


def test_post_pc_then_desk():
    server = _serve_desk(FullSampler(None), DeskState())
    try:
        assert _raw(server, "POST", "/pc", json.dumps(GOOD_PC).encode(),
                    {"X-Desk-Token": TOKEN})[0] == 204
        data = json.loads(_raw(server, "GET", "/desk")[1])
        assert data["pc"]["cpu"] == 42.0
        assert data["pc"]["ram_total_mb"] == 16000
        assert data["pc"]["age_s"] == 0
    finally:
        server.shutdown()


PC_REJECT_CASES = REJECT_CASES + [
    pytest.param({"X-Desk-Token": TOKEN}, json.dumps(dict(GOOD_PC, cpu=-5)).encode(), None, 400, id="negative-cpu"),
]


@pytest.mark.parametrize("headers, body, content_length, expected", PC_REJECT_CASES)
def test_post_pc_rejects(headers, body, content_length, expected):
    server = _serve_desk(FullSampler(None), DeskState())
    try:
        assert _raw(server, "POST", "/pc", json.dumps(GOOD_PC).encode(),
                    {"X-Desk-Token": TOKEN})[0] == 204
        code, _ = _raw(server, "POST", "/pc", body, headers, content_length=content_length)
        assert code == expected
        data = json.loads(_raw(server, "GET", "/desk")[1])
        assert data["pc"]["cpu"] == 42.0
    finally:
        server.shutdown()


def test_desk_has_no_gold():
    server = _serve_desk(FullSampler(None), DeskState())
    try:
        data = json.loads(_raw(server, "GET", "/desk")[1])
        assert "gold" not in data
    finally:
        server.shutdown()


def test_server_token_empty_rejects_everything():
    server = _serve_desk(FullSampler(None), DeskState(), token="")
    try:
        assert _raw(server, "POST", "/usage", json.dumps(GOOD_USAGE).encode(),
                    {"X-Desk-Token": ""})[0] == 403
    finally:
        server.shutdown()


def test_snapshot_ages():
    clock = FakeClock(0.0)
    state = DeskState(clock=clock)
    state.set_pc(dict(GOOD_PC))
    state.set_usage(dict(GOOD_USAGE, age_s=30))
    clock.t = 120.0
    snap = state.snapshot(AT, None)
    assert snap["pc"]["age_s"] == 120
    assert snap["usage"]["age_s"] == 30 + 120


def test_snapshot_usage_age_grows_after_receive():
    clock = FakeClock(0.0)
    state = DeskState(clock=clock)
    state.set_usage(dict(GOOD_USAGE, age_s=30))
    clock.t = 60.0
    assert state.snapshot(AT, None)["usage"]["age_s"] == 90


def test_status_command_failure_marks_down():
    def run(args, **kwargs):
        if args[0] == "systemctl":
            raise subprocess.TimeoutExpired(args, 10)
        raise FileNotFoundError(args[0])

    status = check_status(run=run, get_code=lambda url: 200, now=lambda: AT, check_tcp=lambda *a: True)
    assert [i["name"] for i in status["items"] if not i["ok"]] == ["MQTT", "AdGuard"]   # the two that need docker
    assert status["ok"] is False


def test_status_all_up_reads_units_containers_and_sites():
    calls = []

    def run(args, **kwargs):
        calls.append((args, kwargs))
        if args[0] == "systemctl":
            return subprocess.CompletedProcess(args, 0, "active\n" * 8, "")
        return subprocess.CompletedProcess(
            args, 0, "thai-ocr Up 2 hours\nopenplot-api Up 3 days\nopenplot-web Up 1 hour\n"
            "mosquitto Up 1 hour\nadguardhome-replica Up 1 hour\n", ""
        )

    status = check_status(run=run, get_code=lambda url: 200, now=lambda: AT, check_tcp=lambda *a: True)
    assert status["ok"] is True and status["up"] == status["total"] == 12
    assert all(kwargs.get("timeout") == 10 for _, kwargs in calls)
    assert [args[0] for args, _ in calls].count("systemctl") == 1
    assert [args[0] for args, _ in calls].count("docker") == 1


def test_status_redirect_and_error_codes():
    def get_code(url):
        return 301 if url.endswith("/enviro") else None

    def run(args, **kwargs):
        if args[0] == "systemctl":
            return subprocess.CompletedProcess(args, 0, "active\n" * 8, "")
        return subprocess.CompletedProcess(args, 0, "", "")

    status = check_status(run=run, get_code=get_code, now=lambda: AT, check_tcp=lambda *a: False)
    by_name = {item["name"]: item["ok"] for item in status["items"]}
    assert by_name["ENVIRO"] is True
    assert by_name["BKK Street"] is False
    assert by_name["Portainer"] is False


def test_run_once_failure_keeps_last():
    stored = []

    def job():
        raise ValueError("bad gold field 'asTime'")

    assert run_once(job, stored.append) is False
    assert stored == []


@pytest.mark.parametrize("exc", [ValueError("x"), OverflowError("inf")])
def test_run_once_catches_any_exception(exc):
    def job():
        raise exc

    stored = []
    assert run_once(job, stored.append) is False
    assert stored == []


def test_run_once_stores_on_success():
    stored = []
    assert run_once(lambda: {"buy": 1}, stored.append) is True
    assert stored == [{"buy": 1}]


def test_http_code_does_not_follow_redirects():
    class Redirect(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(301)
            self.send_header("Location", "/elsewhere")
            self.end_headers()

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Redirect)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        assert http_code(f"http://127.0.0.1:{server.server_address[1]}/") == 301
    finally:
        server.shutdown()


def test_http_code_network_error_is_none():
    # Port 1 on loopback refuses the connection: a network error, not an HTTP code.
    assert http_code("http://127.0.0.1:1/", timeout=2) is None


# ---- other LAN machines: fetch_hosts and GET /desk "hosts" ----

fetch_hosts = pistats.fetch_hosts
TWO_HOSTS = (("hp", "http://192.168.1.127:9101/stats"), ("rpi", "http://192.168.1.109:9101/stats"))


@patch.object(pistats, "HOSTS", TWO_HOSTS)
def test_fetch_hosts_one_fails_other_kept():
    def get_json(url):
        if "192.168.1.127" in url:
            raise OSError("unreachable")
        return {"cpu": 5.0, "ram": 20.0, "temp_c": 40.0}

    assert fetch_hosts(get_json=get_json) == {"hp": None, "rpi": {"cpu": 5.0, "ram": 20.0}}


@pytest.mark.parametrize("exc", [ValueError("bad json"), OSError("timeout")])
@patch.object(pistats, "HOSTS", TWO_HOSTS)
def test_fetch_hosts_error_maps_to_none(exc):
    def get_json(url):
        raise exc

    assert fetch_hosts(get_json=get_json) == {"hp": None, "rpi": None}


@patch.object(pistats, "HOSTS", TWO_HOSTS)
def test_fetch_hosts_non_dict_is_none():
    assert fetch_hosts(get_json=lambda url: [1, 2]) == {"hp": None, "rpi": None}


def test_fetch_hosts_asks_each_host_url():
    seen = []

    def get_json(url):
        seen.append(url)
        return {"cpu": 1.0}

    fetch_hosts(get_json=get_json)
    assert seen == [url for _, url in pistats.HOSTS]


def test_http_json_refused_is_oserror():
    with pytest.raises(OSError):
        pistats.http_json("http://127.0.0.1:1/stats", timeout=2)


def test_snapshot_hosts_none_before_set():
    state = DeskState(clock=FakeClock(0.0))
    assert state.snapshot(AT, None)["hosts"] is None


def test_snapshot_hosts_with_age_after_set():
    clock = FakeClock(0.0)
    state = DeskState(clock=clock)
    state.set_hosts({"hp": {"cpu": 5.0}, "rpi": None})
    clock.t = 15.0
    assert state.snapshot(AT, None)["hosts"] == {"hp": {"cpu": 5.0, "age_s": 15}, "rpi": None}


def test_desk_hosts_key_over_http():
    state = DeskState()
    state.set_hosts({"hp": {"cpu": 5.0, "ram": 20.0, "vram": 1.0}, "rpi": None})
    server = _serve_desk(FullSampler(None), state)
    try:
        data = json.loads(_raw(server, "GET", "/desk")[1])
        assert data["hosts"]["hp"]["vram"] == 1.0
        assert data["hosts"]["hp"]["age_s"] == 0
        assert data["hosts"]["rpi"] is None
    finally:
        server.shutdown()


@patch.object(pistats, "HOSTS", TWO_HOSTS)
def test_fetch_hosts_http_exception_and_empty_host_are_none():
    import http.client

    def get_json(url):
        if "127" in url:
            raise http.client.BadStatusLine("x")
        return {"disk": 5}

    assert pistats.fetch_hosts(get_json=get_json) == {"hp": None, "rpi": None}
