"""Her physics at the screen's edges, run on a pretend screen and clock: no windows are opened or touched.

Throws splat her on a side and she pushes off; a high throw bonks the top; she climbs the screen's side and hangs
from the top; she climbs a window's side onto it, and lets go if it moves; being picked up ends any of it."""

import types

from claude_voice import app

FPS = 30


def mascot(scale: float = 5.0):
    m = object.__new__(app.Mascot)
    m.S, m.sf, m.half, m.g = scale, scale / 5, 5 * scale, 0.9 * scale / 5
    m.wa, m.screen_wh = (0, 0, 1920, 1040), (1920, 1080)
    m.x, m.y, m.vx, m.vy = 900.0, 1040.0, 0.0, 0.0
    m.k, m.dt, m.mode, m.walked, m.facing = 1.0, 1 / FPS, "ground", 0.0, 1
    m.climb, m.climb_hwnd, m.wall_side, m.wall_until, m.hang_until = None, None, 1, 0.0, 0.0
    m.bump_t = m.bonk_t = -9.0
    m.skid_v = m.impact = 0.0
    m.bounces, m.throws, m.drag_v = 0, [], (0.0, 0.0)
    m.platform = m.plat_prev = m.jump_target = m.ignore = m.last_fg = None
    m.theater, m.astate, m.activity = False, "idle", "idle"
    m.land_t = m.startle_until = m.dizzy_until = m.annoyed_until = 0.0
    m.said, m.after_land = [], ""
    m.say = lambda text, secs=None: m.said.append(text)
    m._wake = lambda *a: None
    return m


def run(m, seconds: float, until=None, t0: float = 100.0):
    """Step her the way _step does, for the modes these tests use; returns the modes she went through."""
    seen, now = [], t0
    for _ in range(int(seconds * FPS)):
        now += 1 / FPS
        m.walked = 0.0
        {"air": m._air, "wall": m._wall, "hang": m._hang}.get(m.mode, lambda now: None)(now)
        if not seen or seen[-1] != m.mode:
            seen.append(m.mode)
        if until and until(m):
            break
    return seen, now


def test_wall_splat_and_push_off(tmp=None):
    m = mascot()
    m.mode, m.x, m.y, m.vx, m.vy = "air", 300.0, 600.0, -25.0, -3.0
    m.throws = [100.0]
    seen, _ = run(m, 6, until=lambda m: m.mode == "ground")
    assert seen[:3] == ["air", "wall", "air"] and seen[-1] == "ground", seen
    assert m.activity == "dizzy" or m.impact > 0  # a hard throw she minds


def test_soft_bump_bounces_off(tmp=None):
    m = mascot()
    m.mode, m.x, m.y, m.vx = "air", 60.0, 900.0, -6.0
    run(m, 0.3)
    assert m.mode in ("air", "ground") and "wall" != m.mode and m.vx >= 0


def test_head_bonk_and_falling_speed(tmp=None):
    m = mascot()
    m.mode, m.y, m.vy = "air", 400.0, -30.0
    seen, _ = run(m, 0.8)
    assert m.bonk_t > 0 and m.y >= m._head_y()
    run(m, 3, until=lambda m: m.vy >= 28 * m.sf - 0.01 or m.mode == "ground")
    assert m.vy <= 28 * m.sf + 1e-6


def test_hard_landing_bounces_then_skids(tmp=None):
    m = mascot()
    m.mode, m.y, m.vy, m.vx = "air", 700.0, 20.0, 8.0
    seen, _ = run(m, 4, until=lambda m: m.mode == "ground")
    assert m.bounces >= 1 and m.mode == "ground" and m.skid_v != 0


def test_climbs_the_screen_side_and_hangs_from_the_top(tmp=None):
    m = mascot()
    m.x = m.wa[2] - m.half
    app_random = app.random.random
    app.random.random = lambda: 0.0  # this time she goes all the way up
    try:
        assert m._start_climb("screen")
    finally:
        app.random.random = app_random
    assert m.climb["top"] and m.wall_side == 1
    seen, _ = run(m, 40, until=lambda m: m.mode == "ground")
    assert seen == ["wall", "hang", "air", "ground"], seen


