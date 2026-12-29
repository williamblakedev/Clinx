"""Text extraction with per-page hybrid OCR fallback.

For each page independently:
1. Extract digital text (PyMuPDF, then pdfplumber backup)
2. If text density is below threshold, run OCR on that page
3. Rebuild tables from word positions, so empty cells aren't lost (see tables.py)
4. Merge digital + OCR text when both contribute (hybrid PDFs)
5. Work out where each word of the text is on the page, and whether a second OCR reading agrees with it
"""

from __future__ import annotations

import io
import re
from dataclasses import dataclass, field, replace

import fitz  # PyMuPDF
import pdfplumber
import pytesseract
from PIL import Image, ImageFilter

from ..config import get_settings
from .tables import Word, lay_out, page_text, straighten, visual_rows

settings = get_settings()


Box = tuple[float, float, float, float]  # fractions of the page's width and height


@dataclass
class Token:
    """One word of a page's text and where it is on the page."""

    start: int
    end: int
    box: Box
    conf: float | None = None  # None = the PDF's own text, not OCR
    agreed: bool = False  # the second reading has the same word in the same place
    missed_beside: bool = False  # the second reading has a word on this line that the first one doesn't


@dataclass
class PageText:
    page: int  # 1-indexed
    text: str
    method: str  # text | ocr | hybrid
    tokens: list[Token] = field(default_factory=list)  # positions are in text.strip()


@dataclass
class ExtractionResult:
    pages: list[PageText] = field(default_factory=list)
    page_count: int = 0
    # char offsets in full_text for each page (1-indexed page number)
    page_char_offsets: dict[int, tuple[int, int]] = field(default_factory=dict)

    @property
    def method(self) -> str:
        methods = {p.method for p in self.pages}
        if "hybrid" in methods:
            return "hybrid"
        if "ocr" in methods:
            return "ocr"
        return "text"

    @property
    def scanned_pages(self) -> set[int]:
        """Pages with any text read by OCR, where a digit or decimal point can be misread."""
        return {p.page for p in self.pages if p.method != "text"}

    def tokens_in(self, start: int, end: int) -> list[Token]:
        """The words under these positions of full_text."""
        for p in self.pages:
            first, last = self.page_char_offsets.get(p.page, (0, 0))
            if first <= start < last:
                return [t for t in p.tokens if t.start < end - first and start - first < t.end]
        return []

    def boxes(self, start: int, end: int) -> list[dict]:
        """One box per line of the page for the words under these positions."""
        page = next((n for n, (a, b) in self.page_char_offsets.items() if a <= start < b), None)
        lines: list[list[float]] = []
        found = [t.box for t in self.tokens_in(start, end)]
        # OCR sometimes reads a column of flags or a smudge as one tall word, which would mark the rows around it too.
        usual = sorted(y1 - y0 for _, y0, _, y1 in found)[len(found) // 2] if found else 0
        for x0, y0, x1, y1 in (b for b in found if b[3] - b[1] <= 1.8 * usual):
            if lines and abs((y0 + y1) - (lines[-1][1] + lines[-1][3])) < (y1 - y0) and x0 >= lines[-1][0]:
                last = lines[-1]
                lines[-1] = [last[0], min(last[1], y0), max(last[2], x1), max(last[3], y1)]
            else:
                lines.append([x0, y0, x1, y1])
        return [{"page": page, **{k: round(v, 4) for k, v in zip(("x0", "y0", "x1", "y1"), line)}} for line in lines]

    @property
    def full_text(self) -> str:
        parts: list[str] = []
        offset = 0
        self.page_char_offsets.clear()
        for p in self.pages:
            header = f"--- Page {p.page} ---\n"
            body = p.text.strip()
            if not body:
                continue
            chunk = header + body
            start = offset + len(header)
            end = start + len(body)
            self.page_char_offsets[p.page] = (start, end)
            parts.append(chunk)
            offset += len(chunk) + 2  # account for "\n\n" joiner
        return "\n\n".join(parts)


def _ocr_words(page: fitz.Page, scale: float, *, smooth: bool = False) -> list[Word]:
    pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale))
    img = Image.open(io.BytesIO(pix.tobytes("png")))
    if smooth:
        img = img.convert("L").filter(ImageFilter.MedianFilter(5))
    try:
        data = pytesseract.image_to_data(img, output_type=pytesseract.Output.DICT)
    except Exception:
        return []
    numbers: dict[tuple, int] = {}
    lines = [numbers.setdefault(key, len(numbers)) for key in zip(data["block_num"], data["par_num"], data["line_num"])]
    words = [Word(x, y, x + w, y + h, text.strip(), line, float(conf)) for x, y, w, h, text, line, conf in
             zip(data["left"], data["top"], data["width"], data["height"], data["text"], lines, data["conf"]) if text.strip()]

    def kept(w: Word) -> bool:
        # Tesseract reads the ruled lines and specks between cells as bars and dashes.
        if any(ch.isalnum() or ch in "+%<>≤≥" for ch in w.text):
            return True
        # A lone < or > changes the result after it, and OCR may take it for one of these.
        height = w.y1 - w.y0
        return any(ch in "«»‹›~" for ch in w.text) and any(
            v.text[0].isdigit() and 0 <= v.x0 - w.x1 < 2 * (v.y1 - v.y0) and abs((v.y0 + v.y1) - (w.y0 + w.y1)) < max(height, v.y1 - v.y0)
            for v in words)

    return [w for w in words if kept(w)]


