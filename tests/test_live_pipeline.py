"""The live picture pipeline: the player clock (when a frame is shown, underrun, time jumps), frame thinning by
video time and the width cap. Pure logic: no threads, no network. The clock is a fake that the test moves."""
import numpy as np

from backend.vision.live_pipeline import (BUFFER, FROZEN_S, SHOW, WAIT, FrameThinner, FrozenCheck, PlayerClock, buffer_for,
                                          shrink)


class FakeClock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def make_clock(buffer_s=6.0):
    wall = FakeClock()
    return PlayerClock(buffer_s, rebuffer_s=1.0, clock=wall), wall


def test_holds_the_buffer_before_the_first_picture():
    pc, wall = make_clock()
    assert pc.step(0.0, buffered_s=5.9) == BUFFER
    assert pc.step(0.0, buffered_s=6.0) == SHOW


def test_frames_show_at_the_pace_of_their_video_time():
    pc, wall = make_clock()
    assert pc.step(0.0, buffered_s=6.0) == SHOW          # anchored: video 0 is due now (wall 0)
    assert pc.step(1.0, buffered_s=5.0) == WAIT          # video 1.0 is due at wall 1.0
    wall.t = 0.99
    assert pc.step(1.0, buffered_s=5.0) == WAIT
    wall.t = 1.0
    assert pc.step(1.0, buffered_s=5.0) == SHOW


def test_underrun_holds_and_rebuffers_about_a_second():
    pc, wall = make_clock()
    assert pc.step(0.0, buffered_s=6.0) == SHOW
    pc.underrun()
    wall.t = 10.0
    assert pc.step(10.0, buffered_s=0.5) == BUFFER
    assert pc.step(10.0, buffered_s=1.0) == SHOW         # restarts at once, from this frame
    assert pc.step(10.04, buffered_s=0.0) == WAIT         # next frame due 0.04 s after the anchor (wall 10.04)
    wall.t = 10.04
    assert pc.step(10.04, buffered_s=0.0) == SHOW


def test_a_backwards_video_jump_restarts_the_clock():
    pc, wall = make_clock()
    assert pc.step(100.0, buffered_s=6.0) == SHOW
    wall.t = 3.0
    assert pc.step(2.0, buffered_s=5.0) == BUFFER        # reconnect: video started again
    assert pc.step(2.0, buffered_s=6.0) == SHOW


def test_a_forward_jump_of_more_than_ten_seconds_restarts_the_clock():
    pc, wall = make_clock()
    assert pc.step(0.0, buffered_s=6.0) == SHOW
    wall.t = 1.0
    assert pc.step(10.5, buffered_s=6.0) == SHOW         # 10.5 s on: within the window, no restart
    assert pc.step(30.0, buffered_s=0.0) == BUFFER       # 19.5 s on: restart, buffer again


def test_a_jump_of_exactly_ten_seconds_is_not_a_restart():
    pc, wall = make_clock()
    assert pc.step(0.0, buffered_s=6.0) == SHOW
    wall.t = 0.5
    assert pc.step(10.0, buffered_s=0.0) == WAIT


def run_player(arrivals, end, buffer_s=6.0, step=0.01):
    """arrivals: [(wall second, [video times])]. Plays the queue the way the player loop does and returns the
    wall times at which each frame was shown."""
    pc, wall = make_clock(buffer_s)
    ready, shown = [], []
    newest = None
    pending = None
    t = 0.0
    arrivals = sorted(arrivals)
    while t <= end:
        wall.t = t
        while arrivals and arrivals[0][0] <= t + 1e-9:
            for v in arrivals.pop(0)[1]:
                ready.append(v)
                newest = v
        if pending is None and ready:
            pending = ready.pop(0)
        if pending is None:
            pc.underrun()
        elif pc.step(pending, buffered_s=newest - pending) == SHOW:
            shown.append(t)
            pending = None
        t = round(t + step, 6)
    return shown


def segments(first_wall, walls, seg_s=5.0, fps=25.0):
    """HLS-style: each 5 s video segment arrives all at once, at the wall time in walls."""
    out = []
    for k, wall_t in enumerate(walls):
        out.append((wall_t, [round(k * seg_s + i / fps, 3) for i in range(int(seg_s * fps))]))
    return out


