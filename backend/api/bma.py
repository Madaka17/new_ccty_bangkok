"""
BMA traffic cameras: the scanner's counts, snapshots, the live stream and the CSV / archive views.
"""
import asyncio
import io
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse

from backend.bma import bma_best_time as best_time
from backend.bma.bma_service import RAW_DIR as BMA_RAW_DIR
from backend.core import access_guard, stale_stamp
from backend.core.response_cache import cached_json
from backend.core.instance import DATA_DIR
from backend.services import bma_scanner, SAFE_ID
from backend.core.log import get_logger

log = get_logger("Live Snapshot Error")

# Own pool: slow BMA fetches must not use up asyncio's default pool shared with flood reports and patrol buttons
_LIVE_POOL = ThreadPoolExecutor(max_workers=8, thread_name_prefix="bma-live")

# Open MJPEG streams: in total, and per client IP (the visitor's own address behind Cloudflare, as the access guard reads it)
STREAM_MAX = int(os.getenv("BMA_STREAM_MAX", "12"))
STREAM_PER_IP = int(os.getenv("BMA_STREAM_PER_IP", "3"))
# A forgotten tab must not hold its slot for good: the stream ends after this, and the page reopens it.
STREAM_MAX_SECONDS = float(os.getenv("BMA_STREAM_MAX_SECONDS", "1800"))


class StreamSlots:
    def __init__(self, total, per_key):
        self._total = int(total)
        self._per_key = int(per_key)
        self._mutex = threading.Lock()
        self._count = 0
        self._per = {}

    def acquire(self, key):
        """Returns a release callable, or None when the total or the per-key limit is reached."""
        with self._mutex:
            if self._count >= self._total or self._per.get(key, 0) >= self._per_key:
                return None
            self._count += 1
            self._per[key] = self._per.get(key, 0) + 1
        released = [False]

        def release():
            with self._mutex:
                if released[0]:
                    return
                released[0] = True
                self._count -= 1
                left = self._per.get(key, 0) - 1
                if left > 0:
                    self._per[key] = left
                else:
                    self._per.pop(key, None)

        return release


_slots = StreamSlots(STREAM_MAX, STREAM_PER_IP)

router = APIRouter()


# BMA Traffic & YOLO Vehicle Counting Endpoints
@router.get("/api/bma/cameras")
def get_bma_cameras():
    """Returns all BMA cameras with latest detection counts, road, district, and status."""
    cams = bma_scanner.db.get_all_latest()
    if not cams:
        cams = bma_scanner.cameras
    return {"total": len(bma_scanner.cameras), "items": cams}

@router.get("/api/bma/analytics")
def get_bma_analytics(request: Request):
    """Returns comprehensive data analysis for BMA cameras vehicle counts."""
    return cached_json(request, ("bma/analytics",), bma_scanner.get_analytics)

@router.get("/api/bma/best_time")
def get_bma_best_time(request: Request, road: str = "", day: str = Query("workday", pattern="^(workday|weekend)$")):
    """Hour-by-hour car averages for a road (or all roads), with the quietest and busiest hour."""
    bt = best_time.shared(bma_scanner)
    if not bt.is_known_road(road):  # keeps junk values out of the shared response cache
        return JSONResponse({"error": "unknown road"}, status_code=404)
    return cached_json(request, ("bma/best_time", road, day), lambda: bt.profile(road, day))

@router.post("/api/bma/scan")
def trigger_bma_scan():
    """Start an immediate scan of all BMA cameras."""
    return bma_scanner.start_scan()

@router.get("/api/bma/scan/status")
def get_bma_scan_status():
    """Returns current scanning progress across all BMA cameras."""
    return bma_scanner.get_status()

