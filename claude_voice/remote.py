"""Phone app server: use Claude Voice from your iPhone or Android phone.

The phone app is a web app (PWA) served by this PC. Open its address on the phone and
type the 6-digit login code from the mascot's menu ("Connect phone…"). It talks to the
assistant running here: same speech recognition, same Claude, same PC control.

Security:
- Every API call needs the pairing token (32 random bytes, kept in remote_token.txt).
  A phone gets it by typing the one-time code shown on the PC: the code only works while the
  "Connect phone" window is open, for 10 minutes, once, and dies after 5 wrong tries.
  "Log out all phones" makes a fresh token.
- HTTPS with a certificate made on this PC (your phone warns once that it doesn't know it).
- Risky actions still need a yes, as buttons on the phone.
- Only reachable on your own network (Windows asks once whether to allow that).
"""

from __future__ import annotations

import datetime as dt
import ipaddress
import json
import logging
import os
import secrets
import socket
import ssl
import subprocess
import tempfile
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import numpy as np

from . import config
from .sprites import build_frame

log = logging.getLogger(__name__)
STATIC = Path(__file__).parent / "mobile"
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8",
          ".webmanifest": "application/manifest+json", ".png": "image/png", ".svg": "image/svg+xml", ".ico": "image/x-icon"}

# Named poses for the phone's mascot (same sprite as the desktop one).
POSES = {
    "idle": {}, "breathe": dict(bob=1), "blink": dict(eyes="closed"), "look_l": dict(look=-1), "look_r": dict(look=1),
    "walk1": dict(legs="walk1", arms="swing1"), "walk2": dict(legs="walk2", arms="swing2", bob=1),
    "listen": dict(eyes="wide"), "listen2": dict(eyes="wide", bob=1),
    "think": dict(eyes="up", arms="down"), "think2": dict(eyes="up", arms="down", bob=1, look=1),
    "talk1": dict(mouth="open"), "talk2": dict(mouth="small", arms="wave"), "talk3": dict(arms="shrug"),
    "happy": dict(eyes="happy", mouth="smile", arms="wave"), "happy2": dict(eyes="happy", mouth="smile", arms="wave2"),
    "act1": dict(arms="up", legs="walk1", mouth="smile"), "act2": dict(arms="wave2", legs="walk2", bob=1, mouth="smile"),
    "worried": dict(eyes="wide", mouth="small", arms="shrug"),
    "crouch": dict(body="squash", arms="down", bob=1), "jump": dict(body="tall", arms="up", legs="jump"),
    "fall": dict(arms="shrug", legs="dangle"),
    "sit": dict(legs="sit", arms="down"), "sit2": dict(legs="sit", arms="down", bob=1),
    "study": dict(legs="sit", look_y=1), "watch": dict(legs="sit", arms="down", look_y=1),
    "sleep": dict(legs="sit", arms="down", eyes="closed"), "sleep2": dict(legs="sit", arms="down", eyes="closed", bob=1),
    "dance1": dict(arms="up", legs="walk1", look=-1, mouth="smile"), "dance2": dict(arms="swing1", legs="jump", bob=1),
    "dance3": dict(arms="wave2", legs="walk2", look=1, mouth="smile"), "dance4": dict(arms="shrug", legs="tap", bob=1, eyes="happy"),
}


# -- setup helpers -----------------------------------------------------------------------
def lan_ip() -> str:
    """This PC's address on the local network (no traffic is sent)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def token_file() -> Path:
    return config.ROOT / "remote_token.txt"


def get_token(new: bool = False) -> str:
    f = token_file()
    if not new and f.exists() and len(f.read_text().strip()) >= 32:
        return f.read_text().strip()
    tok = secrets.token_urlsafe(32)
    f.write_text(tok)
    return tok


def ensure_cert(ip: str) -> tuple[Path, Path]:
    """Self-signed certificate for this PC's addresses (remade when the IP changes)."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    folder = config.ROOT / "certs"
    folder.mkdir(exist_ok=True)
    cert_p, key_p, ip_p = folder / "cert.pem", folder / "key.pem", folder / "ip.txt"
    if cert_p.exists() and key_p.exists() and ip_p.exists() and ip_p.read_text() == ip:
        return cert_p, key_p
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Claude Voice on " + socket.gethostname())])
    sans = [x509.DNSName("localhost"), x509.DNSName(socket.gethostname()),
            x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]
    try:
        sans.append(x509.IPAddress(ipaddress.ip_address(ip)))
    except ValueError:
        pass
    now = dt.datetime.now(dt.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - dt.timedelta(days=1))
            .not_valid_after(now + dt.timedelta(days=825))
            .add_extension(x509.SubjectAlternativeName(sans), critical=False)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .sign(key, hashes.SHA256()))
    key_p.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                        serialization.NoEncryption()))
    cert_p.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    ip_p.write_text(ip)
    return cert_p, key_p


