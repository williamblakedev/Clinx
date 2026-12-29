"""Opens a stranger's file and returns its text, word positions and page pictures.

This runs as its own process (`python -m app.live.reader`, file on stdin, JSON on stdout) with no API key, limited memory
and a time limit, because a damaged or hostile file can crash or hang the libraries that open it.
"""

from __future__ import annotations

import base64
import io
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
from dataclasses import asdict
from pathlib import Path

from app.pipeline.chunk import PAGE_MARKER

MAX_BYTES = 5_000_000
MAX_PAGES = 3
MAX_SIDE = 1300  # points: a little over A3
MAX_PIXELS = 40_000_000
MAX_CHARS = 12_000  # one chunk for the model (llm_chunk_max_chars)
MAX_NUMBERS = 50  # a result takes about 280 tokens of the model's reply, which is cut off at 16,000
SECONDS = 75
MEMORY = 1_200_000_000  # for each process: this one, and the OCR it starts

KINDS = {b"%PDF-": "pdf", b"\x89PNG\r\n\x1a\n": "image", b"\xff\xd8\xff": "image"}
RANGE = re.compile(r"\d+(?:\.\d+)?\s*(?:[-\u2010-\u2015\u2212]|\bto\b)\s*\d+(?:\.\d+)?")
NUMBER = re.compile(r"(?<![\w./^:-])[<>]?\d+(?:\.\d+)?(?![\d/:^-]|\.\d)")  # not dates or powers of ten
BROKEN = "This file is damaged, or isn't really a PDF, PNG or JPEG."


class Refused(Exception):
    """Why a file isn't read, in words for the visitor. Never anything from the file itself."""


def numbers(text: str) -> int:
    """Roughly how many results a report has. Few reports have more results than this counts."""
    return len(NUMBER.findall(RANGE.sub(" ", PAGE_MARKER.sub(" ", text))))


def kind_of(data: bytes) -> str:
    if len(data) > MAX_BYTES:
        raise Refused("This file is over 5 MB. Try a smaller scan, or fewer pages.")
    kind = next((k for start, k in KINDS.items() if data.startswith(start)), None)
    if kind is None:
        raise Refused("Only PDF, PNG and JPEG files can be read.")
    return kind


def _picture_as_pdf(data: bytes) -> bytes:
    import fitz
    from PIL import Image, ImageOps

    Image.MAX_IMAGE_PIXELS = None  # checked here, before anything is decoded
    img = Image.open(io.BytesIO(data), formats=("PNG", "JPEG"))
    if img.width * img.height > MAX_PIXELS:
        raise Refused("This picture is too large. 40 megapixels is the limit.")
    img = ImageOps.exif_transpose(img).convert("RGB")
    img.thumbnail((3500, 3500))
    height = 595 * img.height / img.width
    if not 100 <= height <= MAX_SIDE:
        raise Refused("This picture is too narrow or too wide to be a page.")
    out = io.BytesIO()
    img.save(out, "JPEG", quality=95)
    with fitz.open() as pdf:
        pdf.new_page(width=595, height=height).insert_image(fitz.Rect(0, 0, 595, height), stream=out.getvalue())
        return pdf.tobytes()


def _pixels(pdf, page) -> int:
    """Pixels in a page's pictures, found without decoding any. A PDF can lie about a JPEG's size, so those are opened."""
    from PIL import Image

    listed = 0
    for xref, _, width, height, _, _, _, _, coding, *_ in page.get_images(full=True):
        if coding in ("JPXDecode", "DCTDecode"):
            Image.MAX_IMAGE_PIXELS = None
            width, height = Image.open(io.BytesIO(pdf.xref_stream_raw(xref))).size
        listed += width * height
    if listed > MAX_PIXELS:
        return listed  # get_image_info would open them
    return max(listed, sum(i["width"] * i["height"] for i in page.get_image_info()))  # also has pictures written into the page itself


