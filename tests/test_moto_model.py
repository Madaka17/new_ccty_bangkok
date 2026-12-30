"""The second YOLO (moto model): merged into one Results with the main model, optional, loaded and unloaded with the
main one, remote calls in flight together. Fake models stand in for the weights; the boxes are hand-made."""
import threading
import time
from types import SimpleNamespace

import numpy as np
import pytest
import torch
from ultralytics.engine.results import Results

from backend.vision import yolo_detector
from backend.vision.yolo_switch import YoloOff

MAIN_NAMES = {0: "person", 1: "bicycle", 2: "car", 3: "motorcycle", 5: "bus", 7: "truck"}
MOTO_NAMES = {0: "Hatchback", 7: "Two-wheeler", 11: "bicycle"}
FRAME = np.zeros((720, 1280, 3), dtype=np.uint8)


class FakeModel:
    """Returns the same rows for every image. rows: [x1, y1, x2, y2, conf, cls]."""

    def __init__(self, names, rows=(), error=None, gate=None, remote=False):
        self.names = names
        self.rows = list(rows)
        self.error = error
        self.gate = gate
        self.remote = remote
        self.calls = []

    def __call__(self, source, **kw):
        self.calls.append(kw)
        if self.gate is not None:
            self.gate.wait(2)
        if self.error is not None:
            raise self.error
        images = source if isinstance(source, list) else [source]
        out = []
        for img in images:
            h, w = img.shape[:2]
            boxes = torch.tensor(self.rows, dtype=torch.float32).reshape(-1, 6)
            out.append(Results(np.zeros((h, w, 3), np.uint8), path="", names=self.names, boxes=boxes))
        return out


MAIN_ROWS = [
    [10, 10, 50, 50, 0.9, 2],        # car
    [100, 100, 140, 160, 0.8, 0],    # person
    [200, 200, 260, 260, 0.9, 3],    # main model's motorcycle: replaced by the moto model's
]
MOTO_ROWS = [
    [200, 200, 260, 260, 0.6, 7],    # Two-wheeler -> COCO 3
    [300, 300, 320, 340, 0.5, 11],   # bicycle -> COCO 1
]


@pytest.fixture
def models(monkeypatch, tmp_path):
    """Local YOLO factory: the moto weights file exists, the main model is any name."""
    monkeypatch.delenv("AI_WORKER_URL", raising=False)
    monkeypatch.setattr(yolo_detector.torch.cuda, "is_available", lambda: False)
    moto_file = tmp_path / "moto.pt"
    moto_file.write_bytes(b"x")
    made = []

    def factory(path):
        made.append(path)
        if path == str(moto_file):
            return FakeModel(MOTO_NAMES, MOTO_ROWS)
        return FakeModel(MAIN_NAMES, MAIN_ROWS)

    monkeypatch.setattr(yolo_detector, "YOLO", factory)
    return str(moto_file), made


def test_infer_merges_main_and_moto_with_class_mapping(models):
    moto_file, _ = models
    d = yolo_detector.VehicleDetectorYOLO11x(model_path="yolo26x.pt", moto_model_path=moto_file)
    r = d.infer(FRAME, tiled=False)
    assert r.names == MAIN_NAMES
    assert sorted(r.boxes.cls.tolist()) == [0, 1, 2, 3]


def test_moto_model_asks_only_for_its_two_classes(models):
    moto_file, _ = models
    d = yolo_detector.VehicleDetectorYOLO11x(model_path="yolo26x.pt", moto_model_path=moto_file)
    d.infer(FRAME, tiled=False)
    assert d.moto_model.calls[-1]["classes"] == [7, 11]     # the last call; the first is the warm-up
    assert d.model.calls[-1]["classes"] == yolo_detector.TARGET_CLASSES


def test_missing_moto_weights_keep_the_old_behaviour(models, tmp_path):
    d = yolo_detector.VehicleDetectorYOLO11x(model_path="yolo26x.pt", moto_model_path=str(tmp_path / "gone.pt"))
    assert d.moto_model is None
    r = d.infer(FRAME, tiled=False)
    assert sorted(r.boxes.cls.tolist()) == [0, 2, 3]    # the main model's own motorcycle stays


def test_moto_model_off_when_no_path(models):
    d = yolo_detector.VehicleDetectorYOLO11x(model_path="yolo26x.pt", moto_model_path=None)
    assert d.moto_model is None


