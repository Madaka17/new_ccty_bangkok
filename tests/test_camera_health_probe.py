"""camera_health: an HLS stream counts as online only when its media playlist moves on between two reads."""
from backend.vision import camera_health as ch

MASTER = b"#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1\nchunklist_w1.m3u8\n"


def media(seq):
    return f"#EXTM3U\n#EXT-X-MEDIA-SEQUENCE:{seq}\n#EXTINF:2,\nmedia_{seq}.ts\n".encode()


def probe(monkeypatch, replies):
    seen = []

    def fetch(url, size):
        seen.append(url)
        return replies[url].pop(0)

    monkeypatch.setattr(ch.CameraHealth, "_fetch", staticmethod(fetch))
    return ch.CameraHealth._probe("https://cam.example/live/playlist.m3u8", sleep=lambda s: None), seen


def test_stuck_playlist_is_offline(monkeypatch):
    replies = {"https://cam.example/live/playlist.m3u8": [(200, MASTER)],
               "https://cam.example/live/chunklist_w1.m3u8": [(200, media(1)), (200, media(1))]}
    assert probe(monkeypatch, replies)[0] == "offline"


def test_moving_playlist_is_online_and_master_is_followed(monkeypatch):
    replies = {"https://cam.example/live/playlist.m3u8": [(200, MASTER)],
               "https://cam.example/live/chunklist_w1.m3u8": [(200, media(7)), (200, media(9))]}
    status, seen = probe(monkeypatch, replies)
    assert status == "online"
    assert seen[1:] == ["https://cam.example/live/chunklist_w1.m3u8"] * 2


def test_media_playlist_given_directly(monkeypatch):
    replies = {"https://cam.example/live/playlist.m3u8": [(200, media(3)), (200, media(5))]}
    assert probe(monkeypatch, replies)[0] == "online"


def test_unreachable_is_offline(monkeypatch):
    def fetch(url, size):
        raise OSError("timed out")
    monkeypatch.setattr(ch.CameraHealth, "_fetch", staticmethod(fetch))
    assert ch.CameraHealth._probe("https://cam.example/x.m3u8", sleep=lambda s: None) == "offline"


def test_mjpeg_only_needs_an_answer(monkeypatch):
    monkeypatch.setattr(ch.CameraHealth, "_fetch", staticmethod(lambda url, size: (200, b"--frame")))
    assert ch.CameraHealth._probe("http://cam.example/video.mjpg", sleep=lambda s: None) == "online"


def test_one_new_segment_is_not_enough(monkeypatch):
    # a stuck DOH session: starts at 1, adds one segment, then stops
    replies = {"https://cam.example/live/playlist.m3u8": [(200, media(1)), (200, media(2))]}
    assert probe(monkeypatch, replies)[0] == "offline"
