"""Viewer slots for the endless MJPEG streams: a cap in total and per visitor, freed when the response ends."""
import asyncio
import threading

from fastapi.responses import StreamingResponse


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


_stopping = False   # set once, when the server is told to stop


def stop_streams():
    """Ends every open SlotStreamingResponse within STOP_CHECK_SECONDS, except one stuck sending to a viewer that
    stopped reading (server.py cuts that connection). Called from a signal handler: only sets a flag."""
    global _stopping
    _stopping = True


STOP_CHECK_SECONDS = 0.5


async def _next_chunk(body):
    return await anext(body, None)   # None at the end


async def _until_stopped(body):
    """The chunks of body until it ends or the server stops, also while body waits for a slow camera site."""
    step = None
    try:
        while not _stopping:
            if step is None:
                step = asyncio.ensure_future(_next_chunk(body))
            await asyncio.wait({step}, timeout=STOP_CHECK_SECONDS)
            if step.done():
                chunk = step.result()
                if chunk is None:
                    return
                step = None
                yield chunk
    finally:
        if step is not None:
            step.cancel()


class SlotStreamingResponse(StreamingResponse):
    """Frees the stream slot when the response ends: done, cancelled, or the client gone before the first frame
    (a BackgroundTask is skipped when send raises ClientDisconnect, so it cannot be relied on).
    Ends by itself when the server stops: uvicorn waits for open responses and an endless one would never finish."""

    def __init__(self, release, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.body_iterator = _until_stopped(self.body_iterator)
        self._release = release

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            self._release()