def test_unload_and_load_drop_and_restore_both_models(models):
    moto_file, made = models
    d = yolo_detector.VehicleDetectorYOLO11x(model_path="yolo26x.pt", moto_model_path=moto_file)
    assert d.moto_model is not None and made == ["yolo26x.pt", moto_file]
    d.unload_models()
    assert d.model is None and d.moto_model is None and not d.models_loaded()
    d.load_models()
    assert d.models_loaded() and d.moto_model is not None
    assert made == ["yolo26x.pt", moto_file, "yolo26x.pt", moto_file]


def test_moto_failure_falls_back_to_the_main_model(models):
    moto_file, _ = models
    d = yolo_detector.VehicleDetectorYOLO11x(model_path="yolo26x.pt", moto_model_path=moto_file)
    d.moto_model.error = YoloOff("AI worker offline")
    r = d.infer(FRAME, tiled=False)
    assert sorted(r.boxes.cls.tolist()) == [0, 2, 3]    # the main model's own motorcycle stays, all its classes
    assert getattr(r, "moto_model_on", False) is False


def test_moto_runtime_error_also_falls_back(models):
    moto_file, _ = models
    d = yolo_detector.VehicleDetectorYOLO11x(model_path="yolo26x.pt", moto_model_path=moto_file)
    d.moto_model.error = RuntimeError("cuda out of memory")
    r = d.infer(FRAME, tiled=False)
    assert sorted(r.boxes.cls.tolist()) == [0, 2, 3]


def test_main_model_yolo_off_still_propagates(models):
    moto_file, _ = models
    d = yolo_detector.VehicleDetectorYOLO11x(model_path="yolo26x.pt", moto_model_path=moto_file)
    d.model.error = YoloOff("AI worker offline")
    with pytest.raises(YoloOff):
        d.infer(FRAME, tiled=False)


def test_answer_from_the_moto_model_is_marked_on_the_result(models):
    moto_file, _ = models
    d = yolo_detector.VehicleDetectorYOLO11x(model_path="yolo26x.pt", moto_model_path=moto_file)
    assert d.infer(FRAME, tiled=False).moto_model_on is True


def test_a_lone_person_stays_a_person_when_the_moto_model_is_down(models):
    moto_file, _ = models
    frame = np.zeros((720, 1280, 3), dtype=np.uint8)
    d = yolo_detector.VehicleDetectorYOLO11x(model_path="yolo26x.pt", moto_model_path=moto_file)
    d.model.rows = [[600, 300, 660, 430, 0.8, 0]]
    d.moto_model.error = YoloOff("AI worker offline")
    # the old single-model rules: a rider-shaped person on the road is a motorcycle
    assert [c for c, *_ in d.detect_boxes(frame, tiled=False)] == [3]


