"""Import a published code set. The files stay out of Git; the database keeps the release's version and notice."""

from __future__ import annotations

import csv
import io
import re
import zipfile
from collections.abc import Iterator
from pathlib import Path

from sqlalchemy import select, text, update
from sqlalchemy.orm import Session

from ..models import CodeEntry, CodeSet
from .text import normalise

LOINC_NOTICE = (
    "This material contains content from LOINC (http://loinc.org). LOINC is copyright © Regenstrief Institute, Inc. "
    "and the Logical Observation Identifiers Names and Codes (LOINC) Committee and is available at no cost under the "
    "license at http://loinc.org/license. LOINC® is a registered United States trademark of Regenstrief Institute, Inc."
)
SYSTEM_URIS = {"loinc": "http://loinc.org"}
_COLUMNS = ("code", "name", "short_name", "component", "property", "timing", "specimen", "scale", "method", "units",
            "status", "rank")


def read_loinc(path: Path) -> tuple[str, Iterator[dict]]:
    """(version, active laboratory codes) from the official zip or an extracted Loinc.csv."""
    if path.suffix == ".zip":
        archive = zipfile.ZipFile(path)
        name = next(n for n in archive.namelist() if n.endswith("LoincTable/Loinc.csv"))
        stream = io.TextIOWrapper(archive.open(name), encoding="utf-8-sig", newline="")
    else:
        stream = path.open(encoding="utf-8-sig", newline="")
    found = re.search(r"(\d+\.\d+)", path.name)

    def rows() -> Iterator[dict]:
        with stream:
            for r in csv.DictReader(stream):
                # CLASSTYPE 1 is laboratory. Codes with a third party's copyright need that party's own notice.
                if r["CLASSTYPE"] != "1" or r["STATUS"] != "ACTIVE" or r["EXTERNAL_COPYRIGHT_NOTICE"]:
                    continue
                yield {
                    "code": r["LOINC_NUM"], "name": r["LONG_COMMON_NAME"], "short_name": r["SHORTNAME"],
                    "component": r["COMPONENT"], "property": r["PROPERTY"], "timing": r["TIME_ASPCT"],
                    "specimen": r["SYSTEM"], "scale": r["SCALE_TYP"], "method": r["METHOD_TYP"],
                    "units": r["EXAMPLE_UCUM_UNITS"], "status": r["STATUS"], "rank": int(r["COMMON_TEST_RANK"] or 0),
                    "synonyms": f"{r['RELATEDNAMES2']} {r['DisplayName']} {r['CONSUMER_NAME']}",
                }

    return (found.group(1) if found else ""), rows()


def import_set(db: Session, system: str, version: str, rows: Iterator[dict], notice: str) -> CodeSet:
    """Load a release and make it the active one, all in one transaction. A release is never loaded twice."""
    if db.scalar(select(CodeSet).where(CodeSet.system == system, CodeSet.version == version)):
        raise ValueError(f"{system} {version} is already imported")
    release = CodeSet(system=system, version=version, notice=notice)
    db.add(release)
    db.flush()
    cursor = db.connection().connection.cursor()
    cursor.execute("CREATE TEMP TABLE incoming (LIKE code_entries, synonyms text, main text, other text) ON COMMIT DROP")
    cursor.execute("ALTER TABLE incoming ALTER id DROP NOT NULL, ALTER code_set_id DROP NOT NULL, ALTER search DROP NOT NULL")
    count = 0
    with cursor.copy(f"COPY incoming ({', '.join(_COLUMNS)}, main, other) FROM STDIN") as copy:
        for r in rows:
            main = normalise(f"{r['component']} {r['short_name']}")
            copy.write_row([r[c] for c in _COLUMNS] + [main, normalise(f"{r['name']} {r.get('synonyms', '')}")])
            count += 1
    if not count:
        raise ValueError("no usable codes in that file")
    columns = ", ".join(_COLUMNS)
    cursor.execute(
        f"INSERT INTO code_entries (code_set_id, {columns}, search) SELECT %s, {columns}, "
        "setweight(to_tsvector('simple', main), 'A') || setweight(to_tsvector('simple', other), 'B') FROM incoming",
        (release.id,),
    )
    release.entry_count = count
    db.execute(update(CodeSet).where(CodeSet.system == system).values(is_active=False))
    release.is_active = True
    db.commit()
    db.execute(text("ANALYZE code_entries"))
    db.commit()
    return release


def active_set(db: Session, system: str = "loinc") -> CodeSet | None:
    return db.scalar(select(CodeSet).where(CodeSet.system == system, CodeSet.is_active))


def get_entry(db: Session, code_set_id: str, code: str) -> CodeEntry | None:
    return db.scalar(select(CodeEntry).where(CodeEntry.code_set_id == code_set_id, CodeEntry.code == code))
