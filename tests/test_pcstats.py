"""Pure-function tests for device/pcstats/pcstats.py (the Windows PC stats service for the desk display)."""
import importlib.util
import json
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

_PATH = Path(__file__).resolve().parents[1] / "device" / "pcstats" / "pcstats.py"
_spec = importlib.util.spec_from_file_location("pcstats", _PATH)
pcstats = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pcstats)

cpu_percent = pcstats.cpu_percent
parse_nvidia_smi = pcstats.parse_nvidia_smi
build_stats = pcstats.build_stats
read_gpu = pcstats.read_gpu
Sampler = pcstats.Sampler
parse_nvidia_gpu_util = pcstats.parse_nvidia_gpu_util
load_push = pcstats.load_push
push_once = pcstats.push_once
push_loop = pcstats.push_loop


def test_cpu_percent_basic():
    assert cpu_percent((800, 1000), (850, 1100)) == 50.0


def test_cpu_percent_counter_reset():
    # PC rebooted: counters restart lower than the previous sample.
    assert cpu_percent((800, 1000), (10, 20)) == 0.0


def test_parse_nvidia_smi():
    assert parse_nvidia_smi("8789, 10240, 55\n") == (8789, 10240, 55.0)


def test_parse_nvidia_smi_first_gpu_only():
    assert parse_nvidia_smi("100, 200, 40\n300, 400, 50\n") == (100, 200, 40.0)


def test_parse_nvidia_smi_bad():
    assert parse_nvidia_smi("") is None
    assert parse_nvidia_smi("[N/A], 10240, 55") is None
    assert parse_nvidia_smi("garbage") is None


def test_build_stats_full():
    stats = build_stats(12.5, (13420, 32684), (8789, 10240, 55.0), 99, 37.0)
    assert stats == {
        "cpu": 12.5,
        "ram": round(100 * 13420 / 32684, 1),
        "ram_used_mb": 13420,
        "ram_total_mb": 32684,
        "vram": 85.8,
        "vram_used_mb": 8789,
        "vram_total_mb": 10240,
        "temp_c": 55.0,
        "uptime_s": 99,
        "gpu": 37.0,
    }


def test_build_stats_no_gpu():
    stats = build_stats(12.5, (13420, 32684), None, 99)
    assert stats["vram"] is None
    assert stats["vram_used_mb"] == 0
    assert stats["vram_total_mb"] == 0
    assert stats["temp_c"] is None
    assert stats["cpu"] == 12.5
    assert stats["ram"] == round(100 * 13420 / 32684, 1)


def test_sample_survives_gpu_failure():
    cpu_reads = iter([(800, 1000), (850, 1100)])
    sampler = Sampler(
        read_cpu=lambda: next(cpu_reads),
        read_mem=lambda: (1000, 4000),
        read_gpu=lambda: None,
        clock=lambda: 1.0,
        uptime=lambda: 5,
    )
    sampler.sample()
    stats, _ts = sampler.latest()
    assert stats["cpu"] == 50.0
    assert stats["ram"] == 25.0
    assert stats["vram"] is None


def test_gpu_query_hides_console():
    seen = {}

    def fake(cmd, **kwargs):
        seen.update(kwargs)
        return SimpleNamespace(returncode=0, stdout="1, 2, 3\n")

    assert read_gpu(run=fake) == "1, 2, 3\n"
    assert seen["creationflags"] == pcstats.CREATE_NO_WINDOW
    if sys.platform == "win32":
        assert pcstats.CREATE_NO_WINDOW == subprocess.CREATE_NO_WINDOW
    assert seen["timeout"] == 3


def test_gpu_query_timeout():
    def fake(cmd, **kwargs):
        raise subprocess.TimeoutExpired("nvidia-smi", 3)

    assert read_gpu(run=fake) is None


def test_gpu_query_nonzero_exit():
    def fake(cmd, **kwargs):
        return SimpleNamespace(returncode=9, stdout="")

    assert read_gpu(run=fake) is None


@pytest.mark.skipif(sys.platform != "win32", reason="reads Windows system calls")
def test_win32_readers_smoke():
    assert pcstats.read_memory()[1] > 0
    assert pcstats.read_cpu_times()[1] > 0
    assert pcstats._uptime_s() >= 0


def test_is_fresh_recent_sample():
    assert pcstats.is_fresh(100.0, 104.9) is True


def test_is_fresh_old_sample():
    assert pcstats.is_fresh(100.0, 105.1) is False


