"""A restart while someone watches a live camera: the endless stream ends by itself, or its connection is cut when the
viewer has stopped reading, so uvicorn does not wait out its timeout and log
"Cancel 1 running task(s), timeout graceful shutdown exceeded".

Runs the real `if __name__ == "__main__":` block of server.py around a small app on a free local port (importing
server.py would start the services and free port 8000)."""
import ast
import asyncio
import logging
import os
import signal
import socket
import threading
import time
import types
from pathlib import Path

import uvicorn
from fastapi import FastAPI

from backend.core import log_filters, stream_slots

ROOT = Path(__file__).resolve().parents[1]


def _main_block():
    tree = ast.parse((ROOT / "server.py").read_text(encoding="utf-8"))
    block = next(n for n in tree.body if isinstance(n, ast.If) and "__main__" in ast.dump(n.test))
    return compile(ast.Module(body=block.body, type_ignores=[]), "server.py", "exec")


def _app(body, released):
    app = FastAPI()

    @app.middleware("http")
    async def guard(request, call_next):   # production streams pass through the access guard's middleware
        return await call_next(request)

    @app.get("/stream")
    async def stream():
        return stream_slots.SlotStreamingResponse(lambda: released.append(1), body(), media_type="text/plain")

    return app


class _Lines(logging.Handler):
    def __init__(self):
        super().__init__()
        self.lines = []

    def emit(self, record):
        self.lines.append(record.getMessage())


def _connect(port):
    for _ in range(100):
        try:
            return socket.create_connection(("127.0.0.1", port), timeout=10)
        except OSError:
            time.sleep(0.1)
    raise AssertionError("the server did not start")


def _serve(monkeypatch, body, watch):
    """Runs the server until watch(conn, stop, ended) calls stop(). watch plays the viewer, in a thread; the ended event
    is set when the server is gone. Returns (uvicorn's log lines since stop(), the slot releases)."""
    monkeypatch.setattr(stream_slots, "_stopping", False, raising=False)
    monkeypatch.setattr(log_filters, "quiet_client_resets", lambda: None)
    monkeypatch.delenv("OPEN_BROWSER", raising=False)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    released, log, ended, stopped = [], _Lines(), threading.Event(), threading.Event()
    uvicorn_log = logging.getLogger("uvicorn.error")

    def stop():
        uvicorn_log.addHandler(log)   # here: uvicorn's own log setup has dropped earlier handlers
        stopped.set()
        signal.raise_signal(signal.SIGTERM)

    def viewer():
        try:
            with _connect(port) as conn:
                conn.sendall(b"GET /stream HTTP/1.1\r\nHost: localhost\r\n\r\n")
                watch(conn, stop, ended)
        except OSError:
            pass
        finally:
            if not stopped.is_set():
                signal.raise_signal(signal.SIGTERM)   # never leave the server running

    names = {"__name__": "__main__", "os": os, "app": _app(body, released), "PORT": port, "DATA_DIR": "",
             "IS_STAGE": False, "free_port_if_needed": lambda port: None,
             "log": logging.getLogger("test_stream_shutdown"),
             "detector": types.SimpleNamespace(model_name="test", target_fps=1.0)}
    before = signal.signal(signal.SIGTERM, lambda *a: None)   # uvicorn raises the signal again when it is done
    thread = threading.Thread(target=viewer, daemon=True)
    try:
        thread.start()
        exec(_main_block(), names)
        ended.set()
        thread.join(10)
    finally:
        ended.set()
        signal.signal(signal.SIGTERM, before)
        uvicorn_log.removeHandler(log)
    assert stopped.is_set()
    return log.lines, released


def _timeouts(lines):
    return [line for line in lines if "graceful shutdown exceeded" in line]


def test_a_stop_signal_ends_an_open_stream_without_the_shutdown_timeout(monkeypatch):
    seen = {"data": b""}

    async def body():
        yield b"--frame"
        await asyncio.Event().wait()   # a camera site that does not answer
        yield b"never"

    def watch(conn, stop, ended):
        while b"--frame" not in seen["data"]:
            part = conn.recv(4096)
            if not part:
                return
            seen["data"] += part
        stop()
        while part := conn.recv(4096):
            seen["data"] += part

    lines, released = _serve(monkeypatch, body, watch)
    assert _timeouts(lines) == []
    assert seen["data"].endswith(b"0\r\n\r\n")   # a complete response, not a cut one
    assert released == [1]


def test_a_viewer_that_stopped_reading_does_not_hold_up_the_stop(monkeypatch):
    config = uvicorn.Config
    monkeypatch.setattr(uvicorn, "Config",   # a shorter wait than production's, to keep the test quick
                        lambda *args, **kwargs: config(*args, **{**kwargs, "timeout_graceful_shutdown": 2}))
    frames = []

    async def body():
        while True:
            frames.append(1)
            yield b"x" * 262144

    def watch(conn, stop, ended):
        conn.recv(1024)   # the stream is open; nothing is read from here on, and the connection stays open
        count = -1
        while count != len(frames):   # until the buffers are full and the server is stuck in send
            count = len(frames)
            time.sleep(0.5)
        stop()
        ended.wait(15)

    lines, released = _serve(monkeypatch, body, watch)
    assert _timeouts(lines) == []
    assert released == [1]
