"""
The services every API module shares, built once when this module is first imported: the live AI detector and
its counters, the BMA scanner and its patrols, flood and traffic watchers, the AI agents. start() starts their
background jobs. Moved out of server.py (Oct 2026) without changing what is built or in which order.
"""
import json
import os
import re
import threading
import time

from backend.agents.flood_agent import FloodAgent
from backend.agents.riskbkk_agent import RiskAgent
from backend.agents.traffy_agent import TraffyAgent
from backend.agents.traffy_history import TraffyHistory
from backend.bma.bma_events import bma_feed
from backend.bma.bma_service import BmaScanner, bma_fetch_enabled
from backend.bma import bma_best_time
from backend.core.atomic_file import write_json_atomic
from backend.core.instance import BASE_DIR, DATA_DIR, model_path
from backend.core.news_feed import news_feed
from backend.core.telemetry_service import telemetry
from backend.traffic import analytics_service, area_roads, rsc_service
from backend.traffic.area_traffic import area_traffic
from backend.traffic.flood_route import FloodRouter, gather, sensor_spots
from backend.traffic.guidance_service import GuidanceService
from backend.traffic.road_service import road_risk
from backend.traffic.traffic_service import traffic
from backend.vision.camera_health import CameraHealth, pick_live_camera
from backend.vision.count_workers import CountManager
from backend.vision.doh_cameras import doh_cameras
from backend.vision.flood_cam_service import FloodCamWatch
from backend.vision.helmet_service import HelmetPatrol
from backend.vision.incident_service import IncidentManager
from backend.vision.itic_frames import IticFrames
from backend.vision.live_streams import LiveStreams
from backend.vision.longdo_cameras import longdo_cameras as _longdo_cameras
from backend.vision.survey import SurveyManager
from backend.vision.vehicle_log import VehicleLog
from backend.vision.violation_service import ViolationMonitor
from backend.vision.world_cameras import world_cameras
from backend.vision.wrongway_service import WrongWayPatrol
from backend.vision.yolo_detector import VehicleDetectorYOLO11x
from backend.vision.remote_yolo import worker_url
from backend.vision.yolo_switch import YoloSwitch, yolo_allowed
from backend.water import north_flow, water_service
from backend.water.air_forecast import air_forecast
from backend.water.air_service import air
from backend.water.road_air import road_air
from backend.water.bkk_districts import BkkDistricts
from backend.water.flood_feeds import hdms_floods, js100_floods, tmd_warnings, traffy_reports
from backend.water.flood_service import flood_roads
from backend.water.nasa_feeds import nasa_feeds
from backend.water.national_forecast import NationalForecast
from backend.water.north_route import NorthRoute
from backend.water.province_flood import ProvinceFlood
from backend.water.user_reports import UserReports
from backend.core.log import get_logger
from backend.core.sqlite_wal import ensure_wal

log = get_logger("YOLO")
log_warning = get_logger("Warning")

# ids that end up in file names: letters, digits, _ . - only (never a path)
SAFE_ID = re.compile(r"[A-Za-z0-9_.-]{1,80}")


# Paths
# Stock COCO yolo26x by default. AI_MODEL=yolo26x_bkk.pt (or any .pt) in .env / env switches weights;
# the fine-tuned file is no longer picked up just because it exists (the first run missed motorcycles).
MODEL_PATH = model_path(os.getenv("AI_MODEL", "yolo26x.pt"))
if not os.path.exists(MODEL_PATH):
    get_logger("AI").info(f"{MODEL_PATH} not found, falling back to yolo26x.pt")
    MODEL_PATH = model_path("yolo26x.pt")
