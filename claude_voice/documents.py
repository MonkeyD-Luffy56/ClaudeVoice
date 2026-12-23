"""Finding and reading documents: PDF, Word, PowerPoint, Excel, text and pictures. Strictly read-only.

- Only folders the user has allowed are searched, and only when a request needs it. There is no index and no
  background scan: a search reads the files then and there, best guesses first, and says if it ran out of time.
- Files are opened for a moment, read and closed again, so they are never copied, locked or changed.
- A document that looks private (bank papers, keys, identity numbers) can be shown on screen after a yes, but its
  text is never given to Claude.

panels.py shows them. Positions on a page are fractions of its width and height, from the top left.
"""

from __future__ import annotations

import ctypes
import functools
import io
import logging
import math
import os
import posixpath
import re
import threading
import time
import unicodedata
import zipfile
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from xml.etree import ElementTree

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from . import config
from .memory import _words as key_words
from .screen import PRIVATE
from .worker import _HIDDEN, _SKIP

log = logging.getLogger(__name__)
PICTURES = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tif", ".tiff"}
PLAIN = {".txt", ".md", ".rst", ".tex", ".csv", ".tsv", ".log"}
KINDS = {".pdf": "PDF", ".docx": "Word document", ".pptx": "presentation", ".xlsx": "spreadsheet",
         **{e: "picture" for e in PICTURES}, **{e: "text" for e in PLAIN}}
_OLD = {".doc", ".ppt", ".xls"}
_CAPTION = re.compile(r"\b((?:figure|fig\.|table|equation|eq\.|theorem|diagram)\s*\(?\d+(?:\.\d+)*\)?)", re.I)
_SENSITIVE = re.compile(
    r"(?:account|a/c|card|customer id)\s*(?:no|number|num)?\.?\s*[:\-]?\s*[\dXx*][\dXx* ]{7,}|\bIFSC\b\W*[A-Z]{4}0|"
    r"(?:password|passcode|pin|api key|secret)\s*[:=]\s*\S{4,}|\b\d{4} \d{4} \d{4}\b(?=[\s\S]{0,400}(?:aadhaar|uidai))|"
    r"permanent account number|seed phrase|-----BEGIN [A-Z ]*PRIVATE KEY", re.I)
_BIG = 80_000_000  # bytes: larger files are found by name only
_MEMBER = 40_000_000  # largest part of an Office file that is unpacked
_pdfium = threading.RLock()  # PDFium does one thing at a time


class DocError(Exception):
    """A reason that can be told to the user."""


# -- pages --------------------------------------------------------------------------------------------
@dataclass
class Word:
    text: str
    box: tuple[float, float, float, float]


@dataclass
class Block:
    """A piece of a document without pages of its own (Word, text, slides, sheets)."""
    kind: str  # title, text, row, code or picture
    text: str = ""
    cells: list[str] = field(default_factory=list)
    data: bytes = b""


def _font(size: int, bold: bool = False, code: bool = False, text: str = "") -> ImageFont.FreeTypeFont:
    indic = any("\u0900" <= c <= "\u0dff" for c in text)
    return _load_font("Nirmala.ttc" if indic else "consola.ttf" if code else "seguisb.ttf" if bold else "segoeui.ttf", max(4, size))


@functools.lru_cache(48)
def _load_font(name: str, size: int) -> ImageFont.FreeTypeFont:
    try:
        return ImageFont.truetype(name, size)
    except OSError:
        return ImageFont.load_default(size)


