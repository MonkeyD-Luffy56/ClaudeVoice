"""A small stripped-down browser for the desk mascot's left screen.

Juniper's tabs open here when the desk mascot is linked: a hidden Chrome (through Playwright) with its own
profile (none of your own Chrome's logins or history), laid out like a phone 320 CSS pixels wide and drawn at
240 x 240, so pages fit the round screen. Chrome says when the page changes (its screencast); TabShow sends the
board only the parts that changed, newest first, with your cursor drawn in, as fast as the cable takes them.

You use it with your own cursor through the desk display (deskdisplay.py): clicks, the wheel and typing go to
the page. Pages that look private (passwords, banks, payments, one-time codes...) are blacked out on the robot.
"""

from __future__ import annotations

import base64
import logging
import queue
import re
import threading
import time
from pathlib import Path

import numpy as np

from .screen import PRIVATE

log = logging.getLogger(__name__)

SIZE = 240  # the screen, in pixels
CSS = 320  # the page's width in CSS pixels (phones are at least this wide; pages break below it)
ZOOM = SIZE / CSS
MOBILE_UA = ("Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) "
             "Chrome/131.0.0.0 Mobile Safari/537.36")
_CSS_TWEAKS = "::-webkit-scrollbar{display:none!important}"
ARROW = ["X", "XX", "X.X", "X..X", "X...X", "X....X", "X.....X", "X......X", "X.......X", "X........X",
         "X.........X", "X......XXXXX", "X...X..X", "X..XX..X", "X.X  X..X", "XX   X..X", "X     X..X",
         "      X..X", "       XX"]


def looks_private(url: str, title: str) -> bool:
    return bool(PRIVATE.search(f"{url} {title}"))


def draw_cursor(img: np.ndarray, x: int, y: int) -> None:
    """The arrow, tip at x, y, onto img (in place)."""
    for r, row in enumerate(ARROW):
        for c, ch in enumerate(row):
            if ch != " " and 0 <= y + r < img.shape[0] and 0 <= x + c < img.shape[1]:
                img[y + r, x + c] = (0, 0, 0) if ch == "X" else (255, 255, 255)


class DeskBrowser:
    """The browser, on a thread of its own (Playwright wants every call from one thread). open(), close() and
    the input calls can come from any thread; frame is the newest picture (240 x 240 RGB) or None."""

    def __init__(self, profile: Path, launcher=None) -> None:
        self.profile = Path(profile)
        self.launcher = launcher  # tests: a stand-in for Playwright
        self.todo: queue.Queue = queue.Queue()
        self.frame: np.ndarray | None = None
        self.changed = 0  # goes up with every new picture
        self.url, self.title = "", ""
        self.error = ""
        self.thread: threading.Thread | None = None
        self.alive = False

    # -- from any thread --
    def open(self, url: str) -> None:
        self._start()
        self.todo.put(("open", url))

    def close(self) -> None:
        if self.alive:
            self.todo.put(("quit",))

    def mouse(self, kind: str, x: float, y: float) -> None:
        """kind: move, down, up; x, y in screen pixels (0-239)."""
        self.todo.put(("mouse", kind, x / ZOOM, y / ZOOM))

    def wheel(self, dy: float) -> None:
        self.todo.put(("wheel", dy))

    def key(self, name: str) -> None:
        self.todo.put(("key", name))

    def text(self, s: str) -> None:
        self.todo.put(("text", s))

    def back(self) -> None:
        self.todo.put(("back",))

    # -- its own thread --
    def _start(self) -> None:
        if self.alive:
            return
        self.alive = True
        self.thread = threading.Thread(target=self._run, name="desk-browser", daemon=True)
        self.thread.start()

    def _run(self) -> None:
        pw = ctx = None
        try:
            if self.launcher is not None:
                ctx = self.launcher(self)
            else:
                from playwright.sync_api import sync_playwright

                pw = sync_playwright().start()
                self.profile.mkdir(parents=True, exist_ok=True)
                ctx = pw.chromium.launch_persistent_context(
                    str(self.profile), channel="chrome", headless=True, viewport={"width": CSS, "height": CSS},
                    device_scale_factor=ZOOM, is_mobile=True, has_touch=False, user_agent=MOBILE_UA,
                    args=["--mute-audio", "--disable-notifications"])
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            cdp = self._watch(ctx, page)
            ctx.on("page", lambda p: self.todo.put(("page", p)))  # a link that opens a new tab: follow it
            while True:
                try:
                    job = self.todo.get(timeout=0.01)
                except queue.Empty:
                    job = None
                if job is not None:
                    what = job[0]
                    if what == "quit":
                        break
                    try:
                        if what == "page":
                            old, page = page, job[1]
                            cdp = self._watch(ctx, page)
                            if old is not page:
                                old.close()
                        else:
                            self._do(page, job)
                    except Exception as exc:  # a page that won't load and the like: keep going
                        log.info("Desk browser: %s failed (%s)", what, exc)
                        self.error = str(exc)[:200]
                if time.monotonic() - getattr(self, "named_at", 0) > 0.5:  # which page it is (for blacking out)
                    self.named_at = time.monotonic()
                    try:
                        self.url, self.title = page.url, page.title()
                    except Exception:
                        pass
                page.wait_for_timeout(8)  # lets Chrome's messages (the pictures) in
        except Exception as exc:
            log.warning("Desk browser stopped: %s", exc)
            self.error = str(exc)[:200]
        finally:
            for thing in (ctx, pw):
                try:
                    if thing is ctx and ctx is not None:
                        ctx.close()
                    elif thing is pw and pw is not None:
                        pw.stop()
                except Exception:
                    pass
            self.alive, self.frame, self.url, self.title = False, None, "", ""
            self.changed += 1

    def _watch(self, ctx, page):
        page.add_init_script(f"addEventListener('DOMContentLoaded',()=>{{const s=document.createElement('style');"
                             f"s.textContent={_CSS_TWEAKS!r};document.head.appendChild(s)}})")
        cdp = ctx.new_cdp_session(page)

        def frame(ev) -> None:
            try:
                cdp.send("Page.screencastFrameAck", {"sessionId": ev["sessionId"]})
            except Exception:
                pass
            self._picture(ev["data"])

        cdp.on("Page.screencastFrame", frame)
        cdp.send("Page.startScreencast", {"format": "png", "maxWidth": SIZE, "maxHeight": SIZE, "everyNthFrame": 1})
        return cdp

    def _picture(self, b64: str) -> None:
        import cv2

        img = cv2.imdecode(np.frombuffer(base64.b64decode(b64), np.uint8), cv2.IMREAD_COLOR)
        if img is None:
            return
        if img.shape[0] != SIZE or img.shape[1] != SIZE:
            img = cv2.resize(img, (SIZE, SIZE), interpolation=cv2.INTER_AREA)
        self.frame = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
        self.changed += 1

    def _do(self, page, job) -> None:
        what = job[0]
        if what == "open":
            url = job[1] if re.match(r"(?i)https?://", job[1]) else "https://" + job[1]
            page.goto(url, wait_until="commit", timeout=20000)
        elif what == "mouse":
            kind, x, y = job[1:]
            page.mouse.move(x, y)
            if kind == "down":
                page.mouse.down()
            elif kind == "up":
                page.mouse.up()
        elif what == "wheel":
            page.mouse.wheel(0, job[1])
        elif what == "key":
            page.keyboard.press(job[1])
        elif what == "text":
            page.keyboard.insert_text(job[1])
        elif what == "back":
            page.go_back(wait_until="commit", timeout=10000)


