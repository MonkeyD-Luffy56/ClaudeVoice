"""Webcam hand-gesture mouse control (MediaPipe hand landmarks).

Poses (hold your hand up, palm facing the camera):
  point  (index finger up, others down)       -> move the cursor
  pinch  (thumb tip to index tip)             -> quick pinch = left click (twice = double click),
                                                 hold, or move while pinching = drag
  pinch  (thumb tip to middle tip)            -> right click
  V      (index + middle up)                  -> scroll like a joystick: hand up/down (or left/right)
                                                 from where the V started; further = faster
  open palm or fist                           -> nothing (rest your hand; the cursor stays put). Like
                                                 lifting a mouse: re-place your hand, point again, carry on

Refinements over a naive version:
- Trackpad-style movement with acceleration: slow moves give pixel-precise control, quick flicks
  cross the screen; follows the middle of your palm, which stays still while fingers move.
- Tremor dead-band, cursor held still as your fingers start closing for a click, and the second
  click of a double click lands exactly on the first.
- GESTURE_MODE=absolute for the old "hand position = screen position" mapping.
- One Euro filter on the cursor: rock-steady when you hold still, no lag when you move fast.
- A pinch only counts when that finger is reaching out: a fist, or a thumb resting on curled fingers
  while you point, doesn't click.
- The cursor glides between camera pictures (Pointer), and scrolling moves by fractions of a line.
- Dark pictures are brightened, and tracking always works on the camera's newest picture.
- Pinch hysteresis (closes at one gap, opens at a wider one): no flicker, no accidental double clicks.
- Click rollback: the click lands where the cursor was just before your fingers started to close,
  not where the pinching motion dragged it.
- Finger up/down measured from the wrist, so it works with the hand tilted or turned.
- A drag is held firmly: blurry pictures, a turning hand or a short dropout don't let go of it. It drops
  where the hand was when the fingers began to open.
- The webcam is kept at full speed in dim rooms (webcam.py).
- Low-latency camera settings (small frames, no frame queue).
"""

from __future__ import annotations

import collections
import ctypes
import logging
import math
import os
import threading
import time
from pathlib import Path
from typing import Callable

import cv2
import numpy as np
from pynput.mouse import Button, Controller as Mouse

from . import camview
from .webcam import low_light

log = logging.getLogger(__name__)

_TIP = {"index": 8, "middle": 12, "ring": 16, "pinky": 20}
_PIP = {"index": 6, "middle": 10, "ring": 14, "pinky": 18}
_MCP = {"index": 5, "middle": 9, "ring": 13, "pinky": 17}
_PINCH_ON, _PINCH_OFF = 0.24, 0.38  # fingertip gap / palm length: closes below ON, opens above OFF
_DRAG_AFTER = 0.45
_DRAG_MOVE = 0.022  # moving the pinched hand this far (camera widths) starts the drag sooner
_ROLLBACK = 0.10  # seconds: click where the cursor was just before the pinch began
_LOST_GRACE = 0.25  # seconds without a hand before it counts as gone
_DRAG_GRACE = 0.7  # the same while dragging: a fast-moving hand blurs, so wait longer before dropping things
_DRAG_OFF = 0.52  # while dragging, the fingers must open wider than this...
_DRAG_OPEN = 0.12  # ...for this many seconds before it lets go (the cursor waits meanwhile)
_SCROLL_DEAD = 0.035  # joystick dead zone (fraction of the camera picture)
_SCROLL_SPEED = 90.0  # scroll lines per second per unit of hand offset beyond the dead zone
# Trackpad-style pointer: hand movement (fraction of the camera picture) times a gain that grows
# with speed. Slow = fine control (about 1 screen pixel per hair of movement), fast = cross the screen.
_GAIN_SLOW, _GAIN_FAST = 0.45, 2.9  # screen widths per full camera width of hand movement
_V_SLOW, _V_FAST = 0.03, 0.9  # hand speed (camera widths per second) where the gain starts and stops rising
_TREMOR = 0.0010  # movements smaller than this (per frame, when slow) are hand tremor: ignored
_DOUBLE_TIME, _DOUBLE_DIST = 0.45, 14  # a second click this soon and close lands exactly on the first
# Absolute mode only (GESTURE_MODE=absolute): part of the camera picture mapped to the whole screen.
_X0, _X1, _Y0, _Y1 = 0.18, 0.82, 0.15, 0.68


