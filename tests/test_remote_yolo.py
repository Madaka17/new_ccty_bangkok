"""RemoteYolo: the YOLO stand-in the Pi uses to run models on the PC's AI worker."""
import json
import os

import numpy as np
import pytest

from backend.core.instance import BASE_DIR
from backend.vision import remote_yolo
from backend.vision.remote_yolo import RemoteYolo, load_yolo, weights_available, worker_url
from backend.vision.yolo_switch import YoloOff


class Reply:
    def __init__(self, status=200, body=None):
        self.status_code = status
        self._body = body

    def json(self):
        if isinstance(self._body, Exception):
            raise self._body
        return self._body


class FakePost:
    def __init__(self, reply=None, error=None):
        self.calls = []
        self.reply = reply
        self.error = error

    def __call__(self, url, data=None, files=None, headers=None, timeout=None):
        self.calls.append({"url": url, "data": data, "files": files, "headers": headers, "timeout": timeout})
        if self.error:
            raise self.error
        return self.reply


NAMES = {"0": "person", "2": "car"}


def boxes_reply(n=1):
    return Reply(200, {"names": NAMES, "results": [{"boxes": [[1, 2, 30, 40, 0.9, 2]], "probs": None}] * n})


def img(h=80, w=100):
    return np.zeros((h, w, 3), dtype=np.uint8)


def make(post, clock=lambda: 0.0):
    return RemoteYolo("yolo26x.pt", "http://pc:8100", "secret", post=post, clock=clock)


def test_call_rebuilds_boxes():
    r = make(FakePost(boxes_reply()))(img())
    assert r[0].boxes.xyxy.tolist() == [[1, 2, 30, 40]]
    assert r[0].boxes.cls.tolist() == [2.0]
    assert r[0].names[2] == "car"
    assert r[0].orig_shape == (80, 100)


def test_call_rebuilds_probs():
    post = FakePost(Reply(200, {"names": {"0": "no", "1": "yes"}, "results": [{"boxes": None, "probs": [0.1, 0.9]}]}))
    r = make(post)(img(), imgsz=160)
    assert int(r[0].probs.top1) == 1


def test_empty_boxes_give_empty_result():
    post = FakePost(Reply(200, {"names": NAMES, "results": [{"boxes": [], "probs": None}]}))
    r = make(post)(img())
    assert len(r[0].boxes) == 0


def test_list_source_sends_one_request():
    post = FakePost(boxes_reply(4))
    r = make(post)([img(), img(), img(), img()])
    assert len(post.calls) == 1
    assert sorted(post.calls[0]["files"]) == ["image0", "image1", "image2", "image3"]
    assert len(r) == 4


def test_kwargs_pass_through_without_verbose():
    post = FakePost(boxes_reply())
    make(post)(img(), conf=0.2, imgsz=640, verbose=False)
    meta = json.loads(post.calls[0]["data"]["meta"])
    assert meta == {"model": "yolo26x.pt", "kwargs": {"conf": 0.2, "imgsz": 640}}
    assert post.calls[0]["url"] == "http://pc:8100/predict"


def test_token_sent_in_header():
    post = FakePost(boxes_reply())
    make(post)(img())
    assert post.calls[0]["headers"]["X-AI-Token"] == "secret"
    assert post.calls[0]["timeout"] == (1, 10)


def test_names_fetched_once_and_cached():
    post = FakePost(boxes_reply())
    m = make(post)
    assert m.names == {0: "person", 2: "car"}
    assert m.names == {0: "person", 2: "car"}
    assert len(post.calls) == 1
    assert post.calls[0]["files"] == {}


def test_connection_error_raises_yolo_off():
    with pytest.raises(YoloOff):
        make(FakePost(error=ConnectionError("refused")))(img())


def test_http_500_raises_yolo_off():
    with pytest.raises(YoloOff):
        make(FakePost(Reply(500, {"error": "x"})))(img())


def test_bad_json_raises_yolo_off():
    with pytest.raises(YoloOff):
        make(FakePost(Reply(200, ValueError("not json"))))(img())


def test_breaker_skips_post_for_30_s():
    now = {"t": 0.0}
    post = FakePost(error=ConnectionError("down"))
    m = make(post, clock=lambda: now["t"])
    with pytest.raises(YoloOff):
        m(img())
    now["t"] = 10.0
    with pytest.raises(YoloOff):
        m(img())
    assert len(post.calls) == 1
    now["t"] = 31.0
    post.error, post.reply = None, boxes_reply()
    assert len(m(img())) == 1
    assert len(post.calls) == 2


def test_worker_url_reads_env():
    assert worker_url({}) is None
    assert worker_url({"AI_WORKER_URL": "  "}) is None
    assert worker_url({"AI_WORKER_URL": " http://pc:8100/ "}) == "http://pc:8100"


def test_load_yolo_remote_when_url_set(monkeypatch):
    monkeypatch.setenv("AI_WORKER_URL", "http://pc:8100")
    monkeypatch.setenv("AI_WORKER_TOKEN", "t")
    m = load_yolo(os.path.join(BASE_DIR, "models", "helmet_det_blur.pt"))
    assert isinstance(m, RemoteYolo)
    assert m.remote is True
    assert m.rel_path == "models/helmet_det_blur.pt"


def test_load_yolo_refuses_local_when_not_allowed(monkeypatch):
    monkeypatch.delenv("AI_WORKER_URL", raising=False)
    monkeypatch.setenv("YOLO_ALLOWED", "0")
    with pytest.raises(YoloOff):
        load_yolo(os.path.join(BASE_DIR, "yolo26x.pt"))