def test_bursty_arrivals_give_an_even_picture():
    # Segments arrive every 5 s, and the fourth one 5 s late: a 6 s buffer covers the stall
    shown = run_player(segments(0, [0, 5, 10, 20, 25, 30]), end=60)
    gaps = [b - a for a, b in zip(shown, shown[1:])]
    assert len(shown) == 6 * 125      # every frame shown once: 30 s of video at 25 fps
    assert max(gaps) <= 0.0501        # 25 fps picture: one frame every 0.04 s (0.01 s sim steps), never a jump


def test_a_stall_longer_than_the_buffer_holds_and_resumes():
    # Segment 3 comes 10 s late: the picture holds from about wall 20 and resumes about a second after the
    # segment is in (wall 30 here: it is in the queue at once)
    shown = run_player(segments(0, [0, 5, 10, 30, 35, 40]), end=60)
    assert not [w for w in shown if 20.1 < w < 29.9]
    assert any(29.9 <= w <= 30.5 for w in shown)


def test_thinner_keeps_target_fps_by_video_time():
    th = FrameThinner(10.0)
    kept = [v for v in [i / 25.0 for i in range(50)] if th.keep(v)]
    assert 19 <= len(kept) <= 21          # about 2 s of video at 10 fps, from 25 fps input


def test_thinner_keeps_every_frame_of_a_slower_source():
    th = FrameThinner(25.0)
    assert all(th.keep(i / 10.0) for i in range(30))


def test_thinner_restarts_after_a_backwards_jump():
    th = FrameThinner(10.0)
    assert th.keep(50.0)
    assert th.keep(1.0)                   # earlier video time: reconnect, keep it


def test_shrink_caps_the_width_at_1280():
    wide = np.zeros((1080, 1920, 3), dtype=np.uint8)
    out = shrink(wide)
    assert out.shape[1] == 1280 and out.shape[0] == 720
    small = np.zeros((288, 352, 3), dtype=np.uint8)
    assert shrink(small) is small


def test_thinner_a_smaller_step_takes_effect_at_once():
    thin = FrameThinner(10)
    thin.step = 8.0                     # one slow detection
    assert thin.keep(0.0)
    thin.step = 0.1                     # detection is fast again
    assert thin.keep(0.1)


def test_frozen_check_first_frame_is_not_stuck():
    assert FrozenCheck().stuck(np.zeros((4, 4, 3), np.uint8), now=100.0) is False


def test_frozen_check_same_picture_early_is_not_stuck():
    f, a = FrozenCheck(), np.zeros((4, 4, 3), np.uint8)
    f.stuck(a, now=100.0)
    assert f.stuck(a, now=100.0 + FROZEN_S - 1) is False


def test_frozen_check_same_picture_late_is_stuck():
    f, a = FrozenCheck(), np.zeros((4, 4, 3), np.uint8)
    f.stuck(a, now=100.0)
    assert f.stuck(a, now=100.0 + FROZEN_S + 1) is True


def test_frozen_check_a_new_picture_resets_the_clock():
    f = FrozenCheck()
    old, new = np.zeros((4, 4, 3), np.uint8), np.full((4, 4, 3), 200, np.uint8)
    f.stuck(old, now=100.0)
    assert f.stuck(new, now=100.0 + FROZEN_S + 1) is False
    assert f.stuck(new, now=100.0 + FROZEN_S + 2) is False   # new picture seen just now: not stuck
    assert f.stuck(new, now=100.0 + 2 * FROZEN_S + 3) is True


def test_a_slow_host_gets_the_longer_buffer():
    assert buffer_for("https://camera1.iticfoundation.org/hls/cam.m3u8", 6.0) == (12.0, 4.0)


def test_the_similar_named_fast_host_keeps_the_normal_buffer():
    assert buffer_for("https://camerai1.iticfoundation.org/hls/cam.m3u8", 6.0) == (6.0, 1.0)


def test_other_hosts_keep_the_normal_buffer():
    assert buffer_for("https://example.com/cam.m3u8", 6.0) == (6.0, 1.0)


def test_no_url_keeps_the_normal_buffer():
    assert buffer_for(None, 6.0) == (6.0, 1.0)


def test_a_larger_configured_buffer_is_kept_for_a_slow_host():
    assert buffer_for("https://camera1.iticfoundation.org/hls/cam.m3u8", 20.0) == (20.0, 4.0)
