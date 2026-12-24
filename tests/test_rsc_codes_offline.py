"""A restart during an outage of the district list still builds the black spots from the cached point files."""
import json

import pytest

from backend.traffic import rsc_service


def pt(accno, date):
    return {"accno": accno, "date": date, "lat": 13.7, "lon": 100.5, "place": "ถนน", "district": "เขต",
            "injured": 0, "dead": 0, "coarse": False}


@pytest.fixture
def cache(tmp_path, monkeypatch):
    monkeypatch.setattr(rsc_service, "CACHE_DIR", str(tmp_path))
    monkeypatch.setattr(rsc_service, "DB_PATH", str(tmp_path / "none.db"))
    for year, code, accno in ((2025, "1001", "a"), (2026, "1001", "b"), (2026, "1002", "c")):
        (tmp_path / f"points_{year}_{code}.json").write_text(json.dumps({"points": [pt(accno, f"{year}-01-01")]}), encoding="utf-8")
    def cached(year, district, force=False):   # what fetch_district_points gives back when the site is down
        path = tmp_path / f"points_{year}_{district}.json"
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"points": []}
    monkeypatch.setattr(rsc_service, "fetch_district_points", cached)
    return tmp_path


def test_build_uses_cached_district_codes_when_the_list_fails(cache, monkeypatch):
    def down():
        raise OSError("thairsc.com unreachable")
    monkeypatch.setattr(rsc_service, "_district_codes", down)

    rsc_service._build([], [2025, 2026], rsc_service.RADIUS_M, False)

    assert rsc_service._risk["status"] == "ready", rsc_service._risk["error"]
    assert sorted(p["accno"] for p in rsc_service._risk["points"]) == ["a", "b", "c"]
