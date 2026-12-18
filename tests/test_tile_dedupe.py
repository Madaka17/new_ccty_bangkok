"""Tiled inference: a vehicle cut by a tile edge is counted once (the full-frame pass sees it whole), and the NMS
groups (cars/buses/trucks, motorcycles, people) and the nested-box rule drop the duplicates."""
import numpy as np
import torch
from ultralytics.engine.results import Results

from backend.vision import yolo_detector

NAMES = {0: "person", 1: "bicycle", 2: "car", 3: "motorcycle", 5: "bus", 7: "truck"}
H, W = 800, 1000


class WindowModel:
    """Sees only what falls inside each image's window, clipped there, as a real detector would.
    objects: [x1, y1, x2, y2, conf, cls] in frame pixels. windows: one (y0, y1, x0, x1) per image, in call order."""

    remote = False

    def __init__(self, objects, windows):
        self.objects = objects
        self.windows = windows
        self.names = NAMES

    def __call__(self, source, **kw):
        out = []
        for img, (y0, y1, x0, x1) in zip(source, self.windows):
            rows = []
            for ox1, oy1, ox2, oy2, conf, cls in self.objects:
                ix1, iy1 = max(ox1, x0), max(oy1, y0)
                ix2, iy2 = min(ox2, x1), min(oy2, y1)
                if ix2 - ix1 >= 3 and iy2 - iy1 >= 3:
                    rows.append([ix1 - x0, iy1 - y0, ix2 - x0, iy2 - y0, conf, cls])
            boxes = torch.tensor(rows, dtype=torch.float32).reshape(-1, 6)
            out.append(Results(np.zeros((y1 - y0, x1 - x0, 3), np.uint8), path="", names=NAMES, boxes=boxes))
        return out


def tiled_windows(d):
    """The windows infer() cuts for a frame of this size, in order: the four tiles, then the full frame."""
    return [(y0, y1, x0, x1) for y0, y1, x0, x1 in d._tiles(H, W)] + [(0, H, 0, W)]


def make_detector(monkeypatch, objects):
    monkeypatch.setattr(yolo_detector.torch.cuda, "is_available", lambda: False)
    monkeypatch.setattr(yolo_detector, "YOLO", lambda path: None)
    d = yolo_detector.VehicleDetectorYOLO11x(model_path="yolo26x.pt", load_models=False)
    d.model = WindowModel(objects, tiled_windows(d))
    return d


def test_car_split_by_a_tile_edge_counts_once(monkeypatch):
    # x 600..700 straddles the top-left tile's right edge (x 650): that tile sees only 600..650
    d = make_detector(monkeypatch, [[600, 100, 700, 200, 0.8, 2]])
    r = d.infer(np.zeros((H, W, 3), np.uint8), tiled=True)
    assert r.boxes.cls.tolist() == [2.0]


def test_tile_box_cut_at_an_inner_edge_is_not_the_one_kept(monkeypatch):
    # The top-left tile's cut box (x 600..650) touches its inner edge: the whole car (x 600..700) is kept instead
    d = make_detector(monkeypatch, [[600, 100, 700, 200, 0.8, 2]])
    r = d.infer(np.zeros((H, W, 3), np.uint8), tiled=True)
    assert r.boxes.xyxy.tolist() == [[600.0, 100.0, 700.0, 200.0]]


def test_a_vehicle_away_from_every_edge_is_kept(monkeypatch):
    d = make_detector(monkeypatch, [[200, 200, 260, 280, 0.7, 2]])
    r = d.infer(np.zeros((H, W, 3), np.uint8), tiled=True)
    assert len(r.boxes) == 1


def test_car_bus_and_truck_compete_as_one_group():
    rows = torch.tensor([[0, 0, 100, 100, 0.9, 2],
                         [2, 2, 102, 102, 0.8, 5],      # bus on the same spot: suppressed
                         [1, 1, 101, 101, 0.7, 7]], dtype=torch.float32).numpy()
    assert yolo_detector.VehicleDetectorYOLO11x._nms(rows, 0.5) == [0]


def test_motorcycle_and_person_are_not_one_group():
    rows = np.array([[0, 0, 100, 100, 0.9, 3],
                     [0, 0, 100, 100, 0.8, 0]], dtype=np.float32)
    assert sorted(yolo_detector.VehicleDetectorYOLO11x._nms(rows, 0.5)) == [0, 1]


def test_nested_box_of_a_group_is_dropped_when_big_enough():
    rows = np.array([[0, 0, 100, 100, 0.9, 2],          # 10000
                     [10, 10, 40, 40, 0.8, 2],          # 900 inside: 9% of the big one -> kept
                     [10, 10, 60, 60, 0.7, 5]],         # 2500 inside: 25% of the big one, nested -> dropped
                    dtype=np.float32)
    keep = yolo_detector.VehicleDetectorYOLO11x._nms(rows, 0.5)
    assert keep == [0, 1]


def test_tiny_box_inside_a_big_one_is_kept():
    rows = np.array([[0, 0, 100, 100, 0.9, 2],
                     [10, 10, 15, 15, 0.8, 2]],         # 25 of 10000: under a tenth
                    dtype=np.float32)
    assert yolo_detector.VehicleDetectorYOLO11x._nms(rows, 0.5) == [0, 1]


def test_untiled_results_get_the_car_bus_group_rule(monkeypatch):
    class Plain(WindowModel):
        def __call__(self, source, **kw):
            img = source
            boxes = torch.tensor([[0, 0, 100, 100, 0.9, 2], [2, 2, 102, 102, 0.8, 5]], dtype=torch.float32)
            return [Results(img, path="", names=NAMES, boxes=boxes)]

    monkeypatch.setattr(yolo_detector.torch.cuda, "is_available", lambda: False)
    monkeypatch.setattr(yolo_detector, "YOLO", lambda path: None)
    d = yolo_detector.VehicleDetectorYOLO11x(model_path="yolo26x.pt", load_models=False)
    d.model = Plain([], [])
    r = d.infer(np.zeros((H, W, 3), np.uint8), tiled=False)
    assert r.boxes.cls.tolist() == [2.0]
