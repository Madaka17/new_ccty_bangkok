"""
Is each live-AI camera's stream reachable right now? For the camera search on the Camera AI page.

Fetches the HLS playlist (or the MJPEG URL when a camera has no HLS) of every camera in
config/cameras_bkk.json, all in parallel, at most once per CACHE_SECONDS. A camera whose source
host is down (camera1.iticfoundation.org timed out its HTTPS handshake for weeks) is "offline",
so people can skip it instead of waiting on a stream that never starts. An HLS playlist that answers but
does not move on (DOH PER_3_008_IN gives every viewer a fresh 2-segment list stuck at sequence 1) is
"offline" too: the live picture waits for 6 s of video and would never start on it. Such a stream still
gains a segment or two at the start of each session, so it must gain MIN_ADVANCE within the wait from _stall_wait.
"""
import re
import threading
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

from backend.core.tls import extra_ca_context

CACHE_SECONDS = 300
TIMEOUT = 6
WORKERS = 40  # one round, so a check takes about TIMEOUT even when many hosts are down
USER_AGENT = "Mozilla/5.0 (BKK StreetSmart camera check)"
STALL_WAIT = 8   # shortest wait between two reads of an HLS media playlist (short 2 s segments need no more)
MAX_STALL_WAIT = 16  # longest wait, so one odd playlist cannot hold up the whole round
# A stuck DOH stream starts every new session at sequence 1 and still adds one or two segments before it stops
MIN_ADVANCE = 2
_SEQ = re.compile(r"#EXT-X-MEDIA-SEQUENCE:(\d+)")
_TARGET = re.compile(r"#EXT-X-TARGETDURATION:(\d+)")


def _stall_wait(playlist):
    # seconds a live stream needs to add MIN_ADVANCE segments of its target duration, plus a margin
    target = _TARGET.search(playlist)
    if target is None:
        return STALL_WAIT
    return min(max(MIN_ADVANCE * int(target.group(1)) + 2, STALL_WAIT), MAX_STALL_WAIT)


class CameraHealth:
    def __init__(self, cameras):
        # cameras: callable returning the current camera list (the server appends cameras at runtime)
        self._cameras = cameras
        self._status = {}
        self._checked = 0.0
        self._lock = threading.Lock()

    def start(self):
        # First check in the background, so the first search does not wait for it
        threading.Thread(target=self.get, daemon=True).start()

    @staticmethod
    def _fetch(url, size):
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=TIMEOUT, context=extra_ca_context()) as resp:
            return resp.status, resp.read(size)

    @classmethod
    def _probe(cls, url, sleep=time.sleep):
        try:
            if ".m3u8" not in url:
                status, _ = cls._fetch(url, 512)   # an MJPEG URL never ends: a first chunk is enough
                return "online" if status == 200 else "offline"
            status, body = cls._fetch(url, 65536)
            text = body.decode("utf-8", "replace")
            if status == 200 and not _SEQ.search(text):   # a master playlist: check its first media playlist
                first = next((l.strip() for l in text.splitlines() if l.strip() and not l.startswith("#")), None)
                if first is None:
                    return "offline"
                url = urllib.parse.urljoin(url, first)
                status, body = cls._fetch(url, 65536)
                text = body.decode("utf-8", "replace")
            before = _SEQ.search(text)
            if status != 200 or before is None:
                return "offline"
            sleep(_stall_wait(text))
            status, body = cls._fetch(url, 65536)
            after = _SEQ.search(body.decode("utf-8", "replace"))
            return "online" if status == 200 and after and int(after.group(1)) - int(before.group(1)) >= MIN_ADVANCE else "offline"
        except Exception:
            return "offline"

    def get(self):
        # One check round at a time; callers that arrive during it wait and share its result
        with self._lock:
            if time.time() - self._checked > CACHE_SECONDS:
                cams = [(c["camid"], c.get("hls_url") or c.get("vdourl")) for c in self._cameras()]
                cams = [(camid, url) for camid, url in cams if url]
                with ThreadPoolExecutor(max_workers=WORKERS) as pool:
                    self._status = dict(zip((camid for camid, _ in cams), pool.map(self._probe, (url for _, url in cams))))
                self._checked = time.time()
            return {"checked_at": int(self._checked), "items": dict(self._status)}


def pick_live_camera(cameras, status, preferred=None):
    """The camera the live AI starts on: the preferred one (the operator's last choice) unless it has no stream or is
    known to be offline; else the first with a stream that answers (status is the "items" map from get(),
    camid -> "online"/"offline"); if none answers, the first with a stream at all. None when no camera has a stream.
    No probe result for the preferred camera counts as usable."""
    with_stream = [c for c in cameras if c.get("hls_url") or c.get("vdourl")]
    for c in with_stream:
        if c["camid"] == preferred and status.get(str(c["camid"])) != "offline":
            return c
    for c in with_stream:
        if status.get(str(c["camid"])) == "online":
            return c
    return with_stream[0] if with_stream else None