class Doc:
    """One document, opened afresh for each thing asked of it."""

    def __init__(self, path: Path) -> None:
        self.path, self.kind = path, KINDS.get(path.suffix.lower(), "")
        if path.suffix.lower() in _OLD:
            raise DocError(f"{path.name} is in the old Office format, which I can't read. Saved as {path.suffix}x it would work")
        if not self.kind:
            raise DocError(f"I can't show {path.suffix or 'that kind of'} files")
        if not path.is_file():
            raise DocError(f"{path.name} isn't there any more")
        self.pages = 1
        self._laid: list[list] | None = None  # pages of (kind, font size, word, x, y, w, h) for documents we lay out
        self.size = (800, 1120)
        if self.kind == "PDF":
            with self._pdf() as pdf:
                self.pages = len(pdf)
        elif self.kind != "picture":
            self._laid = self._lay_out(self._blocks())
            self.pages = len(self._laid)
        if not self.pages:
            raise DocError(f"{path.name} is empty")

    # -- PDF
    def _pdf(self):
        return _Pdf(self.path)

    # -- everything else that has text
    def _blocks(self) -> list[Block | None]:
        """None = start a new page."""
        ext = self.path.suffix.lower()
        try:
            if ext in PLAIN:
                return self._plain(ext)
            with zipfile.ZipFile(self.path) as z:
                return {".docx": _word, ".pptx": _slides, ".xlsx": _sheets}[ext](z)
        except (zipfile.BadZipFile, KeyError, ElementTree.ParseError, OSError) as exc:
            log.warning("%s could not be read: %s", self.path.name, exc)
            raise DocError(f"{self.path.name} is damaged, protected by a password, or open somewhere that won't share it") from exc

    def _plain(self, ext: str) -> list[Block | None]:
        raw = self.path.read_bytes()[:3_000_000]
        for enc in ("utf-8-sig", "utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8", "cp1252"):
            try:
                text = raw.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        else:
            text = raw.decode("utf-8", "replace")
        if ext in (".csv", ".tsv"):
            import csv

            rows = csv.reader(io.StringIO(text.replace("\0", "")), delimiter="\t" if ext == ".tsv" else ",")
            return [Block("row", cells=r) for r, _ in zip(rows, range(5000))]
        out: list[Block | None] = []
        for line in text.splitlines()[:20000]:
            m = re.match(r"#{1,4}\s+(.+)", line) if ext == ".md" else None
            out.append(Block("title", m[1]) if m else Block("code" if line[:1] in " \t" else "text", line.rstrip()))
        return out

    def _lay_out(self, blocks: list[Block | None]) -> list[list]:
        """Break blocks into pages of placed words. Units are pixels on an 800 pixel wide page."""
        wide = self.kind == "presentation"
        self.size = w, h = (1120, 700) if wide else (800, 1120)
        left, right, top, bottom = 64, w - 64, 56, h - 56
        pages: list[list] = [[]]
        y = top

        def new_page() -> None:
            nonlocal y
            if pages[-1]:
                pages.append([])
            y = top

        def put(text: str, kind: str, size: int, x0: int, x1: int, code: bool = False) -> int:
            """Wrap text between x0 and x1 from y down; returns its height."""
            nonlocal y
            x, line, start = x0, round(size * 1.45), y
            font = _font(size, kind == "title", code, text)
            space = font.getlength(" ")
            if code:
                x += round(space * (len(text) - len(text.lstrip())))
            for word in text.split():
                ww = font.getlength(word)
                while ww > x1 - x0 and len(word) > 1:  # longer than a line: cut it
                    n = max(1, int(len(word) * (x1 - x0) / ww) - 1)
                    if y + line > bottom:
                        new_page()
                    pages[-1].append((kind, size, word[:n], x0, y, font.getlength(word[:n]), line))
                    word, y, x = word[n:], y + line, x0
                    ww = font.getlength(word)
                if x + ww > x1 and x > x0:
                    x, y = x0, y + line
                if y + line > bottom:
                    new_page()
                    start = y
                pages[-1].append((kind, size, word, x, y, ww, line))
                x += ww + space
            y += line
            return y - start

        for b in blocks:
            if b is None:
                new_page()
            elif b.kind == "picture":
                try:
                    with Image.open(io.BytesIO(b.data)) as im:
                        iw, ih = im.size
                except Exception:  # a format Pillow doesn't know (drawings as EMF, say)
                    put("(a drawing I can't show here)", "text", 15, left, right)
                    continue
                k = min((right - left) / iw, (bottom - top) * (0.8 if wide else 0.5) / ih, 1.5)
                if y + ih * k > bottom:
                    new_page()
                if y + ih * k > bottom:
                    k = (bottom - y) / ih
                pages[-1].append(("picture", 0, b.data, left, y, iw * k, ih * k))
                y += round(ih * k) + 12
            elif b.kind == "row":
                cells = [str(c)[:200] for c in b.cells[:12]]
                if not any(cells):
                    continue
                step = (right - left) / max(len(cells), 3)
                tallest = max(math.ceil(_font(14, text=c).getlength(c) / max(step - 10, 20)) for c in cells) * 21 + 6
                if y + min(tallest, bottom - top) > bottom:
                    new_page()
                row_top, low, here = y, y, len(pages)
                for i, c in enumerate(cells):
                    y = row_top
                    if c.strip():
                        put(c, "text", 14, round(left + i * step), round(left + (i + 1) * step - 10))
                    if len(pages) > here:  # a cell longer than the page went on to the next one
                        row_top, here = top, len(pages)
                        low = top
                    low = max(low, y)
                y = low + 2
                pages[-1].append(("rule", 0, "", left, y, right - left, 1))
                y += 4
            elif not b.text.strip():
                y += 10
            else:
                size = {"title": 30 if wide else 23, "code": 14}.get(b.kind, 20 if wide else 16)
                if b.kind == "title" and y > top:
                    y += 10
                put(b.text, b.kind, size, left, right, b.kind == "code")
                y += 4 if b.kind == "code" else 7
        while len(pages) > 1 and not pages[-1]:
            pages.pop()
        return pages if any(pages) else []

    # -- what panels and Claude use -------------------------------------------------------------------
    def text(self, page: int) -> str:
        if self.kind == "PDF":
            with self._pdf() as pdf:
                return pdf.text(page)
        if self.kind == "picture":
            return " ".join(w.text for w in self.words(page))
        out, last = [], None
        for kind, _size, word, _x, y, *_ in self._laid[page]:
            if kind not in ("picture", "rule"):
                out.append(("\n" if last is not None and y != last else " ") + word)
                last = y
        return "".join(out).strip()

    def words(self, page: int) -> list[Word]:
        if self.kind == "PDF":
            with self._pdf() as pdf:
                return pdf.words(page)
        if self.kind == "picture":
            return _read_picture(self.path)
        w, h = self.size
        return [Word(t, (x / w, y / h, (x + ww) / w, (y + hh) / h))
                for kind, _s, t, x, y, ww, hh in self._laid[page] if kind not in ("picture", "rule")]

    def shape(self, page: int) -> float:
        """Height divided by width."""
        if self.kind == "PDF":
            with self._pdf() as pdf:
                w, h = pdf.size(page)
                return h / max(w, 1)
        if self.kind == "picture":
            with Image.open(self.path) as im:
                return im.height / max(im.width, 1)
        return self.size[1] / self.size[0]

    def render(self, page: int, width: int) -> tuple[np.ndarray, bool]:
        """(the page as RGB, is it a plain white page with mostly text?)"""
        if self.kind == "PDF":
            with self._pdf() as pdf:
                img, pictures = pdf.render(page, width)
        elif self.kind == "picture":
            with Image.open(self.path) as im:
                im.draft("RGB", (width, width * 4))
                img = np.asarray(im.convert("RGB").resize((width, max(1, round(width * im.height / im.width))), Image.LANCZOS))
            return img, False
        else:
            img, pictures = self._draw(page, width)
        small = img[::7, ::7].min(axis=2)
        return img, pictures < 0.12 and float((small > 225).mean()) > 0.6

    def _draw(self, page: int, width: int) -> tuple[np.ndarray, float]:
        k = 2 * width / self.size[0]  # drawn at twice the size: small letters then keep their spacing
        im = Image.new("RGB", (2 * width, round(self.size[1] * k)), "white")
        pen, pictures = ImageDraw.Draw(im), 0.0
        for kind, size, what, x, y, w, h in self._laid[page]:
            if kind == "picture":
                with Image.open(io.BytesIO(what)) as pic:
                    pic = pic.convert("RGBA").resize((max(1, round(w * k)), max(1, round(h * k))), Image.BILINEAR)
                    im.paste(pic, (round(x * k), round(y * k)), pic)
                pictures += w * h / (self.size[0] * self.size[1])
            elif kind == "rule":
                pen.line((x * k, y * k, (x + w) * k, y * k), "#d8d8d8")
            else:
                pen.text((x * k, y * k), what, "#1b1b1b", _font(int(size * k), kind == "title", kind == "code", what))
        return np.asarray(im.reduce(2)), pictures


