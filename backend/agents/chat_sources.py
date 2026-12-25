"""
Reads the chat's live sources side by side, with one time limit for all of them. Just after a start the water
summary takes about a minute to load, and every question waited for it, also those about traffic.
"""
import threading
import time
from concurrent.futures import ThreadPoolExecutor, wait

from backend.core.log import get_logger

log = get_logger("Chat")

WAIT_SECONDS = 4
_pool = ThreadPoolExecutor(max_workers=32, thread_name_prefix="chat-source")
_lock = threading.Lock()
_running = {}   # key -> Future: a slow source is loaded once, however many questions wait for it
_last = {}      # key -> (monotonic time, its last good answer)
MAX_AGE_SECONDS = 15 * 60   # an older answer is left out: the chat would call it "now"


def _load(key, fn):
    value = fn()
    _last[key] = (time.monotonic(), value)


def gather(sources, seconds=WAIT_SECONDS):
    """{key: value} of the (key, function) pairs. One that fails is left out; one that is late gives its last good
    answer (at most MAX_AGE_SECONDS old), or is left out when it has none, and goes on loading for the next question."""
    with _lock:
        for key, fn in sources:
            if key not in _running or _running[key].done():
                _running[key] = _pool.submit(_load, key, fn)
        futures = {key: _running[key] for key, _ in sources}
    wait(futures.values(), timeout=seconds)
    out = {}
    for key, f in futures.items():
        if f.done() and f.exception():
            log.info(f"{key} unavailable: {f.exception()}")
        elif key in _last and time.monotonic() - _last[key][0] <= MAX_AGE_SECONDS:
            out[key] = _last[key][1]
    return out