def read(data: bytes) -> dict:
    """Every limit is checked before the expensive step after it."""
    import fitz
    from PIL import Image

    from app.pipeline.extract import extract_text

    if kind_of(data) == "image":
        data = _picture_as_pdf(data)
    with fitz.open(stream=data, filetype="pdf") as pdf:
        if pdf.needs_pass:
            raise Refused("This PDF has a password. Remove it and try again.")
        if pdf.page_count == 0:
            raise Refused(BROKEN)
        if pdf.page_count > MAX_PAGES:
            raise Refused(f"This PDF has {pdf.page_count} pages. The limit is {MAX_PAGES}, and nothing was read.")
        for page in pdf:
            if max(page.rect.width, page.rect.height) > MAX_SIDE:
                raise Refused("A page is larger than A3.")
            if _pixels(pdf, page) > MAX_PIXELS:
                raise Refused("A picture in this PDF is too large. 40 megapixels a page is the limit.")
        result = extract_text(data)
        text = result.full_text
        if len(text.strip()) < 40:
            raise Refused("No text could be read on these pages.")
        if len(text) > MAX_CHARS:
            raise Refused(f"There is too much text on these pages: {len(text):,} characters, and the limit is {MAX_CHARS:,}.")
        if numbers(text) > MAX_NUMBERS:
            raise Refused("There are too many results on these pages. This demo reads up to about 50. Try fewer pages.")
        pictures = []
        for page in pdf:
            scale = min(1400 / max(page.rect.width, 1), 2000 / max(page.rect.height, 1))
            pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
            out = io.BytesIO()
            Image.frombytes("RGB", (pix.width, pix.height), pix.samples).save(out, "WEBP", quality=80)
            pictures.append(base64.b64encode(out.getvalue()).decode())
    return {"pages": [asdict(p) for p in result.pages], "pictures": pictures}


def read_apart(data: bytes, seconds: float = SECONDS) -> dict:
    """read(), in a process that can't see this one's secrets and is killed when its time is up."""
    kind_of(data)
    with tempfile.TemporaryDirectory(prefix="clinx-live-") as folder:  # OCR writes page pictures here, and it goes with them
        env = {"PATH": os.environ.get("PATH", ""), "TMPDIR": folder, "HOME": folder, "LANG": "C.UTF-8", "OMP_THREAD_LIMIT": "1",
               "PYTHONPATH": str(Path(__file__).resolve().parents[2])}
        if prefix := os.environ.get("TESSDATA_PREFIX"):
            env["TESSDATA_PREFIX"] = prefix
        child = subprocess.Popen([sys.executable, "-m", "app.live.reader"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                 stderr=subprocess.DEVNULL, env=env, cwd=folder, start_new_session=True)
        try:
            out, _ = child.communicate(data, timeout=seconds)
        except subprocess.TimeoutExpired:
            raise Refused("This file took too long to read. Try a simpler or cleaner one.") from None
        finally:
            try:
                os.killpg(child.pid, signal.SIGKILL)  # OCR it started as well
            except (ProcessLookupError, PermissionError):
                pass
            child.communicate()
    try:
        answer = json.loads(out)
    except ValueError:
        raise Refused(BROKEN) from None
    if "refused" in answer:
        raise Refused(answer["refused"])
    return answer


def main() -> None:
    import resource

    for limit, value in ((resource.RLIMIT_CPU, SECONDS * 2), (resource.RLIMIT_AS, MEMORY)):
        try:
            resource.setrlimit(limit, (value, value))
        except (ValueError, OSError):
            pass  # macOS doesn't allow a memory limit. Linux, where this is deployed, does.
    out = os.fdopen(os.dup(1), "w")
    os.dup2(2, 1)  # libraries that print must not write into the answer
    try:
        answer = read(sys.stdin.buffer.read())
    except Refused as why:
        answer = {"refused": str(why)}
    except Exception:  # noqa: BLE001 - the message could quote the file
        answer = {"refused": BROKEN}
    json.dump(answer, out)
    out.flush()


if __name__ == "__main__":
    main()