class TabShow:
    """The page on the desk mascot's left screen. next_frame(now) gives the next changed patch as a Z frame, False
    when nothing has changed, None once the browser has closed. cursor() gives (screen, x, y) or None."""

    kind = "tab"
    start_line, end_line = "Zt1", "Zt0"

    def __init__(self, browser: DeskBrowser, cursor=lambda: None) -> None:
        self.browser, self.cursor = browser, cursor
        self.shown = np.zeros((SIZE, SIZE, 3), np.uint8)  # what the board has (it starts black)
        self.budget = 2048  # bytes a patch: the link sets this from its speed
        self.private = False

    def picture(self) -> np.ndarray:
        b = self.browser
        img = b.frame.copy() if b.frame is not None else np.zeros((SIZE, SIZE, 3), np.uint8)
        self.private = looks_private(b.url, b.title)
        if self.private:
            import cv2

            img[:] = 0
            cv2.putText(img, "private page", (52, 124), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (200, 200, 200), 1, cv2.LINE_AA)
        c = self.cursor()
        if c and c[0] == 0:
            draw_cursor(img, int(c[1]), int(c[2]))
        return img

    def next_frame(self, now: float):
        if not self.browser.alive and self.browser.frame is None and self.browser.thread is not None:
            return None
        img = self.picture()
        diff = (img != self.shown).any(axis=2)
        rows = np.flatnonzero(diff.any(axis=1))
        if not len(rows):
            return False
        y0 = int(rows[0])
        cols = np.flatnonzero(diff[y0:y0 + 1].any(axis=0))
        x0, x1 = int(cols[0]), int(cols[-1]) + 1
        y1 = y0 + 1
        while y1 < SIZE:  # grow down while it stays within the budget
            c = np.flatnonzero(diff[y1])
            nx0, nx1 = (min(x0, int(c[0])), max(x1, int(c[-1]) + 1)) if len(c) else (x0, x1)
            if not len(c) and not diff[y1 + 1:y1 + 8].any():  # a few clean rows: this patch is done
                break
            if (nx1 - nx0) * (y1 + 1 - y0) * 2 > self.budget:
                break
            x0, x1, y1 = nx0, nx1, y1 + 1
        patch = img[y0:y1, x0:x1]
        self.shown[y0:y1, x0:x1] = patch
        from .deskshow import rgb565

        return f"Z1,{x0},0,{y0},{x1 - x0},{y1 - y0},0,1,0", rgb565(patch)

    def stop(self) -> None:
        self.browser.close()
