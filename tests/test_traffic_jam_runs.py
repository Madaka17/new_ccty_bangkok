"""Jam runs (continuous red stretches) and BMA camera verdicts for the avoid-roads list. Pure functions only."""
import threading
import time

from backend.traffic.traffic_service import (
    CAM_ROAD_KM, JAM_MIN_RUN_KM, RoadIndex, TrafficService, red_runs, camera_verdict,
)

LON, LAT = 100.49, 13.72
DEG_LON_KM = 108.0  # 1 deg lon at Bangkok latitude, ~km
NOW = 1_800_000_000


def ON_ROAD(lon, lat):
    return True


def piece(lon0, lon1, lat=LAT):
    return [(lon0, lat), (lon1, lat)]


def test_touching_same_direction_pieces_form_one_run_with_summed_km():
    a = piece(LON, LON + 0.001)
    b = piece(LON + 0.001, LON + 0.002)
    runs = red_runs([("f", a), ("f", b)])
    assert len(runs) == 1
    assert abs(runs[0]["km"] - 2 * 0.001 * DEG_LON_KM) < 0.01


def test_same_pieces_in_different_directions_are_two_runs():
    a = piece(LON, LON + 0.001)
    b = piece(LON + 0.001, LON + 0.002)
    runs = red_runs([("f", a), ("r", b)])
    assert len(runs) == 2


def test_gap_of_about_200m_separates_runs():
    a = piece(LON, LON + 0.001)
    b = piece(LON + 0.0029, LON + 0.0039)  # gap 0.0019 deg lon ~ 205 m
    assert len(red_runs([("f", a), ("f", b)])) == 2


def test_chained_pieces_join_transitively():
    a = piece(LON, LON + 0.001)
    b = piece(LON + 0.001, LON + 0.002)
    c = piece(LON + 0.002, LON + 0.003)
    runs = red_runs([("f", a), ("f", c), ("f", b)])  # order should not matter
    assert len(runs) == 1
    assert abs(runs[0]["km"] - 3 * 0.001 * DEG_LON_KM) < 0.01


def test_empty_gives_no_runs():
    assert red_runs([]) == []


def test_runs_are_longest_first_with_centre():
    short = piece(LON, LON + 0.0005)
    long_ = piece(LON + 0.01, LON + 0.02)
    runs = red_runs([("f", short), ("f", long_)])
    assert [round(r["km"], 2) for r in runs] == [round(0.01 * DEG_LON_KM, 2), round(0.0005 * DEG_LON_KM, 2)]
    assert set(runs[0]) >= {"km", "lat", "lon"}
    assert abs(runs[0]["lat"] - LAT) < 1e-9


def test_scattered_short_reds_are_all_below_jam_threshold():
    # five 0.1 km pieces, each ~300 m apart: traffic-light reds, not a jam
    pieces = []
    for i in range(5):
        start = LON + i * 0.0037
        pieces.append(("f", piece(start, start + 0.000926)))
    runs = red_runs(pieces)
    assert len(runs) == 5
    assert all(r["km"] < JAM_MIN_RUN_KM for r in runs)


def cam(lat=LAT + 0.0005, lon=LON, total=10, level="free", status="online", ts=None, camid="C1"):
    return {"latitude": lat, "longitude": lon, "total": total, "level": level,
            "status": status, "ts": NOW - 60 if ts is None else ts, "camid": camid, "title": f"cam {camid}"}


SPOT = [{"lat": LAT, "lon": LON, "km": 1.2}]


def test_no_cameras_is_none():
    assert camera_verdict(SPOT, [], NOW, ON_ROAD)["state"] == "none"


def test_one_fresh_free_camera_nearby_clears_the_road():
    v = camera_verdict(SPOT, [cam(lat=LAT + 0.0027)], NOW, ON_ROAD)  # ~0.3 km north
    assert v["state"] == "clear"
    assert v["cameras"][0]["camid"] == "C1"


def test_free_camera_plus_heavy_camera_confirms_jam():
    v = camera_verdict(SPOT, [cam(camid="C1"), cam(camid="C2", level="heavy", lat=LAT - 0.001)], NOW, ON_ROAD)
    assert v["state"] == "confirmed"
    assert len(v["cameras"]) == 2


def test_stale_free_camera_is_ignored():
    v = camera_verdict(SPOT, [cam(ts=NOW - 2 * 3600)], NOW, ON_ROAD)
    assert v["state"] == "none"


def test_offline_camera_is_ignored():
    v = camera_verdict(SPOT, [cam(status="offline")], NOW, ON_ROAD)
    assert v["state"] == "none"


def test_free_camera_at_one_jam_does_not_clear_a_jam_without_camera():
    # Two jam stretches 3 km apart; the only camera sees the first one free -> the second still counts
    spots = SPOT + [{"lat": LAT + 0.027, "lon": LON, "km": 0.8}]
    v = camera_verdict(spots, [cam()], NOW, ON_ROAD)
    assert v["state"] == "partial"


def test_free_cameras_at_every_jam_clear_the_road():
    spots = SPOT + [{"lat": LAT + 0.027, "lon": LON, "km": 0.8}]
    v = camera_verdict(spots, [cam(camid="C1"), cam(camid="C2", lat=LAT + 0.0275)], NOW, ON_ROAD)
    assert v["state"] == "clear"


def test_camera_two_km_away_is_ignored():
    v = camera_verdict(SPOT, [cam(lat=LAT + 0.018)], NOW, ON_ROAD)  # ~2 km north
    assert v["state"] == "none"


def test_free_camera_on_another_road_does_not_clear_the_jam():
    index = RoadIndex()
    index.add("Main", piece(LON - 0.005, LON + 0.005))
    index.add("Soi", piece(LON - 0.005, LON + 0.005, lat=LAT + 0.0027))   # ~0.3 km north

    def on_main(lon, lat):
        return index.distance_to_road("Main", lon, lat, CAM_ROAD_KM) is not None

    assert camera_verdict(SPOT, [cam(lat=LAT + 0.0027)], NOW, on_main)["state"] == "none"
    assert camera_verdict(SPOT, [cam(lat=LAT + 0.0002)], NOW, on_main)["state"] == "clear"


def test_jam_stays_listed_when_the_only_camera_shows_a_free_road():
    # The camera may face the free side of a road jammed one way: the road stays, with the camera state for the note
    svc = TrafficService.__new__(TrafficService)
    svc.lock, svc.history = threading.Lock(), []
    verdict = camera_verdict(SPOT, [cam()], NOW, ON_ROAD)
    assert verdict["state"] == "clear"
    svc.summary = {"roads": [
        {"name": "one side", "level": "ติดขัด", "jam_km": 2.2, "flow": 40, "length_km": 5, "camera": verdict},
        {"name": "short red", "level": "ติดขัด", "jam_km": 0.2, "flow": 40, "length_km": 5, "camera": verdict},
    ]}
    listed = svc.get_summary()["congested"]
    assert [r["name"] for r in listed] == ["one side"]
    assert listed[0]["camera"]["state"] == "clear"