class _Pdf:
    """A PDF, open for the length of a `with`."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def __enter__(self) -> "_Pdf":
        import pypdfium2

        _pdfium.acquire()
        try:
            self.raw = pypdfium2.raw
            self.pdf = pypdfium2.PdfDocument(str(self.path))
        except Exception as exc:
            _pdfium.release()
            why = "is protected by a password" if "password" in str(exc).lower() else "couldn't be opened; it may be damaged"
            raise DocError(f"{self.path.name} {why}") from exc
        return self

    def __exit__(self, *_exc) -> None:
        try:
            self.pdf.close()
        finally:
            _pdfium.release()

    def __len__(self) -> int:
        return len(self.pdf)

    def size(self, page: int) -> tuple[float, float]:
        return self.pdf.get_page_size(page)

    def text(self, page: int) -> str:
        p = self.pdf[page]
        tp = p.get_textpage()
        try:
            return tp.get_text_range().replace("\r\n", "\n").replace("\ufffe", "").replace("\x02", "")
        finally:
            tp.close()
            p.close()

    def words(self, page: int) -> list[Word]:
        raw, p = self.raw, self.pdf[page]
        tp = p.get_textpage()
        out: list[Word] = []
        try:
            l, b, r, t = (ctypes.c_double() for _ in range(4))
            dx, dy = ctypes.c_int(), ctypes.c_int()

            def place(x: float, y: float) -> tuple[float, float]:  # takes care of rotated and cropped pages
                raw.FPDF_PageToDevice(p.raw, 0, 0, 20000, 20000, 0, x, y, ctypes.byref(dx), ctypes.byref(dy))
                return dx.value / 20000, dy.value / 20000

            letters, box = [], None

            def end() -> None:
                nonlocal letters, box
                if letters and box:
                    (x0, y0), (x1, y1) = place(box[0], box[3]), place(box[2], box[1])
                    out.append(Word("".join(letters), (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))))
                letters, box = [], None

            for i in range(min(tp.count_chars(), 60000)):
                c = raw.FPDFText_GetUnicode(tp.raw, i)
                if c in (0, 2, 0xFFFE):  # a soft hyphen at the end of a line
                    end()
                    continue
                ch = chr(c) if c < 0x110000 else "?"
                if ch.isspace():
                    end()
                    continue
                raw.FPDFText_GetCharBox(tp.raw, i, ctypes.byref(l), ctypes.byref(r), ctypes.byref(b), ctypes.byref(t))
                x0, y0, x1, y1 = l.value, b.value, r.value, t.value
                if box and (abs(y0 - box[1]) > 3 * max(y1 - y0, box[3] - box[1], 1) or x0 < box[0] - 20):
                    end()
                letters.append(ch)
                box = [x0, y0, x1, y1] if box is None else [min(box[0], x0), min(box[1], y0), max(box[2], x1), max(box[3], y1)]
            end()
        finally:
            tp.close()
            p.close()
        return out

    def render(self, page: int, width: int) -> tuple[np.ndarray, float]:
        p = self.pdf[page]
        try:
            w, h = p.get_size()
            pictures = 0.0
            for obj in p.get_objects(filter=[self.raw.FPDF_PAGEOBJ_IMAGE], max_depth=3):
                try:
                    l, b, r, t = obj.get_bounds() if hasattr(obj, "get_bounds") else obj.get_pos()
                    pictures += abs((r - l) * (t - b)) / (w * h)
                except Exception:
                    continue
            bitmap = p.render(scale=min(width / w, 6000 / max(h, 1)), rev_byteorder=True)
            img = np.array(bitmap.to_numpy()[..., :3])
            bitmap.close()
            return img, pictures
        finally:
            p.close()


# -- Office files (they are ZIPs of XML) -------------------------------------------------------------------
def _part(z: zipfile.ZipFile, name: str) -> bytes:
    if z.getinfo(name).file_size > _MEMBER:
        raise DocError("That file is too big for me to unpack")
    return z.read(name)


def _tag(el) -> str:
    return el.tag.rsplit("}", 1)[-1] if isinstance(el.tag, str) else ""


def _attr(el, name: str) -> str:
    return next((v for k, v in el.attrib.items() if k.rsplit("}", 1)[-1] == name), "")


def _links(z: zipfile.ZipFile, part: str) -> dict[str, str]:
    """Relationship id -> the part it points to."""
    folder, name = posixpath.split(part)
    try:
        root = ElementTree.fromstring(_part(z, f"{folder}/_rels/{name}.rels"))
    except KeyError:
        return {}
    return {_attr(r, "Id"): posixpath.normpath(posixpath.join("/" + folder, _attr(r, "Target"))).lstrip("/")
            for r in root if _attr(r, "TargetMode") != "External"}


def _picture(z: zipfile.ZipFile, links: dict, el) -> Block | None:
    for blip in el.iter():
        if _tag(blip) == "blip" and (name := links.get(_attr(blip, "embed"))):
            try:
                return Block("picture", data=_part(z, name))
            except KeyError:
                pass
    return None


def _runs(el) -> str:
    """The text in a paragraph, equations included."""
    out = []
    for n in el.iter():
        t = _tag(n)
        if t == "t":
            out.append(n.text or "")
        elif t in ("tab", "br"):
            out.append(" ")
    return "".join(out)


def _word(z: zipfile.ZipFile) -> list[Block | None]:
    links, out = _links(z, "word/document.xml"), []

    def walk(parent) -> None:
        for el in parent:
            t = _tag(el)
            if t == "p":
                style = next((_attr(s, "val") for s in el.iter() if _tag(s) == "pStyle"), "")
                text = _runs(el)
                if any(_tag(n) == "numPr" for n in el.iter()) and text.strip():
                    text = "• " + text
                out.append(Block("title" if re.match(r"heading|title", style, re.I) else "text", text))
                if any(_tag(n) == "blip" for n in el.iter()) and (pic := _picture(z, links, el)):
                    out.append(pic)
            elif t == "tbl":
                for row in (r for r in el if _tag(r) == "tr"):
                    out.append(Block("row", cells=[" ".join(_runs(p) for p in c.iter() if _tag(p) == "p")
                                                   for c in row if _tag(c) == "tc"]))
            elif t in ("sdt", "sdtContent", "ins"):
                walk(el)

    walk(next(e for e in ElementTree.fromstring(_part(z, "word/document.xml")) if _tag(e) == "body"))
    return out


def _slides(z: zipfile.ZipFile) -> list[Block | None]:
    main = "ppt/presentation.xml"
    links, out = _links(z, main), []
    for sid in (e for e in ElementTree.fromstring(_part(z, main)).iter() if _tag(e) == "sldId"):
        rid = next((v for k, v in sid.attrib.items() if k.startswith("{") and k.endswith("}id")), "")
        if not (name := links.get(rid)):
            continue
        if out:
            out.append(None)
        pics = _links(z, name)
        for shape in (e for e in ElementTree.fromstring(_part(z, name)).iter() if _tag(e) in ("sp", "pic", "graphicFrame")):
            if _tag(shape) == "pic":
                if pic := _picture(z, pics, shape):
                    out.append(pic)
                continue
            rows = [r for r in shape.iter() if _tag(r) == "tr"]
            if rows:
                out += [Block("row", cells=[_runs(c) for c in r if _tag(c) == "tc"]) for r in rows]
                continue
            title = any(_tag(n) == "ph" and "itle" in _attr(n, "type") for n in shape.iter())
            out += [Block("title" if title else "text", text) for p in shape.iter() if _tag(p) == "p"
                    and (text := _runs(p)).strip()]
    return out


def _sheets(z: zipfile.ZipFile) -> list[Block | None]:
    main, shared = "xl/workbook.xml", []
    if "xl/sharedStrings.xml" in z.namelist():
        shared = [_runs(si) for si in ElementTree.fromstring(_part(z, "xl/sharedStrings.xml")) if _tag(si) == "si"]
    links, out = _links(z, main), []
    for sheet in (e for e in ElementTree.fromstring(_part(z, main)).iter() if _tag(e) == "sheet"):
        rid = next((v for k, v in sheet.attrib.items() if k.startswith("{") and k.endswith("}id")), "")
        if not (name := links.get(rid)) or "worksheets" not in name:
            continue
        if out:
            out.append(None)
        out.append(Block("title", _attr(sheet, "name")))
        rows = (r for r in ElementTree.fromstring(_part(z, name)).iter() if _tag(r) == "row")
        for row, _ in zip(rows, range(3000)):
            cells: list[str] = []
            for c in (c for c in row if _tag(c) == "c"):
                col = functools.reduce(lambda n, ch: n * 26 + ord(ch) - 64, re.match(r"[A-Z]*", _attr(c, "r"))[0], 0) or len(cells) + 1
                cells += [""] * min(col - 1 - len(cells), 60)
                value = next((v.text or "" for v in c if _tag(v) == "v"), "")
                if _attr(c, "t") == "s" and value.isdigit():
                    value = shared[int(value)] if int(value) < len(shared) else ""
                elif _attr(c, "t") == "inlineStr":
                    value = _runs(c)
                elif re.fullmatch(r"-?\d+\.\d{6,}", value):
                    value = f"{float(value):.6g}"
                cells.append(value)
            out.append(Block("row", cells=cells))
    return out


def _read_picture(path: Path) -> list[Word]:
    """Text in a picture, read by Windows on this PC."""
    import cv2

    from .screen import Ocr

    with Image.open(path) as im:
        im = im.convert("RGB")
        im.thumbnail((2400, 2400))
        bgr = cv2.cvtColor(np.asarray(im), cv2.COLOR_RGB2BGR)
    h, w = bgr.shape[:2]
    try:
        return [Word(t, (x / w, y / h, (x + ww) / w, (y + hh) / h)) for t, x, y, ww, hh in Ocr().words(bgr)]
    except Exception:
        log.exception("Reading the text in %s failed", path.name)
        return []


# -- matching text -------------------------------------------------------------------------------------------
def _plain(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKC", text).lower() if c.isalnum())


def match(words: list[Word], phrase: str) -> tuple[int, int, bool] | None:
    """Where phrase is among words: (first, last, word for word?). Line breaks, hyphens and punctuation don't matter."""
    flat, owner = [], []
    for i, w in enumerate(words):
        p = _plain(w.text)
        flat.append(p)
        owner += [i] * len(p)
    page = "".join(flat)
    if not (want := _plain(phrase)) or not page:
        return None
    if (at := page.find(want)) >= 0:
        return owner[at], owner[at + len(want) - 1], True
    parts = [p for w in phrase.split() if (p := _plain(w))]
    if len(parts) < 4:
        return None
    n, have = len(parts), Counter(parts)  # nearly the same words: the stretch that shares the most
    best, where = 0.0, 0
    for i in range(0, max(1, len(flat) - n + 1)):
        score = sum((have & Counter(flat[i:i + n])).values()) / n
        if score > best:
            best, where = score, i
    return (where, min(where + n, len(flat)) - 1, False) if best >= 0.7 else None