def test_remote_models_run_in_flight_together(monkeypatch, models):
    moto_file, _ = models
    d = yolo_detector.VehicleDetectorYOLO11x(model_path="yolo26x.pt", moto_model_path=moto_file)
    # Make both models remote and make every call wait for the other frame: this only finishes if the
    # two frames are inside the models at the same time (the lock is released for remote models).
    gate = threading.Barrier(4, timeout=3)
    d.model = FakeModel(MAIN_NAMES, MAIN_ROWS, gate=gate, remote=True)
    d.moto_model = FakeModel(MOTO_NAMES, MOTO_ROWS, gate=gate, remote=True)
    errors = []

    def frame():
        try:
            d.infer(FRAME, tiled=False)
        except Exception as e:  # noqa: BLE001 - reported by the assert below
            errors.append(e)

    threads = [threading.Thread(target=frame) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(5)
    assert errors == []


def test_crowd_box_of_small_vehicles_is_dropped():
    big = np.array([[0, 0, 100, 100, 0.6, 3]], dtype=np.float32)          # area 10000
    small = [[10, 10, 30, 30, 0.5, 3], [60, 60, 80, 80, 0.5, 3]]          # area 400 each, centres inside
    assert yolo_detector.VehicleDetectorYOLO11x._crowd_mask(big, np.array(small, np.float32)).tolist() == [True]


def test_one_small_vehicle_is_not_a_crowd():
    big = np.array([[0, 0, 100, 100, 0.6, 3]], dtype=np.float32)
    small = np.array([[10, 10, 30, 30, 0.5, 3]], np.float32)
    assert yolo_detector.VehicleDetectorYOLO11x._crowd_mask(big, small).tolist() == [False]


def test_two_vehicles_too_big_to_be_riders_are_not_a_crowd():
    big = np.array([[0, 0, 100, 100, 0.6, 3]], dtype=np.float32)
    large = np.array([[10, 10, 60, 60, 0.5, 3], [40, 40, 90, 90, 0.5, 3]], np.float32)   # 2500 each: not < 1/4
    assert yolo_detector.VehicleDetectorYOLO11x._crowd_mask(big, large).tolist() == [False]


def test_crowd_box_from_the_moto_model_is_dropped_in_infer(models):
    crowd = [[0, 0, 200, 200, 0.7, 7]]
    lots = [[20, 20, 40, 40, 0.5, 7], [120, 120, 140, 140, 0.5, 7]]
    moto_file, _ = models
    d = yolo_detector.VehicleDetectorYOLO11x(model_path="yolo26x.pt", moto_model_path=moto_file)
    d.moto_model.rows = crowd + lots
    r = d.infer(FRAME, tiled=False)
    boxes = [[int(v) for v in b] for b in r.boxes.xyxy.tolist()]
    assert [0, 0, 200, 200] not in boxes
    assert sorted(r.boxes.cls.tolist()) == [0, 2, 3, 3]   # person, car, and the two small moto boxes


def test_detect_boxes_with_moto_model_skips_the_person_merge(models):
    person = [[600, 300, 660, 430, 0.8, 0]]          # a lone person on the road, rider-shaped
    frame = np.zeros((720, 1280, 3), dtype=np.uint8)
    d_off = yolo_detector.VehicleDetectorYOLO11x(model_path="yolo26x.pt")
    d_off.model.rows = person
    assert [c for c, *_ in d_off.detect_boxes(frame, tiled=False)] == [3]   # old behaviour: a rider on a bike

    moto_file, _ = models
    d_on = yolo_detector.VehicleDetectorYOLO11x(model_path="yolo26x.pt", moto_model_path=moto_file)
    d_on.model.rows = person
    d_on.moto_model.rows = []
    assert d_on.detect_boxes(frame, tiled=False) == []   # the moto model's boxes carry the rider


def lone_person_row():
    return np.array([[100, 100, 140, 180, 5, 0.8, 0, 0]], dtype=np.float64)   # x1,y1,x2,y2,track,conf,cls,idx


def test_lone_person_is_no_motorcycle_with_the_moto_model():
    from backend.vision.vehicle_tracker import VehicleTracker
    counts = {'cars': 0, 'motorcycles': 0, 'trucks': 0}
    new = {'cars': 0, 'motorcycles': 0, 'trucks': 0}
    dets, persons = [], []
    VehicleTracker()._count_lone_riders(lone_person_row(), set(), 0.0, counts, new, dets, [], persons, moto_on=True)
    assert counts['motorcycles'] == 0 and dets == []
    assert len(persons) == 1          # still in tracker.persons for the incidents


def test_lone_person_is_a_motorcycle_without_the_moto_model():
    from backend.vision.vehicle_tracker import VehicleTracker
    counts = {'cars': 0, 'motorcycles': 0, 'trucks': 0}
    new = {'cars': 0, 'motorcycles': 0, 'trucks': 0}
    dets, persons = [], []
    VehicleTracker()._count_lone_riders(lone_person_row(), set(), 0.0, counts, new, dets, [], persons)
    assert counts['motorcycles'] == 1 and dets[0][0] == 3


def test_raw_boxes_skip_the_lone_person_when_the_moto_model_answered():
    from backend.vision.vehicle_tracker import VehicleTracker
    from ultralytics.engine.results import Results
    rows = torch.tensor([[100.0, 100.0, 140.0, 180.0, 0.8, 0.0]])
    on = Results(np.zeros((720, 1280, 3), np.uint8), path="", names=MAIN_NAMES, boxes=rows)
    on.moto_model_on = True
    off = Results(np.zeros((720, 1280, 3), np.uint8), path="", names=MAIN_NAMES, boxes=rows.clone())
    assert [b[5] for b in VehicleTracker()._raw_boxes_with_riders(on)] == []
    assert [b[5] for b in VehicleTracker()._raw_boxes_with_riders(off)] == [3]


def _rows(rows):
    return torch.tensor(rows, dtype=torch.float32).reshape(-1, 6)


def test_moto_box_on_a_car_with_similar_confidence_is_dropped_and_the_car_stays():
    car = _rows([[0, 0, 100, 100, 0.7, 2]])
    moto = _rows([[0, 0, 100, 100, 0.6, 3]])          # not 0.2 surer than the car
    main, kept = yolo_detector.VehicleDetectorYOLO11x._drop_doubles(car, moto)
    assert main.tolist() == car.tolist()
    assert kept.shape[0] == 0


def test_moto_box_much_surer_than_the_car_stays_and_the_car_goes():
    car = _rows([[0, 0, 100, 100, 0.4, 2]])
    moto = _rows([[0, 0, 100, 100, 0.8, 3]])
    main, kept = yolo_detector.VehicleDetectorYOLO11x._drop_doubles(car, moto)
    assert main.shape[0] == 0
    assert kept.tolist() == moto.tolist()


def test_person_overlapping_a_moto_box_is_never_dropped():
    person = _rows([[0, 0, 100, 100, 0.9, 0]])
    moto = _rows([[0, 0, 100, 100, 0.5, 3]])
    main, kept = yolo_detector.VehicleDetectorYOLO11x._drop_doubles(person, moto)
    assert main.tolist() == person.tolist()
    assert kept.tolist() == moto.tolist()


def test_moto_with_small_overlap_on_a_car_keeps_both():
    car = _rows([[0, 0, 100, 100, 0.9, 2]])
    moto = _rows([[80, 80, 180, 180, 0.3, 3]])       # IoU about 0.02
    main, kept = yolo_detector.VehicleDetectorYOLO11x._drop_doubles(car, moto)
    assert main.tolist() == car.tolist()
    assert kept.tolist() == moto.tolist()


def test_drop_doubles_empty_inputs():
    empty = _rows([])
    car = _rows([[0, 0, 100, 100, 0.7, 2]])
    moto = _rows([[0, 0, 100, 100, 0.6, 3]])
    drop = yolo_detector.VehicleDetectorYOLO11x._drop_doubles
    assert drop(empty, moto)[1].tolist() == moto.tolist()
    assert drop(car, empty)[0].tolist() == car.tolist()
    assert drop(empty, empty)[0].shape[0] == 0 and drop(empty, empty)[1].shape[0] == 0


class InferenceFakeModel(FakeModel):
    """Boxes built inside inference mode, as ultralytics does on a CPU: in-place edits then raise."""

    def __call__(self, source, **kw):
        self.calls.append(kw)
        images = source if isinstance(source, list) else [source]
        out = []
        for img in images:
            h, w = img.shape[:2]
            with torch.inference_mode():
                boxes = torch.tensor(self.rows, dtype=torch.float32).reshape(-1, 6)
            out.append(Results(np.zeros((h, w, 3), np.uint8), path="", names=self.names, boxes=boxes))
        return out


@pytest.fixture
def inference_models(monkeypatch, tmp_path):
    monkeypatch.delenv("AI_WORKER_URL", raising=False)
    monkeypatch.setattr(yolo_detector.torch.cuda, "is_available", lambda: False)
    moto_file = tmp_path / "moto.pt"
    moto_file.write_bytes(b"x")

    def factory(path):
        if path == str(moto_file):
            return InferenceFakeModel(MOTO_NAMES, MOTO_ROWS)
        return InferenceFakeModel(MAIN_NAMES, MAIN_ROWS)

    monkeypatch.setattr(yolo_detector, "YOLO", factory)
    return str(moto_file)


def test_not_tiled_infer_with_inference_mode_boxes_returns_boxes(inference_models):
    d = yolo_detector.VehicleDetectorYOLO11x(model_path="yolo26x.pt", moto_model_path=inference_models)
    r = d.infer(FRAME, tiled=False)
    assert sorted(r.boxes.cls.tolist()) == [0, 1, 2, 3]


def test_tiled_infer_with_inference_mode_boxes_returns_boxes(inference_models):
    d = yolo_detector.VehicleDetectorYOLO11x(model_path="yolo26x.pt", moto_model_path=inference_models)
    r = d.infer(FRAME, tiled=True)
    assert len(r.boxes) > 0
    assert set(r.boxes.cls.tolist()) <= {0, 1, 2, 3}


def test_empty_moto_rows_with_inference_mode_do_not_raise(inference_models, monkeypatch):
    d = yolo_detector.VehicleDetectorYOLO11x(model_path="yolo26x.pt", moto_model_path=inference_models)
    d.moto_model.rows = []
    r = d.infer(FRAME, tiled=False)
    assert sorted(r.boxes.cls.tolist()) == [0, 2]      # the moto model answered: no motorcycles, not the main one's


def test_the_live_frame_does_not_wait_behind_every_background_caller(models):
    d = yolo_detector.VehicleDetectorYOLO11x(model_path="main.pt")
    order, first_in, release = [], threading.Event(), threading.Event()

    def infer_models(frame, *_):
        order.append(frame[0, 0, 0])
        first_in.set()
        release.wait(5)
        return SimpleNamespace()

    d._infer_models = infer_models

    def call(n, live=False):
        t = threading.Thread(target=d.infer, args=(np.full((4, 4, 3), n, np.uint8),), kwargs={"live": live})
        t.start()
        return t

    threads = [call(1)]
    assert first_in.wait(5)
    threads += [call(n) for n in (2, 3, 4, 5)]
    time.sleep(0.1)                     # the background callers are queued before the live one arrives
    threads.append(call(9, live=True))
    time.sleep(0.1)
    release.set()
    for t in threads:
        t.join(5)
    assert order.index(9) <= 2 and len(order) == 6


@pytest.fixture
def live(models, monkeypatch):
    """The AI live worker's model: remote, its own rows, so the answer shows which model ran."""
    live_model = FakeModel({0: "person"}, [[10, 10, 20, 20, 0.9, 0]], remote=True)
    live_model.rel_path = "weights/yolo26m.pt"
    monkeypatch.setattr(yolo_detector, "live_yolo", lambda: live_model)
    return live_model


def test_no_live_worker_means_no_live_model(models):
    assert yolo_detector.VehicleDetectorYOLO11x(model_path="yolo26x.pt").live_model is None


def test_live_frames_are_answered_by_the_live_model_alone(models, live):
    d = yolo_detector.VehicleDetectorYOLO11x(model_path="yolo26x.pt")
    r = d.infer(FRAME, tiled=False, live=True)
    assert r.boxes.cls.tolist() == [0.0] and r.model_name == "YOLO26m"
    assert len(live.calls) == 1 and [c for c in d.model.calls if "classes" in c] == []


def test_frames_without_live_use_the_main_model(models, live):
    d = yolo_detector.VehicleDetectorYOLO11x(model_path="yolo26x.pt")
    r = d.infer(FRAME, tiled=False)
    assert sorted(r.boxes.cls.tolist()) == [0, 2, 3] and r.model_name == "YOLO26x"
    assert live.calls == [] and len([c for c in d.model.calls if "classes" in c]) == 1


def test_live_yolo_off_falls_back_to_the_main_model(models, live):
    live.error = YoloOff("AI worker offline")
    d = yolo_detector.VehicleDetectorYOLO11x(model_path="yolo26x.pt")
    r = d.infer(FRAME, tiled=False, live=True)
    assert sorted(r.boxes.cls.tolist()) == [0, 2, 3] and r.model_name == "YOLO26x"
    assert len(live.calls) == 1


def test_a_failing_live_worker_is_logged_once_with_its_reason(models, live, monkeypatch):
    said = []
    monkeypatch.setattr(yolo_detector.log, "warning", said.append)
    d = yolo_detector.VehicleDetectorYOLO11x(model_path="yolo26x.pt")
    live.error = YoloOff("AI worker offline")
    live.error.__cause__ = RuntimeError("HTTP 403")
    d.infer(FRAME, tiled=False, live=True)
    d.infer(FRAME, tiled=False, live=True)
    assert len(said) == 1 and "HTTP 403" in said[0]


def test_no_main_model_is_still_yolo_off_and_the_live_model_is_not_asked(models, live):
    d = yolo_detector.VehicleDetectorYOLO11x(model_path="yolo26x.pt")
    d.model = None
    with pytest.raises(YoloOff):
        d.infer(FRAME, tiled=False, live=True)
    assert live.calls == []


def test_unload_clears_the_live_model(models, live):
    d = yolo_detector.VehicleDetectorYOLO11x(model_path="yolo26x.pt")
    assert d.live_model is live
    d.unload_models()
    assert d.live_model is None


def test_moto_status_off_when_no_path(models):
    d = yolo_detector.VehicleDetectorYOLO11x(model_path="yolo26x.pt", moto_model_path=None)
    assert d.moto_status() == {"file": None, "state": "off"}


def test_moto_status_on_when_loaded(models):
    moto_file, _ = models
    d = yolo_detector.VehicleDetectorYOLO11x(model_path="yolo26x.pt", moto_model_path=moto_file)
    assert d.moto_status() == {"file": "moto.pt", "state": "on"}


def test_moto_status_missing_when_weights_are_not_there(models, tmp_path):
    d = yolo_detector.VehicleDetectorYOLO11x(model_path="yolo26x.pt", moto_model_path=str(tmp_path / "uvh26_yolo11x.pt"))
    assert d.moto_status() == {"file": "uvh26_yolo11x.pt", "state": "missing"}


def test_moto_status_not_loaded_when_weights_are_there_but_not_loaded(models):
    moto_file, _ = models
    d = yolo_detector.VehicleDetectorYOLO11x(model_path="yolo26x.pt", load_models=False, moto_model_path=moto_file)
    assert d.moto_status() == {"file": "moto.pt", "state": "not_loaded"}
