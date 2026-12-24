#!/usr/bin/env python3
"""Pi stats service for the SmallTV desk display.

Samples CPU, RAM, temperature and uptime once per second and serves the latest
values as JSON at GET /stats. Stdlib only, so it runs on the Pi system Python.

Desk panel (ESP32 screen): GET /desk returns one JSON with the Claude usage the PC
posted (POST /usage), the PC stats it posted (POST /pc), the service status, the
Pi stats and "hosts" (cpu/ram/vram of the hp and rpi LAN machines). Both POSTs share
the token in X-Desk-Token. Background threads refresh the service status every 60 s
and the hosts every 10 s.

The Acer it runs on has no power sensor: "watts" is an estimate from CPU load
(about 6 W idle, about 25 W at full load).
"""
import argparse
import json
import os
import shutil
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from desk import (
    CONTAINERS,
    MAX_PC_BODY,
    MAX_USAGE_BODY,
    SITES,
    TCP_CHECKS,
    UNITS,
    HOSTS,
    build_status,
    format_usage,
    parse_docker_ps,
    parse_systemctl,
    site_ok,
    token_ok,
    trim_host,
    validate_pc,
    validate_usage,
)

USER_AGENT = "deskpanel/1.0"
# Acer TravelMate P414-51G (i5-8265U, internal SATA SSD): estimate, no power sensor
IDLE_W = 6.0
LOAD_W = 19.0
SSD_W = 0.0
MAX_AGE_S = 5.0


def parse_proc_stat(text: str) -> tuple[int, int]:
    """Return (idle, total) jiffies from the aggregate 'cpu ' line; idle includes iowait.

    Only the first 8 fields count: guest and guest_nice are already inside user and nice."""
    for line in text.splitlines():
        if line.startswith("cpu "):
            values = [int(v) for v in line.split()[1:9]]
            idle = values[3] + (values[4] if len(values) > 4 else 0)
            return idle, sum(values)
    raise ValueError("no aggregate cpu line")


def cpu_percent(prev: tuple[int, int], cur: tuple[int, int]) -> float:
    """Busy percent between two samples, clamped to 0..100; 0 when counters did not advance."""
    d_total = cur[1] - prev[1]
    d_idle = cur[0] - prev[0]
    if d_total <= 0:
        return 0.0
    busy = 100.0 * (d_total - d_idle) / d_total
    return round(min(100.0, max(0.0, busy)), 1)


def parse_meminfo(text: str) -> tuple[int, int]:
    """Return (used_mb, total_mb) where used = MemTotal - MemAvailable."""
    kb = {}
    for line in text.splitlines():
        name, _, rest = line.partition(":")
        if rest:
            kb[name.strip()] = int(rest.split()[0])
    total = kb["MemTotal"]
    used = total - kb["MemAvailable"]
    return used // 1024, total // 1024


def estimate_watts(cpu: float) -> float:
    cpu = min(100.0, max(0.0, cpu))
    return round(IDLE_W + LOAD_W * cpu / 100.0 + SSD_W, 1)


def find_temp_path(base: str = "/sys/class/thermal") -> str:
    """CPU package sensor (x86_pkg_temp) when present, else thermal_zone0 (the Pi)."""
    import glob, os
    for zone in sorted(glob.glob(os.path.join(base, "thermal_zone*"))):
        try:
            with open(os.path.join(zone, "type")) as f:
                if f.read().strip() == "x86_pkg_temp":
                    return os.path.join(zone, "temp")
        except OSError:
            pass
    return os.path.join(base, "thermal_zone0", "temp")


TEMP_PATH = find_temp_path()


def is_fresh(sample_ts: float | None, now: float) -> bool:
    """True when a sample exists and is at most MAX_AGE_S old (monotonic seconds)."""
    return sample_ts is not None and now - sample_ts <= MAX_AGE_S


def _read(path: str) -> str:
    with open(path, encoding="ascii") as f:
        return f.read()


DISK_PATH = "/mnt/ssd"  # the USB SSD that holds the device files
GB = 1_000_000_000  # decimal gigabytes, as drive labels show them


def disk_percent(used_bytes: int, total_bytes: int) -> float:
    return round(100.0 * used_bytes / total_bytes, 1) if total_bytes else 0.0


def disk_usage(path: str) -> tuple[int, int]:
    """Return (used_bytes, total_bytes) of the filesystem at path."""
    usage = shutil.disk_usage(path)
    return usage.used, usage.total


