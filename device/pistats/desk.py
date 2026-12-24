"""Pure helpers for the desk panel: service status, Claude usage and PC stats.

No I/O here. The stats service feeds these functions the raw text or JSON it
collected, and they return the compact dicts the ESP32 screen renders.
Stdlib only, so it runs on the Pi system Python (3.11).
"""
import hmac
import json
import math
from datetime import datetime, timedelta, timezone

TZ = timezone(timedelta(hours=7))
MAX_USAGE_BODY = 4096
MAX_PC_BODY = 1024

UNITS = (
    ("bkk-production", "production"),
    ("bkk-enviro", "enviro"),
    ("bkk-monitor-web", "mon-web"),
    ("bkk-monitor-collector", "mon-collect"),
    ("bkk-camera-status", "camera"),
    ("cloudflared", "tunnel"),
    ("view-port-agent", "viewport"),
    ("pistats", "pistats"),
)
CONTAINERS = (
    ("thai-ocr", "ocr"),
    ("openplot-api", "op-api"),
    ("openplot-web", "op-web"),
    ("mosquitto", "mqtt"),
    ("adguardhome-replica", "adguard-acer"),
)
SITES = (
    ("https://bkksmartstreet.com", "web"),
    ("https://bkksmartstreet.com/enviro", "web-enviro"),
    ("https://ocr.bkksmartstreet.com", "web-ocr"),
    ("https://openplot.bkksmartstreet.com", "web-openplot"),
    ("http://192.168.1.109:9105/", "power-web"),
    ("http://192.168.1.109:5060/line/health", "line-bot"),
    ("http://192.168.1.129:8080/", "adguard-hp"),
    ("http://192.168.1.129:3002/", "homepage"),
    ("http://192.168.1.129:3001/", "uptime-kuma"),
)
TCP_CHECKS = (
    ("192.168.1.129", 9443, "portainer"),
)
PROJECTS = (
    (
        "BKK Street",
        (),   # runs on the PC (192.168.1.105) since 2026-12-18: judged by the public site
        (),
        ("https://bkksmartstreet.com",),
        (),
    ),
    ("ENVIRO", (), (), ("https://bkksmartstreet.com/enviro",), ()),
    ("Thai-OCR", (), (),   # container on the PC since 2026-12-18
     ("https://ocr.bkksmartstreet.com",), ()),
    ("OpenPlot", (), (),   # containers on the PC since 2026-12-18
     ("https://openplot.bkksmartstreet.com",), ()),
    ("Tunnel", (), (), ("https://bkksmartstreet.com",), ()),   # cloudflared is on the PC
    ("MQTT", (), ("mosquitto",), (), ()),
    ("Power Web", (), (), ("http://192.168.1.109:9105/",), ()),
    ("LINE Bot", (), (), ("http://192.168.1.109:5060/line/health",), ()),
    ("AdGuard", (), ("adguardhome-replica",), ("http://192.168.1.129:8080/",), ()),
    ("Homepage", (), (), ("http://192.168.1.129:3002/",), ()),
    ("Uptime Kuma", (), (), ("http://192.168.1.129:3001/",), ()),
    ("Portainer", (), (), (), ("portainer",)),
)

PET_STAGES = ("egg", "baby", "teen", "adult")
MOODS = ("happy", "hungry", "sulk", "sleep", "tired", "eat_commit", "eat_prompt", "evolve")
USAGE_KEYS = {"five_hour", "seven_day", "pet", "age_s"}
PC_KEYS = {
    "cpu", "ram", "ram_used_mb", "ram_total_mb",
    "vram", "vram_used_mb", "vram_total_mb", "temp_c", "gpu",
}
PC_MAX_VALUE = 1e7  # MB values are large; percentages are only sanity-checked, the panel clamps bars
WINDOW_KEYS = {"pct", "resets_at"}
PET_KEYS = {"name", "stage"}
PET_OPTIONAL_KEYS = {"mood"}


def parse_systemctl(text: str, units: list[str]) -> dict[str, bool]:
    lines = text.splitlines()
    return {
        unit: index < len(lines) and lines[index].strip() == "active"
        for index, unit in enumerate(units)
    }


def parse_docker_ps(text: str) -> set[str]:
    running = set()
    for line in text.splitlines():
        parts = line.split(None, 1)
        if len(parts) == 2 and parts[1].startswith("Up"):
            running.add(parts[0])
    return running


def site_ok(code: int | None) -> bool:
    return code is not None and code < 400