# Second model for motorcycles and bicycles (empty AI_MOTO_MODEL = off)
_moto = os.getenv("AI_MOTO_MODEL", "uvh26_yolo11x.pt")
MOTO_MODEL_PATH = model_path(_moto) if _moto else None
CAMERAS_FILE = os.path.join(BASE_DIR, "config", "cameras_bkk.json")
# React UI (<instance>/dist, built by launch\build_web.bat). Without a build the API still runs and "/" says how to build it.
# Each instance serves its own build, so building the test server's UI leaves the live UI alone. WEB_DIST: another build folder.
WEB_DIST = os.getenv("WEB_DIST") or os.path.join(DATA_DIR, "dist")
INDEX_HTML = os.path.join(WEB_DIST, "index.html")
WEB_BUILT = os.path.exists(INDEX_HTML)
if not WEB_BUILT:
    log_warning.warning(f"{INDEX_HTML} not found: run launch\\build_web.bat (Windows) or launch/build_web.sh (macOS) (needs Node.js), then restart. Serving the API only.")

# Load cameras (strictly verified live streams)
cameras_data = []
if os.path.exists(CAMERAS_FILE):
    try:
        with open(CAMERAS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            cameras_data = data.get("items", [])
            get_logger("Server").info(f"Loaded {len(cameras_data)} verified active cameras from {CAMERAS_FILE}")
    except Exception as e:
        log_warning.warning(f"Failed to load cameras_bkk.json: {e}")

# Initialize the YOLO vehicle detector (model from AI_MODEL, target 10 FPS for smoother playback)
# WAL first: long best-time reads in rollback-journal mode made every writer fail with "database is locked"
ensure_wal(os.path.join(DATA_DIR, "vehicle_counts.db"))
vehicle_log = VehicleLog(os.path.join(DATA_DIR, "vehicle_counts.db"))
# YOLO on/off (launch\yolo_switch.bat): the saved state decides whether any model loads at startup
yolo = YoloSwitch(os.path.join(DATA_DIR, "cache", "yolo_switch.json"),
                  allowed=yolo_allowed() or worker_url() is not None)
if worker_url():
    log.info(f"models run on the AI worker at {worker_url()}")
if not yolo.allowed:
    log.info("not allowed on this machine (YOLO_ALLOWED=0)")
if not yolo.enabled:
    log.info("off (saved state): no models loaded")
# Live picture at AI_LIVE_FPS (the pipeline paces the shown frames by their video time, see yolo_detector)
detector = VehicleDetectorYOLO11x(model_path=MODEL_PATH, target_fps=float(os.getenv("AI_LIVE_FPS", "10")),
                                  conf_threshold=0.15, vehicle_log=vehicle_log, load_models=yolo.enabled,
                                  moto_model_path=MOTO_MODEL_PATH)
# Background counting on user-selected cameras (lower fps to prioritize live camera)
counter = CountManager(detector, vehicle_log, os.path.join(DATA_DIR, "count_cameras.json"), target_fps=0.5, max_cameras=4)
counter.load({c["camid"]: c for c in cameras_data})
# Round-robin survey sampling: default 0 workers to prevent FFmpeg C-level crashes on corrupt Longdo HLS streams
survey_workers = int(os.getenv("SURVEY_WORKERS", "0"))
survey = SurveyManager(detector, vehicle_log, lambda: cameras_data, lambda: set(counter.workers),
                       workers=survey_workers, sample_seconds=12.0, target_fps=0.5)
# Accident / breakdown detection (camera AI + Claude vision) and Longdo accident reports
incidents = IncidentManager(vehicle_log, lambda: {c["camid"]: c for c in cameras_data},
                            os.path.join(DATA_DIR, "cache", "incidents"))
detector.incidents = incidents
analytics_service.configure(incidents=incidents)
# Wrong-way + no-helmet detection on the live AI camera (shares the incident vision provider)
violations = ViolationMonitor(os.path.join(DATA_DIR, "vehicle_counts.db"), vision=incidents,
                              cameras_by_id=lambda: {c["camid"]: c for c in cameras_data},
                              load_models=yolo.enabled)
detector.violations = violations
# One extra AI-page stream per camera a visitor picks, on the same models (see live_streams.py). At a simulated
# 36 ms a frame (the RTX 3080 figure) the main camera plus 2 keep full speed during a BMA scan, and a third slows them all.
# With AI_MOTO_MODEL a frame was taken to cost twice that: then plus 1 without a scan, 0 during one (load test 2026-12-23)
live_streams = LiveStreams(detector, int(os.getenv("AI_LIVE_MAX_STREAMS", "2")))
detector.live_streams = live_streams
# Which live-AI cameras answer right now (the camera search marks the ones without signal)
camera_health = CameraHealth(lambda: cameras_data)

# BMA Traffic Scanner & YOLO Vehicle Counter for all cameras
bma_scanner = BmaScanner(detector=detector)
# The avoid-roads list drops a Longdo red stretch when the BMA cameras on it count a free road
traffic.camera_counts = lambda: bma_scanner.db.get_all_latest()
# Helmet patrol over every BMA camera: motorcycle crops -> helmet agent -> evidence on the data drive
helmet = HelmetPatrol(os.path.join(DATA_DIR, "vehicle_counts.db"), vision=incidents, scanner=bma_scanner, load_models=yolo.enabled)
bma_scanner.helmet = helmet
# Wrong-way patrol over every BMA camera: heading detector + per-camera learned lane directions -> agent -> evidence
wrongway = WrongWayPatrol(os.path.join(DATA_DIR, "vehicle_counts.db"), vision=incidents, scanner=bma_scanner, load_models=yolo.enabled)
bma_scanner.wrongway = wrongway
for _name, _holder in (("detector", detector), ("helmet", helmet), ("wrongway", wrongway), ("violations", violations)):
    yolo.register(_name, _holder)
# Flood watch over every BMA camera: frames tiled 3x3 -> Qwen vision -> water on the road? -> map layer
flood_cams = FloodCamWatch(bma_scanner.cameras)
bma_scanner.flood = flood_cams
# ...and over the iTIC cameras around Bangkok (the Longdo list on the map), one frame from each HLS stream every 5 min
itic_frames = IticFrames(flood_cams, lambda: (longdo_cameras() or {}).get("items", []))
# Flood reports from the public (pin, depth, photo), checked by the same vision model before they reach the maps
user_reports = UserReports()
# Corridor dispersal guidance rebuilt every minute from the live Longdo lines + camera counts
guidance = GuidanceService(traffic, incidents=incidents, bma=bma_scanner, cameras=lambda: cameras_data)

LIVE_CAMERA_FILE = os.path.join(DATA_DIR, "live_camera.json")

def remember_live_camera(camid):
    """Save the camera the operator chose, so a restart starts on it again."""
    try:
        write_json_atomic(LIVE_CAMERA_FILE, {"camid": camid})
    except OSError as e:
        log_warning.warning(f"could not remember live camera {camid}: {e}")

def _remembered_live_camera():
    """The camid saved by remember_live_camera, or None when the file is missing or not an object with a camid."""
    try:
        with open(LIVE_CAMERA_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    return data.get("camid") if isinstance(data, dict) else None

def _start_live_camera():
    """Start the live AI on the camera the operator last chose (remember_live_camera), if it is not offline; else on the
    first camera that answers (cameras_bkk.json's first one is permanently broken). Never saves the file, so a
    fallback does not replace the choice. Runs in a background thread from start(): camera_health.get() blocks while it probes."""
    if not cameras_data or detector is None:
        return
    try:
        status = (camera_health.get() or {}).get("items", {})
    except Exception as e:  # noqa: BLE001 - no probe result: fall back to the first camera with a stream
        log.info(f"live camera: health check failed ({e}), using the first camera with a stream")
        status = {}
    cam = pick_live_camera(cameras_data, status, preferred=_remembered_live_camera())
    if cam is None:
        return
    # someone may have opened a camera from the page while the probe ran: then leave it alone
    if getattr(detector, "current_stream_url", None):
        return
    log.info(f"live camera starts on {cam.get('camid')} ({'online' if status.get(str(cam.get('camid'))) == 'online' else 'no answer yet'})")
    detector.start_stream(cam.get("hls_url") or cam.get("vdourl"), cam)

# When this process started: the health check's uptime
SERVER_START = time.time()

def longdo_cameras():
    """Longdo's camera list (vision/longdo_cameras.py); our own cameras when Longdo and its copy both fail."""
    return _longdo_cameras(fallback=cameras_data)

# ---------------------------------------------------------------- routes for the traffic assistant
def route_hazards():
    """Flooded spots for the chat bot's routes, and the sources that could not be read (flood_route.gather).
    `avoid` = keep the route out (deep enough to stop a car, or reported flooded with no depth); the rest is
    shallow water the answer only mentions."""
    return gather([
        ("เซ็นเซอร์น้ำ กทม.", lambda: sensor_spots(flood_roads.status())),
        ("กล้อง กทม. (AI)", lambda: [
            {"lat": float(c["lat"]), "lng": float(c["lng"]), "name": c.get("title"), "source": "กล้อง กทม. (AI)",
             "depth_text": c.get("level_th"), "avoid": c.get("level") in ("flooded", "severe")}
            for c in flood_cams.status()["items"] if c.get("lat") and c.get("lng") and not c.get("stale")]),
        ("ประชาชนแจ้ง", lambda: [
            {"lat": r["lat"], "lng": r["lng"], "name": r["note"] or "ประชาชนแจ้งน้ำท่วม", "source": "ประชาชนแจ้ง",
             "depth_cm": r["depth_cm"], "depth_text": r["depth_th"], "avoid": (r["depth_cm"] or 0) >= 20}
            for r in user_reports.recent()["items"]]),
        ("Longdo Traffic", lambda: [
            {"lat": f["lat"], "lng": f["lng"], "name": f["place"] or f["title"], "source": "Longdo Traffic",
             "avoid": "ผ่านได้" not in (f["place"] or "") + (f["description"] or "")}
            for f in incidents.floods()["items"] if f["active"]]),
        ("กรมทางหลวง", lambda: [
            {"lat": h["lat"], "lng": h["lng"], "name": h.get("place") or h.get("title"), "source": "กรมทางหลวง",
             "depth_cm": h.get("depth_cm"), "avoid": True}
            for h in hdms_floods.status()["items"] if h.get("active") and h.get("lat") and h.get("lng")]),
        ("ศูนย์จราจร กทม.", lambda: [
            {"lat": e["lat"], "lng": e["lng"], "name": e.get("title") or "น้ำท่วม", "source": "ศูนย์จราจร กทม.", "avoid": True}
            for e in bma_feed.get(kind="flood", hours=6, limit=100)["items"]
            if e.get("lat") is not None and e.get("lng") is not None]),
    ])

def route_jams():
    """Congested stretches of the live traffic roads, for the routes."""
    return [{"road": r["name"], "lat": h["lat"], "lng": h["lon"], "km": h["km"]}
            for r in traffic.get_roads(limit=5000) for h in r.get("hotspots") or []]

flood_router = FloodRouter(hazards=route_hazards, jams=route_jams)

# ---------------------------------------------------------------- Flood analyst agent (local model)
flood_agent = FloodAgent(DATA_DIR, {
    "flood": flood_roads.status, "water": water_service.get_summary, "north_flow": north_flow.brief,
    "forecast": lambda: analytics_service.get_summary().get("flood"),
    "traffy": traffy_reports.water_status, "tmd": tmd_warnings.status,
    "road_risk": lambda: road_risk.status(limit=2000),
    "bma_events": lambda: bma_feed.get(kind="flood", hours=6, limit=20),
    "longdo_floods": lambda: incidents.floods(hours=6),
})

def citizen_flood_reports():
    """Floods people report, for the province tab: Longdo Traffic in every province (still open; not the
    "DOH Admin" posts, which are the DOH highway tickets the tab already counts), this site's report form
    (published) and Traffy Fondue (Bangkok)."""
    out = [{"source": "Longdo Traffic", "title": f["title"], "text": f["description"], "depth": None,
            "ts": f["ts"], "lat": f["lat"], "lng": f["lng"]}
           for f in incidents.floods(national=True)["items"] if f["active"] and f["contributor"] != "DOH Admin"]
    out += [{"source": "แจ้งผ่านเว็บนี้", "title": r["note"] or "คนแจ้งน้ำท่วม", "text": r["ai_note"], "depth": r["depth_th"],
             "ts": r["ts"], "lat": r["lat"], "lng": r["lng"]} for r in user_reports.recent()["items"]]
    out += [{"source": "Traffy Fondue", "title": f"เขต{t['district']} กรุงเทพฯ" if t["district"] else "กรุงเทพมหานคร",
             "text": t["text"], "depth": t["depth"], "ts": t["ts"], "lat": t["lat"], "lng": t["lng"]}
            for t in traffy_reports.water_status()["items"] if t["lat"] is not None]
    return out

# Flood situation in every province, with the same local model's analysis
province_flood = ProvinceFlood(DATA_DIR, reports=citizen_flood_reports)
# 7-day outlook for dams, provinces and roads in the whole country, read by the same model
national_forecast = NationalForecast(DATA_DIR, province_flood)
# Where the northern water goes, the provinces on the way and its 7-day trend, read by the same model
north_route = NorthRoute(DATA_DIR, national_forecast)
# Each Bangkok district: canals, main gauges, road water, rain and Traffy reports, read by the same model
bkk_districts = BkkDistricts(DATA_DIR, {
    "water": water_service.get_map, "roads": flood_roads.status, "rain": water_service.rain_stations,
    "reports": lambda: traffy_reports.water_status()["items"],
    "river": lambda: next((p["days"] for p in north_route.status().get("provinces") or [] if p["province"] == "นนทบุรี-กรุงเทพฯ"), []),
})

# ---------------------------------------------------------------- BMA traffic-risk analyst (local model)
risk_agent = RiskAgent(DATA_DIR, os.path.join(BASE_DIR, "web", "public", "riskbkk"))

# ---------------------------------------------------------------- Traffy flood-report analyst (local model)
traffy_agent = TraffyAgent(DATA_DIR, traffy_reports.status)

# Every Traffy flood report kept in vehicle_counts.db, for day-to-day / week-to-week comparison
traffy_history = TraffyHistory(os.path.join(DATA_DIR, "vehicle_counts.db"), traffy_reports.status)

def _retry_yolo_loop():
    """The Pi: load holders that missed the AI worker (PC off at start, or a model failed) once a minute."""
    while True:
        time.sleep(60)
        try:
            yolo.retry_missing()
        except Exception as e:  # noqa: BLE001 - keep retrying
            log.info(f"retry loop: {e}")


def start():
    """Start every background job, in the order server.py always used."""
    # Started here, not at import, so importing this module has no side effects
    survey.start()
    camera_health.start()
    threading.Thread(target=_start_live_camera, daemon=True, name="live-camera-start").start()
    if worker_url():
        threading.Thread(target=_retry_yolo_loop, daemon=True, name="yolo-retry").start()
    traffic.start()
    area_traffic.start()
    area_roads.warm()
    guidance.start()
    air.start()
    air_forecast.start()
    road_air.start()
    nasa_feeds.start()
    flood_roads.start()
    flood_cams.start()
    itic_frames.start()
    doh_cameras.start()
    world_cameras.start()
    user_reports.start()
    traffy_reports.start()
    tmd_warnings.start()
    hdms_floods.start()
    province_flood.start()
    national_forecast.start()
    north_route.start()
    bkk_districts.start()
    news_feed.start()
    js100_floods.start()
    # Heartbeats stamped by a wrong clock would otherwise sit in the online count forever
    telemetry.purge_future()
    road_risk.traffic, road_risk.flood, road_risk.water = traffic, flood_roads, water_service
    road_risk.start()
    water_service.warm()
    north_flow.start()
    rsc_service.warm(bma_scanner.cameras)
    bma_best_time.shared(bma_scanner).warm()   # first best-time card after a restart does not wait
    if bma_fetch_enabled():
        bma_feed.start()
    flood_agent.start()
    risk_agent.start()
    traffy_agent.start()
    traffy_history.start()