class Sampler:
    """Background thread that keeps the latest stats dict."""

    def __init__(self, read=None, clock=time.monotonic, read_disk=None) -> None:
        self._read = read or _read
        self._clock = clock
        self._read_disk = read_disk or disk_usage
        self._lock = threading.Lock()
        self._latest: dict = {}
        self._ts: float | None = None
        self._prev = parse_proc_stat(self._read("/proc/stat"))

    def sample(self) -> None:
        cur = parse_proc_stat(self._read("/proc/stat"))
        cpu = cpu_percent(self._prev, cur)
        self._prev = cur
        used_mb, total_mb = parse_meminfo(self._read("/proc/meminfo"))
        try:
            temp_c = round(int(self._read(TEMP_PATH)) / 1000.0, 1)
        except (OSError, ValueError):
            temp_c = None  # no sensor reading: the screen shows "--", never a fake 0
        uptime_s = int(float(self._read("/proc/uptime").split()[0]))
        try:
            disk = self._read_disk(DISK_PATH)
        except OSError:
            disk = None  # no disk reading: null keys, never a fake 0
        stats = {
            "cpu": cpu,
            "ram": round(100.0 * used_mb / total_mb, 1) if total_mb else 0.0,
            "ram_used_mb": used_mb,
            "ram_total_mb": total_mb,
            "temp_c": temp_c,
            "watts": estimate_watts(cpu),
            "watts_est": True,
            "uptime_s": uptime_s,
            "disk": None if disk is None else disk_percent(*disk),
            "disk_used_gb": None if disk is None else round(disk[0] / GB, 1),
            "disk_total_gb": None if disk is None else round(disk[1] / GB, 1),
        }
        with self._lock:
            self._latest = stats
            self._ts = self._clock()

    def latest(self) -> tuple[dict, float | None]:
        """Return (stats, monotonic time of that sample, or None before the first one)."""
        with self._lock:
            return dict(self._latest), self._ts

    def run(self) -> None:
        while True:
            time.sleep(1.0)
            try:
                self.sample()
            except Exception as exc:  # keep serving the last good values
                print(f"[pistats] sample failed: {exc}", flush=True)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Return 3xx codes as they are: the site check reports the code, it does not follow it."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)


def http_code(url: str, timeout: float = 8) -> int | None:
    """HTTP status of a GET without following redirects; None on a network error."""
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with _OPENER.open(request, timeout=timeout) as response:
            return response.status
    except urllib.error.HTTPError as exc:
        return exc.code
    except (OSError, ValueError):  # URLError is an OSError; ValueError covers a bad URL
        return None


