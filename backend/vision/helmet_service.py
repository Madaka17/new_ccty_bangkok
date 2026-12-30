"""
Helmet patrol over every BMA camera: capture each motorcycle, ask a vision agent whether the rider
wears a helmet, keep the evidence of every rider without one on the data drive.

Flow (per camera, once per BMA scan cycle, every 3 min by BMA_SCAN_INTERVAL, or on demand via check_now):
    snapshot -> YOLO boxes (shared with BmaScanner) -> motorcycle boxes tall enough to see a head
    -> crop (+margin, upscaled) saved to cache/helmet/<id>.jpg ("captures")
    -> optional local YOLO26x helmet detector (helmet_det.pt from train_helmet_det.py):
         helmet only  -> verdict "helmet" with no API call
         no_helmet    -> the agent confirms it (agent over budget or not answering: pending, asked again later)
         nothing seen -> the agent decides
    -> optional two-step check on this machine (HELMET_LLM_MODEL + HELMET_LLM2_MODEL, off when either is unset):
         model 1 looks at every crop; its "no helmet" waits as 'suspect'
         model 2 looks at the suspects in batches (both models do not fit the GPU together)
         both say no helmet -> pending: a filter only, the helmet agent below must confirm it (else it waits)
         they disagree -> the helmet agent below decides, else unclear
    -> helmet agent (the Qwen vision model behind VISION_LLM_*): JSON {riders, no_helmet, confidence, note_th}
       (no provider, over budget or no answer: the crop is kept as 'unchecked')
    -> verdict no_helmet (confidence >= HELMET_MIN_CONF): full frame with a red box + the crop are
       written to <HELMET_ARCHIVE_DIR>/<YYYY-MM-DD>/<camid>_<HHMMSS>.jpg (+ _crop.jpg) and one row
       goes to helmet.csv there.

Everything is logged in the `helmet_checks` table of vehicle_counts.db and served by /api/helmet/*.
The API budget is bounded: at most HELMET_PATROL_MAX_PER_HOUR agent calls, HELMET_PATROL_PER_CAM
crops per camera per cycle and one visit per camera every HELMET_PATROL_COOLDOWN seconds.
Assistive log, not an enforcement record: confidence and both images are kept for a person to check.
"""
import base64
import json
import os
import queue
import threading
import time
from datetime import datetime

import cv2
import numpy as np
import requests

from backend.core import local_llm
from backend.core.hourly_budget import HourlyBudget

from backend.core.instance import DEFAULT_BMA_DATA_DIR
from backend.core.instance import model_path  # weights/ first, then the project root
from backend.core.instance import DATA_DIR   # cache / db root: instances/production, or instances/test for the test server
from backend.vision.remote_yolo import is_remote, load_yolo, weights_available
from backend.vision.yolo_switch import YoloOff
from backend.vision.patrol_common import Patrol, PatrolStore, AGENT_BACKOFF_S, CACHE_KEEP_H, RATE_BACKOFF_S, archive_evidence
from backend.vision.frame_utils import fingerprint, iou, safe_id, safe_name, same_scene, write_jpeg
from backend.core.log import get_logger

log = get_logger("Helmet")
CACHE_DIR = os.path.join(DATA_DIR, "cache", "helmet")
ARCHIVE_DIR = os.getenv("HELMET_ARCHIVE_DIR", os.path.join(os.getenv("BMA_DATA_DIR", DEFAULT_BMA_DATA_DIR), "helmet"))
LOCAL_DET_PATH = model_path(os.getenv("HELMET_DET", "helmet_det.pt"))
AGENT_TIMEOUT_MS = 40000

MOTO_CLASS = 3                    # COCO motorcycle
MIN_BOX_H = int(os.getenv("HELMET_PATROL_MIN_H", "26"))     # px on the 352x288 BMA frame
MIN_BOX_CONF = 0.35
CROP_MARGIN = 0.35
CROP_MIN_SIDE = 320               # upscale crops so the agent sees a head, not 6 pixels
PER_CAM = int(os.getenv("HELMET_PATROL_PER_CAM", "2"))
COOLDOWN = float(os.getenv("HELMET_PATROL_COOLDOWN", "180"))
MAX_PER_HOUR = int(os.getenv("HELMET_PATROL_MAX_PER_HOUR", "240"))
HELMET_MIN_CONF = 0.7
LOCAL_DET_CONF = 0.5
# Two-step check: each client reads HELMET_LLM_* / HELMET_LLM2_* (URL, MODEL, API_KEY, ...), see local_llm.Client
TWO_STEP = ([local_llm.Client("HELMET_LLM"), local_llm.Client("HELMET_LLM2")]
            if os.getenv("HELMET_LLM_MODEL") and os.getenv("HELMET_LLM2_MODEL") else [])
