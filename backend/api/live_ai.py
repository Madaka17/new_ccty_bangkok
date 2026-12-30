"""
The live AI camera (YOLO on one stream): stats, accuracy checks, settings, the MJPEG stream, violations,
incidents and the AI usage report.
"""
import asyncio
import os
import time

from fastapi import APIRouter, Body, Query, Request
from fastapi.responses import FileResponse, JSONResponse, Response

from backend.core import access_guard
from backend.core.stream_slots import SlotStreamingResponse, StreamSlots
from backend.services import cameras_data, detector, incidents, live_streams, remember_live_camera, vehicle_log, violations, yolo

router = APIRouter()

# Pictures per second sent to one viewer: ~41 KB each at 25 fps would be ~8 Mbit/s over the home uplink.
STREAM_FPS = max(1.0, float(os.getenv("AI_STREAM_FPS", "10")))   # 0 or less would divide by zero
# Open MJPEG streams, as /api/bma/stream caps its own: in total, per visitor, and how long one may last (the page
# asks for a new one before that)
STREAM_MAX_SECONDS = float(os.getenv("AI_STREAM_MAX_SECONDS", "1800"))
_slots = StreamSlots(int(os.getenv("AI_STREAM_MAX", "12")), int(os.getenv("AI_STREAM_PER_IP", "3")))


@router.get("/api/ai/yolo")
def yolo_status():
    """YOLO on/off (launch\\yolo_switch.bat): saved state, which models are on the GPU, VRAM in use."""
    return {**yolo.status(), "moto_model": detector.moto_status()}


@router.post("/api/ai/yolo")
def yolo_set(payload: dict = Body(...)):
    """Switch every YOLO model on or off (operator only: the access guard keeps /api/ai/ POSTs local)."""
    enabled = payload.get("enabled")
    if not isinstance(enabled, bool):
        return JSONResponse(status_code=400, content={"error": "enabled must be true or false"})
    return yolo.set(enabled)


@router.get("/api/ai/stats")
def get_ai_stats(camid: str = Query(None)):
    """The main detector's stats, or with camid that camera's stream stats. Never starts a stream."""
    if not camid:
        return detector.get_stats()
    stream = live_streams.get(camid)
    if stream is not None:
        return {**stream.get_stats(), "open": True}
    return {"camid": camid, "active": False, "preview": False, "stream_error": "", "open": False,
            "full": live_streams.full()}

def _acting_on(camid):
    """The detector a settings request changes: the camera's running stream (camid), else the main one. None if not running."""
    return live_streams.get(camid) if camid else detector

@router.post("/api/ai/reset_passed")
def reset_ai_passed(camid: str = Query(None)):
    """Restart the passed-vehicle counter of the live camera (start of a manual count)."""
    target = _acting_on(camid)
    if target is None:
        return JSONResponse(status_code=404, content={"error": "camera not running"})
    return target.reset_passed()

@router.get("/api/ai/accuracy")
def get_ai_accuracy(limit: int = Query(50, ge=1, le=500)):
    """Manual-vs-AI checks: per-row absolute error / accuracy plus MAE and mean accuracy."""
    return vehicle_log.accuracy_checks(limit=limit)

def _int(value):
    """An int from the page (JSON int or numeric string), else None. Refuses bool: an int in Python."""
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        return None
    try:
        return int(value)
    except ValueError:
        return None

def _count(value, hi=1_000_000):
    """An int in 0..hi, else None. SQLite cannot take a bigger int."""
    n = _int(value)
    return n if n is not None and 0 <= n <= hi else None

def _text_ok(value):
    """None or a string SQLite can store: a lone surrogate from the JSON body would fail the write."""
    if value is None:
        return True
    if not isinstance(value, str):
        return False
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True