def decode_audio(data: bytes) -> np.ndarray:
    """Any phone recording (webm/opus, mp4/aac, wav) -> 16 kHz mono float32, via ffmpeg."""
    fd, path = tempfile.mkstemp(prefix="claude_voice_phone_")
    os.close(fd)
    try:
        Path(path).write_bytes(data)
        raw = subprocess.run(["ffmpeg", "-loglevel", "quiet", "-i", path, "-f", "f32le", "-ac", "1", "-ar", "16000", "-"],
                             capture_output=True, timeout=30, creationflags=_NO_WINDOW).stdout
        return np.frombuffer(raw, np.float32).copy()
    finally:
        os.remove(path)


# -- jobs: one request from the phone ------------------------------------------------------------
def voice_settings() -> dict:
    """Her PC voice for the phone's Voice screen: the saved one and what can be picked."""
    from . import voices
    names = list(voices.PRESETS) if voices.kokoro_installed() else []
    if voices.chatterbox_installed():
        names.append(voices.CHATTERBOX)
    return {"natural": bool(config.NATURAL_VOICE and names), "current": voices.current(), "presets": names,
            "extras": [{"id": v, "label": voices.label(v)} for v in voices.EXTRAS]}


def save_voice(a, got: dict) -> dict:
    """Save a voice picked on the phone (same checks as the Voice window), heard from her next sentence."""
    from . import voices
    if not isinstance(got, dict) or got.get("preset") not in voices.PRESETS and got.get("preset") != voices.CHATTERBOX:
        return {"error": "unknown voice"}
    lim = {"amount": (0, 1), "pitch": (-6, 10), "size": (0.85, 1.25), "speed": (0.7, 1.4)}  # as in the Voice window
    voice = {"preset": got["preset"], "extra": got.get("extra") if got.get("extra") in voices.EXTRAS else ""}
    for k, (lo, hi) in lim.items():
        v = got.get(k)
        voice[k] = round(min(hi, max(lo, float(v))), 2) if isinstance(v, (int, float)) else voices.preset(got["preset"])[k]
    config.save_setting("voice", voice)
    if a is not None and getattr(a, "speaker", None) is not None:
        a.speaker.set_voice(voices.current())
    return voice_settings()


def natural_wav(a, text: str) -> bytes | None:
    """The sentence in her own offline voice, as WAV; None when that voice isn't running."""
    import io
    import wave
    nat = getattr(getattr(a, "speaker", None), "natural", None)
    got = nat.speak(text) if nat is not None and text.strip() else None
    try:
        pcm = got.get(timeout=30) if got else None
    except Exception:
        pcm = None
    if not pcm:
        return None
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(24000)
        w.writeframes(pcm)
    return buf.getvalue()


class Job:
    def __init__(self, heard: str) -> None:
        self.id = uuid.uuid4().hex
        self.heard = heard
        self.messages: list[str] = []
        self.question: str | None = None
        self.done = False
        self.created = time.monotonic()
        self._answer: list[bool] = []
        self._answered = threading.Event()

    # channel interface used by Assistant.ask_remote
    def say(self, text: str) -> None:
        if text:
            self.messages.append(text)

    def confirm(self, question: str) -> bool:
        self._answered.clear()
        self.question = question
        ok = self._answered.wait(60)
        self.question = None
        return ok and bool(self._answer and self._answer[-1])

    def answer(self, yes: bool) -> None:
        self._answer.append(yes)
        self._answered.set()

    def to_json(self) -> dict:
        return {"id": self.id, "heard": self.heard, "messages": self.messages, "question": self.question, "done": self.done}


