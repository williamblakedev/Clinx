"""Test names with known LOINC codes, split so that tuning never sees the locked set.

MIMIC-III demo (https://physionet.org/content/mimiciii-demo/1.4/, Open Database License) is read from a local copy
and is not in the repo. Every name for the same substance goes in the same split, or the locked set would repeat
answers seen in development.
"""

from __future__ import annotations

import csv
import hashlib
import json
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path

from app.coding.specimen import from_words

NZ_UK = Path(__file__).resolve().parents[1] / "benchmarks" / "nz_uk_tests.json"
SPLITS = (("dev", 50), ("validation", 70), ("locked", 100))  # upper bounds, in percent


@dataclass(frozen=True)
class Item:
    id: str
    name: str
    unit: str
    specimen: str | None
    answers: tuple[str, ...]
    group: str
    split: str


def split_of(group: str) -> str:
    place = int(hashlib.sha256(f"clinx-coding-v1|{group}".encode()).hexdigest(), 16) % 100
    return next(name for name, bound in SPLITS if place < bound)


def _loinc(folder: Path) -> tuple[dict, dict]:
    with (folder / "LoincTable" / "Loinc.csv").open(encoding="utf-8-sig", newline="") as f:
        table = {r["LOINC_NUM"]: r for r in csv.DictReader(f)}
    moved = defaultdict(list)
    with (folder / "LoincTable" / "MapTo.csv").open(encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            moved[r["LOINC"]].append(r["MAP_TO"])
    return table, moved


def mimic(folder: Path, loinc: Path) -> list[Item]:
    table, moved = _loinc(loinc)
    units: dict[str, Counter] = defaultdict(Counter)
    with (folder / "LABEVENTS.csv").open(newline="") as f:
        for r in csv.DictReader(f):
            if r["valueuom"].strip():
                units[r["itemid"]][r["valueuom"].strip()] += 1
    items = []
    with (folder / "D_LABITEMS.csv").open(newline="") as f:
        for r in csv.DictReader(f):
            code = r["loinc_code"].strip()
            if not code:
                continue
            # MIMIC used an old release: accept the replacement LOINC names for a retired code as well.
            answers = tuple(dict.fromkeys([code, *moved.get(code, [])]))
            row = table.get(answers[-1]) or table[code]
            group = row["COMPONENT"].split("^")[0].split("/")[0].lower()
            unit = units[r["itemid"]].most_common(1)
            fluid = r["fluid"].strip()
            items.append(Item(f"mimic-{r['itemid']}", r["label"].strip(), unit[0][0] if unit else "",
                              from_words(fluid) or (fluid.lower() or None), answers, group, split_of(group)))
    return items


def nz_uk(loinc: Path) -> list[Item]:
    table, _ = _loinc(loinc)
    items = []
    for i, t in enumerate(json.loads(NZ_UK.read_text())["tests"]):
        codes = tuple(c["code"] for c in t["codes"])
        group = table[codes[0]]["COMPONENT"].split("^")[0].split("/")[0].lower()
        for j, name in enumerate(t["names"]):
            items.append(Item(f"nz-{i}-{j}", name, t["unit"], t["specimen"], codes, group, split_of(group)))
    return items
