import json
import queue
import threading
import time

from flask_sock import Sock
from simple_websocket import ConnectionClosed

from .login_throttle import _ip_key, client_ip

sock = Sock()
# Every open socket holds one server thread, and the page needs no login: cap them in total and per visitor
MAX_CLIENTS = 200
MAX_PER_IP = 20
_clients = []  # (queue, visitor)
_lock = threading.Lock()


def _join(q, visitor):
    """Register a socket's queue; False when the server or this visitor has too many open."""
    with _lock:
        if len(_clients) >= MAX_CLIENTS or sum(v == visitor for _, v in _clients) >= MAX_PER_IP:
            return False
        _clients.append((q, visitor))
        return True


def _leave(q):
    with _lock:
        _clients[:] = [c for c in _clients if c[0] is not q]


def broadcast(message: dict):
    data = json.dumps(message, ensure_ascii=False)
    with _lock:
        targets = list(_clients)
    for q, _ in targets:
        q.put(data)


def register_ws(app, get_simulator):
    sock.init_app(app)

    @sock.route("/ws")
    def ws_endpoint(ws):
        q = queue.Queue()
        if not _join(q, _ip_key(client_ip())):
            ws.close(1013, "too many connections")
            return
        last_tick = 0.0
        try:
            while True:
                try:
                    msg = q.get(timeout=0.2)
                    ws.send(msg)
                except queue.Empty:
                    pass
                now = time.time()
                if now - last_tick >= 0.25:
                    snap = get_simulator().snapshot()
                    ws.send(json.dumps({"type": "tick", "data": snap}, ensure_ascii=False))
                    last_tick = now
        except ConnectionClosed:
            pass
        finally:
            _leave(q)
