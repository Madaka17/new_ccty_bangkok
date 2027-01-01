"""
The live AI camera: one shared YOLO model (tiled inference, night mode) reading the stream the page has open,
tracking and counting with vehicle_tracker.VehicleTracker, and drawing the boxes on the frames it serves.
"""
import cv2
try:
    cv2.utils.logging.setLogLevel(cv2.utils.logging.LOG_LEVEL_ERROR)
except Exception:
    pass
import time
import os
import queue
import threading
import concurrent.futures
import contextlib
from collections import deque
from concurrent.futures import ThreadPoolExecutor
import numpy as np
import torch
from PIL import Image, ImageDraw, ImageFont
from ultralytics import YOLO
from ultralytics.engine.results import Results
from ultralytics.utils.metrics import box_iou

from backend.core.instance import model_path as resolve_model_path, thai_font
from backend.vision.camera_health import CameraHealth
from backend.vision.remote_yolo import is_remote, live_yolo, load_yolo, weights_available
from backend.vision.yolo_switch import YoloOff
from backend.vision.vehicle_tracker import (CLASS_CONFIG, DEFAULT_CLASS, LEVEL_TEXT, PERSON_CLASS, VehicleTracker,
                                            frame_video_time)
from backend.vision.live_pipeline import (FROZEN_S, JUMP_S, MAX_DELAY_S, SHOW, FrameThinner, FrozenCheck, Pipe,
                                          PlayerClock, buffer_for, shrink)
from backend.core.log import get_logger

log = get_logger("AI")
log_ai_worker = get_logger("AI Worker")

# The COCO classes the model looks for: vehicles (see CLASS_CONFIG) and people (PERSON_CLASS, incidents only)
TARGET_CLASSES = [PERSON_CLASS, 1, 2, 3, 5, 7]
SURE_CONF = 0.5   # on the picture, a box below this shows no percentage and a thinner line


def _display_name(path):
    """yolo26x.pt -> YOLO26x, yolo26x_bkk.pt -> YOLO26x_bkk: the name the page shows."""
    stem = os.path.splitext(os.path.basename(path))[0]
    return 'YOLO' + stem[4:] if stem.lower().startswith('yolo') else stem


def stream_answers(url):
    """True when the camera's URL answers at all (asked without OpenCV)."""
    try:
        return CameraHealth._fetch(url, 512)[0] == 200
    except Exception:  # noqa: BLE001 - timeout, refused, HTTP error: not now
        return False


