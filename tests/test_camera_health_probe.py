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


def media_t(seq, target):
    return f"#EXTM3U\n#EXT-X-TARGETDURATION:{target}\n#EXT-X-MEDIA-SEQUENCE:{seq}\n#EXTINF:{target},\nmedia_{seq}.ts\n".encode()


def test_slow_live_camera_with_6s_segments_is_online(monkeypatch):
    # fake clock: the playlist advances one 6 s segment per 6 s of clock, sleep moves the clock
    clock = [0.0]

    def fetch(url, size):
        return 200, media_t(int(clock[0] / 6) + 1, 6)

    def sleep(seconds):
        clock[0] += seconds

    monkeypatch.setattr(ch.CameraHealth, "_fetch", staticmethod(fetch))
    assert ch.CameraHealth._probe("https://cam.example/live/playlist.m3u8", sleep=sleep) == "online"


def test_stuck_playlist_with_long_segments_waits_max_stall_wait(monkeypatch):
    waits = []

    def fetch(url, size):
        return 200, media_t(1, 26)

    monkeypatch.setattr(ch.CameraHealth, "_fetch", staticmethod(fetch))
    assert ch.CameraHealth._probe("https://cam.example/live/playlist.m3u8", sleep=waits.append) == "offline"
    assert waits == [ch.MAX_STALL_WAIT]


def test_short_segments_and_no_target_duration_wait_stall_wait(monkeypatch):
    def probe_waits(body):
        waits = []
        monkeypatch.setattr(ch.CameraHealth, "_fetch", staticmethod(lambda url, size: (200, body)))
        ch.CameraHealth._probe("https://cam.example/live/playlist.m3u8", sleep=waits.append)
        return waits

    assert probe_waits(media_t(1, 2)) == [ch.STALL_WAIT]
    assert probe_waits(media(1)) == [ch.STALL_WAIT]