def http_json(url: str, timeout: float = 3) -> object:
    """GET a URL and parse its JSON body; raises OSError on a network error, ValueError on bad JSON."""
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with _OPENER.open(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def fetch_hosts(get_json: Callable[[str], object] = http_json) -> dict:
    """Stats of the other LAN machines; a host that fails or answers non-JSON-object maps to None."""
    out: dict = {}
    for name, url in HOSTS:
        try:
            data = get_json(url)
            out[name] = (trim_host(data) or None) if isinstance(data, dict) else None
        except Exception:  # one bad host (HTTPException, odd JSON, ...) must not affect the other
            out[name] = None
    return out


def tcp_ok(host: str, port: int, timeout: float = 3.0) -> bool:
    """True when a TCP connection to (host, port) succeeds within timeout."""
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def check_status(
    run: Callable = subprocess.run,
    get_code: Callable[..., int | None] = http_code,
    now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
    check_tcp: Callable[[str, int, float], bool] = tcp_ok,
) -> dict:
    """Service, container, site and TCP status for the desk screen. A failed check marks its group down."""
    units = [unit for unit, _ in UNITS]
    try:
        out = run(["systemctl", "is-active", *units], capture_output=True, text=True, timeout=10).stdout
        unit_state = parse_systemctl(out, units)
    except (OSError, subprocess.SubprocessError):
        unit_state = {}
    try:
        out = run(["docker", "ps", "--format", "{{.Names}} {{.Status}}"],
                  capture_output=True, text=True, timeout=10).stdout
        running = parse_docker_ps(out)
    except (OSError, subprocess.SubprocessError):
        running = set()
    sites = {}
    for url, _ in SITES:
        tout = 3.0 if url.startswith("http://192.168.") else 8.0
        try:
            code = get_code(url, tout)
        except TypeError:
            code = get_code(url)
        sites[url] = site_ok(code)
    tcp = {label: check_tcp(host, port, 3.0) for host, port, label in TCP_CHECKS}
    return build_status(unit_state, running, sites, now(), tcp=tcp)


def run_once(job: Callable[[], dict], store: Callable[[dict], None]) -> bool:
    """Run one job and store its result. Any failure is printed and the old value is kept."""
    try:
        value = job()
    except Exception as exc:
        print(f"[pistats] check failed: {exc}", flush=True)
        return False
    store(value)
    return True


def run_every(seconds: float, job: Callable[[], dict], store: Callable[[dict], None]) -> None:
    while True:
        run_once(job, store)
        time.sleep(seconds)


class DeskState:
    """Latest desk values, each with the monotonic time it was received. Thread-safe."""

    def __init__(self, clock=time.monotonic) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._usage: tuple[dict, float] | None = None
        self._status: tuple[dict, float] | None = None
        self._pc: tuple[dict, float] | None = None
        self._hosts: tuple[dict, float] | None = None

    def set_hosts(self, hosts: dict) -> None:
        with self._lock:
            self._hosts = (hosts, self._clock())

    def set_usage(self, posted: dict) -> None:
        with self._lock:
            self._usage = (posted, self._clock())

    def set_status(self, status: dict) -> None:
        with self._lock:
            self._status = (status, self._clock())

    def set_pc(self, stats: dict) -> None:
        with self._lock:
            self._pc = (stats, self._clock())

    def snapshot(self, now: datetime, pi: dict | None) -> dict:
        with self._lock:
            usage, status, pc, hosts = self._usage, self._status, self._pc, self._hosts
            t = self._clock()

        def age(received: float) -> int:
            return int(t - received)

        usage_out = None
        if usage is not None:
            posted, received = usage
            usage_out = format_usage(posted, posted["age_s"] + age(received), now)
        status_out = None if status is None else {**status[0], "age_s": age(status[1])}
        pc_out = None if pc is None else {**pc[0], "age_s": age(pc[1])}
        hosts_out = None
        if hosts is not None:
            host_stats, received = hosts
            hosts_out = {
                name: None if stats is None else {**stats, "age_s": age(received)}
                for name, stats in host_stats.items()
            }
        return {"usage": usage_out, "status": status_out, "pc": pc_out, "pi": pi, "hosts": hosts_out}


def make_handler(sampler: Sampler, desk: DeskState | None = None, token: str = ""):
    desk_state = desk if desk is not None else DeskState()

    class Handler(BaseHTTPRequestHandler):
        timeout = 5  # seconds; a client that connects and sends nothing must not hold a thread forever

        def _send_json(self, payload: dict) -> None:
            body = json.dumps(payload).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            path = self.path.split("?")[0]
            if path == "/stats":
                stats, ts = sampler.latest()
                if not is_fresh(ts, time.monotonic()):
                    # Sampler stalled: say so, so the screen greys out instead of showing frozen values.
                    self.send_error(503, "stats are stale")
                    return
                self._send_json(stats)
            elif path == "/desk":
                stats, ts = sampler.latest()
                pi = None
                if is_fresh(ts, time.monotonic()):
                    pi = {key: stats.get(key) for key in ("temp_c", "cpu", "ram", "uptime_s")}
                self._send_json(desk_state.snapshot(datetime.now(timezone.utc), pi))
            else:
                self.send_error(404)

        def do_POST(self) -> None:
            routes = {
                "/usage": (validate_usage, desk_state.set_usage, MAX_USAGE_BODY),
                "/pc": (validate_pc, desk_state.set_pc, MAX_PC_BODY),
            }
            route = routes.get(self.path.split("?")[0])
            if route is None:
                self.send_error(404)
                return
            validate, store, max_body = route
            if not token_ok(self.headers.get("X-Desk-Token"), token):
                self.send_error(403)
                return
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                self.send_error(400)
                return
            if length < 0:  # rfile.read(-1) would wait for EOF and bypass the size cap
                self.send_error(400)
                return
            if length > max_body:
                self.send_error(413)  # the body is not read
                return
            body = self.rfile.read(length)
            try:
                posted = validate(body)
            except ValueError:
                self.send_error(400)
                return
            store(posted)
            self.send_response(204)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *args) -> None:  # one request every 2 s; keep the journal quiet
            pass

    return Handler


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=9101)
    args = parser.parse_args()
    token = os.environ.get("DESK_TOKEN", "")
    if not token:
        print("[pistats] DESK_TOKEN is empty: POST /usage and /pc will always answer 403", flush=True)
    sampler = Sampler()
    time.sleep(1.0)
    sampler.sample()
    threading.Thread(target=sampler.run, daemon=True).start()
    desk_state = DeskState()
    threading.Thread(target=run_every, args=(60, check_status, desk_state.set_status), daemon=True).start()
    threading.Thread(target=run_every, args=(10, fetch_hosts, desk_state.set_hosts), daemon=True).start()
    server = ThreadingHTTPServer(("0.0.0.0", args.port), make_handler(sampler, desk_state, token))
    print(f"[pistats] serving /stats and /desk on :{args.port}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