class VehicleDetectorYOLO11x:
    READ_TIMEOUT_MS = 15000  # a healthy iTIC read waits up to 7.4 s for its next 5 s segment: 6 s kept dropping the stream
    # no viewer for this long: the newest buffer_s of frames is kept (not sent to YOLO) so a viewer's picture starts at once
    LIVE_IDLE_S = float(os.getenv("AI_LIVE_IDLE_S", "60"))

    def __init__(self, model_path=None, target_fps=10.0, conf_threshold=0.15, vehicle_log=None, load_models=True,
                 moto_model_path=None, engine=None):
        if model_path is None:
            model_path = resolve_model_path('yolo26x.pt')
        self.target_fps = target_fps
        self.conf_threshold = conf_threshold
        # Live picture: this much video is held before the first picture (AI_LIVE_BUFFER_S), so HLS bursts play evenly
        self.buffer_s = float(os.getenv('AI_LIVE_BUFFER_S', '6'))
        self.vehicle_log = vehicle_log
        # IncidentManager / ViolationMonitor, attached by the server after construction
        self.incidents = None
        self.violations = None
        self.last_viewer = 0.0      # time.monotonic() of the last MJPEG viewer; 0 = never, so it starts idle
        # The detector whose YOLO models this stream uses: itself, or the main one for an extra AI-page stream
        self.engine = engine or self
        # Extra AI-page streams (live_streams.LiveStreams) of the main detector, which counts their cameras too
        self.live_streams = None

        # Display name for the page and logs: yolo26x.pt -> YOLO26x, yolo26x_bkk.pt -> YOLO26x_bkk
        self.model_name = _display_name(model_path)
        log.info(f"Initializing {self.model_name} ({model_path}) with target {target_fps} FPS...")
        self.model_path = model_path
        # Optional second model for motorcycles and bicycles (its boxes replace the main model's 1 and 3)
        self.moto_model_path = moto_model_path
        self._moto_missing_logged = False
        self._moto_warned_at = float('-inf')     # when the moto model last failed (its log line is rate limited)
        self._live_warned_at = float('-inf')     # the same for the live worker
        self._pipeline_threads = ()              # the reader and player of the running stream
        # One GPU: inference from all streams (this one and the background counters) is serialized
        self.model_lock = threading.Lock()
        # Background callers queue here first, so at most one of them is ahead of the live picture at model_lock
        self.background_lock = threading.Lock()
        self.model = None
        self.moto_model = None
        self.live_model = None     # the AI live worker's model for the live picture (None: the main model answers)
        # Runs the moto model's call next to the main one; its own pool, so frame workers never wait on themselves
        self._moto_pool = ThreadPoolExecutor(max_workers=32, thread_name_prefix="moto")   # every live stream waits on it
        if load_models:
            self.load_models()

        self.target_classes = TARGET_CLASSES
        self.CLASS_CONFIG = CLASS_CONFIG

        # Fonts
        self.font = None
        self.font_bold = None
        self._init_fonts()

        # State
        self.current_stream_url = None
        self.current_cam_info = {}
        self.is_running = False
        self.thread = None
        self.stop_event = None
        self.lock = threading.Lock()

        # Latest output
        self.latest_jpeg = None
        self.latest_stats = {
            'active': False,
            # a raw first frame is on screen, no counts yet
            'preview': False,
            'model': self.model_name,
            # 'offline' while the camera's stream cannot be opened (the worker keeps retrying)
            'stream_error': '',
            'camid': '',
            'title': '',
            'province': '',
            'fps': 0.0,
            'target_fps': self.target_fps,
            'latency_ms': 0.0,
            'cars': 0,
            'motorcycles': 0,
            'trucks': 0,
            'total': 0,
            'moving_pct': 100,
            'level': 'free',
            'traffic_level': 'ไม่มีข้อมูล',
            'night_mode': False,
            # vehicles confirmed as passing since the stream started / the counter was reset
            # (ground truth for the manual-vs-AI accuracy check on the live page)
            'passed_cars': 0,
            'passed_motorcycles': 0,
            'passed_trucks': 0,
            'passed_total': 0,
            'passed_since': 0,
        }
        self.night_mode = False
        # Exponent below 1 lifts shadows (64 -> 111); the old 1/0.60 exponent darkened them (64 -> 25)
        self._gamma_table = np.array([((i / 255.0) ** 0.60) * 255 for i in range(256)]).astype("uint8")
        self._clahe = cv2.createCLAHE(clipLimit=2.2, tileGridSize=(8, 8))

    def load_models(self):
        """Load the weights onto the GPU. Does nothing when a model is already loaded."""
        if self.model is not None:
            return
        model = self._load_one(self.model_path)
        moto = None
        if self.moto_model_path:
            if weights_available(self.moto_model_path):
                try:
                    moto = self._load_one(self.moto_model_path)
                except Exception as e:  # noqa: BLE001 - the main model still runs alone
                    log.warning(f"moto model {self.moto_model_path} failed to load, running without it: {e}")
            elif not self._moto_missing_logged:
                log.warning(f"moto model {self.moto_model_path} not found: motorcycles from the main model alone")
                self._moto_missing_logged = True
        live = live_yolo()
        with self.model_lock:
            if self.model is None:
                self.model = model
                self.moto_model = moto
                self.live_model = live

    def _load_one(self, path):
        model = load_yolo(path, local_factory=YOLO)
        if is_remote(model):   # runs on the PC's AI worker: no CUDA here, no warm-up over the network
            log.info(f"detector runs on the AI worker: {model}")
            return model
        if torch.cuda.is_available():
            try:
                model.to('cuda').half()
                log.info("Accelerated with CUDA FP16 (Tensor Cores active, TDR safe)")
            except Exception as e:
                log.info(f"Note: FP16 acceleration skipped: {e}")
        # Warmup model once on dummy image so initial stream frames don't stall
        try:
            dummy = np.zeros((320, 320, 3), dtype=np.uint8)
            model(dummy, verbose=False)
        except Exception:
            pass
        return model

    def unload_models(self):
        """Drop the models once any running inference has finished."""
        with self.model_lock:
            self.model = None
            self.moto_model = None
            self.live_model = None

    def models_loaded(self):
        return self.model is not None

    def moto_status(self):
        """State of the moto model for the status page: off (no path), on (loaded), missing (no weights file: the
        main model alone counts motorcycles) or not_loaded."""
        path = self.moto_model_path
        if not path:
            return {"file": None, "state": "off"}
        name = os.path.basename(path)
        if self.moto_model is not None:
            return {"file": name, "state": "on"}
        return {"file": name, "state": "not_loaded" if weights_available(path) else "missing"}

    def _init_fonts(self):
        chosen = thai_font()

        if chosen:
            try:
                self.font = ImageFont.truetype(chosen, 15)
                self.font_bold = ImageFont.truetype(chosen, 17)
            except Exception as e:
                log.warning(f"Font load warning: {e}")
                self.font = ImageFont.load_default()
                self.font_bold = self.font
        else:
            self.font = ImageFont.load_default()
            self.font_bold = self.font

    # Inference resolution (640 native resolution prevents GPU overload and TDR timeout)
    IMGSZ = int(os.getenv('AI_IMGSZ', '640'))
    # Per-class minimum confidence. Bicycles (1) and motorcycles (3) have no entry: they use the base threshold. 0.22 for cars/trucks
    CLASS_CONF = {PERSON_CLASS: 0.15, 2: 0.22, 5: 0.22, 7: 0.22}

    # Tiled inference: the frame is split into a 2x2 grid of overlapping crops, each run at
    # TILE_IMGSZ, and the boxes are merged with class-aware NMS.
    TILE_MAX_SIDE = 800
    TILE_IMGSZ = 640
    TILE_OVERLAP = 0.15
    # Live stream: default False to prevent 4x GPU saturation; set AI_TILED=1 in env if desired
    TILED_LIVE = {'1': True, '0': False}.get(os.getenv('AI_TILED', '0'), False)
    # Raw frames (up to 1280 wide) waiting for detection: about 22 MB at 1280x720
    LIVE_QUEUE_FRAMES = 8
    MAX_FPS = 30.0
    RETRY_BASE_S = 5.0       # first wait after a failed open or a stuck source; it grows 1.5x per failure, up to 30 s
    YOLO_OFF_RETRY_S = 2.0   # while YOLO is off, how long a frame waits before the stream checks again

    def _tiles(self, h, w):
        oy, ox = int(h * self.TILE_OVERLAP), int(w * self.TILE_OVERLAP)
        ys = ((0, h // 2 + oy), (h // 2 - oy, h))
        xs = ((0, w // 2 + ox), (w // 2 - ox, w))
        return [(y0, y1, x0, x1) for y0, y1 in ys for x0, x1 in xs]

    # Classes the main model keeps when the moto model is on (1 and 3 come from the moto model)
    MAIN_KEEP = (0, 2, 5, 7)
    # Moto model class names (lower case) -> the COCO ids the detector uses
    MOTO_COCO = {'two-wheeler': 3, 'bicycle': 1}
    MOTO_CONF = 0.30

    def infer(self, frame, conf=None, tiled=None, live=False):
        """Run YOLO on one frame (thread-safe). Returns the ultralytics Results object.

        tiled=None picks tiling by frame size (see TILE_MAX_SIDE). Local models run under model_lock; remote
        ones only read the references under it, so several frames can be on the AI worker at once.
        live=True (the picture someone is watching) skips the background callers' queue."""
        h, w = frame.shape[:2]
        if tiled is None:
            tiled = max(h, w) < self.TILE_MAX_SIDE
        # Predict at the lowest per-class floor, then drop boxes under their own class threshold
        base = self.conf_threshold if conf is None else conf
        floor = min(min(self.CLASS_CONF.values()), base)
        live_model = self.live_model if live else None
        if live_model is not None and self.model is not None:   # the main model's off switch stops this too
            try:
                return self._answered(self._infer_models(frame, live_model, None, tiled, base, floor),
                                      _display_name(live_model.rel_path), live_model)
            except YoloOff as e:     # the AI live worker is down: the main model answers this frame
                self._warn_live_down(e)
        with contextlib.nullcontext() if live else self.background_lock, self.model_lock:
            model, moto = self.model, self.moto_model
            if model is None:
                raise YoloOff("YOLO ปิดอยู่")
            if not is_remote(model):
                return self._answered(self._infer_models(frame, model, moto, tiled, base, floor),
                                      self.model_name, model)
        return self._answered(self._infer_models(frame, model, moto, tiled, base, floor), self.model_name, model)

    @staticmethod
    def _answered(result, name, model):
        """Marks the result with the model that answered (its name for the page, remote or not for the latency)."""
        result.model_name = name
        result.answered_remote = is_remote(model)
        return result

    def _frames_go_remote(self):
        """True when live frames go to the AI worker: the live model when there is one, else the main model."""
        model = self.engine.live_model if self.engine.live_model is not None else self.engine.model
        return is_remote(model)

    def _infer_models(self, frame, model, moto, tiled, base, floor):
        if moto is None:
            rows, names = self._predict_rows(model, frame, tiled, floor, self.target_classes)
            return Results(frame, path='', names=names, boxes=self._confident(rows, base, self.CLASS_CONF))
        # The moto model runs next to the main one: both calls wait on the network when the models are remote
        future = self._moto_pool.submit(self._predict_moto, moto, frame, tiled, floor)
        main, names = self._predict_rows(model, frame, tiled, floor, self.target_classes)
        try:
            moto_rows = future.result()
        except Exception as e:  # noqa: BLE001 - YoloOff included: the main model answers this frame alone
            self._warn_moto_down(e)
            # main still asked for classes 1 and 3, so its own motorcycles stand in; single-model rules apply
            return Results(frame, path='', names=names, boxes=self._confident(main, base, self.CLASS_CONF))
        main = main[torch.isin(main[:, 5], torch.tensor(self.MAIN_KEEP, dtype=main.dtype))]
        main = self._confident(main, base, self.CLASS_CONF)
        moto_rows = self._confident(moto_rows, base, dict.fromkeys((1, 3), self.MOTO_CONF))
        vehicles = torch.cat([main[torch.isin(main[:, 5], torch.tensor((2, 5, 7), dtype=main.dtype))], moto_rows])
        crowd = self._crowd_mask(moto_rows.numpy(), vehicles.numpy())
        moto_rows = moto_rows[torch.from_numpy(~crowd)]
        main, moto_rows = self._drop_doubles(main, moto_rows)
        result = Results(frame, path='', names=names, boxes=torch.cat([main, moto_rows]))
        result.moto_model_on = True      # trackers and detect_boxes read this: the moto boxes already carry the riders
        return result

    def _warn_live_down(self, e):
        """Only a real attempt has a cause (HTTP 403, timeout); the calls skipped after it say nothing new."""
        now = time.monotonic()
        if e.__cause__ is not None and now - self._live_warned_at >= 60.0:
            self._live_warned_at = now
            log.warning(f"live AI worker failed, live pictures from the main model: {e.__cause__}")

    def _warn_moto_down(self, e):
        now = time.monotonic()
        if now - self._moto_warned_at >= 60.0:
            self._moto_warned_at = now
            log.warning(f"moto model failed, motorcycles from the main model alone: {e}")

    def _predict_moto(self, moto, frame, tiled, floor):
        """Motorcycle and bicycle rows of the moto model, with the COCO ids 3 and 1."""
        ids = {cid: self.MOTO_COCO[str(name).lower()] for cid, name in moto.names.items()
               if str(name).lower() in self.MOTO_COCO}
        if not ids:
            return torch.zeros((0, 6))
        rows, _ = self._predict_rows(moto, frame, tiled, floor, list(ids))
        for cid, coco in ids.items():
            rows[rows[:, 5] == cid, 5] = coco
        return rows

    def _predict_rows(self, model, frame, tiled, floor, classes):
        """One model on one frame: (rows, names), rows as a tensor of x1, y1, x2, y2, conf, cls in frame pixels."""
        h, w = frame.shape[:2]
        if not tiled:
            r = model(frame, classes=classes, conf=floor, imgsz=self.IMGSZ, iou=0.45, verbose=False)[0]
            # clone: on a CPU, .cpu() returns ultralytics' inference-mode tensor, which cannot be edited in place
            return self._nms_rows(r.boxes.data.cpu().clone()), r.names
        # The four tiles plus the whole frame: a vehicle cut by a tile edge is seen whole by the last one
        windows = self._tiles(h, w) + [(0, h, 0, w)]
        parts = model([frame[y0:y1, x0:x1] for y0, y1, x0, x1 in windows], classes=classes,
                      conf=floor, imgsz=self.TILE_IMGSZ, iou=0.45, verbose=False)
        rows = []
        for (y0, y1, x0, x1), r in zip(windows, parts):
            if len(r.boxes):
                d = r.boxes.data.cpu().clone()      # clone: the in-place edit below needs a normal tensor
                d[:, :4] += torch.tensor([x0, y0, x0, y0], dtype=d.dtype)
                rows.append(d[self._off_inner_edges(d, (y0, y1, x0, x1), (h, w))])
        merged = torch.cat(rows) if rows else torch.zeros((0, 6))
        return self._nms_rows(merged), model.names

    @staticmethod
    def _off_inner_edges(d, window, frame_hw):
        """Mask of a tile's boxes that do not touch (within 2 px) an edge shared with a neighbouring tile."""
        y0, y1, x0, x1 = window
        h, w = frame_hw
        keep = torch.ones(len(d), dtype=torch.bool)
        if x0 > 0:
            keep &= d[:, 0] > x0 + 2
        if x1 < w:
            keep &= d[:, 2] < x1 - 2
        if y0 > 0:
            keep &= d[:, 1] > y0 + 2
        if y1 < h:
            keep &= d[:, 3] < y1 - 2
        return keep

    def _nms_rows(self, rows):
        """rows[...] after _nms at IoU 0.5 (an empty tensor stays as it is)."""
        if not len(rows):
            return rows
        return rows[self._nms(rows.numpy(), 0.5)]

    @staticmethod
    def _confident(rows, base, per_class):
        """Rows at or above their class threshold: max(base, per_class[cls]), base for other classes."""
        if not len(rows):
            return rows
        thr = torch.tensor([max(base, per_class.get(int(c), base)) for c in rows[:, 5]], dtype=rows.dtype)
        return rows[rows[:, 4] >= thr]

    # How much surer than the main model's car the moto model must be to win the same spot
    MOTO_WIN_MARGIN = 0.2

    @classmethod
    def _drop_doubles(cls, main, moto):
        """One vehicle, one box: where a moto box and a car/bus/truck box overlap (IoU > 0.5) only one stays. The moto
        model often takes a car for a motorcycle, so its box wins only when it is clearly surer."""
        if not len(main) or not len(moto):
            return main, moto
        vehicle = torch.isin(main[:, 5], torch.tensor((2, 5, 7), dtype=main.dtype))
        same = (box_iou(moto[:, :4], main[:, :4]) > 0.5) & vehicle
        moto_wins = moto[:, 4:5] > main[:, 4] + cls.MOTO_WIN_MARGIN
        return main[~(same & moto_wins).any(0)], moto[~(same & ~moto_wins).any(1)]

    @staticmethod
    def _crowd_mask(boxes, vehicles):
        """True per box that is a big box round a crowd: 2+ vehicle boxes with their centre inside it, each under
        a quarter of its area (the moto model sometimes draws one box round a whole row of motorcycles)."""
        if not len(boxes):
            return np.zeros(0, dtype=bool)
        bx1, by1, bx2, by2 = boxes[:, 0:1], boxes[:, 1:2], boxes[:, 2:3], boxes[:, 3:4]
        barea = (bx2 - bx1) * (by2 - by1)
        vcx = (vehicles[:, 0] + vehicles[:, 2]) / 2.0
        vcy = (vehicles[:, 1] + vehicles[:, 3]) / 2.0
        varea = (vehicles[:, 2] - vehicles[:, 0]) * (vehicles[:, 3] - vehicles[:, 1])
        inside = ((vcx >= bx1) & (vcx <= bx2) & (vcy >= by1) & (vcy <= by2)
                  & (varea < barea / 4.0))
        return inside.sum(axis=1) >= 2

    def detect_boxes(self, frame, conf=None, tiled=None):
        """Detections as a list of (cls_id, conf, x1, y1, x2, y2) in frame pixels,
        with Rider-Bike fusion and roadway rider conversion to accurately count motorcycles and cars."""
        r = self.infer(frame, conf=conf, tiled=tiled)
        if not len(r.boxes):
            return []

        raw_cars = []
        raw_motos = []
        raw_trucks = []
        raw_persons = []

        for (x1, y1, x2, y2), cf, c in zip(r.boxes.xyxy.tolist(), r.boxes.conf.tolist(), r.boxes.cls.tolist()):
            cid = int(c)
            conf_val = float(cf)
            box = [int(x1), int(y1), int(x2), int(y2)]
            if cid == 2:
                raw_cars.append((cid, conf_val, box))
            elif cid in (5, 7):
                raw_trucks.append((cid, conf_val, box))
            elif cid in (1, 3):
                raw_motos.append({'cls': cid, 'conf': conf_val, 'box': box})
            elif cid == PERSON_CLASS:
                raw_persons.append({'cls': cid, 'conf': conf_val, 'box': box})
        # With the moto model on, its motorcycle boxes already include the rider: no person merge (1) or person-as-bike (2)
        if getattr(r, 'moto_model_on', False):
            raw_persons = []

        # 1. Merge overlapping rider (person) into motorcycle
        used_p = set()
        for m in raw_motos:
            mx1, my1, mx2, my2 = m['box']
            for pi, p in enumerate(raw_persons):
                if pi in used_p:
                    continue
                px1, py1, px2, py2 = p['box']
                ix1, iy1 = max(mx1, px1), max(my1, py1)
                ix2, iy2 = min(mx2, px2), min(my2, py2)
                # Overlap or rider seated directly above/on bike
                if (ix2 > ix1 and iy2 > iy1) or not (px2 < mx1 or px1 > mx2 or py2 < my1 - 25 or py1 > my2 + 25):
                    m['box'] = [min(mx1, px1), min(my1, py1), max(mx2, px2), max(my2, py2)]
                    m['conf'] = max(m['conf'], p['conf'])
                    used_p.add(pi)
                    break

        # 2. Standalone persons: detect motorcycle riders (seated aspect ratio in traffic)
        h_frame = frame.shape[0]
        for pi, p in enumerate(raw_persons):
            if pi in used_p:
                continue
            px1, py1, px2, py2 = p['box']
            pw, ph = px2 - px1, py2 - py1
            if pw > 0 and ph > 0 and 0.65 <= (ph / pw) <= 2.3 and ph <= (h_frame * 0.45):
                # Ensure not a false detection inside an existing car
                inside_car = False
                for _, _, (cx1, cy1, cx2, cy2) in raw_cars + raw_trucks:
                    if px1 >= cx1 and px2 <= cx2 and py1 >= cy1 and py2 <= cy2:
                        inside_car = True
                        break
                if not inside_car:
                    raw_motos.append({'cls': 3, 'conf': p['conf'], 'box': [px1, py1, px2, py2]})

        # 3. Deduplicate overlapping motorcycle boxes
        fused_motos = []
        for m in sorted(raw_motos, key=lambda x: x['conf'], reverse=True):
            dup = False
            for fm in fused_motos:
                ix1, iy1 = max(m['box'][0], fm['box'][0]), max(m['box'][1], fm['box'][1])
                ix2, iy2 = min(m['box'][2], fm['box'][2]), min(m['box'][3], fm['box'][3])
                if ix2 > ix1 and iy2 > iy1:
                    inter = (ix2 - ix1) * (iy2 - iy1)
                    area = (m['box'][2] - m['box'][0]) * (m['box'][3] - m['box'][1])
                    if inter / max(1, area) > 0.45:
                        dup = True
                        break
            if not dup:
                fused_motos.append(m)

        out = []
        for cid, conf_val, box in raw_cars:
            out.append((cid, conf_val, box[0], box[1], box[2], box[3]))
        for m in fused_motos:
            out.append((m['cls'], m['conf'], m['box'][0], m['box'][1], m['box'][2], m['box'][3]))
        for cid, conf_val, box in raw_trucks:
            out.append((cid, conf_val, box[0], box[1], box[2], box[3]))

        return out

    @staticmethod
    def _nms(rows, iou_thr):
        """Greedy NMS over rows of x1,y1,x2,y2,conf,cls. Returns kept indices.

        Cars, buses and trucks (2, 5, 7) compete as one group, motorcycles and bicycles (1, 3) as another, people
        alone. Inside a group a lower-confidence box is also dropped when over 70% of the smaller box lies in the
        bigger one and the smaller is at least a tenth of its size."""
        keep = []
        order = np.argsort(-rows[:, 4])
        x1, y1, x2, y2 = rows[:, 0], rows[:, 1], rows[:, 2], rows[:, 3]
        area = (x2 - x1) * (y2 - y1)
        cls = rows[:, 5]
        group = np.where(np.isin(cls, (2, 5, 7)), 2, np.where(np.isin(cls, (1, 3)), 1, cls))
        suppressed = np.zeros(len(rows), dtype=bool)
        for idx in order:
            if suppressed[idx]:
                continue
            keep.append(int(idx))
            iw = np.clip(np.minimum(x2, x2[idx]) - np.maximum(x1, x1[idx]), 0, None)
            ih = np.clip(np.minimum(y2, y2[idx]) - np.maximum(y1, y1[idx]), 0, None)
            inter = iw * ih
            iou = inter / (area + area[idx] - inter + 1e-6)
            small = np.minimum(area, area[idx])
            nested = (inter > 0.7 * small) & (small >= 0.1 * np.maximum(area, area[idx]))
            suppressed |= (group == group[idx]) & ((iou > iou_thr) | nested)
            suppressed[idx] = True
        return keep

    def set_target_fps(self, fps):
        self.target_fps = max(1.0, min(self.MAX_FPS, float(fps)))
        self.latest_stats['target_fps'] = self.target_fps
        log.info(f"Target FPS updated to {self.target_fps}")

    def set_confidence(self, conf):
        self.conf_threshold = max(0.1, min(0.9, float(conf)))
        log.info(f"Confidence threshold updated to {self.conf_threshold}")

    def set_night_mode(self, enabled: bool):
        self.night_mode = bool(enabled)
        self.latest_stats['night_mode'] = self.night_mode
        log.info(f"Night mode updated to {self.night_mode}")

    def enhance_low_light(self, frame):
        """Adaptive low-light enhancement: Gamma shadow lifting + CLAHE contrast normalization."""
        try:
            lifted = cv2.LUT(frame, self._gamma_table)
            lab = cv2.cvtColor(lifted, cv2.COLOR_BGR2LAB)
            l, a, b = cv2.split(lab)
            l_clahe = self._clahe.apply(l)
            return cv2.cvtColor(cv2.merge((l_clahe, a, b)), cv2.COLOR_LAB2BGR)
        except Exception:
            return frame

    def start_stream(self, stream_url, cam_info=None):
        with self.lock:
            if self.is_running and self.current_stream_url == stream_url:
                log.info(f"Already streaming {stream_url}")
                return

            # Signal old worker to stop (do not join while holding the lock)
            if self.stop_event:
                self.stop_event.set()
            self.stop_event = threading.Event()
            self.current_stream_url = stream_url
            self.current_cam_info = cam_info or {}
            self.latest_jpeg = None
            self.is_running = True
            self._reset_passed_locked()
            # Report the new camera at once, so the page does not show the previous camera's counts as this one's
            info = self.current_cam_info
            self.latest_stats.update(active=False, preview=False, stream_error='', camid=info.get('camid', ''),
                                     title=info.get('short_title', info.get('title', '')), province=info.get('province', ''),
                                     fps=0.0, latency_ms=0.0, cars=0, motorcycles=0, trucks=0, total=0,
                                     moving_pct=100, level='free', traffic_level='ไม่มีข้อมูล')
            if self.violations:
                self.violations.forget(info.get('camid', ''))     # track ids and video time start again
            self.thread = threading.Thread(
                target=self._process_loop,
                args=(stream_url, self.current_cam_info, self.stop_event),
                daemon=True
            )
            self.thread.start()
            log.info(f"Started detection thread for {self.current_cam_info.get('title', stream_url)}")
        if self.live_streams is not None:
            self.live_streams.main_took(self.current_cam_info.get('camid'))


    def _process_loop(self, stream_url, cam_info, stop_event):
        """One stream's pipeline, all of it ended by stop_event: a reader (opens, reads, thins by video time, shrinks),
        detection (up to 4 frames in flight when the model is remote, else 1), tracking and logging in frame order,
        and the player that shows each picture at its video time after a buffer (see live_pipeline.py)."""
        log_ai_worker.info(f"Processing stream at target {self.target_fps} FPS...")
        pipe = Pipe()
        raw = queue.Queue(maxsize=self.LIVE_QUEUE_FRAMES)
        out = queue.Queue(maxsize=int((MAX_DELAY_S + 5) * self.MAX_FPS))   # the fps can be raised while the stream is open
        reader = threading.Thread(target=self._read_stream, args=(stream_url, stop_event, raw, pipe), daemon=True)
        player = threading.Thread(target=self._play, args=(out, cam_info, stop_event, pipe), daemon=True)
        self._pipeline_threads = (reader, player)
        reader.start()
        player.start()
        self._detect_in_order(raw, out, cam_info, stop_event, pipe)
        log_ai_worker.info("Worker stopped.")

    def _read_stream(self, stream_url, stop_event, raw, pipe):
        cap = None
        fail_count = 0
        thin = FrameThinner(self.target_fps)
        last_read = None
        frozen = FrozenCheck()  # the first frame after each open, kept across opens: the same again means stuck
        check_next = False     # the next frame read is the first after an open
        behind = 0.0           # seconds spent waiting for detection and not yet won back by waiting for the camera

        def fail(reason):
            """One failed try (a failed open, or a stuck source): the picture reads offline, the next try waits longer."""
            nonlocal cap, fail_count
            if cap is not None:
                try:
                    cap.release()
                except Exception:
                    pass
                cap = None
            fail_count += 1
            with self.lock:
                if not stop_event.is_set():
                    self.latest_stats.update(active=False, stream_error='offline')
            backoff = min(30.0, self.RETRY_BASE_S * (1.5 ** min(fail_count, 4)))
            log_ai_worker.warning(f"{reason}: {stream_url}. Retrying in {backoff:.0f}s (attempt #{fail_count})...")
            stop_event.wait(backoff)

        while not stop_event.is_set():
            try:
                # Open stream
                if cap is None or not cap.isOpened():
                    # OpenCV opens one stream at a time in the whole process: a dead camera's retries must not block the others
                    try:
                        cap = None if fail_count and not stream_answers(stream_url) else cv2.VideoCapture(stream_url, cv2.CAP_FFMPEG, [cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, 6000, cv2.CAP_PROP_READ_TIMEOUT_MSEC, self.READ_TIMEOUT_MS])
                    except Exception:
                        cap = None
                    if not cap or not cap.isOpened():
                        fail("Could not open stream")
                        continue
                    try:
                        cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
                    except Exception:
                        pass
                    behind = 0.0
                    check_next = True      # fail_count resets only once the first frame proves the source is not stuck

                t_start = time.time()
                ret, frame = cap.read()
                behind = max(0.0, behind - (time.time() - t_start))
                if not ret or frame is None:
                    if check_next:
                        # No good frame since this open: the source is down, so it reads offline and backs off
                        fail("Frame read failed right after open")
                        continue
                    # Retry stream
                    log_ai_worker.warning("Frame read failed. Reconnecting...")
                    try:
                        cap.release()
                    except Exception:
                        pass
                    cap = None
                    stop_event.wait(2.0)
                    continue
                if check_next:
                    # A live HLS playlist has moved on within FROZEN_S: the same first frame again means old video
                    check_next = False
                    if frozen.stuck(frame):
                        with self.lock:
                            pipe.frozen = True
                        fail("Stream is stuck (the same picture as before)")
                        continue
                    pipe.frozen = False
                    fail_count = 0
                video_t = frame_video_time(cap, t_start)
                if last_read is not None and (video_t < last_read or video_t - last_read > JUMP_S):
                    pipe.shown = None          # the stream restarted: nothing to measure the delay against
                last_read = pipe.newest_read = video_t
                thin.step = max(1.0 / self.target_fps, pipe.detect_s)
                if not thin.keep(video_t):
                    continue
                if behind > MAX_DELAY_S and raw.full():
                    continue      # detection cannot keep up: drop frames, or the picture falls further and further behind
                frame = shrink(frame)
                # Blocking put until the queue has room: the player skips video that is too far behind (MAX_DELAY_S)
                put_start = time.monotonic()
                while not stop_event.is_set():
                    try:
                        raw.put((frame, video_t), timeout=0.1)
                        break
                    except queue.Full:
                        continue
                behind += time.monotonic() - put_start
            except Exception as e:
                log_ai_worker.warning(f"Processing error: {e}")
                stop_event.wait(1.0)

        if cap:
            cap.release()

    def mark_viewer(self):
        self.last_viewer = time.monotonic()

    def watched(self) -> bool:
        return time.monotonic() - self.last_viewer <= self.LIVE_IDLE_S

    def stop(self, stop_event=None):
        """End this stream. A worker passes its own stop_event: it never ends a newer stream, nor one a viewer just joined."""
        with self.lock:
            if stop_event is not None and (stop_event is not self.stop_event or self.watched()):
                return
            if self.stop_event:
                self.stop_event.set()
            self.is_running = False

    def _detect_in_order(self, raw, out, cam_info, stop_event, pipe):
        pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="live-detect")
        buffer_s, _ = buffer_for(self.current_stream_url, self.buffer_s)
        # Fresh tracker per stream so IDs and counts do not carry over from the previous camera
        tracker = VehicleTracker()
        inflight = deque()     # (video time, future), oldest first: results are consumed in this order
        held = deque()         # (frame, video time): the newest buffer_s of video while nobody watches; a viewer's picture starts from it at once
        held_at = 0.0          # monotonic time the newest held frame came
        last_sent = None       # video time of the frame sent to detection last
        was_idle = False
        try:
            while not stop_event.is_set():
                if self.engine is not self and not self.watched():
                    self.stop(stop_event)     # an extra stream ends itself, busy or not; the main one stays open
                    continue
                if not self.watched() and not inflight:
                    try:
                        frame, video_t = raw.get(timeout=0.5)     # nobody is watching: YOLO stays free, the newest buffer_s is kept
                    except queue.Empty:
                        pass
                    else:
                        if held and (video_t < held[-1][1] or video_t - held[-1][1] > JUMP_S):
                            held.clear()                          # the stream restarted: what was held is from before it
                        held.append((frame, video_t))
                        held_at = time.monotonic()
                        while len(held) > 1 and video_t - held[1][1] >= buffer_s:
                            held.popleft()
                    was_idle = True
                    continue
                if was_idle:
                    if pipe.frozen or time.monotonic() - held_at > FROZEN_S:
                        held.clear()             # the camera went away while nobody watched: this is old video, not live
                    tracker = VehicleTracker()   # old tracks are stale after the idle gap
                    was_idle = False
                # 4 frames in flight on the AI worker, 1 on a local GPU; read each loop, the model can change
                # An extra stream shares the engine's remote worker with the others: 2 frames in flight each
                # The last answer decides: with the live worker down, a local main model gets 1 again
                remote = self._frames_go_remote() if pipe.answered_remote is None else pipe.answered_remote
                limit = (4 if self.engine is self else 2) if remote else 1
                if len(inflight) < limit:
                    try:
                        frame, video_t = held.popleft() if held else raw.get(timeout=0.05 if inflight else 0.5)
                    except queue.Empty:
                        pass
                    else:
                        # Queued before detection was known to be slow: skip it, or the picture starts late
                        if last_sent is not None and 0 <= video_t - last_sent < pipe.detect_s - 1e-6:
                            continue
                        last_sent = video_t
                        inflight.append((video_t, pool.submit(self._detect_one, frame, stop_event)))
                        self._show_preview(frame, stop_event)
                        continue
                if not inflight:
                    continue
                video_t, fut = inflight[0]
                if not fut.done():
                    concurrent.futures.wait([fut], timeout=0.05)
                    continue
                inflight.popleft()
                tracker = self._publish_in_order(fut, video_t, tracker, cam_info, stop_event, out, pipe)
                if pipe.yolo_off:
                    held.clear()     # by the time YOLO is back this is old video
        finally:
            pool.shutdown(wait=False)

    def _show_preview(self, frame, stop_event):
        """The first raw frame goes on screen at once, so the page does not wait for the first buffered picture.
        Only the first one: playback starts from this same frame, so the picture never jumps back."""
        if self.latest_jpeg is not None:
            return
        try:
            ok, jpeg = cv2.imencode('.jpg', frame, [cv2.IMWRITE_JPEG_QUALITY, 85])
        except cv2.error:
            return
        if not ok:
            return
        with self.lock:
            if not stop_event.is_set() and self.latest_jpeg is None:
                self.latest_jpeg = jpeg.tobytes()
                self.latest_stats['preview'] = True
                self.latest_stats['stream_error'] = ''     # a retry got through: the camera answers again

    def _detect_one(self, frame, stop_event):
        """Night enhancement, then YOLO. None when YOLO is off (the stream stays open and checks again shortly)."""
        if self.night_mode:
            frame = self.enhance_low_light(frame)
        t0 = time.time()
        try:
            result = self.engine.infer(frame, tiled=self.TILED_LIVE, live=True)
        except YoloOff:
            stop_event.wait(self.YOLO_OFF_RETRY_S)
            return None
        return frame, result, (time.time() - t0) * 1000.0

    def _publish_in_order(self, fut, video_t, tracker, cam_info, stop_event, out, pipe):
        """Tracking, violations, incidents and the vehicle log for one frame, in frame order; then queued for the
        player with its stats. Returns the tracker to use next (a new one after YOLO was off)."""
        try:
            done = fut.result()
        except Exception as e:  # noqa: BLE001 - one bad frame must not stop the pipeline
            log_ai_worker.warning(f"Processing error: {e}")
            stop_event.wait(1.0)
            return tracker
        if done is None:
            with self.lock:
                pipe.yolo_off = True
                if not stop_event.is_set():
                    self.latest_stats.update(active=False, stream_error='yolo_off')
            return VehicleTracker()      # old tracks would be stale after the pause
        frame, result, latency_ms = done
        # Not on the AI worker: its latency includes queueing, and thinning to it cost a third of the frames
        pipe.answered_remote = getattr(result, 'answered_remote', self._frames_go_remote())
        pipe.detect_s = 0.0 if pipe.answered_remote else latency_ms / 1000.0
        try:
            dets, stats, new_vehicles = tracker.update(result, frame, video_t)
            if tracker.restarted:
                # New track ids (a reopened stream, an idle gap, YOLO back on): the old ids mean other vehicles now
                tracker.restarted = False
                if self.violations:
                    self.violations.forget(cam_info.get('camid', ''))
            stats['latency_ms'] = round(latency_ms, 1)
            stats['model'] = getattr(result, 'model_name', self.model_name)
            flagged = {}
            if self.violations:
                try:
                    flagged = self.violations.observe(cam_info.get('camid', ''), cam_info.get('short_title', cam_info.get('title', '')), tracker, frame, dets, video_t)
                except Exception as e:
                    get_logger("Violation").warning(f"observe failed: {e}")
            annotated_jpeg = self._annotate_frame(frame, dets, stats, flagged)
            if self.incidents:
                self.incidents.observe(cam_info.get('camid', ''), cam_info.get('short_title', cam_info.get('title', '')), tracker, frame)
            if self.vehicle_log and any(new_vehicles.values()):
                self.vehicle_log.add(
                    cam_info.get('camid', ''),
                    cam_info.get('short_title', cam_info.get('title', '')),
                    **new_vehicles
                )
        except Exception as e:  # noqa: BLE001 - one bad frame must not freeze the picture; the old tracker stays
            log_ai_worker.warning(f"Processing error: {e}")
            stop_event.wait(1.0)
            return tracker
        with self.lock:
            pipe.yolo_off = False
        pipe_item = (annotated_jpeg, stats, video_t, new_vehicles)
        pipe.newest_out = video_t
        while not stop_event.is_set():
            try:
                out.put(pipe_item, timeout=0.1)
                break
            except queue.Full:
                continue
        return tracker

    def _play(self, out, cam_info, stop_event, pipe):
        """Shows each picture at its video time (PlayerClock). Holds the last picture when none is ready."""
        buffer_s, rebuffer_s = buffer_for(self.current_stream_url, self.buffer_s)
        clock = PlayerClock(buffer_s, rebuffer_s, clock=time.monotonic)
        pending = None
        skip_to = None         # video time the player jumps to after too much delay: frames before it are not shown
        shown_at = deque()

        def count_passed(new_vehicles):      # call with self.lock held
            for k, v in new_vehicles.items():
                self.latest_stats['passed_' + k] += v
            self.latest_stats['passed_total'] += sum(new_vehicles.values())

        def discard(new_vehicles):           # not shown, but tracked once, so its vehicles still count
            with self.lock:
                if not stop_event.is_set():
                    count_passed(new_vehicles)

        while not stop_event.is_set():
            if pending is None:
                try:
                    pending = out.get(timeout=0.05)
                except queue.Empty:
                    if pipe.shown is not None:
                        clock.underrun()
                        pipe.shown = None
                        with self.lock:
                            if not stop_event.is_set():
                                self.latest_stats['fps'] = 0.0
                    continue
            jpeg, stats, video_t, new_vehicles = pending
            if pipe.yolo_off or pipe.frozen:    # YOLO is off, or the camera is stuck: a frame queued before that is not shown as live
                discard(new_vehicles)
                pending = None
                skip_to = None
                continue
            buffered = 0.0 if pipe.newest_out is None else pipe.newest_out - video_t
            if buffered < 0:    # newer frames carry an older video time: a reconnect, this frame is from before it
                discard(new_vehicles)
                pending = None
                clock.reset()
                skip_to = None
                continue
            if buffered > MAX_DELAY_S:      # too far behind: jump to near the newest frame instead of freezing
                skip_to = pipe.newest_out - 2 * buffer_s
                clock.reset()
            if skip_to is not None:
                if video_t < skip_to:
                    discard(new_vehicles)
                    pending = None
                    continue
                skip_to = None
            ahead = buffered     # video read but not detected yet is in hand too, once the player has started on detected video
            if buffered >= clock.rebuffer_s and pipe.newest_read is not None:
                ahead = max(buffered, pipe.newest_read - video_t)
            if clock.step(video_t, ahead) != SHOW:
                time.sleep(0.005)
                continue
            now = time.monotonic()
            shown_at.append(now)
            while shown_at and now - shown_at[0] > 1.0:
                shown_at.popleft()
            with self.lock:
                if stop_event.is_set():
                    break
                if pipe.yolo_off or pipe.frozen:
                    count_passed(new_vehicles)
                    pending = None
                    continue
                self.latest_jpeg = jpeg
                self.latest_stats.update(stats)
                count_passed(new_vehicles)
                self.latest_stats['active'] = True
                self.latest_stats['preview'] = False
                self.latest_stats['stream_error'] = ''
                self.latest_stats['camid'] = cam_info.get('camid', '')
                self.latest_stats['title'] = cam_info.get('short_title', cam_info.get('title', ''))
                self.latest_stats['province'] = cam_info.get('province', '')
                self.latest_stats['fps'] = float(len(shown_at))
            pipe.shown = video_t
            pending = None

    VIOLATION_LABEL = {'wrong_way': 'ย้อนศร', 'no_helmet': 'ไม่สวมหมวก'}

    def _annotate_frame(self, frame, dets, stats, flagged=None):
        h, w = frame.shape[:2]
        flagged = flagged or {}

        # Convert BGR OpenCV to RGB PIL for high quality anti-aliased Thai text
        pil_img = Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
        draw = ImageDraw.Draw(pil_img)

        for cls_id, conf, x1, y1, x2, y2, track_id in dets:
            cfg = CLASS_CONFIG.get(cls_id, DEFAULT_CLASS)
            cat = cfg['category']
            kind = flagged.get(track_id)

            # Thin, rounded pastel box; red and thicker for a vehicle breaking a rule
            color = (220, 50, 50) if kind else cfg['color']
            draw.rounded_rectangle([x1, y1, x2, y2], radius=8, outline=color,
                                   width=3 if kind else 2 if conf >= SURE_CONF else 1)

            # Small label pill floating above the vehicle: e.g. "รถยนต์ 89%" / "ย้อนศร · มอไซ". The thresholds are
            # low on purpose (every vehicle counts), but "รถยนต์ 27%" on screen reads as a wrong guess, so a box the
            # model is unsure of keeps a thin line and its name without the number.
            label_text = (f"{self.VIOLATION_LABEL.get(kind, kind)} · {cat}" if kind
                          else f"{cat} {int(conf * 100)}%" if conf >= SURE_CONF else cat)
            ty = max(4, y1 - 20)
            text_bbox = draw.textbbox((x1 + 6, ty), label_text, font=self.font)
            pill = [text_bbox[0] - 6, text_bbox[1] - 3, text_bbox[2] + 6, text_bbox[3] + 3]
            draw.rounded_rectangle(pill, radius=9, fill=(255, 226, 226) if kind else cfg['bg_color'], outline=color, width=1)
            draw.text((x1 + 6, ty), label_text, fill=(120, 20, 20) if kind else (46, 42, 51), font=self.font)

        level_color = LEVEL_TEXT[stats['level']][1]

        # Soft corner tag instead of a dark HUD bar (counts live in the UI tiles)
        tag = f"{stats['total']} คัน"
        tb = draw.textbbox((0, 0), tag, font=self.font_bold)
        tw, th = tb[2] - tb[0], tb[3] - tb[1]
        py = h - th - 26
        pill = [w - tw - 30, py, w - 12, py + th + 14]
        draw.rounded_rectangle(pill, radius=14, fill=(253, 252, 251), outline=level_color, width=2)
        draw.text((w - tw - 21, py + 5), tag, fill=(46, 42, 51), font=self.font_bold)

        # Convert back to BGR and encode to JPEG
        annotated_bgr = cv2.cvtColor(np.array(pil_img), cv2.COLOR_RGB2BGR)
        _, jpeg_bytes = cv2.imencode('.jpg', annotated_bgr, [cv2.IMWRITE_JPEG_QUALITY, 85])
        return jpeg_bytes.tobytes()

    def get_latest_frame(self):
        with self.lock:
            return self.latest_jpeg

    def get_stats(self):
        with self.lock:
            return dict(self.latest_stats)

    def _reset_passed_locked(self):
        self.latest_stats.update(passed_cars=0, passed_motorcycles=0, passed_trucks=0, passed_total=0,
                                 passed_since=int(time.time()))

    def reset_passed(self):
        """Restart the passed-vehicle counter (user starts counting by hand at the same moment)."""
        with self.lock:
            self._reset_passed_locked()
            return dict(self.latest_stats)
