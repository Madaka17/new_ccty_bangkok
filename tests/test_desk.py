"""Pure-function tests for device/pistats/desk.py (desk panel status, usage and PC stats helpers)."""
import importlib.util
from datetime import datetime, timezone
from pathlib import Path

import pytest

_PATH = Path(__file__).resolve().parents[1] / "device" / "pistats" / "desk.py"
_spec = importlib.util.spec_from_file_location("desk", _PATH)
desk = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(desk)

parse_systemctl = desk.parse_systemctl
parse_docker_ps = desk.parse_docker_ps
site_ok = desk.site_ok
build_status = desk.build_status
validate_pc = desk.validate_pc
validate_usage = desk.validate_usage
format_usage = desk.format_usage
token_ok = desk.token_ok

ALL_UP_UNITS = {unit: True for unit, _ in desk.UNITS}
ALL_UP_RUNNING = {name for name, _ in desk.CONTAINERS}
ALL_UP_SITES = {url: True for url, _ in desk.SITES}
ALL_UP_TCP = {label: True for _, _, label in desk.TCP_CHECKS}
AT = datetime(2026, 12, 2, 10, 3, tzinfo=timezone.utc)


def test_parse_systemctl():
    assert parse_systemctl("active\ninactive\n", ["a", "b", "c"]) == {"a": True, "b": False, "c": False}


def test_parse_docker_ps():
    text = "thai-ocr Up 17 hours\nopenplot-api Exited (1) 2 min ago\n"
    assert parse_docker_ps(text) == {"thai-ocr"}


@pytest.mark.parametrize("code", [200, 301, 302])
def test_site_ok_true(code):
    assert site_ok(code) is True


@pytest.mark.parametrize("code", [404, 502, None])
def test_site_ok_false(code):
    assert site_ok(code) is False


def test_build_status_all_ok():
    status = build_status(ALL_UP_UNITS, ALL_UP_RUNNING, ALL_UP_SITES, AT, tcp=ALL_UP_TCP)
    assert status["ok"] is True
    assert status["up"] == 12
    assert status["total"] == 12
    assert status["items"][0] == {"name": "BKK Street", "ok": True}
    assert status["items"][-1]["name"] == "Portainer"
    assert status["hm"] == "17:03"


def test_build_status_missing_is_down():
    status = build_status(ALL_UP_UNITS, ALL_UP_RUNNING, {}, AT)
    assert status["ok"] is False
    assert [item["name"] for item in status["items"] if item["ok"]] == ["MQTT"]   # the one project with no site or port


def test_every_project_check_is_collected():
    for name, units, containers, sites, tcp in desk.PROJECTS:
        assert set(units) <= set(ALL_UP_UNITS), name
        assert set(containers) <= ALL_UP_RUNNING, name
        assert set(sites) <= set(ALL_UP_SITES), name
        assert set(tcp) <= set(ALL_UP_TCP), name


PC_OK = (
    b'{"cpu": 12.5, "ram": 40.0, "ram_used_mb": 6500, "ram_total_mb": 16000,'
    b' "vram": null, "vram_used_mb": 1200, "vram_total_mb": 8192,'
    b' "temp_c": 61, "gpu": 35}'
)


def test_validate_pc_ok():
    data = validate_pc(PC_OK)
    assert data["cpu"] == 12.5
    assert data["vram"] is None
    assert data["ram_total_mb"] == 16000