def test_parse_nvidia_gpu_util():
    assert parse_nvidia_gpu_util("8789, 10240, 55, 37\n") == 37.0
    assert parse_nvidia_gpu_util("8789, 10240, 55\n") is None  # old 3-field output
    assert parse_nvidia_gpu_util("8789, 10240, 55, [N/A]\n") is None
    assert parse_nvidia_gpu_util("") is None


def test_load_push_missing_and_bad(tmp_path):
    assert load_push(tmp_path / "missing.json") is None
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    assert load_push(bad) is None
    cfg = tmp_path / "desk.json"
    cfg.write_text(json.dumps({"url": "https://pi/pc", "token": "t"}), encoding="utf-8")
    assert load_push(cfg) is None  # https is refused
    cfg.write_text(json.dumps({"url": "http://pi/pc", "token": ""}), encoding="utf-8")
    assert load_push(cfg) is None  # empty token
    cfg.write_text(json.dumps({"url": "http://pi:8080/pc", "token": "t"}), encoding="utf-8")
    assert load_push(cfg) == ("http://pi:8080/pc", "t")


def test_push_once_sends_token():
    received = {}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length", 0))
            received["token"] = self.headers.get("X-Desk-Token")
            received["body"] = json.loads(self.rfile.read(length))
            received["path"] = self.path
            self.send_response(204)
            self.end_headers()

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        port = server.server_address[1]
        stats = build_stats(12.5, (1000, 4000), None, 9)
        ok = push_once(f"http://127.0.0.1:{port}/pc", "secret", stats)
    finally:
        server.shutdown()
        server.server_close()
    assert ok is True
    assert received["token"] == "secret"
    assert received["path"] == "/pc"
    # Only the keys the Pi accepts: it rejects any extra key (uptime_s made every push a 400).
    assert received["body"] == {k: stats[k] for k in pcstats.PUSH_KEYS}
    assert "uptime_s" not in received["body"]


def test_push_keys_match_what_the_pi_accepts():
    path = Path(__file__).resolve().parents[1] / "device" / "pistats" / "desk.py"
    spec = importlib.util.spec_from_file_location("desk_for_contract", path)
    desk = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(desk)
    assert set(pcstats.PUSH_KEYS) == set(desk.PC_KEYS)


def test_push_once_failure_returns_false():
    def refuse(url, body, headers, timeout):
        raise OSError("connection refused")

    assert push_once("http://127.0.0.1:9/pc", "t", {"cpu": 1.0}, post=refuse) is False


def test_push_failure_backs_off():
    sleeps = []
    logs = []
    results = iter([False, False, False])  # every attempt fails

    rounds = push_loop(
        "http://pi/pc",
        "secret",
        latest=lambda: {"cpu": 1.0},
        push=lambda url, token, stats: next(results),
        sleep=sleeps.append,
        log=logs.append,
        rounds=3,
    )
    assert rounds == 3
    assert sleeps == [30.0, 30.0, 30.0]  # 30 s after each failure, never a tight loop
    assert len(logs) == 1  # one line on the ok -> failing change, not per attempt
    assert "secret" not in logs[0]  # never log the token


def test_push_recovery_logs_and_resumes_five_seconds():
    sleeps = []
    logs = []
    results = iter([False, True])

    push_loop(
        "http://pi/pc",
        "t",
        latest=lambda: {"cpu": 1.0},
        push=lambda url, token, stats: next(results),
        sleep=sleeps.append,
        log=logs.append,
        rounds=2,
    )
    assert sleeps == [30.0, 5.0]
    assert len(logs) == 2  # ok -> failing, then failing -> ok


def test_push_loop_survives_latest_error():
    sleeps = []
    logs = []
    calls = iter([RuntimeError("sampler gone"), {"cpu": 1.0}])

    def latest():
        value = next(calls)
        if isinstance(value, Exception):
            raise value
        return value

    rounds = push_loop(
        "http://pi/pc",
        "secret",
        latest=latest,
        push=lambda url, token, stats: True,
        sleep=sleeps.append,
        log=logs.append,
        rounds=2,
    )
    assert rounds == 2  # the thread keeps running after the exception
    assert sleeps == [30.0, 5.0]  # the exception counts as a failed push
    assert len(logs) == 2  # ok -> failing, then failing -> ok


def test_push_loop_survives_log_error():
    sleeps = []

    def broken_log(message):
        raise OSError("stdout closed")

    rounds = push_loop(
        "http://pi/pc",
        "secret",
        latest=lambda: {"cpu": 1.0},
        push=lambda url, token, stats: False,
        sleep=sleeps.append,
        log=broken_log,
        rounds=2,
    )
    assert rounds == 2
    assert sleeps == [30.0, 30.0]