def test_weights_available_remote_true_for_missing_file(monkeypatch):
    missing = os.path.join(BASE_DIR, "no_such_weights.pt")
    monkeypatch.delenv("AI_WORKER_URL", raising=False)
    assert weights_available(missing) is False
    monkeypatch.setenv("AI_WORKER_URL", "http://pc:8100")
    remote_yolo._weights_cache.clear()
    assert weights_available(missing, get=FakeGet(error=ConnectionError())) is True



def test_images_sent_lossless():
    # Small BMA frames change YOLO results even after a q100 JPEG round trip: the worker must get the exact pixels.
    import cv2
    rng = np.random.default_rng(1)
    frame = rng.integers(0, 256, size=(288, 352, 3), dtype=np.uint8)
    post = FakePost(boxes_reply())
    make(post)(frame)
    _, data, _ = post.calls[0]["files"]["image0"]
    back = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_COLOR)
    assert np.array_equal(back, frame)


class FakeGet:
    def __init__(self, reply=None, error=None):
        self.calls, self.reply, self.error = 0, reply, error

    def __call__(self, url, timeout=None):
        self.calls += 1
        if self.error:
            raise self.error
        return self.reply


def test_weights_available_asks_the_worker(monkeypatch):
    # The PC has no helmet_cls.pt: the Pi must not retry loading it every minute.
    monkeypatch.setenv("AI_WORKER_URL", "http://pc:8100")
    remote_yolo._weights_cache.clear()
    get = FakeGet(Reply(200, {"ok": True, "loaded": [], "weights": ["yolo26x.pt"]}))
    assert weights_available(os.path.join(BASE_DIR, "yolo26x.pt"), get=get) is True
    assert weights_available(os.path.join(BASE_DIR, "helmet_cls.pt"), get=get) is False
    assert get.calls == 1          # cached


def test_weights_available_true_when_worker_unreachable(monkeypatch):
    monkeypatch.setenv("AI_WORKER_URL", "http://pc:8100")
    remote_yolo._weights_cache.clear()
    assert weights_available(os.path.join(BASE_DIR, "helmet_cls.pt"), get=FakeGet(error=ConnectionError())) is True


def test_weights_available_alternate(monkeypatch):
    # The worker moved its files to weights/; the Pi still asks for the root spelling (or the reverse).
    monkeypatch.setenv("AI_WORKER_URL", "http://pc:8100")
    remote_yolo._weights_cache.clear()
    get = FakeGet(Reply(200, {"ok": True, "loaded": [], "weights": ["weights/a.pt", "b.pt"]}))
    assert weights_available(os.path.join(BASE_DIR, "a.pt"), get=get) is True
    assert weights_available(os.path.join(BASE_DIR, "weights", "b.pt"), get=get) is True


def test_load_yolo_sends_the_spelling_the_worker_lists(monkeypatch):
    # New Pi (resolves to weights/x.pt, file absent locally) talking to a worker that still has x.pt in its root.
    monkeypatch.setenv("AI_WORKER_URL", "http://pc:8100")
    remote_yolo._weights_cache.clear()
    get = FakeGet(Reply(200, {"ok": True, "loaded": [], "weights": ["yolo26x.pt"]}))
    model = load_yolo(os.path.join(BASE_DIR, "weights", "yolo26x.pt"), get=get)
    assert model.rel_path == "yolo26x.pt"
    remote_yolo._weights_cache.clear()
    get = FakeGet(Reply(200, {"ok": True, "loaded": [], "weights": ["weights/yolo26x.pt"]}))
    assert load_yolo(os.path.join(BASE_DIR, "weights", "yolo26x.pt"), get=get).rel_path == "weights/yolo26x.pt"


def test_live_side_sends_a_jpeg_at_live_size_and_scales_boxes_back():
    import cv2
    reply = Reply(200, {"names": NAMES, "results": [{"boxes": [[100, 50, 300, 200, 0.9, 2]], "probs": None}]})
    post = FakePost(reply)
    r = RemoteYolo("weights/yolo26m.pt", "http://pc:8100", "secret", post=post, live_side=640)(img(720, 1280))
    name, data, mime = post.calls[0]["files"]["image0"]
    sent = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_COLOR)
    assert (name, mime, sent.shape) == ("0.jpg", "image/jpeg", (360, 640, 3))
    assert r[0].boxes.xyxy.tolist() == [[200, 100, 600, 400]]
    assert r[0].orig_shape == (720, 1280)


def test_live_side_does_not_enlarge_a_small_image():
    import cv2
    post = FakePost(boxes_reply())
    RemoteYolo("yolo26m.pt", "http://pc:8100", "secret", post=post, live_side=640)(img(240, 320))
    _, data, _ = post.calls[0]["files"]["image0"]
    assert cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_COLOR).shape == (240, 320, 3)


def test_default_still_sends_png():
    post = FakePost(boxes_reply())
    make(post)(img())
    assert post.calls[0]["files"]["image0"][0] == "0.png"


def test_live_yolo_unset_is_none():
    assert remote_yolo.live_yolo({}) is None
    assert remote_yolo.live_yolo({"AI_LIVE_WORKER_URL": "  "}) is None


def test_live_yolo_reads_its_own_url_model_and_token():
    live = remote_yolo.live_yolo({"AI_LIVE_WORKER_URL": "http://mac:8100/", "AI_LIVE_WORKER_TOKEN": "tok"})
    assert (live.rel_path, live.url, live.token, live.live_side) == ("weights/yolo26m.pt", "http://mac:8100", "tok", 640)
    other = remote_yolo.live_yolo({"AI_LIVE_WORKER_URL": "http://mac:8100", "AI_LIVE_MODEL": "yolo26s.pt"})
    assert other.rel_path == "weights/yolo26s.pt" and other.token == ""