REPLY_SCHEMA = {"type": "object", "required": ["riders", "no_helmet", "confidence", "note_th"],
                "properties": {"riders": {"type": "integer"}, "no_helmet": {"type": "integer"},
                               "confidence": {"type": "number"}, "note_th": {"type": "string"}}}
SECOND_EVERY_S = 600              # how often waiting suspects go to model 2: a swap costs ~16 s of GPU, production makes 3,000+ crops/h
SECOND_BATCH = 100
TWO_STEP_PAUSE_S = 60             # a model that is down or behind gets no calls for this long
TWO_STEP_MAX_QUEUE = 500          # frames wait in memory: past this, skip the model
WORKERS = int(os.getenv("HELMET_PATROL_WORKERS", "4"))   # Qwen calls are network-bound
VERDICT_TH = {"pending": "รอตรวจ", "helmet": "สวมหมวก", "no_helmet": "ไม่สวมหมวกกันน็อก", "unclear": "มองไม่ชัด", "unchecked": "ไม่ได้ตรวจ", "suspect": "น่าสงสัย รอตรวจซ้ำ", "error": "ตรวจไม่สำเร็จ"}

AGENT_PROMPT = (
    "You are the helmet-compliance agent of the Bangkok traffic control room. You receive one crop "
    "from a low-resolution street CCTV camera showing one motorcycle, usually with a rider and possibly "
    "passengers. Decide for each person on the motorcycle whether they wear a motorcycle helmet. "
    "Answer ONLY with JSON: "
    '{"riders": <number of people on the motorcycle>, "no_helmet": <number of them clearly NOT wearing a helmet>, '
    '"confidence": <0..1 that your no_helmet count is right>, "note_th": "<one short Thai sentence describing what you see>"}. '
    "Rules: a cap, hood, hijab, hair or a helmet carried on the arm is NOT a worn helmet. If the heads are not "
    "clearly visible (too small, blurred, dark, cut off, or the object is not a motorcycle) set no_helmet to 0 "
    "and confidence below 0.5. Never guess."
)


def _server_down(e):
    """The model server is down or behind (connection, timeout, 5xx, 404, 429, no free slot). Anything else is about one picture."""
    if isinstance(e, requests.HTTPError):
        code = e.response.status_code if e.response is not None else 0
        return code >= 500 or code in (404, 429)
    if isinstance(e, (requests.ConnectionError, requests.Timeout, ConnectionError, TimeoutError)):
        return True
    return isinstance(e, RuntimeError) and "no free slot" in str(e)