@pytest.mark.parametrize(
    "body",
    [
        b"x" * 1025,
        b"[]",
        b'{"cpu": 1, "ram": 1, "ram_used_mb": 1, "ram_total_mb": 1, "vram": 1, "vram_used_mb": 1, "vram_total_mb": 1, "temp_c": 1}',
        b'{"cpu": 1, "ram": 1, "ram_used_mb": 1, "ram_total_mb": 1, "vram": 1, "vram_used_mb": 1, "vram_total_mb": 1, "temp_c": 1, "gpu": 1, "extra": 1}',
        b'{"cpu": true, "ram": 1, "ram_used_mb": 1, "ram_total_mb": 1, "vram": 1, "vram_used_mb": 1, "vram_total_mb": 1, "temp_c": 1, "gpu": 1}',
        b'{"cpu": "12", "ram": 1, "ram_used_mb": 1, "ram_total_mb": 1, "vram": 1, "vram_used_mb": 1, "vram_total_mb": 1, "temp_c": 1, "gpu": 1}',
        b'{"cpu": -1, "ram": 1, "ram_used_mb": 1, "ram_total_mb": 1, "vram": 1, "vram_used_mb": 1, "vram_total_mb": 1, "temp_c": 1, "gpu": 1}',
        b'{"cpu": 1e8, "ram": 1, "ram_used_mb": 1, "ram_total_mb": 1, "vram": 1, "vram_used_mb": 1, "vram_total_mb": 1, "temp_c": 1, "gpu": 1}',
        b'{"cpu": NaN, "ram": 1, "ram_used_mb": 1, "ram_total_mb": 1, "vram": 1, "vram_used_mb": 1, "vram_total_mb": 1, "temp_c": 1, "gpu": 1}',
        b"\xff",
    ],
    ids=["too-long", "not-object", "missing-key", "extra-key", "bool", "string", "negative", "too-big", "nan", "not-utf8"],
)
def test_validate_pc_rejects(body):
    with pytest.raises(ValueError):
        validate_pc(body)


USAGE_OK = (
    b'{"five_hour": {"pct": 6.5, "resets_at": "2026-12-02T14:30:00+00:00"},'
    b' "seven_day": {"pct": 20.0, "resets_at": "2026-12-06T05:00:00+00:00"},'
    b' "pet": {"name": "Byte", "stage": "baby"},'
    b' "age_s": 30}'
)


def test_validate_usage_ok():
    posted = validate_usage(USAGE_OK)
    assert posted["age_s"] == 30
    assert posted["pet"] == {"name": "Byte", "stage": "baby"}


@pytest.mark.parametrize(
    "body",
    [
        b"x" * 4097,
        b"[]",
        b'{"five_hour": null, "seven_day": null, "pet": null, "age_s": 0, "extra": 1}',
        b'{"five_hour": {"pct": 2000, "resets_at": null}, "seven_day": {"pct": null, "resets_at": null}, "pet": null, "age_s": 0}',
        b'{"five_hour": {"pct": true, "resets_at": null}, "seven_day": {"pct": null, "resets_at": null}, "pet": null, "age_s": 0}',
        b'{"five_hour": {"pct": null, "resets_at": null}, "seven_day": {"pct": null, "resets_at": null}, "pet": {"name": "Byte", "stage": "dragon"}, "age_s": 0}',
        b'{"five_hour": {"pct": null, "resets_at": null}, "seven_day": {"pct": null, "resets_at": null}, "pet": null, "age_s": -1}',
        b'{"five_hour": {"pct": null, "resets_at": "tomorrow"}, "seven_day": {"pct": null, "resets_at": null}, "pet": null, "age_s": 0}',
        b"\xff",
    ],
    ids=["too-long", "not-object", "extra-key", "pct-too-big", "pct-bool", "bad-stage", "negative-age", "bad-resets-at", "not-utf8"],
)
def test_validate_usage_rejects(body):
    with pytest.raises(ValueError):
        validate_usage(body)


MOODS_EXPECTED = ("happy", "hungry", "sulk", "sleep", "tired", "eat_commit", "eat_prompt", "evolve")


def test_moods_tuple_order():
    assert desk.MOODS == MOODS_EXPECTED


def _usage_with_pet(pet_json: bytes) -> bytes:
    return (
        b'{"five_hour": {"pct": null, "resets_at": null}, "seven_day": {"pct": null, "resets_at": null},'
        b' "pet": ' + pet_json + b', "age_s": 0}'
    )


def test_validate_usage_accepts_mood():
    posted = validate_usage(_usage_with_pet(b'{"name": "Byte", "stage": "baby", "mood": "sleep"}'))
    assert posted["pet"] == {"name": "Byte", "stage": "baby", "mood": "sleep"}


@pytest.mark.parametrize("mood", ["dancing", "Happy", "", None, 1])
def test_validate_usage_rejects_bad_mood(mood):
    import json

    body = _usage_with_pet(json.dumps({"name": "Byte", "stage": "baby", "mood": mood}).encode())
    with pytest.raises(ValueError):
        validate_usage(body)


