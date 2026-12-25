"""Pure pieces of the live picture pipeline (yolo_detector._process_loop): when each frame is shown, which frames
to keep for the target fps, how wide a frame may be. No threads and no network, so they are unit tested alone.

HLS cameras deliver frames in bursts (a ~5 s segment, then a stall). The reader stamps each frame with its video
time; the player shows it when its video time comes round, after a buffer of video is in hand."""
import hashlib
import time
from urllib.parse import urlsplit

import cv2

MAX_WIDTH = 1280        # wider frames are shrunk before detection (and before they are held in the queue)
JUMP_S = 10.0           # a video-time jump this big (a reconnect) restarts the clock
MAX_DELAY_S = 30.0      # video waiting to be shown beyond this is skipped, oldest first; a healthy HLS camera reaches about 20 s
FROZEN_S = 15.0         # a healthy HLS playlist has moved on by then, so the same first frame again means the source is stuck
WAIT, SHOW, BUFFER = 'wait', 'show', 'buffer'
SLOW_HOSTS = ("camera1.iticfoundation.org",)   # HLS segments of 2 s arrive in 1-9 s: 6 s / 1 s stutters here
SLOW_BUFFER_S = 12.0    # buffer before the first picture for a slow host
SLOW_REBUFFER_S = 4.0   # video to hold again after an underrun, for a slow host


def buffer_for(url, buffer_s):
    """(buffer_s, rebuffer_s) for a stream: a slow host gets the longer buffer, others keep buffer_s and 1.0 s."""
    if urlsplit(url or "").hostname in SLOW_HOSTS:
        return max(buffer_s, SLOW_BUFFER_S), SLOW_REBUFFER_S
    return buffer_s, 1.0


class PlayerClock:
    """When to show each frame. Holds buffer_s of video before the first picture; then frame t is shown at
    anchor_wall + (t - anchor_video). With no frame to show the picture is held (underrun) and the clock is
    anchored again after rebuffer_s of video. A video-time jump (backwards, or more than JUMP_S forward)
    restarts it."""

    def __init__(self, buffer_s, rebuffer_s=1.0, clock=time.monotonic):
        self.buffer_s = buffer_s
        self.rebuffer_s = min(rebuffer_s, buffer_s)
        self.clock = clock
        self.reset()

    def reset(self):
        self._anchor = None          # (wall time, video time) the schedule starts from
        self._need = self.buffer_s   # video seconds to hold before the next picture
        self._last = None            # video time of the picture last shown

    def underrun(self):
        """Nothing to show: the last picture stays, and the next one waits for rebuffer_s of video."""
        self._anchor = None
        self._need = self.rebuffer_s

    def step(self, video_t, buffered_s):
        """What to do with the frame at video_t, with buffered_s of video queued behind it: SHOW, WAIT (not due
        yet) or BUFFER (not enough video in hand to start or restart)."""
        if self._last is not None and (video_t < self._last or video_t - self._last > JUMP_S):
            self.reset()
        if self._anchor is None:
            if buffered_s < self._need:
                return BUFFER
            self._anchor = (self.clock(), video_t)
        due = self._anchor[0] + (video_t - self._anchor[1])
        if self.clock() < due:
            return WAIT
        self._last = video_t
        return SHOW


class FrozenCheck:
    """Spots a camera that serves the same old video again after a reopen: feed it the first frame after each open.
    The same picture for longer than FROZEN_S means stuck; a new picture resets the clock."""

    def __init__(self):
        self.digest = None
        self.seen = 0.0           # monotonic time the current digest was first seen

    def stuck(self, frame, now=None):
        digest = hashlib.md5(frame.tobytes()).digest()
        now = time.monotonic() if now is None else now
        if digest == self.digest:
            return now - self.seen > FROZEN_S
        self.digest, self.seen = digest, now
        return False


class FrameThinner:
    """Keeps frames at fps by VIDEO time: a frame is kept when its video time reaches the next slot."""

    def __init__(self, fps):
        self.step = 1.0 / fps
        self.next_t = None
        self.last = None
        self.kept = None         # video time of the frame kept last

    def keep(self, video_t):
        if self.last is not None and video_t < self.last:    # backwards: the stream started again
            self.next_t = None
        self.last = video_t
        if self.next_t is not None:     # step can shrink while the stream is open: the wait shrinks with it
            self.next_t = min(self.next_t, self.kept + self.step)
        if self.next_t is not None and video_t < self.next_t - 1e-6:
            return False
        if self.next_t is None or video_t - self.next_t > self.step:   # first frame, or a gap: slot from here
            self.next_t = video_t
        self.next_t += self.step
        self.kept = video_t
        return True


def shrink(frame, max_w=MAX_WIDTH):
    """The frame at most max_w wide (aspect kept); a frame that is already narrower is returned as it is."""
    h, w = frame.shape[:2]
    if w <= max_w:
        return frame
    return cv2.resize(frame, (max_w, int(h * max_w / w)), interpolation=cv2.INTER_AREA)


class Pipe:
    """What the stages of one stream share: video time of the newest frame read, of the newest frame queued for
    the picture, and of the picture on screen (None until the first). Plain attributes: each is set by one stage."""

    def __init__(self):
        self.newest_read = None
        self.newest_out = None
        self.shown = None
        self.yolo_off = False     # set while YOLO is off: frames queued before then are not shown as live
        self.frozen = False       # set while the camera serves the same old video again: queued frames are not shown as live
        self.detect_s = 0.0       # seconds one frame takes on a local model, 0 on the AI worker; the reader thins to it
        self.answered_remote = None   # did the last frame's model run on an AI worker; None before the first answer
