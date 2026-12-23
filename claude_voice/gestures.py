"""Webcam hand-gesture mouse control (MediaPipe hand landmarks).

Poses (hold your hand up, palm facing the camera):
  point  (index finger up, others down)       -> move the cursor
  pinch  (thumb tip to index tip)             -> quick pinch = left click (twice = double click),
                                                 hold, or move while pinching = drag
  pinch  (thumb tip to middle tip)            -> right click
  V      (index + middle up)                  -> scroll like a joystick: hand up/down (or left/right)
                                                 from where the V started; further = faster
  pinch  (thumb tip to ring tip)              -> middle click (opens a link in a new tab)
  pinch  (thumb tip to little-finger tip)     -> Back
  open palm swiped sideways                   -> Alt+Tab: keep the palm open and move it left or right to
                                                 choose a window; make a fist (or lower your hand) to pick it
  thumbs up / thumbs down, held               -> Yes / No, when Juniper is asking you something
  open palm or fist                           -> nothing (rest your hand; the cursor stays put). Like
                                                 lifting a mouse: re-place your hand, point again, carry on

With a second hand up (the one on your left; your right hand stays the mouse):
  pinch thumb to index (held)                 -> hold Ctrl     pinch thumb to middle (held) -> hold Shift
  V                                           -> scroll, while the mouse hand keeps the cursor still
  pinch thumb to ring and turn the hand       -> volume dial (clockwise = louder)
  1, 3, 4 or 5 fingers held still             -> a shortcut each (settings.json "gesture_shortcuts"); 2 = the V
  thumb slid along the raised index finger    -> fine scrolling
Open palm shaken side to side three times      -> a wave: Juniper waves back and comes over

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
from pynput.keyboard import Controller as Keyboard, Key
from pynput.mouse import Button, Controller as Mouse

from . import camview, config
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
_SWIPE_DIST, _SWIPE_TIME = 0.14, 0.35  # an open palm moved this far sideways (camera widths) this fast opens Alt+Tab
_SWITCH_STEP = 0.07  # then: palm movement per window
_SWITCH_SETTLE = 0.3  # the swipe's own follow-through doesn't count as choosing
_SWITCH_MOST = 20.0  # Alt is never held longer than this
_THUMB_HOLD = 0.5  # seconds a thumbs up/down is held before it answers
_DIAL_STEP = 15.0  # degrees of turn per volume step
_WAVE_STROKES, _WAVE_TIME, _WAVE_SIZE = 3, 1.6, 0.05  # a wave: this many shakes, within this long, at least this big
_COUNT_HOLD = 0.8  # fingers counted on the second hand, held still this long, run their shortcut
_SLIDE_NEAR = 0.2  # the thumb is on the index finger when it's this close to it (palm lengths)
_SLIDE_STEP = 0.05  # thumb movement along the finger (finger lengths) per quarter of a wheel notch
SHORTCUTS = {"1": "play/pause", "3": "task view", "4": "show desktop", "5": "mute"}  # fingers -> what they do
NAMED = {"play/pause": "media_play_pause", "next track": "media_next", "previous track": "media_previous",
         "mute": "media_volume_mute", "task view": "cmd+tab", "show desktop": "cmd+d", "snip": "cmd+shift+s",
         "copy": "ctrl+c", "paste": "ctrl+v", "undo": "ctrl+z", "new tab": "ctrl+t", "reopen tab": "ctrl+shift+t"}
_ALIASES = {"win": "cmd", "windows": "cmd", "control": "ctrl", "escape": "esc", "return": "enter"}


def _combo(text: str) -> list:
    """'ctrl+shift+t', 'win+d' or a name from NAMED -> pynput keys."""
    keys = []
    for part in NAMED.get(text.strip().lower(), text).lower().replace(" ", "").split("+"):
        part = _ALIASES.get(part, part)
        if len(part) == 1:
            keys.append(part)
        elif hasattr(Key, part):
            keys.append(getattr(Key, part))
        else:
            raise ValueError(f"unknown key {part!r}")
    return keys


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


def _ratchet(value: float, sent: int, give: float = 0.65) -> int:
    """Whole steps that follow a moving value without flickering at the edge between two steps."""
    while value - sent > give:
        sent += 1
    while sent - value > give:
        sent -= 1
    return sent


class _Keys:
    """Keys pressed for gestures. Every held key is let go when the hand goes or gestures stop."""

    def __init__(self, keyboard=None) -> None:
        self.kb = keyboard or Keyboard()
        self.held: list = []

    def hold(self, key) -> None:
        if key not in self.held:
            self.kb.press(key)
            self.held.append(key)

    def tap(self, key, shift: bool = False) -> None:
        shift = shift and Key.shift not in self.held
        if shift:
            self.kb.press(Key.shift)
        self.kb.press(key)
        self.kb.release(key)
        if shift:
            self.kb.release(Key.shift)

    def let_go(self, *keys) -> None:
        for key in reversed(list(self.held)):
            if not keys or key in keys:
                self.held.remove(key)
                try:
                    self.kb.release(key)
                except Exception:
                    log.exception("Letting go of %s failed", key)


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
        self.keys = _Keys()
        self.on_thumb: Callable[[bool], bool] | None = None  # thumbs up/down: answers a question if one is waiting
        self.on_wave: Callable[[], None] | None = None  # you waved at the camera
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
        # palm swipe = Alt+Tab
        self._sweep: collections.deque[tuple[float, float, float]] = collections.deque()
        self._switch: dict | None = None
        self._switched_at = float("-inf")
        self._swipe_at: tuple[float, int, float] | None = None  # a swipe that may still turn into a wave: (when, way, x)
        self._held_n: str | None = None  # fingers counted on the second hand
        self._held_at, self._held_xy, self._held_done = 0.0, (0.0, 0.0), False
        self._slide: list | None = None  # [steps sent] while the thumb slides along the index finger
        # ring / little-finger pinches, thumbs
        self._xpinch: str | None = None
        self._xcount = 0
        self._thumb: str | None = None
        self._thumb_at, self._thumb_done = 0.0, False
        # the second hand
        self._hup = dict.fromkeys(_TIP, False)
        self._helper_at = 0.0
        self._hpinch: str | None = None
        self._hcand, self._hcount = None, 0
        self._hpinch_at = 0.0
        self._dial: list | None = None  # [angle when it began, steps sent]
        self._hscroll_from: tuple[float, float] | None = None
        self._help_label = ""
        self._main_xy: tuple[float, float] | None = None
        self._help_xy: tuple[float, float] | None = None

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
        landmarker = None  # (one hand, two hands): looking for a second hand costs as much again, so the
        last_ts = tick = 0  # two-hand one runs on every 6th picture, or every picture while two hands are up
        hand_at = looked_at = two_until = 0.0  # when a hand was last seen, last looked for; two hands seen until
        while not self._quit.is_set():
            if not self._enabled.is_set():
                if camera is not None:
                    self._end_drag()  # first: closing the camera can take a moment
                    self._let_go_keys()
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

                landmarker = tuple(vision.HandLandmarker.create_from_options(
                    vision.HandLandmarkerOptions(
                        base_options=BaseOptions(model_asset_path=self.model_path),
                        running_mode=vision.RunningMode.VIDEO,
                        num_hands=n,
                        min_hand_detection_confidence=0.6,
                        min_hand_presence_confidence=0.5,
                        min_tracking_confidence=0.5,
                    )
                ) for n in (1, 2))
            frame, taken = camera.newest()
            if frame is None:
                if time.monotonic() - taken > 5:
                    log.error("The camera stopped sending pictures")
                    self._enabled.clear()
                    self.notify("The camera stopped sending pictures, so gesture control is off.")
                continue
            frame = _brighten(cv2.flip(frame, 1))  # mirror, so moving right moves the cursor right
            hands = []
            if taken - hand_at < 2 or taken - looked_at > 0.07:  # no hand for a while: look less often
                looked_at = taken
                ts = max(int(taken * 1000), last_ts + 1)
                last_ts = ts
                image = mp.Image(image_format=mp.ImageFormat.SRGB,
                                 data=cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
                tick += 1
                two = taken < two_until or tick % 6 == 0
                result = landmarker[two].detect_for_video(image, ts)
                if result.hand_landmarks:
                    hands, hand_at = list(result.hand_landmarks[:2]), taken
                if len(hands) == 2:
                    two_until = taken + 1.5
            h, w = frame.shape[:2]
            try:
                self._hands(hands, w / h, taken)
                if self.view_width and taken - self._drawn_at > 0.028:  # the corner picture, about 30 a second
                    self._drawn_at = taken
                    self.picture = camview.draw(frame, hands, self.showing(taken) if hands else "none",
                                                self.view_width, self._help_label if hands else "")
            except Exception:
                log.exception("Gesture step failed")
                self._let_go_keys()  # never leave Alt or Ctrl held down
            self._frames += 1
            if self._frames == 300:
                log.info("Hand tracking at %.0f fps, %.0f ms behind the camera",
                         300 / (time.monotonic() - self._since), (time.monotonic() - taken) * 1000)
        self._end_drag()
        self._let_go_keys()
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
        self._fingers(p, self._up)
        up = self._up
        if up["index"] and up["middle"] and not up["ring"] and not up["pinky"] and gap_m > _PINCH_OFF:
            return "scroll", gap_i, gap_m
        if up["index"] and not up["middle"] and not up["ring"]:
            return "point", gap_i, gap_m
        return "idle", gap_i, gap_m

    @staticmethod
    def _fingers(p, up: dict) -> dict:
        """Which fingers are up. One is up when its tip is clearly further from the wrist than its middle joint
        (and stays up until it is clearly bent, so a half-bent finger doesn't flicker)."""
        palm = math.dist(p[0], p[9]) or 1e-6
        for f in _TIP:
            straight = math.dist(p[0], p[_TIP[f]]) / (math.dist(p[0], p[_PIP[f]]) or 1e-6)
            length = math.dist(p[_MCP[f]], p[_TIP[f]]) / palm
            up[f] = straight > (1.02 if up[f] else 1.12) and length > (0.48 if up[f] else 0.55)
        return up

    @staticmethod
    def _thumb_way(p) -> str | None:
        """'up' or 'down' for a thumbs up or down (the fingers curled, the thumb out), else None."""
        palm = math.dist(p[0], p[9]) or 1e-6
        if math.dist(p[4], p[5]) / palm < 0.6 or math.dist(p[4], p[2]) / palm < 0.55:
            return None  # the thumb isn't out
        knuckles = [p[i][1] for i in (5, 9, 13, 17)]
        if p[4][1] < min(knuckles) - 0.35 * palm and p[3][1] < p[2][1]:
            return "up"
        if p[4][1] > max(knuckles) + 0.35 * palm and p[3][1] > p[2][1]:
            return "down"
        return None

    def _other_pinch(self, p, gap_i: float, gap_m: float) -> str | None:
        """Thumb on the ring finger or the little finger, with the fingers before it still up."""
        if gap_i < _PINCH_OFF or gap_m < _PINCH_OFF:
            return None
        palm = math.dist(p[0], p[9]) or 1e-6
        for finger, others in (("ring", ("index", "middle")), ("pinky", ("index", "middle", "ring"))):
            gap = math.dist(p[4], p[_TIP[finger]]) / palm
            if self._xpinch == finger:
                if gap < _PINCH_OFF:
                    return finger
            elif gap < _PINCH_ON and self._reaching(p, finger) and all(self._up[o] for o in others):
                return finger
        return None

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
                self._end_switch(now)  # lowering your hand picks the window
                self._sweep.clear()
                self._swipe_at = None
                self._xpinch, self._xcount, self._thumb = None, 0, None
            return
        self._last_seen = now
        step, self._frame_t = min(max(now - self._frame_t, 0.005), 0.1), now
        self.pointer.tau += 0.1 * (min(step, 0.05) * 0.45 - self.pointer.tau)
        p = self._points(hand, aspect)
        seen, gap_i, gap_m = self._classify(p)
        # the middle of the palm: barely moves when the fingers do (pinching, curling)
        palm = (0, 5, 9, 13, 17)
        anchor = (sum(hand[i].x for i in palm) / 5, sum(hand[i].y for i in palm) / 5)
        if self._switch is not None:
            self._choose(anchor, now)
            return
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

        extra = self._other_pinch(p, gap_i, gap_m)
        if extra:
            self._xcount = self._xcount + 1 if self._xpinch == extra else 1
            self._xpinch = extra
            if self._xcount == 2:  # seen twice, so one bad frame can't click
                self.pointer.rate, self._scroll_from = (0.0, 0.0), None
                if extra == "ring":
                    self.pointer.snap(*(self._position_before(now - _ROLLBACK) or self.pointer.where()))
                    self.mouse.click(Button.middle)
                else:
                    self.mouse.click(Button.x1)  # the mouse's Back button
                self._flash = ("mclick" if extra == "ring" else "back", now + 0.35)
            if self._xcount >= 2:
                self._pose = "mclick" if extra == "ring" else "back"
            self._track(anchor, now)
            return
        self._xpinch, self._xcount = None, 0

        thumb = self._thumb_way(p) if not any(self._up.values()) else None
        if thumb is None:
            self._thumb = None
        elif self._thumb != thumb:
            self._thumb, self._thumb_at, self._thumb_done = thumb, now, False
        elif not self._thumb_done and now - self._thumb_at >= _THUMB_HOLD:
            self._thumb_done = True
            if self.on_thumb and self.on_thumb(thumb == "up"):
                self._flash = ("yes" if thumb == "up" else "no", now + 0.8)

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
        elif self._scroll_from is not None:
            self._scroll_from, self.pointer.rate = None, (0.0, 0.0)
        self._pose = pose
        if seen == "idle" and all(self._up.values()) and now - self._switched_at > 0.8:
            self._swiping(anchor, now)
        else:
            self._sweep.clear()
            self._swipe_at = None

    # -- palm swipe: Alt+Tab -----------------------------------------------------
    @staticmethod
    def _strokes(samples, give: float = 0.03) -> list:
        """Side-to-side movements in (time, x, y) samples: [(start, furthest), ...], the last one may be going on."""
        out, start, peak, way = [], samples[0], samples[0], 0
        for s in samples[1:]:
            if way == 0:
                if abs(s[1] - start[1]) > give:
                    way, peak = (1 if s[1] > start[1] else -1), s
                continue
            if (s[1] - peak[1]) * way > 0:
                peak = s
            elif abs(s[1] - peak[1]) > give:  # turned back
                out.append((start, peak))
                start, peak, way = peak, s, -way
        if way:
            out.append((start, peak))
        return out

    def _swiping(self, anchor, now: float) -> None:
        """An open palm: one quick sideways swipe = Alt+Tab, shaking it side to side = a wave. The swipe waits for
        the hand to stop (a fraction of a second), so the first shake of a wave doesn't open Alt+Tab."""
        self._sweep.append((now, anchor[0], anchor[1]))
        while now - self._sweep[0][0] > _WAVE_TIME:
            self._sweep.popleft()
        shakes = [s for s in self._strokes(list(self._sweep)) if abs(s[1][1] - s[0][1]) >= _WAVE_SIZE]
        if len(shakes) >= _WAVE_STROKES:
            self._sweep.clear()
            self._swipe_at, self._switched_at = None, now  # no swipe for a moment after
            self._flash = ("wave", now + 1.0)
            log.info("Gestures: a wave")
            if self.on_wave:
                self.on_wave()
            return
        if self._swipe_at is None:
            recent = [s for s in self._sweep if now - s[0] <= _SWIPE_TIME]
            dx, dy = anchor[0] - recent[0][1], anchor[1] - recent[0][2]
            if abs(dx) > _SWIPE_DIST and abs(dy) < 0.6 * abs(dx):
                self._swipe_at = (now, 1 if dx > 0 else -1, anchor[0])
            return
        at, way, far = self._swipe_at
        far = max(far, anchor[0]) if way > 0 else min(far, anchor[0])
        self._swipe_at = (at, way, far)
        if (far - anchor[0]) * way > _WAVE_SIZE:
            return  # coming back: perhaps a wave; if not, it's no swipe either (wait for the next one)
        last = [s for s in self._sweep if now - s[0] <= 0.1]
        stopped = abs(anchor[0] - last[0][1]) < 0.012
        if now - at >= 0.1 and stopped or now - at > 0.45:
            self._sweep.clear()
            self._swipe_at = None
            self.pointer.rate, self._scroll_from = (0.0, 0.0), None
            self.keys.hold(Key.alt)
            self.keys.tap(Key.tab)
            self._switch = {"at": now, "ref": None, "sent": 0, "fist": 0}
            self._pose = "switch"
            log.info("Gestures: Alt+Tab")

    def _choose(self, anchor, now: float) -> None:
        """Alt+Tab is open: the open palm moves the choice; a fist picks it."""
        s, self._pose = self._switch, "switch"
        if not any(self._up.values()):
            s["fist"] += 1
            if s["fist"] >= 2:
                self._end_switch(now)
            return
        s["fist"] = 0
        if now - s["at"] > _SWITCH_MOST:
            self._end_switch(now)
            return
        if now - s["at"] < _SWITCH_SETTLE:
            return
        if s["ref"] is None:
            s["ref"] = anchor[0]
            return
        want = _ratchet((anchor[0] - s["ref"]) / _SWITCH_STEP, s["sent"])
        for _ in range(abs(want - s["sent"])):
            self.keys.tap(Key.tab, shift=want < s["sent"])
        s["sent"] = want

    def _end_switch(self, now: float | None = None) -> None:
        if self._switch is not None:
            self._switch = None
            self.keys.let_go(Key.alt)  # Windows switches to the window that's chosen
            self._switched_at = time.monotonic() if now is None else now
            self._sweep.clear()
            self._pose = "idle"

    # -- the second hand ----------------------------------------------------------
    def _hands(self, hands, aspect: float = 4 / 3, now: float | None = None) -> None:
        """Up to two hands: the one on the right of the (mirrored) picture, your right hand, is the mouse."""
        now = time.monotonic() if now is None else now
        hands = [h for h in hands if h is not None and math.dist(
            (h[0].x * aspect, h[0].y), (h[9].x * aspect, h[9].y)) >= 0.06]  # tiny: someone in the background
        main = helper = None
        if len(hands) >= 2:
            helper, main = sorted(hands[:2], key=lambda h: h[9].x)
        elif hands:
            spot = (hands[0][9].x, hands[0][9].y)
            if self._help_xy and self._main_xy and now - self._helper_at < 0.5 and now - self._last_seen < 1.5 \
                    and math.dist(spot, self._help_xy) < math.dist(spot, self._main_xy):
                helper = hands[0]  # the mouse hand dropped out of sight a moment: this one is still the other
            else:
                main = hands[0]
        if main is not None:
            spot = (main[9].x, main[9].y)
            if self._main_xy and math.dist(spot, self._main_xy) > 0.2:
                self._prev = None  # a different hand, not a fast move: don't fling the cursor after it
            self._main_xy = spot
        if helper is not None:
            self._help_xy = (helper[9].x, helper[9].y)
        self._handle(main, aspect, now)
        self._helper(helper, aspect, now)

    def _helper(self, hand, aspect: float = 4 / 3, now: float | None = None) -> None:
        now = time.monotonic() if now is None else now
        if hand is None:
            if self._helper_at and now - self._helper_at > _LOST_GRACE:
                self._helper_off()
            return
        self._helper_at = now
        p = self._points(hand, aspect)
        palm = math.dist(p[0], p[9]) or 1e-6
        self._fingers(p, self._hup)
        gi, gm, gr = (math.dist(p[4], p[_TIP[f]]) / palm for f in ("index", "middle", "ring"))
        anchor = (sum(hand[i].x for i in (0, 5, 9, 13, 17)) / 5, sum(hand[i].y for i in (0, 5, 9, 13, 17)) / 5)
        if self._sliding(p, palm):
            return
        held = self._hpinch
        if held:
            still = {"index": gi, "middle": gm, "ring": gr}[held] < _PINCH_OFF
            seen = held if still else None
        elif gi < _PINCH_ON and self._reaching(p, "index"):
            seen = "index"
        elif gm < _PINCH_ON and gi > _PINCH_OFF and self._reaching(p, "middle"):
            seen = "middle"
        elif gr < _PINCH_ON and gi > _PINCH_OFF and gm > _PINCH_OFF and self._reaching(p, "ring"):
            seen = "ring"
        else:
            seen = None
        if seen != held:
            if seen is None:
                self._end_hpinch()
            else:
                self._hcount = self._hcount + 1 if self._hcand == seen else 1
                self._hcand = seen
                if self._hcount >= 2:  # seen twice: a new pinch
                    self._hpinch, self._hpinch_at, self._hcand, self._hcount = seen, now, None, 0
                    if seen == "index":
                        self.keys.hold(Key.ctrl)
                    elif seen == "middle":
                        self.keys.hold(Key.shift)
                    elif seen == "ring":
                        self._dial = [self._angle(p), 0]
        else:
            self._hcand, self._hcount = None, 0
        if self._hpinch == "ring" and self._dial:
            turn = (self._angle(p) - self._dial[0] + 180) % 360 - 180
            want = _ratchet(turn / _DIAL_STEP, self._dial[1])
            for _ in range(abs(want - self._dial[1])):
                self.keys.tap(Key.media_volume_up if want > self._dial[1] else Key.media_volume_down)
            self._dial[1] = want
        v = self._hpinch is None and self._hup["index"] and self._hup["middle"] \
            and not self._hup["ring"] and not self._hup["pinky"]
        if v:
            if self._hscroll_from is None:
                self._hscroll_from = anchor
            elif self._scroll_from is None:  # the mouse hand isn't scrolling itself
                self.pointer.rate = self._joystick(anchor, self._hscroll_from)
        elif self._hscroll_from is not None:
            self._hscroll_from = None
            if self._scroll_from is None:
                self.pointer.rate = (0.0, 0.0)
        self._help_label = "scrolling" if v else {
            "index": "Ctrl",
            "middle": "Shift", "ring": "volume"}.get(self._hpinch or "", "")
        self._counting(p, palm, anchor, now)

    def _sliding(self, p, palm: float) -> bool:
        """The second hand's thumb sliding along its raised index finger: fine scrolling. True while it does."""
        up = self._hup
        alone = up["index"] and not up["middle"] and not up["ring"] and not up["pinky"] and self._hpinch is None
        base, tip = p[5], p[8]
        seg = (tip[0] - base[0], tip[1] - base[1])
        length2 = seg[0] ** 2 + seg[1] ** 2 or 1e-9
        t = ((p[4][0] - base[0]) * seg[0] + (p[4][1] - base[1]) * seg[1]) / length2
        near = math.dist(p[4][:2], (base[0] + t * seg[0], base[1] + t * seg[1])) / palm
        on = alone and near < (_SLIDE_NEAR * 1.5 if self._slide else _SLIDE_NEAR) and \
            (0.0 if self._slide else 0.12) <= t <= (0.85 if self._slide else 0.65)
        if not on:
            if self._slide is not None:
                self._slide = None
                self._help_label = ""
            return False
        if self._slide is None:
            self._slide = [t, 0]
            self._held_n = None
        want = _ratchet((t - self._slide[0]) / _SLIDE_STEP, self._slide[1])
        if want != self._slide[1]:
            _wheel(30 * (want - self._slide[1]), sideways=False)  # towards the fingertip = scroll up
            self._slide[1] = want
        self._help_label = "fine scroll"
        return True

    def _counting(self, p, palm: float, anchor, now: float) -> None:
        """1, 3, 4 or 5 fingers up on the second hand, held still: that number's shortcut, once."""
        up = self._hup
        pattern = "".join("1" if up[f] else "0" for f in _TIP)
        thumb_out = math.dist(p[4], p[5]) / palm > 0.6
        n = {"1000": "1", "1110": "3", "1111": "5" if thumb_out else "4"}.get(pattern) \
            if self._hpinch is None and self._slide is None else None
        if n != self._held_n or math.dist(anchor, self._held_xy) > 0.03:
            self._held_n, self._held_at, self._held_xy, self._held_done = n, now, anchor, False
            return
        if n is None:
            return
        shortcuts = {**SHORTCUTS, **{str(k): v for k, v in (config.setting("gesture_shortcuts", {}) or {}).items()}}
        what = shortcuts.get(n)
        self._help_label = f"{n}: {what}" if what else ""
        if what and not self._held_done and now - self._held_at >= _COUNT_HOLD:
            self._held_done = True
            try:
                keys = _combo(what)
            except ValueError as exc:
                log.warning("Gesture shortcut %s = %r: %s", n, what, exc)
                return
            for k in keys:
                self.kb_press(k)
            for k in reversed(keys):
                self.kb_release(k)
            self._flash = ("shortcut", now + 0.8)
            log.info("Gestures: %s fingers = %s", n, what)

    def kb_press(self, key) -> None:
        self.keys.kb.press(key)

    def kb_release(self, key) -> None:
        self.keys.kb.release(key)

    @staticmethod
    def _angle(p) -> float:
        return math.degrees(math.atan2(p[9][1] - p[0][1], p[9][0] - p[0][0]))

    def _end_hpinch(self) -> None:
        was, self._hpinch = self._hpinch, None
        self._hcand, self._hcount = None, 0
        if was == "index":
            self.keys.let_go(Key.ctrl)
        elif was == "middle":
            self.keys.let_go(Key.shift)
        self._dial = None

    def _helper_off(self) -> None:
        self._end_hpinch()
        self._slide, self._held_n = None, None
        self._helper_at = 0.0
        self._hup = dict.fromkeys(_TIP, False)
        if self._hscroll_from is not None and self._scroll_from is None:
            self.pointer.rate = (0.0, 0.0)
        self._hscroll_from, self._help_label = None, ""

    def _let_go_keys(self) -> None:
        self._switch = None
        self.keys.let_go()

    def _scroll(self, anchor, now: float) -> None:
        """Joystick scrolling: the further the hand is from where the V started, the faster."""
        if self._scroll_from is None:
            self._scroll_from = anchor
            return
        self.pointer.rate = self._joystick(anchor, self._scroll_from)

    def _joystick(self, anchor, origin) -> tuple[float, float]:
        off_x = anchor[0] - origin[0]
        off_y = anchor[1] - origin[1]  # hand up = scroll down, like pushing the page up
        want = [0.0, 0.0]
        i = 1 if abs(off_y) >= abs(off_x) else 0  # one direction at a time
        off = (off_x, off_y)[i]
        mag = abs(off) - _SCROLL_DEAD
        if mag > 0:
            want[i] = math.copysign(mag * _SCROLL_SPEED * (1 + 4 * mag), off)
        return tuple(0.0 if not b else a + (b - a) * 0.4 for a, b in zip(self.pointer.rate, want))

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
