"""Black spots come from the accident points rsc_service already holds, not from files on disk."""
from backend.traffic import analytics_service, rsc_service


def point(lat, lon, date, dead=0, injured=0):
    return {"lat": lat, "lon": lon, "date": date, "dead": dead, "injured": injured, "place": "ถนนทดสอบ", "district": "เขตทดสอบ",
            "coarse": False}


def test_black_spots_use_points_rsc_service_holds(monkeypatch):
    points = [point(13.7, 100.5, "2025-03-01"), point(13.7001, 100.5001, "2026-02-01", dead=1),
              point(13.7002, 100.5002, "2026-05-01", injured=2)]
    coarse = [dict(point(13.9, 100.9, "2026-01-01"), coarse=True) for _ in range(25)]
    monkeypatch.setitem(rsc_service._risk, "points", points + coarse)
    monkeypatch.setattr(rsc_service, "get_summary", lambda: {})

    section = analytics_service._accident_section()

    assert section["points_total"] == 3
    assert len(section["black_spots"]) == 1
    spot = section["black_spots"][0]
    assert spot["cases"] == 3
    assert spot["years"] == ["2025", "2026"]


def test_no_points_before_rsc_service_is_ready(monkeypatch):
    monkeypatch.setitem(rsc_service._risk, "points", [])
    monkeypatch.setattr(rsc_service, "get_summary", lambda: {})

    section = analytics_service._accident_section()

    assert section["black_spots"] == []
    assert section["points_total"] == 0
