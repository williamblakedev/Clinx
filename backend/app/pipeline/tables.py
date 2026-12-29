"""Rebuild tables from word positions, keeping empty cells.

PDF text comes out cell by cell, so a blank cell disappears and "107 | | 209" reads the same as "107 | 209 |".
Which date each result belongs to is then unknowable. Here words are grouped into lines and columns by where they
are on the page, and every table row is written with the same number of cells: "Creatinine | 107 | | 209 | umol/L".
"""

from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass
class Word:
    x0: float
    y0: float
    x1: float
    y1: float
    text: str
    line: int | None = None  # the OCR engine's own line, used to measure how far a scan is tilted
    conf: float | None = None  # how sure the OCR engine is of this word, 0 to 100


@dataclass
class Cell:
    x0: float
    x1: float
    text: str


@dataclass
class Line:
    top: float
    bottom: float
    cells: list[Cell]

    @property
    def text(self) -> str:
        return " ".join(c.text for c in self.cells)


def _middle(values: list[float]) -> float:
    return sorted(values)[len(values) // 2]


def _tilt(words: list[Word]) -> float | None:
    """The slope of the page, from words the OCR engine put on one line. None if it can't be told reliably.

    Guessing from the overall pattern isn't safe: on a strongly tilted page, names line up with the next row's values.
    """
    by_line: dict[int, list[Word]] = {}
    for w in words:
        if w.line is not None:
            by_line.setdefault(w.line, []).append(w)
    height = _middle([w.y1 - w.y0 for w in words])
    slopes = []
    for row in by_line.values():
        # Compare the bottoms of words that sit on the line: "g", "p" or a bracket hangs below it.
        row = sorted((w for w in row if not set(w.text) & set("gjpqyQ,;()[]/|_")), key=lambda w: w.x0)
        if len(row) > 1 and (run := row[-1].x0 - row[0].x0) > 5 * height:
            slopes.append(((row[-1].y1 - row[0].y1) / run, run))
    if not slopes:
        return None
    slopes.sort()
    half, seen = sum(run for _, run in slopes) / 2, 0.0
    for slope, run in slopes:
        seen += run
        if seen >= half:
            break
    # Boxes are out by a pixel or two, which matters less the longer the line. One long line has to agree.
    agree = [run for s, run in slopes if abs(s - slope) < 0.005 + 0.25 * height / run]
    sure = max(agree, default=0) > 15 * height and sum(agree) > 0.6 * 2 * half
    return slope if sure and abs(slope) < math.tan(math.radians(8)) else None


def straighten(words: list[Word]) -> list[Word] | None:
    """Undo the tilt of a scan, or None if the tilt can't be measured well enough to trust the rows."""
    if len(words) < 8:
        return None
    rough = _tilt(words)
    if rough is None:
        return None
    height = _middle([w.y1 - w.y0 for w in words])
    points = [((w.x0 + w.x1) / 2, (w.y0 + w.y1) / 2) for w in words]

    def spread(slope: float) -> float:
        ys = sorted(y - slope * x for x, y in points)
        return sum(min(b - a, height) ** 0.5 for a, b in zip(ys, ys[1:]))

    # Fine-tune close to the measured tilt only, where neighbouring rows can't be mistaken for each other.
    slope = min((rough + n / 1000 for n in range(-10, 11)), key=lambda s: (round(spread(s), 6), abs(s - rough)))
    return [Word(w.x0, w.y0 - slope * (w.x0 + w.x1) / 2, w.x1, w.y1 - slope * (w.x0 + w.x1) / 2, w.text, w.line, w.conf)
            for w in words]


def as_read(words: list[Word]) -> str:
    """The text in the OCR engine's own order and lines, with no table structure claimed."""
    lines: dict[int | None, list[str]] = {}
    for w in words:
        lines.setdefault(w.line, []).append(w.text)
    return "\n".join(" ".join(line) for line in lines.values())


def visual_rows(words: list[Word]) -> list[list[Word]]:
    """Words that sit on one line of the page, top to bottom, each line left to right."""
    rows: list[list[Word]] = []
    for w in sorted(words, key=lambda w: (w.y0 + w.y1) / 2):
        middle = (w.y0 + w.y1) / 2
        if rows:
            last = _middle([(v.y0 + v.y1) / 2 for v in rows[-1]])
            if middle - last < 0.5 * _middle([v.y1 - v.y0 for v in rows[-1]]):
                rows[-1].append(w)
                continue
        rows.append([w])
    return [sorted(row, key=lambda w: w.x0) for row in rows]


def group_lines(words: list[Word]) -> list[Line]:
    """Words into visual lines, and lines into cells wherever the gap is wider than a space could be."""
    lines = []
    for row in visual_rows(words):
        height = _middle([w.y1 - w.y0 for w in row])
        cells: list[Cell] = []
        for w in row:
            if cells and w.x0 - cells[-1].x1 < 0.8 * height:
                cells[-1] = Cell(cells[-1].x0, max(cells[-1].x1, w.x1), f"{cells[-1].text} {w.text}")
            else:
                cells.append(Cell(w.x0, w.x1, w.text))
        lines.append(Line(min(w.y0 for w in row), max(w.y1 for w in row), cells))
    return lines


def find_tables(lines: list[Line]) -> list[tuple[int, int]]:
    """(first, last + 1) of each run of lines laid out in columns. Two rows need three cells or more."""
    tables, i = [], 0
    while i < len(lines):
        if len(lines[i].cells) < 2:
            i += 1
            continue
        end = i + 1
        while end < len(lines):
            near = lines[end].top - lines[end - 1].bottom < 2.5 * (lines[end].bottom - lines[end].top)
            # A section heading such as "HAEMATOLOGY" can sit between rows; "Collected: 1/2/26" starts something new.
            heading = (len(lines[end].cells) == 1 and end + 1 < len(lines) and len(lines[end + 1].cells) > 1
                       and len(lines[end].text) < 60 and not any(ch.isdigit() or ch == ":" for ch in lines[end].text))
            if not near or not (len(lines[end].cells) > 1 or heading):
                break
            end += 1
        if sum(len(line.cells) > 2 for line in lines[i:end]) >= 2:
            tables.append((i, end))
        i = end
    return tables


def render_table(lines: list[Line]) -> list[str]:
    """One string per line, every row with the same number of cells so that the position shows the column."""
    columns: list[list[float]] = []
    for cell in sorted((c for line in lines if len(line.cells) > 1 for c in line.cells), key=lambda c: c.x0):
        if columns and cell.x0 < columns[-1][1]:
            columns[-1][1] = max(columns[-1][1], cell.x1)
        else:
            columns.append([cell.x0, cell.x1])
    out = []
    for line in lines:
        if len(line.cells) == 1:
            out.append(line.text)
            continue
        slots = [""] * len(columns)
        for cell in line.cells:
            n = next(n for n, (a, b) in enumerate(columns) if a <= cell.x0 < b or cell.x0 == a)
            if slots[n]:  # a wide cell joined two columns, so positions can't be trusted: claim no table
                return [" ".join(c.text for c in x.cells) for x in lines]
            slots[n] = cell.text
        out.append(" | ".join(slots))
    return out


def lay_out(words: list[Word]) -> tuple[list[Line], list[tuple[int, int, list[str]]]]:
    """(lines, tables as (first line, last line + 1, rendered rows))."""
    lines = group_lines(words)
    return lines, [(a, b, render_table(lines[a:b])) for a, b in find_tables(lines)]


def page_text(words: list[Word], *, tilted: bool = False) -> str:
    """The whole page, top to bottom, with its tables rebuilt."""
    if tilted:
        straight = straighten(words)
        if straight is None:
            return as_read(words)
        words = straight
    lines, tables = lay_out(words)
    starts = {a: (b, rows) for a, b, rows in tables}
    out, i = [], 0
    while i < len(lines):
        if i in starts:
            i, rows = starts[i]
            out += [*rows, ""]  # a blank line ends the table
        else:
            out.append(lines[i].text)
            i += 1
    return "\n".join(out)