class OneEuro:
    """The 1€ filter (Casiez et al.): adaptive low-pass, smooth when slow, responsive when fast."""

    def __init__(self, min_cutoff: float = 1.0, beta: float = 0.02, d_cutoff: float = 1.0) -> None:
        self.min_cutoff, self.beta, self.d_cutoff = min_cutoff, beta, d_cutoff
        self.x = self.dx = None
        self.t = 0.0

    @staticmethod
    def _alpha(cutoff: float, dt: float) -> float:
        tau = 1.0 / (2 * math.pi * cutoff)
        return 1.0 / (1.0 + tau / dt)

    def __call__(self, x: float, t: float) -> float:
        if self.x is None:
            self.x, self.dx, self.t = x, 0.0, t
            return x
        dt = max(t - self.t, 1e-3)
        self.t = t
        dx = (x - self.x) / dt
        self.dx += self._alpha(self.d_cutoff, dt) * (dx - self.dx)
        cutoff = self.min_cutoff + self.beta * abs(self.dx)
        self.x += self._alpha(cutoff, dt) * (x - self.x)
        return self.x


class Pointer:
    """Moves the real cursor. Hand positions arrive 30-60 times a second; this glides between them 125 times
    a second, and scrolls in fractions of a line. If you move the real mouse, it lets go at once."""

    def __init__(self, mouse: Mouse) -> None:
        self.mouse = mouse
        self.tau = 0.010  # how softly it follows; about half the time between camera frames
        self.target: tuple[float, float] | None = None
        self.rate = (0.0, 0.0)  # scrolling, in lines per second (right, up)
        self._at = [0.0, 0.0]
        self._set: tuple[int, int] | None = None  # where we last put it
        self._recent: collections.deque[tuple[int, int]] = collections.deque(maxlen=4)
        self.dragging = False
        self._left = [0.0, 0.0]
        self._lock = threading.RLock()
        self._closed = False

    def start(self) -> "Pointer":
        threading.Thread(target=self._run, name="pointer", daemon=True).start()
        return self

    def close(self) -> None:
        self._closed = True

    def release(self) -> None:
        with self._lock:
            self.target, self.rate = None, (0.0, 0.0)

    def where(self) -> tuple[float, float]:
        """Where the cursor is heading (or is, when we're not moving it)."""
        with self._lock:
            self._check_user()
            return self.target or self.mouse.position

    def glide(self, x: float, y: float) -> None:
        with self._lock:
            if self.target is None:
                self._at = [float(v) for v in self.mouse.position]
                self._set = None
                self._recent.clear()
            self.target = (x, y)

    def snap(self, x: float, y: float) -> None:
        """Be exactly there, now (for clicks)."""
        with self._lock:
            self.target, self._at = (float(x), float(y)), [float(x), float(y)]
            self._put()

    def _put(self) -> None:
        spot = (round(self._at[0]), round(self._at[1]))
        if spot != self._set:
            if self.dragging:
                _drag_to(*spot)  # like a real mouse: some apps ignore a drag that only teleports the cursor
            else:
                self.mouse.position = spot
            self._set = spot
            self._recent.append(spot)

    def _check_user(self) -> None:
        if self.target and self._set:
            at = self.mouse.position  # can be a move or two behind ours
            if all(math.dist(at, spot) > 3 for spot in (self._set, *self._recent)):
                self.target = None  # the real mouse moved it

    def step(self, dt: float) -> None:
        with self._lock:
            self._check_user()
            if self.target:
                k = 1 - math.exp(-dt / self.tau)
                for i in (0, 1):
                    self._at[i] += (self.target[i] - self._at[i]) * k
                self._put()
            for i, rate in enumerate(self.rate):
                self._left[i] = self._left[i] + rate * 120 * dt if rate else 0.0
                units = int(self._left[i] / 30) * 30  # quarter lines: smooth in browsers, fine elsewhere
                if units:
                    self._left[i] -= units
                    _wheel(units, sideways=i == 0)

    def _run(self) -> None:
        last = time.perf_counter()
        while not self._closed:
            time.sleep(0.008 if self.target or any(self.rate) else 0.03)
            now = time.perf_counter()
            try:
                self.step(min(now - last, 0.05))
            except Exception:
                log.exception("Moving the cursor failed")
            last = now