class PhoneServer:
    def __init__(self, get_assistant, get_state, port: int = 8765) -> None:
        self.get_assistant = get_assistant  # () -> Assistant | None
        self.get_state = get_state  # () -> dict for the phone mascot
        self.port = port
        self.token = get_token()
        self.ip = lan_ip()
        self.jobs: dict[str, Job] = {}
        self.httpd: ThreadingHTTPServer | None = None
        self.local_httpd: ThreadingHTTPServer | None = None
        self.sprites = json.dumps({k: build_frame(**v) for k, v in POSES.items()})
        self.error = ""
        self.otp: str | None = None
        self.otp_until = 0.0
        self.otp_tries = 0
        self.otp_lock = threading.Lock()
        self.on_paired = lambda: None  # set by the desktop window

    @property
    def address(self) -> str:
        return f"https://{self.ip}:{self.port}"

    def new_otp(self, minutes: int = 10) -> str:
        with self.otp_lock:
            self.otp = f"{secrets.randbelow(1_000_000):06d}"
            self.otp_until = time.monotonic() + minutes * 60
            self.otp_tries = 0
            return self.otp

    def clear_otp(self) -> None:
        with self.otp_lock:
            self.otp = None

    def try_otp(self, code: str) -> str | None:
        """Swap a correct one-time code for the pairing token (once)."""
        code = "".join(ch for ch in code if ch.isdigit())
        with self.otp_lock:
            if not self.otp or time.monotonic() > self.otp_until:
                self.otp = None
                return None
            if secrets.compare_digest(code, self.otp):
                self.otp = None
                return self.token
            self.otp_tries += 1
            if self.otp_tries >= 5:
                self.otp = None
            return None

    @property
    def url(self) -> str:
        return f"https://{self.ip}:{self.port}/#t={self.token}"

    def new_token(self) -> str:
        self.token = get_token(new=True)
        return self.url

    def start(self) -> None:
        handler = self._handler()
        try:
            cert, key = ensure_cert(self.ip)
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.load_cert_chain(cert, key)
            self.httpd = ThreadingHTTPServer(("0.0.0.0", self.port), handler)
            self.httpd.socket = ctx.wrap_socket(self.httpd.socket, server_side=True)
            self.httpd.daemon_threads = True
            threading.Thread(target=self.httpd.serve_forever, name="phone-https", daemon=True).start()
            # plain HTTP on this PC only, for an optional HTTPS tunnel such as `tailscale serve`
            self.local_httpd = ThreadingHTTPServer(("127.0.0.1", self.port + 1), handler)
            self.local_httpd.daemon_threads = True
            threading.Thread(target=self.local_httpd.serve_forever, name="phone-local", daemon=True).start()
            log.info("Phone app at https://%s:%d (pair from the mascot menu)", self.ip, self.port)
        except Exception as exc:
            self.error = str(exc)
            log.exception("Phone app server failed to start")

    def stop(self) -> None:
        for h in (self.httpd, self.local_httpd):
            if h:
                h.shutdown()

    # -- request handling ----------------------------------------------------------------------
    def _handler(self):
        server = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, fmt, *args):  # quiet; never log URLs
                pass

            def _send(self, code: int, body: bytes, ctype: str = "application/json", extra: dict | None = None) -> None:
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Referrer-Policy", "no-referrer")
                for k, v in (extra or {}).items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(body)

            def _json(self, obj, code: int = 200) -> None:
                self._send(code, json.dumps(obj).encode())

            def _authed(self) -> bool:
                tok = self.headers.get("X-Token", "")
                if tok and secrets.compare_digest(tok, server.token):
                    return True
                time.sleep(0.5)  # slow down guessing
                self._json({"error": "not paired"}, 401)
                return False

            def _body(self, limit: int = 15_000_000) -> bytes:
                n = int(self.headers.get("Content-Length") or 0)
                if n > limit:
                    raise ValueError("too large")
                return self.rfile.read(n)

            def do_GET(self):
                path = urlparse(self.path).path
                if not path.startswith("/api/"):
                    return self._static(path)
                if not self._authed():
                    return
                a = server.get_assistant()
                if path == "/api/hello":
                    from . import persona
                    return self._json({"ok": True, "ready": a is not None, "greeting": persona.greeting(),
                                       "model": config.MODEL})
                if path == "/api/sprites":
                    return self._send(200, server.sprites.encode())
                if path == "/api/state":
                    return self._json(server.get_state())
                if path.startswith("/api/job/"):
                    job = server.jobs.get(path.rsplit("/", 1)[-1])
                    return self._json(job.to_json()) if job else self._json({"error": "no such job"}, 404)
                if path == "/api/screen":
                    from .screen import screenshot_jpeg
                    return self._send(200, screenshot_jpeg(max_width=1280, quality=60), "image/jpeg")
                if path == "/api/voice_settings":
                    return self._json(voice_settings())
                if path == "/api/tts":
                    from .speech import synthesize
                    q = parse_qs(urlparse(self.path).query)
                    text = q.get("text", [""])[0][:1500]
                    try:
                        if q.get("pc") == ["1"] and (wav := natural_wav(a, text)):
                            return self._send(200, wav, "audio/wav")
                        return self._send(200, synthesize(text, config.VOICE, config.VOICE_RATE), "audio/mpeg")
                    except Exception as exc:
                        return self._json({"error": str(exc)}, 502)
                return self._json({"error": "not found"}, 404)

            def do_POST(self):
                path = urlparse(self.path).path
                if path == "/api/pair":
                    try:
                        code = str(json.loads(self._body(1000) or b"{}").get("code", ""))
                    except Exception:
                        code = ""
                    tok = server.try_otp(code)
                    if not tok:
                        time.sleep(1.0)
                        return self._json({"error": "Wrong or expired code. Check the PC for the current one."}, 403)
                    log.info("A phone logged in")
                    server.on_paired()
                    return self._json({"token": tok})
                if not self._authed():
                    return
                a = server.get_assistant()
                try:
                    if path == "/api/ask":
                        text = str(json.loads(self._body(100_000) or b"{}").get("text", "")).strip()[:2000]
                        if not text:
                            return self._json({"error": "empty"}, 400)
                        return self._json(server._start(a, text))
                    if path == "/api/voice":
                        audio = decode_audio(self._body())
                        if a is None:
                            return self._json({"error": "Still waking up. Try again in a few seconds."}, 503)
                        if len(audio) < 4000:
                            return self._json({"heard": "", "error": "That was too short."})
                        text = a.stt.refine(audio)  # no wake word needed: you pressed the button
                        if not text:
                            return self._json({"heard": "", "error": "I didn't catch that."})
                        return self._json(server._start(a, text))
                    if path.startswith("/api/job/") and path.endswith("/answer"):
                        job = server.jobs.get(path.split("/")[3])
                        if not job:
                            return self._json({"error": "no such job"}, 404)
                        job.answer(bool(json.loads(self._body(1000) or b"{}").get("yes")))
                        return self._json({"ok": True})
                    if path == "/api/voice_settings":
                        return self._json(save_voice(a, json.loads(self._body(5000) or b"{}")))
                    if path == "/api/reset" and a is not None:
                        a.brain.reset()
                        return self._json({"ok": True})
                except Exception as exc:
                    log.exception("Phone request failed")
                    return self._json({"error": str(exc)}, 500)
                return self._json({"error": "not found"}, 404)

            def _static(self, path: str) -> None:
                name = "index.html" if path in ("/", "") else path.lstrip("/")
                f = (STATIC / name).resolve()
                if STATIC.resolve() not in f.parents or not f.is_file():
                    return self._send(404, b"not found", "text/plain")
                extra = {"Content-Security-Policy": "default-src 'self'; img-src 'self' blob: data:; media-src 'self' blob:; "
                                                    "style-src 'self' 'unsafe-inline'; connect-src 'self'"}
                self._send(200, f.read_bytes(), _TYPES.get(f.suffix, "application/octet-stream"), extra)

        return Handler

    def _start(self, a, text: str) -> dict:
        if a is None:
            return {"error": "Still waking up. Try again in a few seconds."}
        now = time.monotonic()
        for jid in [j for j, job in self.jobs.items() if now - job.created > 600]:
            self.jobs.pop(jid, None)
        job = Job(text)
        self.jobs[job.id] = job

        def run() -> None:
            try:
                a.ask_remote(text, job)
            except Exception as exc:
                log.exception("Phone request failed")
                job.say(f"Something broke: {exc}")
            finally:
                job.done = True

        threading.Thread(target=run, name="phone-job", daemon=True).start()
        return {"job": job.id, "heard": text}