def lines(words: list[Word], first: int, last: int) -> list[tuple[float, float, float, float]]:
    """One box per line for words first..last."""
    out: list[list[float]] = []
    for w in words[first:last + 1]:
        x0, y0, x1, y1 = w.box
        if out and abs((y0 + y1) - (out[-1][1] + out[-1][3])) < (y1 - y0 + out[-1][3] - out[-1][1]) * 0.6 and x0 > out[-1][0]:
            b = out[-1]
            b[1], b[2], b[3] = min(b[1], y0), max(b[2], x1), max(b[3], y1)
        else:
            out.append([x0, y0, x1, y1])
    return [tuple(b) for b in out]


def looks_private(path: Path, text: str = "") -> bool:
    return bool(PRIVATE.search(f"{path.parent.name} {path.name}".replace("_", " ")) or _HIDDEN.search(str(path))
                or _SENSITIVE.search(text[:20000]))


# -- the library: which folders, and what's in them --------------------------------------------------------------
@dataclass
class Hit:
    path: Path
    score: float
    pages: list[tuple[int, str, list[str]]]  # (page index, the words around the match, figures and tables on it)


class Library:
    def __init__(self, recent) -> None:
        self.recent = recent  # memory.Memory: remembers which documents were opened
        self.found: list[Path] = []  # the last search's results, so "the second one" can be opened

    @staticmethod
    def folders() -> list[Path]:
        saved = config.setting("document_folders", []) or []
        return [Path(p) for p in saved if isinstance(p, str)]

    @staticmethod
    def check_folder(folder: str) -> Path:
        """The folder to allow, or DocError with the reason it can't be."""
        p = Path(os.path.expandvars(os.path.expanduser(str(folder).strip().strip('"'))))
        if not p.is_absolute():
            home = Path.home()
            p = next((c for c in (home / p, home / "OneDrive" / p, home / "Documents" / p, home / "Desktop" / p) if c.is_dir()), p)
        if not p.is_absolute() or not p.is_dir():
            raise DocError("I couldn't find that folder")
        p = p.resolve()
        if p == Path(p.anchor) or p in (Path.home().resolve(), Path.home().resolve().parent):
            raise DocError("That's too broad. Pick a folder with documents in it, such as Documents or Downloads")
        system = [Path(os.environ[v]).resolve() for v in ("WINDIR", "ProgramFiles", "ProgramFiles(x86)", "ProgramData",
                                                          "APPDATA", "LOCALAPPDATA") if os.environ.get(v)]
        if any(p == s or s in p.parents for s in system) or any(part.startswith(".") for part in p.parts):
            raise DocError("I don't look in system or settings folders")
        return p

    def allow(self, folder: Path) -> None:
        kept = [f for f in self.folders() if f != folder and folder not in f.parents]
        config.save_setting("document_folders", [str(f) for f in [*kept, folder]])
        log.info("Documents may be searched in %s", folder)

    def disallow(self, folder: Path) -> None:
        config.save_setting("document_folders", [str(f) for f in self.folders() if f != folder])
        log.info("Documents may no longer be searched in %s", folder)

    def allowed(self, path: Path) -> bool:
        real = path.resolve()
        if config.WORKSHOP.resolve() in real.parents and not any(p.startswith(".") for p in real.relative_to(config.WORKSHOP.resolve()).parts):
            return True  # what it made itself
        return any(f.resolve() in real.parents for f in self.folders())

    def _files(self, until: float) -> list[os.DirEntry]:
        out, todo, seen = [], list(self.folders()), set()
        while todo and time.monotonic() < until and len(out) < 20000:
            folder = todo.pop(0)
            if str(folder).lower() in seen:
                continue
            seen.add(str(folder).lower())
            try:
                for e in os.scandir(folder):
                    if e.name.startswith((".", "~$")) or e.is_symlink() or e.is_junction():
                        continue
                    if e.is_dir(follow_symlinks=False):
                        if e.name.lower() not in _SKIP:
                            todo.append(Path(e.path))
                    elif os.path.splitext(e.name)[1].lower() in KINDS and not _HIDDEN.search(e.path):
                        out.append(e)
            except OSError:
                continue
        return out

    def search(self, query: str, seconds: float = 12.0, skip: Path | None = None, kinds: str = "",
               share: float = 0.5) -> tuple[list[Hit], dict]:
        """Best documents for the query, and what was and wasn't looked at. share: how much of it a page must mention."""
        start = time.monotonic()
        until = start + seconds
        files = [e for e in self._files(until) if Path(e.path) != skip]
        if kinds:
            files = [e for e in files if kinds.lower() in (KINDS[os.path.splitext(e.name)[1].lower()].lower(),
                                                           os.path.splitext(e.name)[1].lower().lstrip("."))] or files
        want = key_words(query) or [w for w in re.findall(r"\w+", query.lower()) if len(w) > 1]
        info = {"files": len(files), "read": 0, "private": 0, "online": 0, "skipped": 0, "done": True}

        def by_name(e) -> tuple:
            name = re.sub(r"[_\-.]+", " ", e.name.lower())
            return sum(w in name for w in want), e.stat().st_mtime

        ranked = sorted(((*by_name(e), e) for e in files), key=lambda t: t[:2], reverse=True)
        hits: list[Hit] = []
        for named, _when, e in ranked:
            path, st = Path(e.path), e.stat()
            if looks_private(path):
                info["private"] += bool(named)
                continue
            base = 3.0 * named / max(len(want), 1)
            online = getattr(st, "st_file_attributes", 0) & 0x441000  # kept in the cloud: reading would download it
            if online or st.st_size > _BIG or time.monotonic() > until:
                info["online" if online else "skipped"] += 1
                info["done"] = info["done"] and not (time.monotonic() > until)
                if named:
                    hits.append(Hit(path, base, []))
                continue
            if KINDS[path.suffix.lower()] == "picture":  # reading text out of pictures is slow: by name only
                if named:
                    hits.append(Hit(path, base, []))
                continue
            info["read"] += 1
            try:
                pages, private = self._pages(path, want, query, until, share)
            except DocError:
                info["skipped"] += 1
                pages, private = [], False
            except Exception:
                log.exception("Searching %s failed", path.name)
                info["skipped"] += 1
                pages, private = [], False
            if private:
                info["private"] += bool(named or pages)
            elif named or pages:
                hits.append(Hit(path, base + (pages[0][0] if pages else 0), [p[1:] for p in pages]))
        hits.sort(key=lambda h: -h.score)
        self.found = [h.path for h in hits[:6]]
        log.info("Looked for documents about %r: %d found, %d read, %.1f s", query, len(hits), info["read"], time.monotonic() - start)
        return hits[:6], info

    @staticmethod
    def _pages(path: Path, want: list[str], query: str, until: float, share: float) -> tuple[list, bool]:
        """The pages that fit best as (score, index, snippet, captions), and whether the document looks private."""
        out, phrase = [], _plain(query)

        def judge(i: int, text: str) -> None:
            low = text.lower()
            have = [w for w in want if w in low]
            if len(have) < max(1, math.ceil(len(want) * share)):
                return
            score = 2 * len(have) / len(want) + min(0.6, sum(low.count(w) for w in have) * 0.04)
            if len(phrase) > 5 and phrase in _plain(text):
                score += 2
            at = [low.find(w) for w in have]
            near = min(at, key=lambda a: sum(abs(a - b) for b in at))
            snippet = " ".join(text[max(0, near - 90):near + 170].split())
            out.append((score, i, snippet, list(dict.fromkeys(_CAPTION.findall(text)))[:5]))

        if path.suffix.lower() == ".pdf":
            with _Pdf(path) as pdf:
                for i in range(len(pdf)):
                    text = pdf.text(i)
                    if i < 3 and looks_private(path, text):
                        return [(1, 0, "", [])] if any(w in text.lower() for w in want) else [], True
                    judge(i, text)
                    if time.monotonic() > until:
                        break
        else:
            doc = Doc(path)
            for i in range(doc.pages):
                text = doc.text(i)
                if i < 3 and looks_private(path, text):
                    return [(1, 0, "", [])], True
                judge(i, text)
        out.sort(key=lambda p: -p[0])
        return out[:3], False

    def locate(self, name: str) -> Path:
        """The document meant by a path, a name or "2" (the second search result)."""
        name = str(name).strip().strip('"')
        if name.isdigit() and 0 < int(name) <= len(self.found):
            return self.found[int(name) - 1]
        if re.match(r"[a-z]:[\\/]|\\\\|~|%", name, re.I):
            p = Path(os.path.expandvars(os.path.expanduser(name)))
            if not p.is_file():
                raise DocError(f"there's no file at {p}")
            return p
        key = _plain(re.sub(r"\.\w{2,4}$", "", name))
        if not key:
            raise DocError("no document was named")
        known = [*self.found, *(Path(p) for p, *_ in self.recent.documents(40))]
        for p in known:
            if _plain(p.stem) == key and p.is_file():
                return p
        files = [Path(e.path) for e in self._files(time.monotonic() + 5)]
        for test in (lambda s: s == key, lambda s: key in s,
                     lambda s: all(_plain(w) in s for w in re.sub(r"\.\w{2,4}$", "", name).split())):
            got = [p for p in [*known, *files] if test(_plain(p.stem)) and p.is_file()]
            if got:
                return max(dict.fromkeys(got), key=lambda p: p.stat().st_mtime)
        raise DocError(f"I couldn't find a document called {name} in the folders I may search" if self.folders() else
                       "the user hasn't allowed any folder to be searched yet; ask which one, then use op allow")

    @staticmethod
    def topic(doc: Doc, most: int = 20) -> str:
        """The words a document uses most, for finding related ones."""
        text = " ".join(doc.text(i) for i in range(min(doc.pages, 12)))
        count = Counter(w for w in re.findall(r"[^\W\d_]{5,}", text.lower()) if key_words(w))
        return " ".join(w for w, _ in count.most_common(most))