def _fraction(w: Word, width: float, height: float) -> Box:
    return w.x0 / width, w.y0 / height, w.x1 / width, w.y1 / height


def _by_line(words: list[Word]) -> list[list[Word]]:
    """Words grouped by the line number the PDF or the OCR engine gave them."""
    lines: dict[int | None, list[Word]] = {}
    for w in words:
        lines.setdefault(w.line, []).append(w)
    return list(lines.values())


def _place_words(text: str, rows: list[list[Word]]) -> list[tuple[int, int, Word]]:
    """(start, end, word) for the words of each line of text. A line that can't be placed for certain gets none.

    A whole line of the page is matched first, and lines that read the same are taken in order. Part of a line only
    counts when it is the only place left with those words, so a lone "140" is never marked in another test's row.
    """
    whole: dict[tuple[str, ...], list[list[Word]]] = {}
    for row in rows:
        whole.setdefault(tuple(w.text for w in row), []).append(row)
    out, at, later, used = [], 0, [], set()

    def take(parts, words) -> None:
        used.update(id(w) for w in words)
        out.extend((a, b, w) for (a, b, _), w in zip(parts, words, strict=True))

    for line in text.split("\n"):
        parts = [(at + m.start(), at + m.end(), m.group()) for m in re.finditer(r"\S+", line) if m.group() != "|"]
        at += len(line) + 1
        if not parts:
            continue
        wanted = tuple(p[2] for p in parts)
        free = [row for row in whole.get(wanted, []) if not any(id(w) in used for w in row)]
        if free:
            take(parts, free[0])
        else:
            later.append((parts, wanted))
    for parts, wanted in later:
        runs = (row[i:i + len(wanted)] for row in rows for i in range(len(row) - len(wanted) + 1) if row[i].text == wanted[0])
        found = {tuple(id(w) for w in run): run for run in runs
                 if tuple(w.text for w in run) == wanted and not any(id(w) in used for w in run)}
        if len(found) == 1:
            take(parts, next(iter(found.values())))
    return sorted(out, key=lambda p: p[0])


def _plain(word: str) -> str:
    """The word without differences that can't change a result: capitals, and how a scan shows the ^ of x10^9."""
    return re.sub(r"(?<=x10)[°*^]+(?=\d)", "^", word.casefold())


_FLAGS = {"h", "l", "hh", "ll", "n", "a", "*"}  # often read only once, and they don't change a result


def _compare(first: list[tuple[int, int, Word]], size: tuple[float, float], second: list[Word], scale: float, slope: float = 0.0) -> list[Token]:
    """The first reading's words, each marked with whether the second reading (`scale` times larger) agrees.

    `slope` is the page's tilt: without it, words far apart on one line look as if they were on different ones.
    """
    again = [Word(w.x0 / scale, w.y0 / scale, w.x1 / scale, w.y1 / scale, w.text) for w in second]
    placed = [w for _, _, w in first]

    def overlaps(a: Word, b: Word) -> bool:
        width, height = min(a.x1, b.x1) - max(a.x0, b.x0), min(a.y1, b.y1) - max(a.y0, b.y0)
        return width > 0.5 * min(a.x1 - a.x0, b.x1 - b.x0) and height > 0.3 * min(a.y1 - a.y0, b.y1 - b.y0)

    def level(w: Word) -> float:
        return (w.y0 + w.y1) / 2 - slope * (w.x0 + w.x1) / 2

    missed = [b for b in again if b.text.casefold() not in _FLAGS and not any(overlaps(a, b) for a in placed)]
    out = []
    for start, end, w in first:
        there = [b.text for b in again if overlaps(w, b)]
        height = w.y1 - w.y0
        beside = any(abs(level(b) - level(w)) < 0.6 * height for b in missed)
        out.append(Token(start, end, _fraction(w, *size), w.conf, [_plain(x) for x in there] == [_plain(w.text)], beside))
    return out


