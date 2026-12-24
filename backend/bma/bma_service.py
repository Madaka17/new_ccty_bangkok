"""
The BMA camera scanner: every few minutes it fetches a frame from each BMA Traffic camera (bma_session), counts
the vehicles with the shared YOLO model, keeps the annotated and plain frames on disk, and stores the counts
(bma_db) for the camera pages and the analytics.
"""
import os
import time
import json
import threading
import hashlib
import requests
from datetime import datetime
from functools import lru_cache
from concurrent.futures import ThreadPoolExecutor
import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from backend.bma import bma_site
from backend.bma.bma_camera_list import REFRESH_SECONDS, RETRY_SECONDS, merge_cameras, parse_locations
from backend.bma.bma_archive import CycleArchiver, public_comparison
from backend.bma.bma_db import BmaDatabase
from backend.bma.bma_session import BmaSession
from backend.core.env_flags import flag_on

from backend.vision.yolo_switch import YoloOff
from backend.core.instance import BASE_DIR, model_path  # project root
from backend.core.instance import thai_font
from backend.core.instance import DATA_DIR   # cache / db root: instances/production, or instances/test for the test server
from backend.core.atomic_file import write_json_atomic
from backend.core.log import get_logger

log = get_logger("BMA Scanner")
log_bma = get_logger("BMA")
CACHE_DIR = os.path.join(DATA_DIR, "cache", "bma_snapshots")
os.makedirs(CACHE_DIR, exist_ok=True)
# The same frames without the YOLO boxes, for pages that show the plain camera (the live camera wall)
RAW_DIR = os.path.join(CACHE_DIR, "raw")
os.makedirs(RAW_DIR, exist_ok=True)


@lru_cache(maxsize=4)
def _label_font(size):
    """The Thai font for the snapshot labels, loaded once (it was read from disk for every snapshot)."""
    path = thai_font()
    return ImageFont.truetype(path, size) if path else ImageFont.load_default()


def save_raw_frame(camid, jpeg):
    """Keep a camera's newest plain frame: written whole, then swapped in, so a reader never gets half.
    Best effort: while a page reads the old one Windows refuses the swap, and the next frame tries again."""
    path = os.path.join(RAW_DIR, f"{camid}.jpg")
    tmp = f"{path}.{threading.get_ident()}.tmp"
    try:
        with open(tmp, "wb") as f:
            f.write(jpeg)
        os.replace(tmp, path)
    except OSError:
        try:
            os.remove(tmp)
        except OSError:
            pass


CAMERAS_FILE = os.path.join(BASE_DIR, "config", "cameras_bma.json")
# The list refreshed from the bmatraffic home page (bma_camera_list); kept out of config/ because git pull runs there
LIVE_CAMERAS_FILE = os.path.join(DATA_DIR, "cameras_bma.json")

# get_analytics is polled by every dashboard visitor; the build takes ~0.1-0.3 s under the DB lock
ANALYTICS_TTL = 30  # seconds

# A live frame (and its YOLO result) is shared by every viewer of one camera for LIVE_TTL seconds; while a new one
# is fetched, a viewer may still get the old one if it is younger than LIVE_MAX_AGE
LIVE_TTL = 2.0
LIVE_MAX_AGE = 10.0

# Target YOLO classes for traffic: 1: bicycle, 2: car, 3: motorcycle, 5: bus, 7: truck
VEHICLE_CLASSES = {1: 'motorcycles', 2: 'cars', 3: 'motorcycles', 5: 'trucks', 7: 'trucks'}

# Colors (BGR for OpenCV)
BOX_COLORS = {
    'cars': (220, 160, 50),       # Blueish/Cyan
    'motorcycles': (50, 180, 240), # Gold/Orange
    'trucks': (60, 80, 230),       # Crimson/Red
}

CLASS_THAI = {
    'cars': 'รถยนต์',
    'motorcycles': 'มอไซ',
    'trucks': 'บรรทุก/บัส'
}


# A scan cycle with fresh frames from fewer than this share of the cameras means the BMA site is down (no
# frames) or frozen (the same picture again). On Oct 1 2026 the whole site answered 404 from 10:19 on.
SOURCE_MIN_SHARE = 0.05