@router.get("/api/bma/snapshot/{camid}")
async def get_bma_snapshot(camid: str, live: bool = False, annotate: bool = True):
    """Returns annotated or raw snapshot for a BMA camera. If live=True, fetches latest real-time frame."""
    loop = asyncio.get_running_loop()
    if live:
        try:
            jpeg_bytes, stats = await loop.run_in_executor(
                _LIVE_POOL, lambda: bma_scanner.get_live_snapshot(camid, annotate=annotate)
            )
            if jpeg_bytes:
                return Response(
                    content=jpeg_bytes,
                    media_type="image/jpeg",
                    headers={"Cache-Control": "no-cache, no-store, must-revalidate"}
                )
        except Exception as e:
            log.warning(f"{e}")

    if not SAFE_ID.fullmatch(camid):
        raise HTTPException(400, "bad camera id")
    # annotate=0: the plain frame, not the one the scanner keeps with its YOLO boxes drawn on
    cache_file = os.path.join(DATA_DIR, "cache", "bma_snapshots", f"{camid}.jpg")
    if not annotate:
        cache_file = os.path.join(BMA_RAW_DIR, f"{camid}.jpg")
    if os.path.exists(cache_file):
        # the scanner's last frame; while the BMA site is down it can be hours old, so it says so on the picture
        return Response(content=stale_stamp.stamp_file(cache_file), media_type="image/jpeg",
                        headers={"Cache-Control": "no-cache"})
    if not annotate:
        # No plain frame yet (the scanner keeps one on each pass). Asking BMA here would be one request per
        # tile of the camera wall, and BMA answers such a burst with 429 for everyone, the scanner included.
        return Response(status_code=404)

    try:
        raw = await loop.run_in_executor(_LIVE_POOL, lambda: bma_scanner.session.fetch_snapshot(str(camid), timeout=4.0))
        if raw:
            return Response(content=raw, media_type="image/jpeg", headers={"Cache-Control": "no-cache"})
    except Exception:
        pass
    return Response(status_code=404)

