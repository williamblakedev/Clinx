"""Import a LOINC release into the database and use it from now on. The file is never committed.

    python -m scripts.import_codes ~/Downloads/Loinc_2.83.zip

Set CODE_SEARCH_MODEL to also search by meaning (see README). Running this again adds any missing vectors.
Download it from https://loinc.org/downloads (free account). Documents already processed keep the codes they have.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from sqlalchemy import select

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import db  # noqa: E402
from app.coding import codeset, vectors  # noqa: E402
from app.models import CodeSet  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("file", type=Path, help="the official zip, or Loinc.csv from it")
    ap.add_argument("--version", default="", help="needed when the file name doesn't include it")
    a = ap.parse_args(argv)
    found, rows = codeset.read_loinc(a.file)
    if not (version := a.version or found):
        ap.error("the file name has no version, so give --version")
    db.init_db()
    with db.SessionLocal() as session:
        made = session.scalar(select(CodeSet).where(CodeSet.system == "loinc", CodeSet.version == version))
        if made:
            print(f"LOINC {version} is already imported")
        else:
            made = codeset.import_set(session, "loinc", version, rows, codeset.LOINC_NOTICE)
            print(f"Imported {made.entry_count} laboratory codes from LOINC {version}")
        if model := vectors.encoder():
            print("Adding vectors, which takes several minutes the first time...")
            try:
                print(f"Added {vectors.fill(session, made.id, model)} vectors")
            except ValueError as exc:
                print(f"No vectors added, so codes are found by keyword only: {exc}")
                return 1
        else:
            print("CODE_SEARCH_MODEL isn't set, so codes are found by keyword only")
    return 0


if __name__ == "__main__":
    sys.exit(main())