def _pixels_id(img):
    """Same id for the same picture: a frozen feed re-sends identical pixels, a live camera's clock overlay
    changes them every second even on an empty street."""
    return hashlib.md5(img.tobytes()).digest()


# A camera that sends the same picture this many scans in a row is frozen: it adds nothing to the counts
FROZEN_AFTER = 3


def frame_streak(prev_streak, is_new):
    """How many scans in a row a camera has sent the same picture: 0 when the picture is new."""
    return 0 if is_new else prev_streak + 1


def traffic_level(total):
    """The congestion band of one camera's vehicle count."""
    return 'free' if total <= 4 else 'moderate' if total <= 12 else 'heavy'


def count_vehicles(boxes):
    """(cars, motos, trucks, dets) from the detector's (cls, conf, x1, y1, x2, y2) boxes; other classes (people) are skipped."""
    cars = motos = trucks = 0
    dets = []
    for cls_id, conf, x1, y1, x2, y2 in boxes:
        category = VEHICLE_CLASSES.get(cls_id)
        if not category:
            continue
        if category == 'cars':
            cars += 1
        elif category == 'motorcycles':
            motos += 1
        elif category == 'trucks':
            trucks += 1
        dets.append({'class': category, 'name': CLASS_THAI.get(category, category), 'conf': round(conf, 2), 'box': [x1, y1, x2, y2]})
    return cars, motos, trucks, dets


def counted_cameras(latest, now_ts):
    """The cameras whose counts make the live numbers: status online, or a count from the last 30 minutes
    whatever the status, except frozen and offline cameras."""
    return [c for c in latest if c.get('status') == 'online'
            or (c.get('status') not in ('frozen', 'offline') and c.get('total', 0) > 0 and c.get('ts', 0) > now_ts - 1800)]


def bma_fetch_enabled(env=os.environ):
    """False only with BMA_FETCH=0: a second machine on our public IP (the Raspberry Pi test) then starts
    no scan cycles and no event feed, so BMA does not see double traffic and answer 429."""
    return flag_on(env, "BMA_FETCH")


class NoFetchSession:
    """BmaSession stand-in for BMA_FETCH=0: every snapshot fetch returns None without a request. Camera
    pages, streams and the patrols' check_now all fetch through scanner.session, so this one gate covers them."""

    def __init__(self, real):
        self._real = real

    def fetch_snapshot(self, camid, timeout=7.0):
        return None

    def __getattr__(self, name):
        return getattr(self._real, name)