class _SlotStreamingResponse(StreamingResponse):
    """Frees the stream slot when the response ends: done, cancelled, or the client gone before the first frame
    (a BackgroundTask is skipped when send raises ClientDisconnect, so it cannot be relied on)."""

    def __init__(self, release, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._release = release

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            self._release()


@router.get("/api/bma/stream/{camid}")
async def stream_bma_camera(camid: str, request: Request, fps: float = 2.0):
    """Live MJPEG video stream with real-time YOLO detection overlay for any BMA camera."""
    cam = next((c for c in bma_scanner.cameras if str(c.get('camid')) == str(camid)), None)
    if not cam:
        return JSONResponse(status_code=404, content={"error": "unknown camera"})
    release = _slots.acquire(access_guard.client_ip(request))
    if release is None:
        return JSONResponse(status_code=503, content={"error": "too many viewers"})

    async def _stream():
        
        # 1. Immediately yield cached snapshot so client never experiences a black screen!
        cache_file = os.path.join(DATA_DIR, "cache", "bma_snapshots", f"{camid}.jpg")
        last_frame = None
        if os.path.exists(cache_file):
            try:
                last_frame = stale_stamp.stamp_file(cache_file)
                if last_frame:
                    yield (b'--frame\r\n'
                           b'Content-Type: image/jpeg\r\n\r\n' + last_frame + b'\r\n')
            except Exception:
                pass

        interval = 1.0 / max(0.5, min(5.0, fps))
        loop = asyncio.get_running_loop()
        deadline = time.time() + STREAM_MAX_SECONDS
        while time.time() < deadline:
            t0 = time.time()
            try:
                # The scanner's shared live frame: viewers of one camera do not each fetch and run YOLO
                jpeg_bytes, _ = await loop.run_in_executor(_LIVE_POOL, lambda: bma_scanner.get_live_snapshot(camid))
                if jpeg_bytes:
                    last_frame = jpeg_bytes
                    yield (b'--frame\r\n'
                           b'Content-Type: image/jpeg\r\n\r\n' + jpeg_bytes + b'\r\n')
                elif last_frame:
                    # Keep yielding last frame to prevent stream connection from stalling
                    yield (b'--frame\r\n'
                           b'Content-Type: image/jpeg\r\n\r\n' + last_frame + b'\r\n')
            except (asyncio.CancelledError, GeneratorExit):
                break
            except Exception:
                pass
            
            elapsed = time.time() - t0
            sleep_time = max(0.5, interval - elapsed)
            await asyncio.sleep(sleep_time)

    return _SlotStreamingResponse(
        release,
        _stream(),
        media_type="multipart/x-mixed-replace; boundary=frame"
    )

@router.get("/api/bma/live_analysis/{camid}")
async def get_bma_live_analysis(camid: str):
    """Fetches a real-time snapshot, runs YOLO, and returns live vehicle detection analysis."""
    loop = asyncio.get_running_loop()
    try:
        jpeg_bytes, stats = await loop.run_in_executor(
            _LIVE_POOL, lambda: bma_scanner.get_live_snapshot(camid, annotate=True)
        )
        if stats:
            return {
                "camid": camid,
                "cars": stats["cars"],
                "motorcycles": stats["motorcycles"],
                "trucks": stats["trucks"],
                "total": stats["total"],
                "level": stats["level"],
                "ts": stats["timestamp"],
                "detections": stats.get("detections", []),
                "live": True
            }
    except Exception as e:
        get_logger("Live Analysis Error").warning(f"{e}")
    
    c = bma_scanner.db.get_camera_latest(camid)
    if c:
        return c
    return {"error": "Camera unavailable", "camid": camid}

@router.get("/api/bma/export/csv")
def export_bma_csv():
    """Export BMA vehicle count data as CSV."""
    import csv
    cams = bma_scanner.db.get_all_latest()
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow([
        "Camera ID", "Camera Code", "Location", "Road", "District",
        "Cars", "Motorcycles", "Trucks/Buses", "Total Vehicles",
        "Traffic Level", "Status", "Timestamp"
    ])
    for c in cams:
        ts_val = c.get('ts')
        ts_str = datetime.fromtimestamp(ts_val).strftime('%Y-%m-%d %H:%M:%S') if ts_val else ""
        writer.writerow([
            c.get('camid', ''), c.get('camera_code', ''), c.get('title', ''),
            c.get('road', ''), c.get('district', ''),
            c.get('cars', 0), c.get('motorcycles', 0), c.get('trucks', 0), c.get('total', 0),
            c.get('level', ''), c.get('status', ''), ts_str
        ])
    output.seek(0)
    return Response(
        content=output.getvalue().encode('utf-8-sig'),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=bma_traffic_vehicle_counts.csv"}
    )

@router.get("/api/bma/cycle")
def get_bma_cycle(request: Request):
    """Automatic count cycle: running totals since the last reset and when the next reset happens."""
    return cached_json(request, ("bma/cycle",), bma_scanner.get_cycle_status)

def _folder_counts(files):
    """The folder layout without server paths or file names, for callers that are not trusted."""
    return {"exists": files["exists"], "total_files": files["total_files"],
            "folders": {name: {"count": f["count"]} for name, f in files["folders"].items()}}


@router.get("/api/bma/comparison")
def get_bma_comparison(request: Request, period: str = Query("day", pattern="^(day|week|month)$")):
    """Returns comparative data analysis across Day, Week, and Month periods."""
    trusted = access_guard.is_trusted(request)

    def build():
        data = bma_scanner.get_comparison(period=period)
        if trusted:
            return data
        cycle = {k: v for k, v in data["cycle"].items() if k != "data_dir"}
        cycle["last_error"] = True if cycle.get("last_error") else None   # the page only asks whether it failed
        return {**data, "cycle": cycle, "drive_d": _folder_counts(data["drive_d"])}
    return cached_json(request, ("bma/comparison", period, trusted), build)

@router.get("/api/bma/drive_d_status")
def get_bma_drive_d_status(request: Request):
    """Folder layout under the CSV export directory (D:\\Data by default)."""
    files = bma_scanner.archiver.files_status()
    return files if access_guard.is_trusted(request) else _folder_counts(files)
