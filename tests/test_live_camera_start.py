"""Which camera the live AI starts on at boot: the first one that answers, else the first with a stream (camera_health.pick_live_camera)."""
from backend.vision.camera_health import pick_live_camera


def test_online_camera_is_preferred_over_an_earlier_offline_one():
    cams = [{"camid": "DOHBHS0016", "hls_url": "https://a/broken.m3u8"},
            {"camid": "DOH0002", "hls_url": "https://b/ok.m3u8"}]
    status = {"DOHBHS0016": "offline", "DOH0002": "online"}
    assert pick_live_camera(cams, status)["camid"] == "DOH0002"


def test_falls_back_to_the_first_camera_with_a_stream_when_none_is_online():
    cams = [{"camid": "A", "hls_url": "https://a/x.m3u8"},
            {"camid": "B", "vdourl": "https://b/mjpg"}]
    status = {"A": "offline", "B": "offline"}
    assert pick_live_camera(cams, status)["camid"] == "A"


def test_falls_back_when_status_is_empty():
    cams = [{"camid": "A", "hls_url": "https://a/x.m3u8"}]
    assert pick_live_camera(cams, {})["camid"] == "A"


def test_cameras_without_a_stream_url_are_skipped():
    cams = [{"camid": "NOURL"},
            {"camid": "EMPTY", "hls_url": "", "vdourl": ""},
            {"camid": "OK", "vdourl": "https://c/mjpg"}]
    status = {"NOURL": "online", "EMPTY": "online", "OK": "offline"}
    assert pick_live_camera(cams, status)["camid"] == "OK"


def test_an_online_camera_without_a_url_is_not_picked():
    cams = [{"camid": "NOURL"}, {"camid": "OK", "hls_url": "https://c/x.m3u8"}]
    assert pick_live_camera(cams, {"NOURL": "online"})["camid"] == "OK"


def test_nothing_with_a_stream_returns_none():
    assert pick_live_camera([{"camid": "X"}], {"X": "online"}) is None
    assert pick_live_camera([], {}) is None