class BmaScanner:
    """High-performance multi-threaded scanner that processes all BMA cameras with YOLO."""

    def __init__(self, detector=None, cameras_file=CAMERAS_FILE):
        self.detector = detector
        self.cameras_file = cameras_file
        self.fetch_enabled = bma_fetch_enabled()
        self.session = BmaSession() if self.fetch_enabled else NoFetchSession(BmaSession())
        self.db = BmaDatabase()
        # Hourly count cycles + every CSV under D:\Data (see bma_archive.py)
        self.archiver = CycleArchiver(self.db)
        self.archiver.run_forever()
        self.cameras = []
        self._load_cameras()
        self._init_analytics_cache()

        self.is_scanning = False
        self.thread = None
        self.lock = threading.Lock()
        self._live = {}   # (camid, annotate) -> {"lock", "at", "value"} of its live frame, see get_live_snapshot
        self._live_yolo = threading.Lock()   # live views of all BMA cameras put one frame at a time on the GPU

        # Stats
        self.current_index = 0
        self.total_cameras = len(self.cameras)
        self.last_scan_time = None
        self.last_scan_duration = 0.0
        self.cycle_count = 0
        # Is the BMA site giving us live pictures? Set after every cycle; see source_status()
        self._frame_ids = {}       # camid -> _pixels_id of its last frame
        self._same_frames = {}     # camid -> scans in a row with the same picture (see FROZEN_AFTER)
        raw = [os.path.join(RAW_DIR, f) for f in os.listdir(RAW_DIR) if f.endswith('.jpg')]
        self._last_fresh = max((os.path.getmtime(p) for p in raw), default=None)   # survives a restart
        self.source = {"state": "starting", "site": bma_site.host(), "frames_ok": None, "frames_new": None,
                       "last_frame_at": int(self._last_fresh) if self._last_fresh else None}
        # BMA answers slowly (~1.3 s a picture): 5 at a time with one session per camera (BmaSession)
        # scan the 574 cameras in ~2.5 min; the first cycle after a start binds every session (~10 min)
        self.download_workers = int(os.getenv("BMA_SCAN_WORKERS", "8"))
        # seconds from one cycle's start to the next: the helmet patrol checks each camera this often
        self.scan_interval = int(os.getenv("BMA_SCAN_INTERVAL", "180"))
        self.infer_lock = threading.Lock()
        self._last_tick_error = None   # last start_scan error printed, so a repeating one prints once
        # HelmetPatrol (helmet_service.py) / WrongWayPatrol (wrongway_service.py) set by the server:
        # both get every snapshot (+ its boxes)
        self.helmet = None
        self.wrongway = None
        # FloodCamWatch (flood_cam_service.py) set by the server: gets every raw snapshot
        self.flood = None

        # Auto background scan every scan_interval
        self.auto_scan_thread = threading.Thread(target=self._auto_scan_loop, daemon=True)
        if self.fetch_enabled:
            self.auto_scan_thread.start()
        else:
            log.info("BMA_FETCH=0: no fetching from BMA on this machine")

    def _detect(self, img):
        """(cls_id, conf, x1, y1, x2, y2) per vehicle. Shares the server's detector (tiled 2x2 on
        small frames, per-class thresholds); falls back to a local yolo26m when run standalone."""
        if self.detector and hasattr(self.detector, 'detect_boxes'):
            return self.detector.detect_boxes(img)
        from ultralytics import YOLO
        if not hasattr(self, '_local_model'):
            m_path = model_path('yolo26x.pt')
            if not os.path.exists(m_path):
                m_path = 'yolo26m.pt'   # stock name: ultralytics downloads it
            self._local_model = YOLO(m_path)
        r = self._local_model(img, conf=0.08, classes=[0, 1, 2, 3, 5, 7], imgsz=960, verbose=False)[0]
        return [(int(c), float(cf), int(x1), int(y1), int(x2), int(y2))
                for (x1, y1, x2, y2), cf, c in zip(r.boxes.xyxy.tolist(), r.boxes.conf.tolist(), r.boxes.cls.tolist())]

    def _load_cameras(self):
        """The refreshed live list when it can be read, else the list in config/."""
        for path in (LIVE_CAMERAS_FILE, self.cameras_file):
            if not os.path.exists(path):
                continue
            try:
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                self.cameras = data.get("items", [])
                self.total_cameras = len(self.cameras)
                log.info(f"Loaded {len(self.cameras)} BMA cameras from {path}")
                return
            except Exception as e:
                log.warning(f"Error loading cameras from {path}: {e}")

    def refresh_camera_list(self):
        """Read the camera list from the bmatraffic home page and, when it looks whole, make it the scanner's list.
        True when the list was replaced; any failure keeps the old list."""
        try:
            r = requests.get(bma_site.base(), headers={"User-Agent": bma_site.USER_AGENT}, timeout=30)
            fresh = parse_locations(r.content.decode("utf-8", errors="replace"))
            merged = merge_cameras(self.cameras, fresh)
            if merged is None:
                log.warning(f"Camera list refresh skipped: only {len(fresh)} cameras on the home page")
                return False
            new_ids = {c["camid"] for c in merged}
            old_ids = {str(c.get("camid")) for c in self.cameras}
            write_json_atomic(LIVE_CAMERAS_FILE, {
                "total": len(merged), "source": bma_site.base(),
                "updated_at": datetime.now().isoformat(timespec="seconds"), "items": merged,
            }, ensure_ascii=False, indent=1)
            with self.lock:
                self.cameras[:] = merged
                self.total_cameras = len(merged)
            self.db.prune_latest(new_ids)
            log.info(f"Camera list refreshed: {len(merged)} cameras, +{len(new_ids - old_ids)} "
                     f"-{len(old_ids - new_ids)}")
            return True
        except Exception as e:
            log.warning(f"Camera list refresh failed: {e}")
            return False

    def start_scan(self):
        if not self.fetch_enabled:
            return {"status": "disabled", "message": "BMA_FETCH=0: เครื่องนี้ไม่ดึงภาพจาก BMA"}
        with self.lock:
            if self.is_scanning:
                return {"status": "already_running", "message": "การสแกนกำลังทำงานอยู่"}
            self.is_scanning = True
            self.current_index = 0
            self.thread = threading.Thread(target=self._run_scan_cycle, daemon=True)
            try:
                self.thread.start()
            except Exception:
                self.is_scanning = False   # no cycle is running: the next tick may start one
                raise
            return {"status": "started", "total_cameras": self.total_cameras}

    def yolo_enabled(self):
        return bool(self.detector is None or getattr(self.detector, "models_loaded", lambda: True)())

    def get_status(self):
        with self.lock:
            pct = round((self.current_index / max(1, self.total_cameras)) * 100, 1)
            return {
                "is_scanning": self.is_scanning,
                "current_index": self.current_index,
                "total_cameras": self.total_cameras,
                "percent": pct,
                "cycle_count": self.cycle_count,
                "last_scan_time": self.last_scan_time,
                "last_scan_duration": round(self.last_scan_duration, 1),
                "source": dict(self.source),
            }

    def _auto_scan_loop(self):
        """Start a scan cycle every scan_interval, or as soon as the last one ends when it ran longer
        (a plain sleep between cycles skipped a whole turn after a long cycle: twice the time between frames)."""
        time.sleep(3.0) # wait for server start
        last_start = 0.0
        last_refresh = None
        while True:
            last_refresh = self._refresh_tick(last_refresh)
            last_start = self._scan_tick(last_start)
            time.sleep(5)

    def _refresh_tick(self, last_refresh):
        """One pass of the camera list schedule: refresh when due and no scan is running (a running scan could
        recreate a row the refresh pruned). Returns the new last_refresh; it is stamped only when a refresh ran.
        A failed refresh is stamped so that the next try comes after RETRY_SECONDS, not after a whole day."""
        due = last_refresh is None or time.time() - last_refresh >= REFRESH_SECONDS
        if not (self.fetch_enabled and due and not self.is_scanning):
            return last_refresh
        if self.refresh_camera_list():
            return time.time()
        return time.time() - REFRESH_SECONDS + RETRY_SECONDS

    def _scan_tick(self, last_start):
        """One pass of the scheduler: start a cycle if one is due. Returns the new last_start."""
        try:
            if not self.is_scanning and time.time() - last_start >= self.scan_interval:
                last_start = time.time()
                self.start_scan()
        except Exception as e:
            # Print only a new error: the same one would repeat every 5 s
            if str(e) != self._last_tick_error:
                self._last_tick_error = str(e)
                log_bma.warning(f"start_scan failed: {e}")
        return last_start

    def _run_scan_cycle(self):
        try:
            self._scan_cameras()
        except Exception as e:
            # last_scan_time and cycle_count stay as they were, so /healthz goes stale
            log_bma.warning(f"scan cycle failed: {e}")
        finally:
            self.is_scanning = False

    def _scan_cameras(self):
        t0 = time.time()
        log.info(f"Starting scan cycle #{self.cycle_count + 1} on {len(self.cameras)} cameras...")
        
        # We fetch and process cameras using worker thread pool
        cams = list(self.cameras)
        tally = {"ok": 0, "new": 0}   # cameras that sent a picture / a picture different from their last one

        # Run with ThreadPoolExecutor
        self.current_index = 0
        with ThreadPoolExecutor(max_workers=self.download_workers) as executor:
            futures = []
            for cam in cams:
                futures.append(executor.submit(self._process_camera, cam, tally))

            failed, first_error = 0, None
            for f in futures:
                try:
                    f.result()
                except Exception as e:
                    failed += 1
                    if failed == 1:
                        first_error = str(e)
            if failed:
                log_bma.warning(f"{failed} cameras failed this cycle, first: {first_error}")

        self.last_scan_duration = time.time() - t0
        self.last_scan_time = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        self.cycle_count += 1
        need = SOURCE_MIN_SHARE * max(1, len(cams))
        state = "down" if tally["ok"] < need else "frozen" if tally["new"] < need else "ok"
        if state != "ok":
            log.info(f"BMA site {state}: {tally['ok']} pictures, {tally['new']} new, from {len(cams)} cameras")
        if state == "down" and bma_site.failover():
            self.session.reset()
            log.info(f"BMA site moved: now reading {bma_site.base()}")
        self.source = {"state": state, "site": bma_site.host(), "frames_ok": tally["ok"], "frames_new": tally["new"],
                       "last_frame_at": int(self._last_fresh) if self._last_fresh else None}
        log.info(f"Finished scan cycle #{self.cycle_count} in {self.last_scan_duration:.1f}s")
        # Live snapshot CSVs (what every camera sees right now); cycle files are written by the archiver
        try:
            self.archiver.write_live_snapshot(self.db.get_all_latest())
        except Exception as e:
            log.warning(f"live snapshot export failed: {e}")

    def _note_frame(self, camid, img, tally):
        """Compare a camera's picture with its last one. True when the picture is new (a live camera)."""
        fid = _pixels_id(img)
        prev = self._frame_ids.get(camid)
        if prev is None:   # first frame since a restart: compare with the one kept on disk
            old = cv2.imread(os.path.join(RAW_DIR, f"{camid}.jpg"))
            prev = _pixels_id(old) if old is not None else None
        self._frame_ids[camid] = fid
        is_new = fid != prev
        with self.lock:
            tally["ok"] += 1
            if is_new:
                tally["new"] += 1
                self._last_fresh = time.time()
        return is_new

    def _process_camera(self, cam, tally):
        camid = cam['camid']
        try:
            raw_bytes = self.session.fetch_snapshot(camid)
            
            if not raw_bytes:
                # Offline
                self.db.update_camera_count(
                    cam, cars=0, motos=0, trucks=0, total=0,
                    level='free', status='offline', latency_ms=0.0, detections=[]
                )
                return

            # Decode
            arr = np.frombuffer(raw_bytes, np.uint8)
            img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
            if img is None:
                self.db.update_camera_count(
                    cam, cars=0, motos=0, trucks=0, total=0,
                    level='free', status='offline', latency_ms=0.0, detections=[]
                )
                return
            is_new = self._note_frame(camid, img, tally)
            save_raw_frame(camid, raw_bytes)
            # The same picture again and again is a frozen feed: no YOLO, and no counts until it changes
            streak = frame_streak(self._same_frames.get(camid, 0), is_new)
            self._same_frames[camid] = streak
            if streak >= FROZEN_AFTER:
                self.db.update_camera_count(
                    cam, cars=0, motos=0, trucks=0, total=0,
                    level='free', status='frozen', latency_ms=0.0, detections=[]
                )
                return
            if self.flood is not None:
                try:
                    self.flood.observe(cam, img)
                except Exception as e:  # noqa: BLE001 - flood watch is best effort
                    log.warning(f"flood watch failed on {camid}: {e}")

            # YOLO Inference (serialize via detector.model_lock if present)
            t_infer = time.time()
            infer_latency = 0.0
            
            try:
                # Tiled 2x2 inference on the small 352x288 BMA frames (see VehicleDetectorYOLO11x.infer)
                with self.infer_lock:
                    try:
                        boxes = self._detect(img)
                    except YoloOff:
                        # YOLO switched off: frames and flood watch above already ran; keep the last counts
                        return
                infer_latency = (time.time() - t_infer) * 1000.0
                if self.helmet is not None:
                    try:
                        self.helmet.observe(cam, img, boxes)
                    except Exception as e:  # noqa: BLE001 - patrol is best effort
                        log.warning(f"helmet patrol failed on {camid}: {e}")
                if self.wrongway is not None:
                    try:
                        self.wrongway.observe(cam, img, boxes)
                    except Exception as e:  # noqa: BLE001
                        log.warning(f"wrong-way patrol failed on {camid}: {e}")
                cars, motos, trucks, dets = count_vehicles(boxes)

                total = cars + motos + trucks
                
                level = traffic_level(total)

                # Draw annotated image
                annotated = self._annotate_snapshot(img, dets, cam, cars, motos, trucks, total, level)
                # Save annotated snapshot to cache
                out_path = os.path.join(CACHE_DIR, f"{camid}.jpg")
                cv2.imwrite(out_path, annotated, [cv2.IMWRITE_JPEG_QUALITY, 85])

                # Update database
                self.db.update_camera_count(
                    cam, cars, motos, trucks, total, level, 'online', infer_latency, dets
                )
            except Exception as e:
                log.warning(f"Error inferring camera {camid}: {e}")
        finally:
            with self.lock:
                self.current_index += 1

    def get_comparison(self, period="day", trusted=True):
        data = self.archiver.comparison(period=period)
        return data if trusted else public_comparison(data)

    def get_cycle_status(self):
        return self.archiver.status()

    def _annotate_snapshot(self, img, dets, cam, cars, motos, trucks, total, level):
        """Draw bounding boxes, counters, and location banner on the image."""
        draw_img = img.copy()
        h, w = draw_img.shape[:2]

        # Boxes in OpenCV; labels are Thai so they are drawn with PIL below (cv2.putText has no Thai glyphs)
        for d in dets:
            x1, y1, x2, y2 = d['box']
            cv2.rectangle(draw_img, (x1, y1), (x2, y2), BOX_COLORS.get(d['class'], (0, 255, 0)), 2)

        # Top overlay bar for camera title and counts
        cv2.rectangle(draw_img, (0, 0), (w, 34), (20, 20, 25), -1)
        
        # Traffic level indicator
        level_color = (80, 200, 100) if level == 'free' else ((60, 180, 240) if level == 'moderate' else (60, 60, 230))
        cv2.circle(draw_img, (14, 17), 6, level_color, -1)

        # Camera Code & Title
        title_text = f"{cam.get('camera_code', '')} | {cam.get('short_title', '')[:28]}"
        # Use English/ASCII fallback for OpenCV putText, or PIL for Thai
        try:
            pil_im = Image.fromarray(cv2.cvtColor(draw_img, cv2.COLOR_BGR2RGB))
            draw = ImageDraw.Draw(pil_im)
            font = font_bold = _label_font(13)

            # Box labels (PIL works in RGB; BOX_COLORS are BGR)
            for d in dets:
                x1, y1 = d['box'][:2]
                label = f"{d['name']} {int(d['conf'] * 100)}%" if d['conf'] >= 0.5 else d['name']   # unsure: no number
                b, g, r_ = BOX_COLORS.get(d['class'], (0, 255, 0))
                tw = int(draw.textlength(label, font=font))
                ty = max(0, y1 - 16)
                draw.rectangle((x1, ty, x1 + tw + 6, ty + 16), fill=(r_, g, b))
                draw.text((x1 + 3, ty + 1), label, font=font, fill=(255, 255, 255))

            # Title, cut so it never runs into the counters on the right
            count_str = f"รวม {total} · รถยนต์ {cars} · มอไซ {motos} · บรรทุก {trucks}"
            cw = int(draw.textlength(count_str, font=font))
            avail = w - cw - 40
            # One character off at a time. It stops at "…" alone: "…"[:-2] + "…" is "…" again, so the old loop
            # spun forever (holding the GIL) whenever the counters left less room than the "…" itself.
            while len(title_text) > 1 and draw.textlength(title_text, font=font_bold) > avail:
                title_text = title_text.rstrip('…')[:-1] + '…'
            if draw.textlength(title_text, font=font_bold) > avail:
                title_text = ''
            draw.text((26, 8), title_text, font=font_bold, fill=(240, 240, 250))
            
            # Counters on right
            draw.text((w - cw - 8, 8), count_str, font=font, fill=(255, 255, 255))
            
            draw_img = cv2.cvtColor(np.array(pil_im), cv2.COLOR_RGB2BGR)
        except Exception:
            pass

        return draw_img

    def _init_analytics_cache(self):
        self._analytics_lock = threading.Lock()
        self._analytics = None
        self._analytics_at = 0.0

    def get_analytics(self):
        """Cached for ANALYTICS_TTL seconds; only one thread rebuilds while the others wait for it."""
        if self._analytics is not None and time.monotonic() - self._analytics_at < ANALYTICS_TTL:
            return self._analytics
        with self._analytics_lock:
            if self._analytics is not None and time.monotonic() - self._analytics_at < ANALYTICS_TTL:
                return self._analytics
            try:
                result = self._build_analytics()
            except Exception:
                if self._analytics is not None:
                    return self._analytics  # keep serving the last good result
                raise
            self._analytics = result
            self._analytics_at = time.monotonic()
            return result

    def _build_analytics(self):
        """Generate comprehensive Data Analysis on the counted vehicle data."""
        latest_cams = self.db.get_all_latest()
        total_cameras = len(self.cameras)
        
        now_ts = int(time.time())
        online_cams = counted_cameras(latest_cams, now_ts)
        if self.source["state"] in ("down", "frozen") or not self.yolo_enabled():
            # an offline camera keeps its last counts and gets a new ts every cycle, so with the site down the
            # rule above still counted 539 cameras with the morning's traffic as live
            online_cams = []
        offline_cams = [c for c in latest_cams if c not in online_cams]
        
        total_cars = sum(c.get('cars', 0) for c in online_cams)
        total_motos = sum(c.get('motorcycles', 0) for c in online_cams)
        total_trucks = sum(c.get('trucks', 0) for c in online_cams)
        total_vehicles = total_cars + total_motos + total_trucks

        # Congestion counts
        free_cams = [c for c in online_cams if c.get('level') == 'free']
        mod_cams = [c for c in online_cams if c.get('level') == 'moderate']
        heavy_cams = [c for c in online_cams if c.get('level') == 'heavy']

        # Same set the counts come from: status 'online' OR counted in the last 30 min. Counting only
        # status == 'online' gave 1 camera against 300+ counted ones, so free_pct came out as 22400%.
        online_count = len(online_cams)
        free_pct = round((len(free_cams) / max(1, online_count)) * 100, 1)
        mod_pct = round((len(mod_cams) / max(1, online_count)) * 100, 1)
        heavy_pct = round((len(heavy_cams) / max(1, online_count)) * 100, 1)

        # Vehicle type shares
        cars_pct = round((total_cars / max(1, total_vehicles)) * 100, 1)
        motos_pct = round((total_motos / max(1, total_vehicles)) * 100, 1)
        trucks_pct = round((total_trucks / max(1, total_vehicles)) * 100, 1)

        # Top 15 Most Congested Cameras
        top_congested = sorted(online_cams, key=lambda x: x.get('total', 0), reverse=True)[:15]

        # Top 10 Clear / Free Flow Cameras
        top_free = sorted(online_cams, key=lambda x: x.get('total', 0))[:10]

        # District aggregation
        district_data = {}
        for c in online_cams:
            dist = c.get('district') or 'กรุงเทพมหานคร'
            if dist not in district_data:
                district_data[dist] = {
                    'district': dist,
                    'cameras': 0,
                    'cars': 0,
                    'motorcycles': 0,
                    'trucks': 0,
                    'total': 0,
                    'heavy_count': 0
                }
            district_data[dist]['cameras'] += 1
            district_data[dist]['cars'] += c.get('cars', 0)
            district_data[dist]['motorcycles'] += c.get('motorcycles', 0)
            district_data[dist]['trucks'] += c.get('trucks', 0)
            district_data[dist]['total'] += c.get('total', 0)
            if c.get('level') == 'heavy':
                district_data[dist]['heavy_count'] += 1

        districts_list = list(district_data.values())
        for d in districts_list:
            d['avg_vehicles'] = round(d['total'] / max(1, d['cameras']), 1)
        districts_list.sort(key=lambda x: x['total'], reverse=True)

        # Road aggregation
        road_data = {}
        for c in online_cams:
            r = c.get('road') or c.get('title')
            if r not in road_data:
                road_data[r] = {'road': r, 'cameras': 0, 'total': 0, 'level': 'free'}
            road_data[r]['cameras'] += 1
            road_data[r]['total'] += c.get('total', 0)
        
        roads_list = list(road_data.values())
        for r in roads_list:
            r['avg_vehicles'] = round(r['total'] / max(1, r['cameras']), 1)
            r['level'] = 'heavy' if r['avg_vehicles'] > 12 else ('moderate' if r['avg_vehicles'] >= 5 else 'free')
        roads_list.sort(key=lambda x: x['total'], reverse=True)

        # Hourly history
        hourly_history = self.db.get_history_summary(hours=24)

        return {
            "summary": {
                "total_cameras": total_cameras,
                "online_cameras": online_count,
                "offline_cameras": len(offline_cams),
                "total_vehicles": total_vehicles,
                "cars": total_cars,
                "cars_pct": cars_pct,
                "motorcycles": total_motos,
                "motorcycles_pct": motos_pct,
                "trucks": total_trucks,
                "trucks_pct": trucks_pct,
                "avg_per_camera": round(total_vehicles / max(1, online_count), 1),
                "congestion": {
                    "free_count": len(free_cams),
                    "free_pct": free_pct,
                    "moderate_count": len(mod_cams),
                    "moderate_pct": mod_pct,
                    "heavy_count": len(heavy_cams),
                    "heavy_pct": heavy_pct
                }
            },
            "top_congested": top_congested,
            "top_free": top_free,
            "districts": districts_list,
            "major_roads": roads_list[:20],
            "hourly_trends": hourly_history,
            "scan_status": {**self.get_status(), "yolo_enabled": self.yolo_enabled()}
        }

    def process_image_and_detect(self, cam, raw_bytes):
        """Runs YOLO on raw image bytes, returns (annotated_jpeg_bytes, stats_dict)."""
        if not raw_bytes:
            return None, None
        try:
            arr = np.frombuffer(raw_bytes, np.uint8)
            img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
            if img is None:
                return None, None

            cars, motos, trucks, dets = count_vehicles(self._detect(img))

            total = cars + motos + trucks
            level = traffic_level(total)
            annotated = self._annotate_snapshot(img, dets, cam, cars, motos, trucks, total, level)
            ret, jpeg = cv2.imencode('.jpg', annotated, [cv2.IMWRITE_JPEG_QUALITY, 85])
            if not ret:
                return None, None
            
            stats = {
                'cars': cars,
                'motorcycles': motos,
                'trucks': trucks,
                'total': total,
                'level': level,
                'timestamp': time.time(),
                'detections': dets
            }
            return jpeg.tobytes(), stats
        except YoloOff:
            return raw_bytes, None      # YOLO off: live views show the plain frame, nothing to log per frame
        except Exception as e:
            get_logger("BMA Detect Error").warning(f"{e}")
            return None, None

    def get_live_snapshot(self, camid: str, annotate: bool = True):
        """A live frame of a BMA camera (with its YOLO result when annotate). The viewers of one camera share it:
        one fetch per LIVE_TTL, and while a fetch runs the others get the old frame if it is younger than LIVE_MAX_AGE."""
        cam = next((c for c in self.cameras if str(c.get('camid')) == str(camid)), None)
        if not cam:
            return None, None
        with self.lock:   # held only to find or create the slot
            slot = self._live.setdefault((str(camid), annotate), {"lock": threading.Lock(), "at": float("-inf"), "value": (None, None)})
        lock = slot["lock"]
        if not lock.acquire(blocking=False):
            # never wait: a slow BMA site would hold a thread of the shared pool for up to 45 s
            if time.monotonic() - slot["at"] < LIVE_MAX_AGE:
                return slot["value"]
            return None, None
        try:
            if time.monotonic() - slot["at"] < LIVE_TTL:   # the wait may have ended with a fresh frame
                return slot["value"]
            slot["value"] = self._fetch_live(cam, camid, annotate)
            slot["at"] = time.monotonic()
            return slot["value"]
        finally:
            lock.release()

    def _fetch_live(self, cam, camid, annotate):
        raw = self.session.fetch_snapshot(str(camid), timeout=7.0)
        if raw:
            save_raw_frame(camid, raw)
        if raw and annotate:
            with self._live_yolo:   # one live frame at a time on the GPU; the fetch above stays outside
                jpeg_bytes, stats = self.process_image_and_detect(cam, raw)
            if jpeg_bytes:
                return jpeg_bytes, stats
            return raw, None
        return raw, None