@router.post("/api/ai/accuracy")
def add_ai_accuracy(payload: dict = Body(...)):
    """Save one check. ai_count defaults to the live camera's passed_total since the last reset."""
    manual = _count(payload.get("manual_count"))
    if manual is None:
        return JSONResponse(status_code=400, content={"error": "manual_count must be an integer 0..1000000"})
    if not all(_text_ok(payload.get(k)) for k in ("camid", "title", "note")):
        return JSONResponse(status_code=400, content={"error": "camid, title and note must be strings"})
    st = detector.get_stats()
    camid = payload.get("camid") or st.get("camid") or ""
    stream = live_streams.get(camid) if camid else None
    st = stream.get_stats() if stream is not None else st
    title = payload.get("title") or (st.get("title") if camid == st.get("camid") else None)
    if not title:
        cam = next((c for c in cameras_data if c["camid"] == camid), None)
        title = cam.get("short_title", cam.get("title")) if cam else camid
    ai = payload.get("ai_count")
    duration = payload.get("duration_s")
    if duration is not None:
        duration = _int(duration)   # the page's clock may be off: clamp, do not refuse
        if duration is None:
            return JSONResponse(status_code=400, content={"error": "duration_s must be an integer or null"})
        duration = min(max(duration, 0), 86400 * 7)
    if ai is None:
        if camid != st.get("camid"):
            return JSONResponse(status_code=400, content={"error": "ai_count required when camera is not the live one"})
        ai = st.get("passed_total", 0)
        if duration is None and st.get("passed_since"):
            duration = int(time.time()) - int(st["passed_since"])
    else:
        ai = _count(ai)
        if ai is None:
            return JSONResponse(status_code=400, content={"error": "ai_count must be an integer 0..1000000"})
    row = vehicle_log.add_accuracy_check(camid, title, manual, ai, duration_s=duration, note=(payload.get("note") or None))
    return row

@router.delete("/api/ai/accuracy/{check_id}")
def delete_ai_accuracy(check_id: int):
    if not vehicle_log.delete_accuracy_check(check_id):
        return JSONResponse(status_code=404, content={"error": "not found"})
    return {"deleted": check_id}

@router.get("/api/ai/history")
def get_ai_history(range: str = Query("24h", pattern="^(24h|7d|30d)$"), date: str = Query(None, pattern=r"^\d{4}-\d{2}-\d{2}$"), camid: str = Query(None)):
    """Vehicles that passed each camera: hourly for 24h or a given date, daily for 7d/30d."""
    return vehicle_log.history(range_=range, date=date, camid=camid)

@router.post("/api/ai/switch_camera")
def switch_camera(
    camid: str = Query(..., description="Camera ID"),
    stream_url: str = Query(None, description="Direct stream URL"),
    title: str = Query(None, description="Camera title"),
    province: str = Query(None, description="Camera province")
):
    cam = next((c for c in cameras_data if c["camid"] == camid), None)
    
    if not cam and stream_url:
        # Create dynamic camera entry from frontend parameters
        cam = {
            "camid": camid,
            "title": title or camid,
            "short_title": title or camid,
            "province": province or "กรุงเทพมหานคร",
            "hls_url": stream_url
        }
        cameras_data.append(cam)
    
    if not cam:
        return JSONResponse(status_code=404, content={"error": f"Camera {camid} not found"})

    target_url = stream_url or cam.get("hls_url") or cam.get("vdourl")
    if not target_url:
        return JSONResponse(status_code=400, content={"error": "Camera has no stream URL"})

    detector.start_stream(target_url, cam)
    remember_live_camera(camid)
    return {"status": "success", "camid": camid, "title": cam.get("short_title", cam.get("title"))}

@router.post("/api/ai/set_fps")
def set_fps(fps: float = Query(5.0, ge=1.0, le=30.0), camid: str = Query(None)):
    target = _acting_on(camid)
    if target is None:
        return JSONResponse(status_code=404, content={"error": "camera not running"})
    target.set_target_fps(fps)
    return {"status": "success", "target_fps": fps}

@router.post("/api/ai/set_conf")
def set_conf(conf: float = Query(0.20, ge=0.05, le=0.9)):
    detector.set_confidence(conf)
    return {"status": "success", "conf_threshold": conf}

@router.post("/api/ai/set_night_mode")
def set_night_mode(enabled: bool = Query(True), camid: str = Query(None)):
    target = _acting_on(camid)
    if target is None:
        return JSONResponse(status_code=404, content={"error": "camera not running"})
    target.set_night_mode(enabled)
    return {"status": "success", "night_mode": enabled}