class HelmetPatrol(Patrol):
    table, api, bad_verdict = "helmet_checks", "/api/helmet", "no_helmet"
    today_verdicts = ("helmet", "no_helmet", "unchecked")
    verdict_th = VERDICT_TH
    log = log
    _confirm_lock = threading.RLock()   # check-then-write on one row: a person's verdict against the AI's, or two clicks

    @property
    def cache_dir(self):
        return CACHE_DIR

    @property
    def archive_dir(self):
        return ARCHIVE_DIR

    @property
    def cooldown(self):
        return COOLDOWN

    @property
    def per_camera(self):
        return PER_CAM

    def __init__(self, db_path, vision=None, scanner=None, load_models=True):
        """vision: IncidentManager-like object with .provider/.client. scanner: BmaScanner (for check_now)."""
        self.db_path = db_path
        self.vision = vision
        self.scanner = scanner
        self.lock = threading.Lock()
        self._open_store()
        self._last_visit = {}         # camid -> ts
        self._last_frame = {}         # camid -> fingerprint of the last snapshot we captured from
        self._last_boxes = {}         # camid -> [(x1,y1,x2,y2), ...] captured last time (parked / frozen bikes)
        self._budget = HourlyBudget(MAX_PER_HOUR)   # agent calls in the last hour
        self._queue = queue.Queue()
        self.last_check = 0
        self.agent_error = None       # {"ts", "message"} after a quota/auth failure; calls pause AGENT_BACKOFF_S
        os.makedirs(CACHE_DIR, exist_ok=True)
        self._init_db()
        self.local_det = None
        self._det_lock = threading.Lock()
        self._two_step_lock = threading.Lock()  # one local model at a time: a swap costs seconds
        self._two_step_paused_until = 0.0       # time.monotonic(); set when a model server fails
        self._two_step_down = False             # no good reply since a server failure: one probe at a time
        self._switched_off = not load_models    # YOLO off: no AI calls on leftovers either
        if load_models:
            self.load_models()
        for _ in range(WORKERS):
            threading.Thread(target=self._worker, daemon=True).start()
        threading.Thread(target=self._cleanup_loop, daemon=True).start()
        # Captures left "pending" by a restart (the in-memory queue is gone): run them again
        threading.Thread(target=self._resume_pending, daemon=True).start()
        if TWO_STEP:
            threading.Thread(target=self._second_loop, daemon=True).start()
        log.info(f"agent: {self.provider() or 'off'} · archive: {ARCHIVE_DIR}")

    # ------------------------------------------------------------ models (YOLO switch)
    def load_models(self):
        """Load the local helmet detector. No-op when it is already loaded."""
        with self._det_lock:
            if self.local_det is not None:
                return
        det = None
        if weights_available(LOCAL_DET_PATH):
            try:
                det = load_yolo(LOCAL_DET_PATH)
                if not is_remote(det):
                    det(np.zeros((320, 320, 3), dtype=np.uint8), verbose=False)
                log.info(f"local detector loaded: {LOCAL_DET_PATH} {det.names}")
            except Exception as e:  # noqa: BLE001
                log.warning(f"local detector failed to load: {e}")
                det = None
        with self._det_lock:
            if self.local_det is None:
                self.local_det = det
        self._switched_off = False

    def unload_models(self):
        self._switched_off = True
        with self._det_lock:
            self.local_det = None

    def models_loaded(self):
        return self.local_det is not None

    # ------------------------------------------------------------ storage
    def _open_store(self):
        self._store = PatrolStore(self.db_path, "helmet_checks", """
        CREATE TABLE IF NOT EXISTS helmet_checks (
            id          TEXT PRIMARY KEY,
            ts          INTEGER NOT NULL,
            camid       TEXT NOT NULL,
            title       TEXT,
            district    TEXT,
            box         TEXT,               -- [x1,y1,x2,y2] on the frame
            verdict     TEXT NOT NULL,      -- pending | suspect | helmet | no_helmet | unclear | unchecked | error
            source      TEXT,               -- local | two-step | qwen | gemini | claude | human (a person, see confirm)
            riders      INTEGER,
            no_helmet   INTEGER,
            confidence  REAL,
            note        TEXT,
            archive     TEXT                -- evidence frame on the data drive when no_helmet
        )""",
                                  "CREATE INDEX IF NOT EXISTS helmet_checks_ts ON helmet_checks(ts)", self.lock)

    def _by_person(self, hid):
        return (self._row(hid) or {}).get("source") == "human"

    def _update(self, rid, **fields):
        """Every AI verdict is written here: one that comes in after a person's is dropped."""
        with self._confirm_lock:
            if fields.get("source") == "human" or not self._by_person(rid):
                super()._update(rid, **fields)

    # ------------------------------------------------------------ paths
    @staticmethod
    def crop_path(hid):
        return os.path.join(CACHE_DIR, f"{safe_id(hid)}.jpg")

    @staticmethod
    def frame_path(hid):
        return os.path.join(CACHE_DIR, f"{safe_id(hid)}_frame.jpg")

    def evidence_path(self, hid):
        """The picture a pending check still needs: the crop."""
        return self.crop_path(hid)

    def provider(self):
        return "qwen" if local_llm.vision.enabled() else None

    def enabled(self):
        return self.provider() is not None or self.local_det is not None or bool(TWO_STEP)

    # ------------------------------------------------------------ capture (called from the scanner)
    def observe(self, cam, frame, boxes, force=False):
        """Pick the motorcycles worth a look in this snapshot and queue them. Returns capture ids."""
        if not self.enabled():
            return []
        camid = str(cam.get("camid"))
        now = time.time()
        if not force and now - self._last_visit.get(camid, 0) < COOLDOWN:
            return []
        motos = [(x1, y1, x2, y2, conf) for cls_id, conf, x1, y1, x2, y2 in boxes
                 if cls_id == MOTO_CLASS and conf >= MIN_BOX_CONF and (y2 - y1) >= MIN_BOX_H]
        if not motos:
            return []
        # Frozen feed (BMA keeps serving the same frame): same picture as last time -> nothing new to check
        fp = fingerprint(frame)
        if not force and same_scene(fp, self._last_frame.get(camid)):
            return []
        # A bike standing in the same spot as last capture (parked, or a stuck frame) is not a new rider
        prev = self._last_boxes.get(camid, [])
        motos = [m for m in motos if not any(iou(m[:4], pb) >= 0.6 for pb in prev)]
        if not motos:
            self._last_frame[camid] = fp
            return []
        self._last_visit[camid] = now
        self._last_frame[camid] = fp
        motos.sort(key=lambda b: -(b[3] - b[1]))
        h, w = frame.shape[:2]
        ids = []
        for n, (x1, y1, x2, y2, conf) in enumerate(motos[:PER_CAM]):
            mx, my = int((x2 - x1) * CROP_MARGIN), int((y2 - y1) * CROP_MARGIN)
            # extra room above: the head sits over the top of the motorcycle box
            cx1, cy1, cx2, cy2 = max(0, x1 - mx), max(0, y1 - my * 2), min(w, x2 + mx), min(h, y2 + my)
            crop = frame[cy1:cy2, cx1:cx2]
            if crop.size == 0:
                continue
            scale = max(1.0, CROP_MIN_SIDE / max(crop.shape[:2]))
            if scale > 1.0:
                crop = cv2.resize(crop, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
            hid = f"{safe_name(camid)}-{int(now)}-{n}"
            write_jpeg(self.crop_path(hid), crop)
            marked = frame.copy()
            cv2.rectangle(marked, (x1, y1), (x2, y2), (0, 0, 255), 2)
            write_jpeg(self.frame_path(hid), marked, 85)
            self._insert((hid, int(now), camid, cam.get("title") or cam.get("short_title") or camid, cam.get("district"),
                          json.dumps([x1, y1, x2, y2]), "pending", None, None, None, None, None, None))
            self._queue.put((hid, camid, cam, crop, marked))
            ids.append(hid)
        self._last_boxes[camid] = [m[:4] for m in motos[:PER_CAM]]
        return ids

    def check_now(self, camid):
        """Fetch a fresh snapshot of one camera and run the patrol on it regardless of cooldown."""
        if not self.scanner:
            return {"ok": False, "error": "no scanner"}
        cam = self._camera(camid)
        if not cam:
            return {"ok": False, "error": "unknown camera"}
        img, err = self._fresh_snapshot(camid)
        if err:
            return {"ok": False, "error": err}
        try:
            with self.scanner.infer_lock:
                boxes = self.scanner._detect(img)
        except YoloOff:
            return {"ok": False, "error": "YOLO ปิดอยู่"}
        motos = sum(1 for b in boxes if b[0] == MOTO_CLASS)
        usable = sum(1 for b in boxes if b[0] == MOTO_CLASS and b[1] >= MIN_BOX_CONF and (b[5] - b[3]) >= MIN_BOX_H)
        ids = self.observe(cam, img, boxes, force=True)
        if ids:
            msg = f"จับภาพมอไซ {len(ids)} คัน ส่งให้ AI ตรวจแล้ว"
        elif usable:
            msg = f"เห็นมอไซ {usable} คัน แต่เป็นคันเดิมตำแหน่งเดิม (ภาพกล้องไม่เปลี่ยน) ไม่จับซ้ำ"
        elif motos:
            msg = f"เห็นมอไซ {motos} คัน แต่เล็กเกินกว่าจะเห็นหมวก"
        else:
            msg = "ไม่พบมอไซในภาพตอนนี้"
        return {"ok": True, "camid": str(camid), "motorcycles": motos, "captures": ids, "message": msg}

    # ------------------------------------------------------------ analysis
    def _local_verdict(self, crop):
        """(verdict, conf) from the YOLO26x helmet detector, or None when it sees no head at all."""
        with self._det_lock:
            det = self.local_det
            if det is None:
                return None
            r = det(crop, imgsz=640, conf=0.25, verbose=False)[0]
        best = {}
        for c, cf in zip(r.boxes.cls.tolist(), r.boxes.conf.tolist()):
            name = r.names[int(c)]
            best[name] = max(best.get(name, 0.0), float(cf))
        if not best:
            return None
        if best.get("no_helmet", 0) >= LOCAL_DET_CONF:
            return "no_helmet", best["no_helmet"]
        if best.get("helmet", 0) >= LOCAL_DET_CONF:
            return "helmet", best["helmet"]
        return None

    def _analyse(self, hid, camid, cam, crop, marked, agent="auto"):
        """agent: auto (two-step if set, else the AI agent when budget allows) | cloud (the AI agent, forced) | local (helmet detector only)
        | check (two-step, also with YOLO off), the last three from reanalyse."""
        now = time.time()
        if agent == "auto" and self._by_person(hid):
            return
        if agent == "auto" and self._awaits_agent(hid):     # both local models already said no helmet: only the agent settles it
            if not self._switched_off:
                self._ask_agent(hid, camid, cam, crop, marked, None, "auto", keep=True)
            return
        try:
            local = self._local_verdict(crop)
        except YoloOff:
            return      # the Pi's AI worker is down: the row stays pending, as with YOLO off
        if agent == "local":
            self._settle_local(hid, camid, cam, crop, marked, local)
            self.last_check = int(now)
            return
        if agent in ("auto", "check") and local and local[0] == "helmet":
            self._update(hid, verdict="helmet", source="local", riders=1, no_helmet=0, confidence=round(local[1], 2),
                         note=f"AI ของระบบเห็นหมวกกันน็อก (มั่นใจ {local[1]:.0%})")
            self.last_check = int(now)
            return
        if agent == "auto" and self._switched_off:
            return      # YOLO off: the row stays pending, no AI call until it is switched on again
        if TWO_STEP and agent in ("auto", "check") and self._first_check(hid, crop):
            self.last_check = int(now)
            return
        if agent == "check":
            self._update(hid, verdict="unchecked", note="โมเดลตรวจหมวกในเครื่องไม่ตอบ")
            return
        self._ask_agent(hid, camid, cam, crop, marked, local, agent)

    # ------------------------------------------------------------ two-step check
    def _awaits_agent(self, hid):
        row = self._row(hid)
        return bool(row) and row["verdict"] == "pending" and row["source"] == "two-step"

    def _look(self, client, crop):
        """(verdict, riders, no_helmet, confidence, note) from one local model."""
        jpeg = cv2.imencode(".jpg", crop, [cv2.IMWRITE_JPEG_QUALITY, 90])[1].tobytes()
        image = "data:image/jpeg;base64," + base64.b64encode(jpeg).decode("ascii")
        # Prompt beside the image and a fixed JSON shape: faster than look()'s system prompt on both 4B models, and
        # fewer missed riders (35 labelled crops, 2026-12-28)
        v = self._reply_json(client.chat([{"role": "user", "content": [{"type": "image_url", "image_url": {"url": image}},
                                                                       {"type": "text", "text": AGENT_PROMPT}]}],
                                         max_tokens=300, temperature=0, json_schema=REPLY_SCHEMA, timeout=60))
        riders, bad, conf = int(v.get("riders") or 0), int(v.get("no_helmet") or 0), float(v.get("confidence") or 0)
        verdict = "unclear" if conf < HELMET_MIN_CONF or riders < 1 else "no_helmet" if bad > 0 else "helmet"
        return verdict, riders, bad, round(conf, 2), (v.get("note_th") or "").strip()[:300]

    def _two_step_paused(self):
        return time.monotonic() < self._two_step_paused_until

    def _two_step_failed(self, e, which):
        """True when the model server is down or behind: the model pauses. Anything else spoils this picture only."""
        if not _server_down(e):
            log.warning(f"two-step {which} failed on this picture: {str(e)[:160]}")
            return False
        if not self._two_step_paused():     # once per pause, not per crop
            log.warning(f"two-step {which} down, paused {TWO_STEP_PAUSE_S}s: {str(e)[:160]}")
        self._two_step_paused_until = time.monotonic() + TWO_STEP_PAUSE_S
        self._two_step_down = True
        return True

    def _first_check(self, hid, crop):
        """Model 1 on one crop. False when it gave no usable answer, so the caller goes on without it."""
        if self._two_step_paused() or self._queue.qsize() > TWO_STEP_MAX_QUEUE:   # a slow model must not grow the queue
            return False
        try:
            if self._two_step_down and self._two_step_lock.locked():   # the probe after a pause runs: don't queue behind it
                return False
            with self._two_step_lock:
                if self._two_step_paused():     # the workers queued on the lock: none of them waits out a pause
                    return False
                verdict, riders, bad, conf, note = self._look(TWO_STEP[0], crop)
                self._two_step_down = False
        except Exception as e:  # noqa: BLE001 - model server down, or a reply that is not JSON
            self._two_step_failed(e, "model 1")
            return False
        self._update(hid, verdict="suspect" if verdict == "no_helmet" else verdict, source="two-step",
                     riders=riders, no_helmet=bad, confidence=conf, note=note)
        return True

    def _second_pass(self):
        """Model 2 on the waiting suspects, oldest first. Returns how many rows it settled: a full batch means more may wait."""
        if self._two_step_paused():
            return 0
        conn = self._db()
        rows = [dict(r) for r in conn.execute(
            "SELECT * FROM helmet_checks WHERE ts >= ? AND verdict = 'suspect' ORDER BY ts LIMIT ?",
            (int(time.time() - CACHE_KEEP_H * 3600), SECOND_BATCH))]
        conn.close()
        looked = []
        with local_llm.local_turn:      # flood calls on the same GPU wait for the batch (one model fits at a time)
            with self._two_step_lock:       # the whole batch on one model
                if self._two_step_paused():
                    return 0
                for r in rows:
                    crop = self._read_crop(r["id"])
                    if crop is None:            # cache gone or unreadable: settled, and it must not block the batch
                        looked.append((r, None, ("unclear", r["riders"], r["no_helmet"], 0.0, "ภาพนี้ไม่มีในแคชแล้ว")))
                        continue
                    try:
                        looked.append((r, crop, self._look(TWO_STEP[1], crop)))
                        self._two_step_down = False
                    except Exception as e:  # noqa: BLE001 - a server failure ends the batch, anything else is this picture
                        if self._two_step_failed(e, "model 2"):
                            break               # the rest wait for the next pass
                        looked.append((r, crop, ("unclear", r["riders"], r["no_helmet"], 0.0, str(e)[:200])))
        for r, crop, (verdict, riders, bad, conf, note) in looked:
            self._settle_second(r, crop, verdict, riders, bad, conf, note)
        return len(looked)

    def _read_crop(self, hid):
        path = self.crop_path(hid)
        if not os.path.exists(path):
            return None
        try:
            return cv2.imdecode(np.fromfile(path, np.uint8), cv2.IMREAD_COLOR)   # None when not a picture
        except cv2.error:
            return None

    def _settle_second(self, r, crop, verdict, riders, bad, conf, note):
        hid, camid = r["id"], r["camid"]
        if self._row(hid)["verdict"] != "suspect":     # an operator reanalysed it while the batch ran: that verdict stands
            return
        if crop is None:
            self._update(hid, verdict="unclear", source="two-step", note=note)
            return
        cam = self._camera(camid, r)
        frame_p = self.frame_path(hid)
        marked = cv2.imdecode(np.fromfile(frame_p, np.uint8), cv2.IMREAD_COLOR) if os.path.exists(frame_p) else crop
        if verdict == "no_helmet":      # both models agree: a filter only, the paid agent confirms before any evidence
            self._update(hid, verdict="pending", source="two-step", riders=riders, no_helmet=bad,
                         confidence=round(min(conf, r["confidence"]), 2),
                         note=(note + " · " if note else "") + "รอ AI ยืนยัน")
        else:
            self._update(hid, verdict="unclear", source="two-step", note="โมเดลในเครื่องสองตัวเห็นไม่ตรงกัน")
        now = time.time()
        if not self._switched_off and self.provider() and self._budget_ok(now):
            self._ask_agent(hid, camid, cam, crop, marked, None, "auto", keep=True)

    def _second_loop(self):
        while True:
            time.sleep(SECOND_EVERY_S)
            try:
                while self._second_pass() == SECOND_BATCH:     # a full batch: more may wait, drain them now
                    pass
            except Exception as e:  # noqa: BLE001 - the loop must go on
                log.warning(f"two-step second pass failed: {e}")

    def _ask_agent(self, hid, camid, cam, crop, marked, local, agent, keep=False):
        """The helmet agent (Qwen gateway) decides, within the hourly budget unless forced."""
        now = time.time()
        provider = self.provider()
        if not provider or (agent == "auto" and not (self._budget_ok(now) and self._budget.try_spend(now))):
            reason = self._agent_reason(now) if provider else "ไม่มี AI ตรวจซ้ำ"
            self._settle_without_agent(hid, camid, cam, crop, marked, local, reason, provider or "none", keep)
            return
        jpeg = cv2.imencode(".jpg", crop, [cv2.IMWRITE_JPEG_QUALITY, 90])[1].tobytes()
        hint = f" A local detector suspects no helmet ({local[1]:.0%})." if local else ""
        context = f"Camera: {cam.get('title') or camid}, Bangkok. One motorcycle crop from a 352x288 CCTV frame.{hint}"
        if agent != "auto":
            self._budget.spend(now)   # operator-forced (reanalyse): recorded whatever the cap says
        try:
            text = self._ask(jpeg, context)
        except Exception as e:  # noqa: BLE001
            msg = str(e)
            kind = self._note_agent_error(msg, now)
            if kind == "rate":
                log.info(f"AI agent rate-limited, pausing {RATE_BACKOFF_S}s")
            elif kind == "quota":
                log.info(f"AI agent paused {AGENT_BACKOFF_S}s: {msg[:160]}")
            else:
                log.warning(f"AI agent error: {msg[:160]}")
            self._settle_without_agent(hid, camid, cam, crop, marked, local, "AI ตรวจซ้ำไม่ตอบ", provider, keep)
            return
        self.agent_error = None
        self._apply_verdict(hid, camid, cam, crop, marked, text, provider)

    def _apply_verdict(self, hid, camid, cam, crop, marked, text, source):
        now = time.time()
        v = self._reply_json(text)
        riders = int(v.get("riders", 0) or 0)
        bad = int(v.get("no_helmet", 0) or 0)
        conf = float(v.get("confidence", 0) or 0)
        note = (v.get("note_th") or "").strip()[:300]
        self.last_check = int(now)
        log.info(f"{source} · {cam.get('title') or camid}: riders {riders}, no helmet {bad}, conf {conf:.2f}")
        if bad > 0 and conf >= HELMET_MIN_CONF:
            self._finish_no_helmet(hid, camid, cam, crop, marked, riders, bad, conf, note, source)
        elif conf >= 0.5 and riders > 0 and bad == 0:
            self._update(hid, verdict="helmet", source=source, riders=riders, no_helmet=bad, confidence=round(conf, 2), note=note)
        else:
            self._update(hid, verdict="unclear", source=source, riders=riders, no_helmet=bad, confidence=round(conf, 2), note=note)

    def confirm(self, hid, verdict, riders=1, no_helmet=1):
        """A person's verdict on a saved capture. Returns the row, or "gone" (no capture or no crop), "recorded"
        (evidence already filed as no helmet, and the person says otherwise: the evidence stays as it is) or
        "unfiled" (the evidence could not be saved: nothing is recorded, ask again later)."""
        with self._confirm_lock:
            row = self._row(hid)
            if not row:
                return "gone"
            if row["verdict"] == "no_helmet":
                return row if verdict == "no_helmet" else "recorded"
            if verdict == "no_helmet":
                crop = self._read_crop(hid)
                if crop is None:
                    return "gone"
                frame_p = self.frame_path(hid)
                try:
                    marked = cv2.imdecode(np.fromfile(frame_p, np.uint8), cv2.IMREAD_COLOR)
                except (OSError, cv2.error):    # no frame, or an empty file
                    marked = None
                note = "คนยืนยันแล้วว่าไม่สวมหมวก"
                archived = self._archive(hid, row["camid"], self._camera(row["camid"], row), crop,
                                         crop if marked is None else marked, riders, no_helmet, 1.0, note)
                if archived is None:
                    return "unfiled"
                self._update(hid, verdict="no_helmet", source="human", riders=riders, no_helmet=no_helmet,
                             confidence=1.0, note=note, archive=archived)
            else:
                fields = {"no_helmet": 0} if verdict == "helmet" else {}
                self._update(hid, verdict=verdict, source="human", note="คนตรวจแล้วว่าสวมหมวก" if verdict == "helmet" else "คนดูแล้วมองไม่ชัด", **fields)
        return self._row(hid)

    def reanalyse(self, hid, agent="cloud"):
        """Second opinion on a saved capture from the page. Runs inline (a few seconds) and returns the row."""
        crop_p, frame_p = self.crop_path(hid), self.frame_path(hid)
        row = self._row(hid)
        if not row:
            return {"ok": False, "error": "ไม่พบรายการ"}
        if not os.path.exists(crop_p):
            return {"ok": False, "error": "ไม่มีภาพนี้ในแคชแล้ว"}
        if agent == "local" and self.local_det is None:
            return {"ok": False, "error": "ไม่มีโมเดลในเครื่อง (helmet_det.pt)"}
        if agent == "check" and not TWO_STEP:
            return {"ok": False, "error": "ไม่ได้ตั้งโมเดลตรวจหมวกในเครื่อง (HELMET_LLM_MODEL, HELMET_LLM2_MODEL)"}
        if agent not in ("local", "check") and not self.provider() and not (agent == "auto" and TWO_STEP):
            return {"ok": False, "error": "ไม่มีโมเดล AI (Qwen)"}
        if agent != "auto" and row["source"] == "human":
            self._store.update(hid, source=None)    # the operator asks for a new answer: let it replace the person's
        camid = row["camid"]
        cam = self._camera(camid, row)
        crop = cv2.imdecode(np.fromfile(crop_p, np.uint8), cv2.IMREAD_COLOR)
        marked = cv2.imdecode(np.fromfile(frame_p, np.uint8), cv2.IMREAD_COLOR) if os.path.exists(frame_p) else crop
        try:
            self._analyse(hid, camid, cam, crop, marked, agent=agent)
        except Exception as e:  # noqa: BLE001 - e.g. an answer that is not JSON: not retried as pending
            self._update(hid, verdict="error", note=str(e)[:200])
            return {"ok": False, "error": str(e)[:200]}
        return {"ok": True, "item": self._row(hid)}

    def _settle_local(self, hid, camid, cam, crop, marked, local):
        """Verdict from the local helmet detector alone (reanalyse with agent=local): no API call at all."""
        if not local:
            self._update(hid, verdict="unclear", source="local", note="AI ของระบบเห็นหัวผู้ขับขี่ไม่ชัด ตัดสินไม่ได้")
        elif local[0] == "no_helmet":
            self._finish_no_helmet(hid, camid, cam, crop, marked, 1, 1, local[1],
                                   f"AI ของระบบไม่เห็นหมวกกันน็อก (มั่นใจ {local[1]:.0%})", "local")
        else:
            self._update(hid, verdict="helmet", source="local", riders=1, no_helmet=0, confidence=round(local[1], 2),
                         note=f"AI ของระบบเห็นหมวกกันน็อก (มั่นใจ {local[1]:.0%})")

    def _settle_without_agent(self, hid, camid, cam, crop, marked, local, reason, provider, keep=False):
        """Agent unavailable: a crop the local detector flagged as no helmet stays pending for the agent
        (_resume_pending asks again; the detector alone is wrong too often to log a violation), else unchecked: nobody looked at it.
        keep: the row stays as it is (waiting for the agent: two local models already looked at the crop)."""
        if keep:
            return
        if local and local[0] == "no_helmet":
            self._update(hid, verdict="pending", note=f"AI ของระบบไม่เห็นหมวกกันน็อก (มั่นใจ {local[1]:.0%}) · รอ AI ตรวจซ้ำ ({reason})")
        else:
            self._update(hid, verdict="unchecked", note=reason)

    def _finish_no_helmet(self, hid, camid, cam, crop, marked, riders, bad, conf, note, source):
        with self._confirm_lock:
            if self._by_person(hid):
                return      # no evidence against a person's verdict, and none twice
            archived = self._archive(hid, camid, cam, crop, marked, riders, bad, conf, note)
            self._update(hid, verdict="no_helmet", source=source, riders=riders, no_helmet=bad,
                         confidence=round(conf, 2), note=note, archive=archived)
        log.info(f"NO HELMET at {cam.get('title') or camid} ({bad}/{riders}, {conf:.0%})" + (f" -> {archived}" if archived else ""))

    def _archive(self, hid, camid, cam, crop, marked, riders, bad, conf, note):
        return archive_evidence(
            ARCHIVE_DIR, "helmet.csv", hid, camid, cam, crop, marked,
            f"NO HELMET {bad}/{riders} {conf:.0%}  {{datetime}}", 18, 13, 0.42,
            ["id", "datetime", "camid", "camera", "district", "riders", "no_helmet", "confidence", "note", "frame", "crop"],
            [riders, bad, round(float(conf), 2), note], "Helmet")

    def _ask(self, jpeg, context):
        return local_llm.vision.look(AGENT_PROMPT, jpeg, context, timeout=AGENT_TIMEOUT_MS / 1000)

    # ------------------------------------------------------------ API
    def _reanalyse_verdicts(self):
        """Without the two-step check nobody else settles a suspect, so the agent takes it."""
        return super()._reanalyse_verdicts() + (() if TWO_STEP else ("suspect",))

    def status(self):
        s = super().status()
        day0 = int(datetime.now().replace(hour=0, minute=0, second=0, microsecond=0).timestamp())
        conn = self._db()
        waiting = conn.execute("SELECT COUNT(*) FROM helmet_checks WHERE ts >= ? AND verdict = 'suspect'", (day0,)).fetchone()[0]
        conn.close()
        s["today"]["pending"] += waiting                    # waiting for model 2 counts as pending
        s.update({"local_detector": os.path.basename(LOCAL_DET_PATH) if self.local_det is not None else None,
                  "min_box_h": MIN_BOX_H})
        return s

    def _camera_fields(self, cid, live):
        return {"motorcycles": live.get("motorcycles") or 0}

    def cameras(self):
        out = super().cameras()
        out["items"].sort(key=lambda c: (-c["no_helmet"], -c["captures"], -c["motorcycles"]))
        return out