def test_validate_usage_rejects_extra_pet_key():
    with pytest.raises(ValueError):
        validate_usage(_usage_with_pet(b'{"name": "Byte", "stage": "baby", "colour": "red"}'))


def test_format_usage_pet_stage_and_mood():
    posted = {
        "five_hour": {"pct": None, "resets_at": None},
        "seven_day": {"pct": None, "resets_at": None},
        "pet": {"name": "Byte", "stage": "baby", "mood": "sleep"},
        "age_s": 0,
    }
    now = datetime(2026, 12, 2, 10, 3, 30, tzinfo=timezone.utc)
    out = format_usage(posted, 0, now)
    assert out["stage"] == 1
    assert out["mood"] == "sleep"


def test_format_usage_pet_null_stage_and_mood_none():
    posted = {
        "five_hour": {"pct": None, "resets_at": None},
        "seven_day": {"pct": None, "resets_at": None},
        "pet": None,
        "age_s": 0,
    }
    now = datetime(2026, 12, 2, 10, 3, 30, tzinfo=timezone.utc)
    out = format_usage(posted, 0, now)
    assert out["stage"] is None
    assert out["mood"] is None


def test_format_usage_pet_without_mood_mood_none():
    posted = {
        "five_hour": {"pct": None, "resets_at": None},
        "seven_day": {"pct": None, "resets_at": None},
        "pet": {"name": "Byte", "stage": "adult"},
        "age_s": 0,
    }
    now = datetime(2026, 12, 2, 10, 3, 30, tzinfo=timezone.utc)
    out = format_usage(posted, 0, now)
    assert out["stage"] == 3
    assert out["mood"] is None


def test_format_usage():
    posted = {
        "five_hour": {"pct": 6.5, "resets_at": "2026-12-02T14:30:00+00:00"},
        "seven_day": {"pct": 20.0, "resets_at": "2026-12-06T05:00:00+00:00"},
        "pet": {"name": "Byte", "stage": "baby"},
        "age_s": 30,
    }
    now = datetime(2026, 12, 2, 10, 3, 30, tzinfo=timezone.utc)
    out = format_usage(posted, 30, now)
    assert out["h5"] == {"pct": 7, "reset": "21:30"}
    assert out["d7"] == {"pct": 20, "reset": "12:00", "dow": 0}
    assert out["pet"] == "Byte: baby"
    assert out["hm"] == "17:03"
    assert out["age_s"] == 30


def test_format_usage_nulls():
    posted = {
        "five_hour": {"pct": None, "resets_at": None},
        "seven_day": {"pct": None, "resets_at": None},
        "pet": None,
        "age_s": 0,
    }
    now = datetime(2026, 12, 2, 10, 3, 30, tzinfo=timezone.utc)
    out = format_usage(posted, 0, now)
    assert out["h5"] == {"pct": None, "reset": None}
    assert out["d7"] == {"pct": None, "reset": None, "dow": None}
    assert out["pet"] == ""


@pytest.mark.parametrize(
    "header, expected, ok",
    [("abc", "abc", True), ("abd", "abc", False), (None, "abc", False), ("", "", False)],
)
def test_token_ok(header, expected, ok):
    assert token_ok(header, expected) is ok


def test_hosts_constant():
    assert desk.HOSTS == (
        ("rpi", "http://192.168.1.109:9101/stats"),
    )


def test_trim_host_keeps_numeric_cpu_ram_vram_rounded():
    raw = {"cpu": 12.345, "ram": 40, "vram": 10.06, "ram_used_mb": 100, "gpu": 3, "uptime_s": 9}
    assert desk.trim_host(raw) == {"cpu": 12.3, "ram": 40.0, "vram": 10.1}


def test_trim_host_drops_missing_non_numeric_and_non_finite():
    raw = {"cpu": "12", "ram": None, "vram": True, "gpu": 1}
    assert desk.trim_host(raw) == {}
    assert desk.trim_host({"cpu": float("nan"), "ram": float("inf")}) == {}


def test_trim_host_no_vram_key_for_pi():
    assert desk.trim_host({"cpu": 3.0, "ram": 50.0, "temp_c": 48.2}) == {"cpu": 3.0, "ram": 50.0}


def test_trim_host_skips_huge_int():
    assert desk.trim_host({"cpu": 10**400, "ram": 5}) == {"ram": 5.0}