def _ocr_page(page: fitz.Page, scale: int) -> tuple[str, list[Token]]:
    """The page's text and its words, checked against a second reading if that is switched on."""
    words = _ocr_words(page, scale)
    text = page_text(words, tilted=True).strip()
    straight = straighten(words)
    size = (page.rect.width * scale, page.rect.height * scale)
    slope = 0.0
    if straight:  # rows are found on the straightened page, but the boxes belong on the page as it is
        original = {id(s): w for s, w in zip(straight, words, strict=True)}
        rows = [[original[id(w)] for w in row] for row in visual_rows(straight)]
        far, flat = max(zip(words, straight), key=lambda p: p[0].x0 + p[0].x1)
        slope = (far.y0 - flat.y0) / ((far.x0 + far.x1) / 2)
    else:
        rows = _by_line(words)
    placed = _place_words(text, rows)
    second = _ocr_words(page, 1.5 * scale, smooth=True) if settings.ocr_second_read and placed else []
    return text, _compare(placed, size, second, 1.5, slope)


def _digital_tokens(page: fitz.Page, text: str) -> list[Token]:
    """Where the PDF's own words are, on the page as it is shown."""
    found: list[Word] = []
    numbers: dict[tuple, int] = {}
    for *corners, word, block, line, _ in page.get_text("words"):
        box = fitz.Rect(corners) * page.rotation_matrix
        found.append(Word(box.x0, box.y0, box.x1, box.y1, word, numbers.setdefault((block, line), len(numbers))))
    if not found:
        return []
    # The PDF's own lines first, which is how text outside tables is written, then the lines as they look.
    placed = _place_words(text, [*_by_line(found), *visual_rows(found)])
    return [Token(a, b, _fraction(w, page.rect.width, page.rect.height)) for a, b, w in placed]


def _digital_page(page: fitz.Page) -> str:
    """The page's own text. Tables are rebuilt with their empty cells; everything else keeps the PDF's order."""
    plain = page.get_text("text") or ""
    if page.rotation:
        return plain
    lines, tables = lay_out([Word(*w[:5]) for w in page.get_text("words")])
    if not tables:
        return plain
    areas = [(lines[a].top, lines[b - 1].bottom, rows) for a, b, rows in tables]
    out: list[str] = []
    written: set[int] = set()
    for block in page.get_text("dict")["blocks"]:
        for line in block.get("lines", []):
            middle = (line["bbox"][1] + line["bbox"][3]) / 2
            inside = next((n for n, (top, bottom, _) in enumerate(areas) if top <= middle <= bottom), None)
            if inside is None:
                out.append("".join(span["text"] for span in line["spans"]))
            elif inside not in written:
                written.add(inside)
                out += [*areas[inside][2], ""]  # a blank line ends the table
    return "\n".join(out)


def _pdfplumber_page_text(pdf_bytes: bytes, page_index: int) -> str:
    try:
        with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
            if page_index < len(pdf.pages):
                return pdf.pages[page_index].extract_text() or ""
    except Exception:
        pass
    return ""


def _merge_page_text(digital: str, ocr: str) -> tuple[str, str]:
    """Combine digital and OCR text for hybrid pages."""
    digital = digital.strip()
    ocr = ocr.strip()
    if not ocr:
        return digital, "text"
    if not digital:
        return ocr, "ocr"
    if digital == ocr or digital in ocr:
        return ocr if len(ocr) > len(digital) else digital, "hybrid"
    if ocr in digital:
        return digital, "hybrid"
    return f"{digital}\n{ocr}", "hybrid"


def extract_text(pdf_bytes: bytes) -> ExtractionResult:
    result = ExtractionResult()
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    result.page_count = doc.page_count
    threshold = settings.ocr_min_chars_per_page

    for i in range(doc.page_count):
        page = doc.load_page(i)
        digital = _digital_page(page)
        backup = _pdfplumber_page_text(pdf_bytes, i)
        if len(backup.strip()) > max(len(digital.strip()), len(page.get_text("text").strip())):
            digital = backup

        density = len(digital.strip())
        method = "text"
        page_text = digital

        # Per-page OCR when density is low (handles scans and hybrid pages).
        if density < threshold:
            ocr_text, ocr_tokens = _ocr_page(page, settings.ocr_render_scale)
            if ocr_text:
                page_text, method = _merge_page_text(digital, ocr_text)
        else:
            if density < threshold * 3:
                ocr_text, ocr_tokens = _ocr_page(page, settings.ocr_render_scale)
                if len(ocr_text.strip()) > density * 1.5:
                    page_text, method = _merge_page_text(digital, ocr_text)

        body = page_text.strip()
        tokens = _digital_tokens(page, body) if method != "ocr" else []
        # OCR text is kept whole when it is used at all, so its words only have to be moved along.
        if method != "text" and (moved := body.rfind(ocr_text)) >= 0:
            known = [replace(t, start=t.start + moved, end=t.end + moved) for t in ocr_tokens]
            tokens = [t for t in tokens if t.end <= moved] + known
        result.pages.append(PageText(page=i + 1, text=page_text, method=method, tokens=tokens))

    doc.close()
    # Build full_text once to populate page_char_offsets.
    _ = result.full_text
    return result