def build_status(
    units: dict[str, bool],
    running: set[str],
    sites: dict[str, bool],
    at: datetime,
    tcp: dict[str, bool] | None = None,
) -> dict:
    tcp_map = tcp or {}
    items = []
    for label, req_units, req_containers, req_sites, req_tcp in PROJECTS:
        ok = (
            all(units.get(u, False) for u in req_units)
            and all(c in running for c in req_containers)
            and all(sites.get(s, False) for s in req_sites)
            and all(tcp_map.get(t, False) for t in req_tcp)
        )
        items.append({"name": label, "ok": ok})
    up = sum(1 for item in items if item["ok"])
    return {
        "ok": up == len(items),
        "up": up,
        "total": len(items),
        "items": items,
        "hm": at.astimezone(TZ).strftime("%H:%M"),
    }


def _check_window(window: object) -> None:
    if not isinstance(window, dict) or set(window) != WINDOW_KEYS:
        raise ValueError("bad usage window")
    pct = window["pct"]
    if pct is not None and (
        isinstance(pct, bool) or not isinstance(pct, (int, float)) or not 0 <= pct <= 1000
    ):
        raise ValueError("bad pct")
    resets_at = window["resets_at"]
    if resets_at is not None:
        try:
            parsed = datetime.fromisoformat(resets_at)
        except (TypeError, ValueError) as exc:
            raise ValueError("bad resets_at") from exc
        if parsed.tzinfo is None:
            raise ValueError("resets_at needs an offset")


def _check_pet(pet: object) -> None:
    if pet is None:
        return
    if not isinstance(pet, dict):
        raise ValueError("bad pet")
    keys = set(pet)
    if not PET_KEYS <= keys <= PET_KEYS | PET_OPTIONAL_KEYS:
        raise ValueError("bad pet")
    name = pet["name"]
    if not isinstance(name, str) or not 1 <= len(name) <= 16:
        raise ValueError("bad pet name")
    if pet["stage"] not in PET_STAGES:
        raise ValueError("bad pet stage")
    if "mood" in pet and pet["mood"] not in MOODS:
        raise ValueError("bad pet mood")


def validate_usage(body: bytes) -> dict:
    if len(body) > MAX_USAGE_BODY:
        raise ValueError("usage body too large")
    data = json.loads(body.decode("utf-8"))
    if not isinstance(data, dict) or set(data) != USAGE_KEYS:
        raise ValueError("bad usage keys")
    _check_window(data["five_hour"])
    _check_window(data["seven_day"])
    _check_pet(data["pet"])
    age_s = data["age_s"]
    if isinstance(age_s, bool) or not isinstance(age_s, int) or not 0 <= age_s <= 86400:
        raise ValueError("bad age_s")
    return data


def validate_pc(body: bytes) -> dict:
    if len(body) > MAX_PC_BODY:
        raise ValueError("pc body too large")
    data = json.loads(body.decode("utf-8"))
    if not isinstance(data, dict) or set(data) != PC_KEYS:
        raise ValueError("bad pc keys")
    for key, value in data.items():
        if value is None:
            continue
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"bad pc value {key!r}")
        if not 0 <= value <= PC_MAX_VALUE:
            raise ValueError(f"pc value out of range {key!r}")
    return data


def _round_pct(pct: float | None) -> int | None:
    return None if pct is None else math.floor(pct + 0.5)


def _local_reset(resets_at: str | None) -> datetime | None:
    if resets_at is None:
        return None
    return datetime.fromisoformat(resets_at).astimezone(TZ)


def format_usage(posted: dict, age_s: int, now: datetime) -> dict:
    five = posted["five_hour"]
    seven = posted["seven_day"]
    reset5 = _local_reset(five["resets_at"])
    reset7 = _local_reset(seven["resets_at"])
    pet = posted["pet"]
    return {
        "h5": {
            "pct": _round_pct(five["pct"]),
            "reset": reset5.strftime("%H:%M") if reset5 else None,
        },
        "d7": {
            "pct": _round_pct(seven["pct"]),
            "reset": reset7.strftime("%H:%M") if reset7 else None,
            "dow": reset7.isoweekday() % 7 if reset7 else None,
        },
        "pet": f"{pet['name']}: {pet['stage']}" if pet else "",
        "stage": PET_STAGES.index(pet["stage"]) if pet else None,
        "mood": pet.get("mood") if pet else None,
        "hm": (now - timedelta(seconds=age_s)).astimezone(TZ).strftime("%H:%M"),
        "age_s": age_s,
    }


HOSTS = (
    ("rpi", "http://192.168.1.109:9101/stats"),
)
HOST_KEYS = ("cpu", "ram", "vram")


def trim_host(raw: dict) -> dict:
    """Keep only the numeric cpu, ram and vram of another machine's stats, rounded to 1 decimal."""
    out = {}
    for key in HOST_KEYS:
        value = raw.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            continue
        try:
            number = float(value)
        except OverflowError:  # a huge JSON int
            continue
        if not math.isfinite(number):
            continue
        out[key] = round(number, 1)
    return out


def token_ok(header: str | None, expected: str) -> bool:
    if not expected or header is None:
        return False
    return hmac.compare_digest(header.encode("utf-8"), expected.encode("utf-8"))