async def generate_mjpeg_stream(camid=None):
    """MJPEG stream for the live page (the main detector's, or the given camera's until its stream ends). A new picture goes out as soon as
    the detector has one (polled every 10 ms), but no sooner than 1/STREAM_FPS after the last send; the last one is
    re-sent every second so the connection stays alive while the camera is quiet."""
    sent = None
    last_sent = 0.0
    deadline = time.monotonic() + STREAM_MAX_SECONDS
    try:
        while time.monotonic() < deadline:
            live = live_streams.get(camid) if camid else detector     # each pass: the main detector may take the camera over
            if live is None:
                return
            live.mark_viewer()
            frame = live.get_latest_frame()
            now = time.monotonic()
            due = now - last_sent
            if frame is not None and ((frame is not sent and due >= 1.0 / STREAM_FPS) or due >= 1.0):
                yield (b"--frame\r\n"
                       b"Content-Type: image/jpeg\r\n\r\n" + frame + b"\r\n")
                sent, last_sent = frame, now
            await asyncio.sleep(0.01)
    except (asyncio.CancelledError, GeneratorExit):
        pass
    except Exception:
        pass

@router.get("/api/ai/stream")
async def video_feed(request: Request, camid: str = None):
    media = "multipart/x-mixed-replace; boundary=frame"
    # Each camera a visitor picks has its own stream (live_streams); the shared main detector is never switched
    cam = next((c for c in cameras_data if c["camid"] == camid), None) if camid else None
    if camid and cam is None:
        return JSONResponse(status_code=404, content={"error": f"Camera {camid} not found"})
    release = _slots.acquire(access_guard.rate_key(access_guard.client_ip(request)))
    if release is None:
        return JSONResponse(status_code=503, content={"error": "too many viewers"})
    try:
        if cam is None:
            detector.mark_viewer()          # detection starts as soon as someone opens the page
        elif await asyncio.to_thread(live_streams.open, cam) is None:
            release()
            return JSONResponse(status_code=503, content={"error": "no free AI stream, or the camera has no stream URL"})
    except BaseException:
        release()
        raise
    return SlotStreamingResponse(release, generate_mjpeg_stream(camid), media_type=media)

@router.get("/api/ai/violations")
def ai_violations(request: Request, hours: int = Query(24, ge=1, le=168), camid: str = Query(None), kind: str = Query(None, pattern="^(wrong_way|no_helmet)$"), limit: int = Query(100, ge=1, le=500)):
    """Logged violations from the live AI camera, newest first, with evidence image links."""
    return access_guard.without_paths(request, violations.recent(hours=hours, camid=camid, kind=kind, limit=limit))

@router.get("/api/ai/violations/status")
def ai_violations_status(request: Request, camid: str = Query(None)):
    """How much of each camera's direction-of-travel map is learned, and whether helmet checks are on."""
    return access_guard.without_paths(request, violations.status(camid=camid))

@router.get("/api/ai/violations/{vid}/image")
def ai_violation_image(vid: str):
    p = violations.image_path(vid)
    if not p:
        return Response(status_code=404)
    return FileResponse(p, media_type="image/jpeg", headers={"Cache-Control": "max-age=3600"})

@router.get("/api/ai/usage")
def ai_usage(request: Request, minutes: int = Query(30, ge=1, le=1440)):
    """Requests and tokens sent to the AI model (LOCAL_LLM_*) per calling module over the last `minutes`.
    Operator only: it shows which jobs run and how often."""
    if not access_guard.is_trusted(request):
        return JSONResponse(status_code=403, content={"error": "operator only"})
    from backend.core import local_llm
    return local_llm.usage(minutes)

@router.get("/api/incidents")
def get_incidents():
    return incidents.status()

@router.get("/api/incidents/history")
def get_incident_history(hours: int = Query(24, ge=1, le=168)):
    items = vehicle_log.recent_incidents(hours) + incidents.recent_longdo(hours)
    return {"hours": hours, "items": sorted(items, key=lambda i: -i['ts'])}

@router.get("/api/incidents/{incident_id}/image")
def get_incident_image(incident_id: str):
    path = incidents.snapshot_path(incident_id)
    if not path:
        return Response(status_code=404)
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "max-age=3600"})