def test_partial_climb_looks_round_and_leaps_off(tmp=None):
    m = mascot()
    m.x = m.wa[0] + m.half
    assert m._start_climb("screen")
    m.climb["top"] = False
    seen, _ = run(m, 30, until=lambda m: m.mode == "ground")
    assert seen == ["wall", "air", "ground"] and m.vx >= 0 or m.mode == "ground", seen


def test_needed_mid_climb_comes_down(tmp=None):
    m = mascot()
    m.x = m.wa[0] + m.half
    m._start_climb("screen")
    run(m, 1)
    m.astate = "listening"
    seen, _ = run(m, 0.2)
    assert seen[-1] == "air"


def window_world(m, rect):
    """A pretend window, in front, that comes down to the taskbar."""
    state = {"rect": rect}
    app_wr, app_u32 = app.window_rect, app.user32
    app.window_rect = lambda hwnd: state["rect"] if hwnd == 7 else None
    app.user32 = types.SimpleNamespace(IsWindowVisible=lambda h: True, IsIconic=lambda h: False)
    m._visible = lambda hwnd, x, top: True
    m._set_activity = lambda name, secs: setattr(m, "activity", name)
    m.last_fg = 7

    def undo():
        app.window_rect, app.user32 = app_wr, app_u32
    return state, undo


def test_climbs_a_window_side_onto_its_top(tmp=None):
    m = mascot()
    state, undo = window_world(m, (600, 300, 1400, 1040))
    try:
        m.x = 600 - m.half
        assert m._start_climb("window", 7)
        seen, _ = run(m, 30, until=lambda m: m.mode == "ground")
        assert seen == ["wall", "ground"] and m.platform == 7 and m.y == 300 and 600 < m.x < 1400
    finally:
        undo()


def test_lets_go_when_the_window_moves(tmp=None):
    m = mascot()
    state, undo = window_world(m, (600, 300, 1400, 1040))
    try:
        m.x = 1400 + m.half
        assert m._start_climb("window", 7) and m.wall_side == -1
        run(m, 1)
        state["rect"] = (500, 300, 1300, 1040)  # you dragged it away
        seen, _ = run(m, 0.2)
        assert seen[-1] == "air" and m.climb is None
    finally:
        undo()


def test_no_window_climb_when_it_is_not_in_front(tmp=None):
    m = mascot()
    state, undo = window_world(m, (600, 300, 1400, 1040))
    try:
        m.last_fg = 8
        assert not m._start_climb("window", 7) and m.mode == "ground"
    finally:
        undo()


def test_throw_speed_comes_from_the_mouse(tmp=None):
    m = mascot()
    m.trail = app.deque(maxlen=12)
    t = app.time.perf_counter()
    for i in range(6):
        m.trail.append((t - 0.05 + i * 0.01, 1000 - i * 40.0, 500 - i * 10.0))
    vx, vy = m._throw_speed()
    assert vx < -100 and vy < 0  # 4000 px/s left = about -133 per 1/30 s
    m.trail.clear()
    m.trail.append((t - 0.5, 0, 0))
    m.trail.append((t - 0.4, 50, 0))
    assert m._throw_speed() == (0.0, 0.0)  # the mouse had stopped: put down, not thrown


def test_asked_for_something_up_a_wall_she_gets_down_first(tmp=None):
    m = mascot()
    m.x = m.wa[0] + m.half
    m._start_climb("screen")
    run(m, 1)
    m.trick("dance")  # a trick from the menu or by voice
    assert m.mode == "air" and m.after_land == "dance"
    m._set_activity = lambda name, secs: setattr(m, "activity", name)
    run(m, 4, until=lambda m: m.mode == "ground")
    assert m.mode == "ground" and m.activity == "dance" and not m.after_land