def _drag_to(x: int, y: int) -> None:
    user = ctypes.windll.user32
    w, h = user.GetSystemMetrics(0), user.GetSystemMetrics(1)
    user.mouse_event(0x8001, (x * 65536 + 32768) // w, (y * 65536 + 32768) // h, 0, 0)  # move | absolute


def _wheel(units: int, sideways: bool) -> None:
    ctypes.windll.user32.mouse_event(0x1000 if sideways else 0x0800, 0, 0, ctypes.c_ulong(units & 0xFFFFFFFF), 0)


class _Camera:
    """Reads the camera on its own thread, so hand tracking always gets the newest picture."""

    def __init__(self, cap) -> None:
        self.cap = cap
        self._frame = None
        self._taken = time.monotonic()
        self._new = threading.Condition()
        self._open = True
        self._thread = threading.Thread(target=self._run, name="camera", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while self._open:
            ok, frame = self.cap.read()
            if not ok:
                time.sleep(0.02)
                continue
            with self._new:
                self._frame, self._taken = frame, time.monotonic()
                self._new.notify()
        self.cap.release()

    def newest(self):
        """(picture, time taken), waiting for one that hasn't been used; picture None if none came."""
        with self._new:
            if self._frame is None:
                self._new.wait(0.5)
            frame, self._frame = self._frame, None
            return frame, self._taken

    def close(self) -> None:
        self._open = False
        self._thread.join(3)


def _brighten(frame: np.ndarray) -> np.ndarray:
    """Lift a dark picture: hands are found far more reliably."""
    light = frame[::16, ::16].mean()
    if light > 75:
        return frame
    gamma = max(0.45, math.log(95 / 255) / math.log(max(light, 8) / 255))
    return cv2.LUT(frame, (255 * (np.arange(256) / 255) ** gamma).astype(np.uint8))


class Gestures:
    def __init__(self, model_path: Path, camera_index: int, notify: Callable[[str], None]) -> None:
        self.model_path = str(model_path)
        self.camera_index = camera_index
        self.picture = None  # the newest corner picture (see camview.py); None = nothing yet
        self.view_width = 0  # how wide to draw it, 0 = don't
        self.speed = 1.0  # cursor speed, from the menu
        self._drawn_at = 0.0
        self._low_light: int | None = None  # the camera's own setting, put back afterwards
        self._frames, self._since = 0, 0.0
        self.notify = notify
        self.mode = os.environ.get("CLAUDE_VOICE_GESTURE_MODE", "relative").lower()
        self.mouse = Mouse()
        self.pointer = Pointer(self.mouse).start()
        user32 = ctypes.windll.user32
        self.screen = (user32.GetSystemMetrics(0), user32.GetSystemMetrics(1))
        self._enabled = threading.Event()
        self._quit = threading.Event()
        self._reset_state()
        threading.Thread(target=self._loop, name="gestures", daemon=True).start()

    # -- control -------------------------------------------------------------
    @property
    def enabled(self) -> bool:
        return self._enabled.is_set()

    def set(self, on: bool) -> str:
        if on:
            self._enabled.set()
            return "gesture control is on"
        self._enabled.clear()
        return "gesture control is off"

    def stop(self) -> None:
        self._enabled.clear()
        self._quit.set()

    # -- loop ------------------------------------------------------------------
    def _reset_state(self) -> None:
        self.pointer.release()
        self._flash = ("idle", 0.0)
        self._up = dict.fromkeys(_TIP, False)
        self._pinch_from = (0.0, 0.0)
        self._pinch_palm = 0.0  # palm length when the pinch began
        self._open_count = 0
        self._open_at: float | None = None  # when the fingers seemed to start opening
        self._rcount = 0
        self._rclicked = False
        self._frame_t = 0.0
        self._pose = "idle"
        self._candidate, self._count = "idle", 0
        self._pinched = self._rpinched = False
        self._pinch_start = 0.0
        self._freeze_at: tuple[int, int] | None = None
        self._dragging = False
        self._new_filters()
        self._trail: collections.deque[tuple[float, int, int]] = collections.deque(maxlen=30)
        self._prev: tuple[float, float, float] | None = None  # last filtered hand position and time
        self._last_click: tuple[float, tuple[int, int]] = (0.0, (0, 0))
        self._gap_prev = 1.0  # last thumb-index gap
        self._scroll_from: tuple[float, float] | None = None
        self._last_seen = 0.0

    def _new_filters(self) -> None:
        if self.mode == "absolute":
            self._fx, self._fy = OneEuro(1.0, 0.025), OneEuro(1.0, 0.025)  # on screen pixels
        else:
            self._fx, self._fy = OneEuro(1.4, 18.0), OneEuro(1.4, 18.0)  # on the hand position

    def _open_camera(self):
        self._low_light = low_light(self.camera_index, 0)
        cap = cv2.VideoCapture(self.camera_index, cv2.CAP_DSHOW)
        if not cap.isOpened():
            return None
        cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))  # lets most webcams run at 30-60 fps
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
        cap.set(cv2.CAP_PROP_FPS, 60)
        cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)  # always the newest frame, no backlog
        return cap

    def _loop(self) -> None:
        camera = None
        landmarker = None
        last_ts = 0
        hand_at = looked_at = 0.0  # when a hand was last seen, and last looked for
        while not self._quit.is_set():
            if not self._enabled.is_set():
                if camera is not None:
                    self._end_drag()  # first: closing the camera can take a moment
                    camera.close()
                    camera = None
                    self._restore_camera()
                    self._reset_state()
                self.picture = None
                time.sleep(0.1)
                continue
            if camera is None:
                cap = self._open_camera()
                if cap is None:
                    log.error("Cannot open camera %s", self.camera_index)
                    self._enabled.clear()
                    self.notify("I can't open the camera, so gesture control is off.")
                    continue
                log.info("Camera on, gesture control active (%.0f fps)", cap.get(cv2.CAP_PROP_FPS))
                camera = _Camera(cap)
                self._frames, self._since = 0, time.monotonic()
            if landmarker is None:
                import mediapipe as mp  # here, not at the top: 40 MB that most sessions never need
                from mediapipe.tasks.python import BaseOptions, vision

                landmarker = vision.HandLandmarker.create_from_options(
                    vision.HandLandmarkerOptions(
                        base_options=BaseOptions(model_asset_path=self.model_path),
                        running_mode=vision.RunningMode.VIDEO,
                        num_hands=1,
                        min_hand_detection_confidence=0.6,
                        min_hand_presence_confidence=0.5,
                        min_tracking_confidence=0.5,
                    )
                )
            frame, taken = camera.newest()
            if frame is None:
                if time.monotonic() - taken > 5:
                    log.error("The camera stopped sending pictures")
                    self._enabled.clear()
                    self.notify("The camera stopped sending pictures, so gesture control is off.")
                continue
            frame = _brighten(cv2.flip(frame, 1))  # mirror, so moving right moves the cursor right
            hand = None
            if taken - hand_at < 2 or taken - looked_at > 0.07:  # no hand for a while: look less often
                looked_at = taken
                ts = max(int(taken * 1000), last_ts + 1)
                last_ts = ts
                image = mp.Image(image_format=mp.ImageFormat.SRGB,
                                 data=cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
                result = landmarker.detect_for_video(image, ts)
                if result.hand_landmarks:
                    hand, hand_at = result.hand_landmarks[0], taken
            h, w = frame.shape[:2]
            try:
                self._handle(hand, w / h, taken)
                if self.view_width and taken - self._drawn_at > 0.028:  # the corner picture, about 30 a second
                    self._drawn_at = taken
                    self.picture = camview.draw(frame, hand, self.showing(taken) if hand is not None else "none",
                                                self.view_width)
            except Exception:
                log.exception("Gesture step failed")
            self._frames += 1
            if self._frames == 300:
                log.info("Hand tracking at %.0f fps, %.0f ms behind the camera",
                         300 / (time.monotonic() - self._since), (time.monotonic() - taken) * 1000)
        self._end_drag()
        if camera is not None:
            camera.close()
            self._restore_camera()
        self.pointer.close()

    def _restore_camera(self) -> None:
        if self._low_light:
            low_light(self.camera_index, self._low_light)

    def showing(self, now: float) -> str:
        """The pose to name on the picture; a click is so short that it stays up a moment longer."""
        return self._flash[0] if now < self._flash[1] and self._pose in ("idle", "point") else self._pose

    # -- gestures --------------------------------------------------------------
    @staticmethod
    def _points(hand, aspect: float) -> list[tuple[float, float, float]]:
        # x scaled by the picture's aspect ratio so distances are the same in every direction
        return [(lm.x * aspect, lm.y, lm.z * aspect) for lm in hand]

    def _classify(self, p) -> tuple[str, float, float]:
        """(pose, thumb-index gap, thumb-middle gap); gaps are relative to the palm length."""
        palm = math.dist(p[0], p[9]) or 1e-6
        gap_i = math.dist(p[4], p[8]) / palm
        gap_m = math.dist(p[4], p[12]) / palm
        # a finger is up when its tip is clearly further from the wrist than its middle joint
        # (and stays up until it is clearly bent, so a half-bent finger doesn't flicker)
        for f in _TIP:
            straight = math.dist(p[0], p[_TIP[f]]) / (math.dist(p[0], p[_PIP[f]]) or 1e-6)
            length = math.dist(p[_MCP[f]], p[_TIP[f]]) / palm
            self._up[f] = straight > (1.02 if self._up[f] else 1.12) and length > (0.48 if self._up[f] else 0.55)
        up = self._up
        if up["index"] and up["middle"] and not up["ring"] and not up["pinky"] and gap_m > _PINCH_OFF:
            return "scroll", gap_i, gap_m
        if up["index"] and not up["middle"] and not up["ring"]:
            return "point", gap_i, gap_m
        return "idle", gap_i, gap_m

    @staticmethod
    def _reaching(p, finger: str) -> bool:
        """Is this finger held out towards the thumb, not curled into the palm?"""
        palm = math.dist(p[0], p[9]) or 1e-6
        return math.dist(p[_MCP[finger]], p[_TIP[finger]]) / palm > 0.36 \
            and math.dist(p[0], p[_TIP[finger]]) > 0.86 * math.dist(p[0], p[_PIP[finger]])

    def _handle(self, hand, aspect: float = 4 / 3, now: float | None = None) -> None:
        now = time.monotonic() if now is None else now
        if hand is not None and math.dist((hand[0].x * aspect, hand[0].y), (hand[9].x * aspect, hand[9].y)) < 0.06:
            hand = None  # tiny: someone in the background
        if hand is None:
            if now - self._last_seen > (_DRAG_GRACE if self._dragging else _LOST_GRACE):  # really gone, not one blurry frame
                self._end_drag()
                self._pinched = self._rpinched = False
                self._open_at = None
                self._pose, self._candidate, self._count = "idle", "idle", 0
                self._scroll_from = None
                self._new_filters()
                self._prev = None
                self._up = dict.fromkeys(_TIP, False)
                self._rcount, self._rclicked = 0, False
                self.pointer.rate = (0.0, 0.0)
            return
        self._last_seen = now
        step, self._frame_t = min(max(now - self._frame_t, 0.005), 0.1), now
        self.pointer.tau += 0.1 * (min(step, 0.05) * 0.45 - self.pointer.tau)
        p = self._points(hand, aspect)
        seen, gap_i, gap_m = self._classify(p)
        # the middle of the palm: barely moves when the fingers do (pinching, curling)
        palm = (0, 5, 9, 13, 17)
        anchor = (sum(hand[i].x for i in palm) / 5, sum(hand[i].y for i in palm) / 5)
        closing = gap_i < 0.55 and (self._gap_prev - gap_i) / step > 0.7  # fingers on their way to a pinch
        self._gap_prev = gap_i

        # pinches, with hysteresis: they react on the first frame but don't flicker
        was_pinched = self._pinched
        size = math.dist(p[0], p[9]) or 1e-6
        flat = math.dist(p[4][:2], p[8][:2])  # the gap as seen, without the camera's poor guess at depth
        if not was_pinched:
            self._pinched = not self._rpinched and self._reaching(p, "index") and (
                gap_i < _PINCH_ON or flat / size < 0.17 and gap_i < _PINCH_OFF)
            self._pinch_palm, self._open_at, self._open_count = size, None, 0
        else:
            if self._dragging:  # a hand tilted away looks smaller, which would make the gap look wider
                gap = min(gap_i * size, flat * 1.1) / max(size, self._pinch_palm * 0.9)
                opening, wait, need = gap > _DRAG_OFF, _DRAG_OPEN, 3
            else:
                # a still hand is clicking: answer fast. A moving one is starting a drag: be sure first
                moving = math.dist(anchor, self._pinch_from) > 0.008
                opening, wait = gap_i > _PINCH_OFF, 0.09 if moving else 0.025
                need = 3 if moving else 2
            if not opening:
                self._open_at, self._open_count = None, 0
            else:
                self._open_at = self._open_at or now
                self._open_count += 1
            self._pinched = not (opening and self._open_count >= need and now - self._open_at >= wait)
            if self._pinched and opening:
                return  # opening, or just a bad picture: hold everything still until it's clear
        rp_was = self._rpinched
        self._rpinched = not self._pinched and gap_i > (_PINCH_ON if rp_was else _PINCH_OFF) and (
            gap_m < _PINCH_OFF if rp_was else gap_m < _PINCH_ON and self._reaching(p, "middle"))

        if self._pinched and not was_pinched:
            self._pinch_start, self._pinch_from = now, anchor
            self.pointer.rate, self._scroll_from = (0.0, 0.0), None
            self._freeze_at = self._position_before(now - _ROLLBACK)
            last_t, last_pos = self._last_click
            if now - last_t < _DOUBLE_TIME and self._freeze_at \
                    and math.dist(self._freeze_at, last_pos) < _DOUBLE_DIST:
                self._freeze_at = last_pos  # second click of a double click: exactly the same spot
            if self._freeze_at:
                self.pointer.snap(*self._freeze_at)
                self._trail.clear()  # forget the drift, or a quick second click would land on it
                self._trail.append((0.0, *self._freeze_at))
        if self._pinched:
            held = now - self._pinch_start
            if not self._dragging and (held > _DRAG_AFTER
                                       or held > 0.07 and math.dist(anchor, self._pinch_from) > _DRAG_MOVE):
                self.pointer.snap(*self.pointer.where())
                self.mouse.press(Button.left)  # exactly where you pinched
                self.pointer.dragging = True
                self._dragging = True
            if self._dragging:
                self._move(anchor, now)
            else:
                self._track(anchor, now)  # cursor held still, but keep following the hand
            self._pose = "drag" if self._dragging else "pinch"
            return
        if was_pinched:  # just opened
            if self._dragging:
                drop = self._position_before((self._open_at or now) - 0.04)
                if drop:
                    self.pointer.snap(*drop)
                self._end_drag()
            else:
                self.pointer.snap(*self.pointer.where())
                self.mouse.click(Button.left)
                self._last_click = (now, tuple(self.mouse.position))
                self._flash = ("pinch", now + 0.35)
            self._freeze_at = None
            self._candidate, self._count = "idle", 0
            self._pose = "idle"
            return
        if self._rpinched:
            self._rcount += 1
            if self._rcount >= 2 and not self._rclicked:  # seen twice, so one bad frame can't open a menu
                self._rclicked = True
                self.pointer.rate, self._scroll_from = (0.0, 0.0), None
                self.pointer.snap(*(self._position_before(now - _ROLLBACK) or self.pointer.where()))
                self.mouse.click(Button.right)
                self._flash = ("rpinch", now + 0.35)
            self._pose = "rpinch" if self._rclicked else self._pose
            self._track(anchor, now)
            return
        self._rcount, self._rclicked = 0, False

        # other poses must hold for 2 frames before they count (filters flicker)
        if seen == self._candidate:
            self._count += 1
        else:
            self._candidate, self._count = seen, 1
        pose = seen if self._count >= 2 else self._pose
        if pose in ("pinch", "drag", "rpinch"):
            pose = "idle"

        if pose == "point":
            if closing:
                self._track(anchor, now)  # about to click: hold the cursor where it is
            else:
                self._move(anchor, now)
        else:
            self._prev = None  # resting hand = mouse lifted: re-place your hand without moving the cursor
        if pose == "scroll":
            self._scroll(anchor, now)
        else:
            self._scroll_from, self.pointer.rate = None, (0.0, 0.0)
        self._pose = pose

    def _scroll(self, anchor, now: float) -> None:
        """Joystick scrolling: the further the hand is from where the V started, the faster."""
        if self._scroll_from is None:
            self._scroll_from = anchor
            return
        off_x = anchor[0] - self._scroll_from[0]
        off_y = anchor[1] - self._scroll_from[1]  # hand up = scroll down, like pushing the page up
        want = [0.0, 0.0]
        i = 1 if abs(off_y) >= abs(off_x) else 0  # one direction at a time
        off = (off_x, off_y)[i]
        mag = abs(off) - _SCROLL_DEAD
        if mag > 0:
            want[i] = math.copysign(mag * _SCROLL_SPEED * (1 + 4 * mag), off)
        self.pointer.rate = tuple(0.0 if not b else a + (b - a) * 0.4 for a, b in zip(self.pointer.rate, want))

    def _track(self, anchor, now: float) -> None:
        """Follow the hand without moving the cursor (so it doesn't jump when movement resumes)."""
        if self.mode != "absolute":
            self._prev = (self._fx(anchor[0], now), self._fy(anchor[1], now), now)

    def _move(self, anchor, now: float) -> None:
        w, h = self.screen
        if self.mode == "absolute":
            x = min(max((anchor[0] - _X0) / (_X1 - _X0), 0.0), 1.0) * (w - 1)
            y = min(max((anchor[1] - _Y0) / (_Y1 - _Y0), 0.0), 1.0) * (h - 1)
            self._place(self._fx(x, now), self._fy(y, now), now)
            return
        hx, hy = self._fx(anchor[0], now), self._fy(anchor[1], now)
        prev = self._prev
        if prev is None:  # hand just came back: start from wherever the cursor is now
            self._prev = (hx, hy, now)
            return
        dx, dy, dt = hx - prev[0], hy - prev[1], max(now - prev[2], 1e-3)
        dist = math.hypot(dx, dy)
        speed = dist / dt
        if dist < _TREMOR and now - prev[2] < 0.6:
            return  # tremor; a slow, steady move adds up from the same start until it counts
        self._prev = (hx, hy, now)
        k = min(max((speed - _V_SLOW) / (_V_FAST - _V_SLOW), 0.0), 1.0)
        k = k * k * (3 - 2 * k)  # smooth ease between fine and fast
        gain = (_GAIN_SLOW + (_GAIN_FAST - _GAIN_SLOW) * k) * w * self.speed
        x, y = self.pointer.where()  # wherever the real mouse left it, if that moved it
        self._place(x + dx * gain, y + dy * gain * 1.15, now)  # hands move less up/down

    def _place(self, x: float, y: float, now: float) -> None:
        w, h = self.screen
        x, y = min(max(x, 0.0), w - 1.0), min(max(y, 0.0), h - 1.0)
        self._trail.append((now, round(x), round(y)))
        self.pointer.glide(x, y)

    def _position_before(self, t: float) -> tuple[int, int] | None:
        if self.pointer.target is None:  # the real mouse moved it since
            return None
        best = None
        for at, x, y in self._trail:
            if at <= t:
                best = (x, y)
        return best or (self._trail[0][1:] if self._trail else None)

    def _end_drag(self) -> None:
        if self._dragging:
            if self.pointer.target:
                self.pointer.snap(*self.pointer.where())  # drop where the hand is, not mid-glide
            self.mouse.release(Button.left)
            self._dragging = self.pointer.dragging = False
