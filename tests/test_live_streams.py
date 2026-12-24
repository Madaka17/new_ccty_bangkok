"""Each AI camera a visitor picks gets its own stream on one shared YOLO model (the engine). Same camera twice is one
stream, an extra stream ends itself when nobody watches, the main detector keeps its stream, and a remote engine
keeps at most 2 frames in flight per extra stream."""
import threading
import time

import pytest

from backend.vision import live_streams, yolo_detector
from backend.vision.live_streams import LiveStreams
from backend.vision.yolo_detector import VehicleDetectorYOLO11x
from test_live_pipeline_threads import FakeCap, PicModel, wait_for


def cam(camid):
    return {"camid": camid, "hls_url": f"https://cams.example/{camid}.m3u8", "short_title": camid}


@pytest.fixture
def streams(monkeypatch):
    monkeypatch.setattr(yolo_detector.torch.cuda, "is_available", lambda: False)
    monkeypatch.setattr(yolo_detector.cv2, "VideoCapture", lambda *a, **k: FakeCap())
    monkeypatch.setenv("AI_LIVE_BUFFER_S", "0.3")     # a short buffer so the picture starts within the test
    main = VehicleDetectorYOLO11x(model_path="yolo26x.pt", load_models=False)
    main.model = PicModel()
    live = LiveStreams(main, max_streams=3)
    main.live_streams = live
    yield live, main
    main.stop()
    for s in live.streams:
        s.stop()


def test_two_cameras_run_at_once_on_one_model_and_each_shows_its_own(streams):
    live, main = streams
    a = live.open(cam("a"))
    b = live.open(cam("b"))
    assert a is not None and b is not None and a is not b
    assert a.engine is main and b.engine is main
    assert a.model is None and b.model is None      # they use the engine's model, not their own
    assert wait_for(lambda: a.get_stats()["camid"] == "a" and a.get_stats()["active"])
    assert wait_for(lambda: b.get_stats()["camid"] == "b" and b.get_stats()["active"])


def test_same_camera_twice_gives_one_stream(streams):
    live, _ = streams
    a1 = live.open(cam("a"))
    a2 = live.open(cam("a"))
    assert a2 is a1
    assert live.get("a") is a1


def test_a_camera_without_stream_url_opens_nothing(streams):
    live, _ = streams
    assert live.open({"camid": "nourl"}) is None
    assert live.get("nourl") is None


def test_an_unwatched_extra_stream_stops_by_itself_and_the_main_does_not(streams, monkeypatch):
    live, main = streams
    monkeypatch.setattr(live_streams, "IDLE_S", 0.2)
    monkeypatch.setattr(VehicleDetectorYOLO11x, "LIVE_IDLE_S", 0.2)
    a = live.open(cam("a"))
    main.start_stream("https://cams.example/m.m3u8", cam("m"))
    assert wait_for(lambda: not a.is_running)
    time.sleep(0.6)
    assert main.is_running


def test_a_stopped_camera_can_be_opened_again(streams):
    live, _ = streams
    a = live.open(cam("a"))
    a.stop()
    again = live.open(cam("a"))
    assert again is not None and again is not a
    assert again.is_running
    assert live.get("a") is again


def test_get_returns_the_main_detector_for_its_own_camera(streams):
    live, main = streams
    assert live.get("m") is None
    main.start_stream("https://cams.example/m.m3u8", cam("m"))
    assert live.get("m") is main
    assert live.get("other") is None


def test_open_returns_the_main_detector_when_it_already_streams_the_camera(streams):
    live, main = streams
    main.start_stream("https://cams.example/m.m3u8", cam("m"))
    assert live.open(cam("m")) is main


def test_an_extra_stream_keeps_at_most_two_frames_in_flight_on_a_remote_engine(streams, monkeypatch):
    live, main = streams
    main.model = PicModel(remote=True, delay=lambda k: 0.2)
    lock = threading.Lock()
    now, peak = {}, {}
    original = VehicleDetectorYOLO11x._detect_one

    def tracked(self, frame, stop_event):
        with lock:
            now[self] = now.get(self, 0) + 1
            peak[self] = max(peak.get(self, 0), now[self])
        try:
            return original(self, frame, stop_event)
        finally:
            with lock:
                now[self] -= 1

    monkeypatch.setattr(VehicleDetectorYOLO11x, "_detect_one", tracked)
    opened = [live.open(cam(c)) for c in ("a", "b", "c")]
    assert wait_for(lambda: all(peak.get(s, 0) >= 2 for s in opened))
    assert max(peak[s] for s in opened) == 2


def test_an_unwatched_stream_stops_though_detection_is_slower_than_the_camera(streams, monkeypatch):
    live, main = streams
    monkeypatch.setattr(live_streams, "IDLE_S", 0.3)
    main.model = PicModel(remote=True, delay=lambda k: 0.5)      # frames are always in flight
    a = live.open(cam("a"))
    assert wait_for(lambda: not a.is_running, timeout=4)


def test_a_worker_does_not_stop_a_stream_a_viewer_just_joined(streams):
    live, _ = streams
    a = live.open(cam("a"))
    a.mark_viewer()
    a.stop(a.stop_event)
    assert a.is_running


def test_a_full_gpu_opens_no_new_camera_until_one_ends(streams):
    live, _ = streams
    first = live.open(cam("a"))
    assert live.open(cam("b")) and live.open(cam("c"))
    assert live.full() and live.open(cam("d")) is None
    assert live.open(cam("a")) is first          # joining a running camera always works
    first.stop()
    assert not live.full() and live.open(cam("d")) is not None


def test_the_main_detector_taking_a_camera_ends_its_extra_stream(streams):
    live, main = streams
    a = live.open(cam("a"))
    main.start_stream("https://cams.example/a.m3u8", cam("a"))
    assert not a.is_running and live.get("a") is main


def test_a_camera_that_failed_once_is_not_given_to_opencv_until_it_answers(streams, monkeypatch):
    live, _ = streams
    opened, answers = [], []

    class Dead(FakeCap):
        def isOpened(self):
            return False

    monkeypatch.setattr(yolo_detector.cv2, "VideoCapture", lambda *a, **k: opened.append(1) or Dead())
    monkeypatch.setattr(yolo_detector, "stream_answers", lambda url: answers.append(url) and False)
    real_wait = threading.Event.wait
    monkeypatch.setattr(threading.Event, "wait", lambda self, t=None: real_wait(self, min(t or 0.05, 0.05)))
    a = live.open(cam("a"))
    assert wait_for(lambda: len(answers) >= 3)
    a.stop()
    assert len(opened) == 1
