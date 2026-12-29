"""Benchmark that scores every extracted row on harder synthetic reports (no PHI, no database).

    # free: a perfect reply for every report. Anything flagged here is a false alarm.
    python -m scripts.row_benchmark --oracle
    # free: a perfect reply with one planted error per report. Anything not flagged here got through.
    python -m scripts.row_benchmark --plant
    # billed: a real model, stopping before the limit. --record saves the replies.
    python -m scripts.row_benchmark --model claude-haiku-5-5 --max-cost 1.00 --record tests/recorded/haiku.json
    # free: the same run again from the saved replies, as CI does
    python -m scripts.row_benchmark --replay tests/recorded/haiku.json
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import random
import re
import sys
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import get_settings  # noqa: E402
from app.constants import REVIEW_CONFIDENCE_THRESHOLD  # noqa: E402
from app.pipeline import llm  # noqa: E402
from app.pipeline.chunk import PAGE_MARKER  # noqa: E402
from app.pipeline.classify import classify_document  # noqa: E402
from app.pipeline.extract import extract_text  # noqa: E402
from app.pipeline.evidence import name_key, unit_key  # noqa: E402
from app.pipeline.prompts.templates import SYSTEM_PROMPT  # noqa: E402
from app.pipeline.providers import registry  # noqa: E402
from app.pipeline.providers.anthropic_provider import FALLBACK_MODELS  # noqa: E402
from app.pipeline.providers.completion import PRICES, Completion, cost_usd  # noqa: E402
from app.pipeline.providers.router import ModelRouter, ProviderChoice  # noqa: E402
from app.pipeline.review import scan_check  # noqa: E402
from app.pipeline.unflatten import model_output  # noqa: E402
from app.schemas import ClinicalRecord  # noqa: E402
from scripts.scoring import score, summarise, table  # noqa: E402
from scripts.synthetic_rows import VARIANTS, decoys, make_case, optional_rows, printed_dates  # noqa: E402

TEXT_VARIANTS = tuple(v for v in VARIANTS if v != "scanned")  # OCR output differs between machines


class OverBudget(RuntimeError):
    pass


# ------------------------------------------------------------- free replies
def reply_with(truth: ClinicalRecord, text: str):
    """Stand in for the model: answer each section and chunk with the truth rows found in that chunk."""
    from app.pipeline.evidence import _find, _phrase

    whole = model_output(truth)

    def seen(fv: dict, chunk: str) -> bool:
        return bool(_find(_phrase(fv["source_text"] or ""), chunk))

    def answer(router, chunk, doc_type, section, *, few_shot_block=""):
        single = len(PAGE_MARKER.findall(chunk)) == len(PAGE_MARKER.findall(text))
        out = {"demographics": {k: v for k, v in whole["demographics"].items() if single or seen(v, chunk)}}
        for name in ("vitals", "labs"):
            # In a multi-part report a row belongs to the part that has its name, and its date or its result. At
            # least one of those is right even when an error was planted in the row.
            out[name] = [r for r in whole[name]
                         if single or (seen(r["type" if name == "vitals" else "test_name"], chunk)
                             and (seen(r["date"], chunk) or seen(r["value"], chunk)))]
        return json.dumps(out if section == "full" else {section: out[section]})

    return answer


def _same_number(a: str, b: str) -> bool:
    """"5" and "5.0" are the same result, so swapping them is not an error."""
    try:
        return float(a) == float(b)
    except ValueError:
        return a == b


def plant(truth: ClinicalRecord, rng: random.Random, traps: list = (), dates: list = ()) -> tuple[ClinicalRecord, str, str]:
    """Copy the truth with one believable error. Returns (record, kind of error, path of the wrong field)."""
    bad = copy.deepcopy(truth)
    if traps:  # text in the report that is easy to mistake for a result
        kind, row = rng.choice(traps)
        same = [x for x in bad.labs if x.test_name.value == row.test_name.value
                and (x.value.value == row.value.value or x.date.value == row.date.value)]
        bad.labs = [x for x in bad.labs if not any(x is y for y in same)] + [row.model_copy(deep=True)]
        return bad, kind, f"labs[{len(bad.labs) - 1}].{'test_name' if kind.startswith('name') else 'date' if kind.startswith('date') else 'value'}"
    if rng.random() < 0.3:
        return plant_detail(bad, rng, dates)
    i = rng.randrange(len(bad.labs))
    row, value = bad.labs[i], bad.labs[i].value.value
    others = [x for x in bad.labs if x.test_name.value != row.test_name.value and not _same_number(x.value.value, value)]
    kinds = ["no quote", "wrong date", "invented quote", "value from another row, own quote", "value and quote from another row",
             "value and quote from a row left out", "unit from a row left out"]
    # Not a date on which this test really had this result: that would make the row right.
    real = {x.date.value for x in bad.labs if name_key(x.test_name.value) == name_key(row.test_name.value) and x.value.value == value}
    elsewhere = [d for d in dates if d.value not in real]
    kinds += ["date from elsewhere in the report"] * (3 if elsewhere else 0)  # the likeliest mistake with dates
    ranges = [x.reference_range for x in others if x.reference_range.value and x.reference_range.value != row.reference_range.value]
    kinds += ["reference range from another row"] if ranges and row.reference_range.value else []
    kinds = [k for k in kinds if "left out" not in k or others]
    if row.unit.value:
        kinds.append("wrong unit")
    if value.replace(".", "").isdigit():
        kinds += ["digit changed", "decimal moved", "comparator added", "sign added"]
    if value[0] in "<>":
        kinds.append("comparator dropped")
    if value.lower() == "not detected":
        kinds.append("negation dropped")
    kind = rng.choice(kinds)
    field = "value"
    if kind == "no quote":
        row.value.source_text = None
    elif kind == "wrong date":
        field = "date"
        row.date.value = f"{int(row.date.value[:4]) - 1}{row.date.value[4:]}"
    elif kind.startswith("date from"):
        field = "date"
        row.date = rng.choice(elsewhere).model_copy()
    elif kind.startswith("reference"):
        field = "reference_range"
        row.reference_range = rng.choice(ranges).model_copy()
    elif kind == "invented quote":
        row.value.value = f"{rng.uniform(300, 900):.2f}"
        row.value.source_text = f"{row.test_name.value} {row.value.value} {row.unit.value or ''}"
    elif kind.startswith("value"):
        other = rng.choice(others)
        row.value.value = other.value.value
        if "and quote" in kind:
            row.value.source_text = other.value.source_text
        if "left out" in kind:
            bad.labs = [x for x in bad.labs if x.test_name.value != other.test_name.value]
            i = next(n for n, x in enumerate(bad.labs) if x is row)
    elif kind == "unit from a row left out":
        field = "unit"
        different = [x for x in others if x.unit.value and unit_key(x.unit.value) != unit_key(row.unit.value)]
        if not different:
            return plant(truth, rng, (), dates)
        other = rng.choice(different)
        row.unit = other.unit.model_copy()
        bad.labs = [x for x in bad.labs if x.test_name.value != other.test_name.value]
        i = next(n for n, x in enumerate(bad.labs) if x is row)
    elif kind == "wrong unit":
        field = "unit"
        row.unit.value = {"g/L": "g/dL", "mmol/L": "mg/dL", "umol/L": "mg/dL", "ug/L": "mg/L"}.get(row.unit.value, "mmol/L")
    elif kind == "digit changed":
        at = rng.choice([n for n, ch in enumerate(value) if ch.isdigit()])
        row.value.value = value[:at] + rng.choice([d for d in "123456789" if d != value[at]]) + value[at + 1:]
    elif kind == "decimal moved":
        row.value.value = value.replace(".", "") if "." in value else f"{value[:-1] or '0'}.{value[-1]}"
    elif kind == "comparator added":
        row.value.value = "<" + value
    elif kind == "sign added":
        row.value.value = "-" + value
    elif kind == "comparator dropped":
        row.value.value = value[1:]
    elif kind == "negation dropped":
        row.value.value = "Detected"
    return bad, kind, f"labs[{i}].{field}"


def plant_detail(bad: ClinicalRecord, rng: random.Random, dates: list) -> tuple[ClinicalRecord, str, str]:
    """One believable error in the patient's details or a vital sign."""
    demo = bad.demographics
    wrong_dates = [d for d in dates if d.value != demo.date_of_birth.value]
    kind = rng.choice(["wrong age", "wrong sex", "wrong patient ID"] + ["wrong date of birth"] * bool(wrong_dates)
                      + ["wrong vital sign"] * bool(bad.vitals))
    if kind == "wrong vital sign":
        i = rng.randrange(len(bad.vitals))
        value = bad.vitals[i].value
        value.value = re.sub(r"\d+", lambda m: str(int(m.group()) + rng.randint(1, 9)), value.value, count=1)
        return bad, kind, f"vitals[{i}].value"
    if kind == "wrong age":
        demo.age.value = str(int(demo.age.value) + rng.choice([-10, -1, 1, 10]))
        return bad, kind, "demographics.age"
    if kind == "wrong sex":
        demo.sex.value = "Male" if demo.sex.value == "Female" else "Female"
        return bad, kind, "demographics.sex"
    if kind == "wrong patient ID":
        demo.subject_id.value = demo.subject_id.value[:-1] + str((int(demo.subject_id.value[-1]) + 1) % 10)
        return bad, kind, "demographics.subject_id"
    demo.date_of_birth = rng.choice(wrong_dates).model_copy()
    return bad, kind, "demographics.date_of_birth"


# ------------------------------------------------------------ billed replies
class Meter:
    """Holds back the most each call could cost before it is made, so the limit can't be passed."""

    def __init__(self, limit: float) -> None:
        self.limit, self.spent, self.held, self.calls, self.stopped = limit, 0.0, 0.0, 0, ""
        self.change = threading.Condition()

    def stop(self, reason: str) -> None:
        with self.change:
            self.stopped = self.stopped or f"{reason} (spent ${self.spent:.3f} of ${self.limit:.2f})"
            self.change.notify_all()
        raise OverBudget(self.stopped)

    def start(self, most: float) -> None:
        with self.change:
            # Calls in progress usually cost far less than was held for them, so wait for those first.
            while not self.stopped and self.held and self.spent + self.held + most > self.limit:
                self.change.wait()
            if self.stopped or self.spent + self.held + most > self.limit:
                self.stop("the next call could pass the limit")
            self.held += most

    def finish(self, most: float, cost: float) -> None:
        with self.change:
            self.held = max(0.0, self.held - most) if self.held - most > 1e-9 else 0.0
            self.spent += cost
            self.calls += 1
            self.change.notify_all()


MAX_OUTPUT = 16_000  # max_tokens in anthropic_provider


def _key(model: str, prompt: str) -> str:
    return hashlib.sha256(f"{model}\n{prompt}".encode()).hexdigest()[:24]


def metered(call, meter: Meter, saved: dict):
    def wrapped(provider, model, prompt):
        # Two characters a token is a high estimate of the prompt, and most answers are far below max_tokens.
        most = cost_usd(model, (len(prompt) + len(SYSTEM_PROMPT)) // 2, MAX_OUTPUT)
        if most is None:
            meter.stop(f"the price of {model} is unknown")
        if model.startswith(FALLBACK_MODELS):
            # A declined request is billed, then answered by a model that may cost more.
            most += max(cost_usd(m, (len(prompt) + len(SYSTEM_PROMPT)) // 2, MAX_OUTPUT) for m in PRICES)
        meter.start(most)
        cost = most  # if it fails after being sent, assume it was billed in full
        try:
            done = call(provider, model, prompt)
            cost = most if done.cost is None else done.cost
        except Exception as exc:
            if getattr(exc, "status_code", None) in (400, 401, 403, 404, 413, 422, 429, 529):
                cost = 0.0  # refused before any tokens were used; a timeout (408) might not have been
            raise
        finally:
            meter.finish(most, cost)
        saved.setdefault(_key(model, prompt), []).append(asdict(done))
        if done.cost is None:
            meter.stop(f"the price of {done.model} is unknown")
        return done

    return wrapped


def replayed(saved: dict):
    left = {k: list(v) for k, v in saved.items()}
    lock = threading.Lock()

    def call(provider, model, prompt):
        with lock:
            answers = left.get(_key(model, prompt))
            if not answers:
                raise KeyError("no saved reply for this prompt: prompts or reports changed, so record again")
            done = answers.pop(0) if len(answers) > 1 else answers[0]
        return Completion(done["text"], done["model"], [tuple(b) for b in done["billed"]])

    return call


# ---------------------------------------------------------------------- run
def run_case(variant: str, seed: int, *, router=None, reply=None, planted=False) -> dict:
    pdf, truth = make_case(variant, seed)
    pages = extract_text(pdf)
    text = pages.full_text
    kind = path = None
    if reply == "truth":
        given = truth
        if planted:
            given, kind, path = plant(truth, random.Random(f"plant-{variant}-{seed}"), decoys(variant, seed),
                                      printed_dates(variant, seed))
        llm._call_model = reply_with(given, text)
    warnings: list[str] = []
    dtype = classify_document(text)
    record, *_ = llm.extract_clinical_record(text, str(getattr(dtype, "value", dtype)), router=router, warnings=warnings,
                                               scanned_pages=pages.scanned_pages, scan_check=scan_check(pages))
    out = {"variant": variant, "seed": seed, "score": score(truth, record, optional_rows(variant, seed)), "warnings": warnings}
    if kind:
        section, field = path.split(".")
        if section == "demographics":
            want = getattr(given.demographics, field).value
            hits = [f for f in [getattr(record.demographics, field)] if f.value == want]
        else:
            name = "type" if section.startswith("vitals") else "test_name"
            rows = section.split("[")[0]
            row = getattr(given, rows)[int(section.split("[")[1][:-1])]
            want = getattr(row, field).value
            # A value and a date that don't belong together can be flagged on either one.
            def shown(x):
                found = getattr(x, field)
                return x.date if field == "value" and not found.issues and "other_date" in x.date.issues else found

            hits = [shown(x) for x in getattr(record, rows)
                    if name_key(getattr(x, name).value) == name_key(getattr(row, name).value) and getattr(x, field).value == want
                    and x.date.value == row.date.value  # the same result on another date is a different, correct row
                    and (field == "value" or x.value.value == row.value.value)]
        out["planted"] = kind
        # Every row for that test with the planted value must be flagged, and losing the row isn't catching it.
        out["caught"] = bool(hits) and all(f.issues and f.confidence < REVIEW_CONFIDENCE_THRESHOLD for f in hits)
        out["detail"] = f"{path}={want!r}"
    return out


def report(results: list[dict]) -> dict:
    print(table(summarise([r["score"] for r in results])))
    print("\nby layout         perfect   exact rows   silent errors   coverage")
    layouts = {}
    for variant in dict.fromkeys(r["variant"] for r in results):
        s = summarise([r["score"] for r in results if r["variant"] == variant])
        layouts[variant] = s
        cells = [f"{s[m]['part']}/{s[m]['whole']}" for m in ("perfect_reports", "exact_rows", "silent_error_rate", "coverage")]
        print(f"  {variant:14} {cells[0]:>8} {cells[1]:>12} {cells[2]:>15} {cells[3]:>10}")
    return layouts


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--per-layout", type=int, default=2, help="reports per layout")
    ap.add_argument("--first-seed", type=int, default=0)
    ap.add_argument("--layouts", default="", help=f"comma-separated, from: {', '.join(VARIANTS)}")
    ap.add_argument("--oracle", action="store_true", help="answer with the truth: shows false alarms")
    ap.add_argument("--plant", action="store_true", help="answer with one planted error per report: shows misses")
    ap.add_argument("--model", default="")
    ap.add_argument("--effort", default="")
    ap.add_argument("--max-cost", type=float, help="required for a billed run: stop before spending more (USD)")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--record", type=Path)
    ap.add_argument("--replay", type=Path)
    ap.add_argument("--out", type=Path, help="write every field result as JSON")
    ap.add_argument("--max-silent-errors", type=float, help="exit 1 if the silent error rate is above this (0-1)")
    ap.add_argument("--min-coverage", type=float, help="exit 1 if coverage is below this (0-1)")
    a = ap.parse_args(argv)
    settings = get_settings()
    free = a.oracle or a.plant

    meta: dict = {}
    if a.replay:
        meta = json.loads(a.replay.read_text())
        a.model, a.per_layout, a.first_seed = meta["model"], meta["per_layout"], meta["first_seed"]
        a.effort, a.layouts = meta["effort"], ",".join(v for v in meta["layouts"] if v != "scanned")
    layouts = [v.strip() for v in a.layouts.split(",") if v.strip()] or list(TEXT_VARIANTS if free else VARIANTS)
    if unknown := set(layouts) - set(VARIANTS):
        ap.error(f"unknown layouts: {sorted(unknown)}")
    cases = [(v, s) for s in range(a.first_seed, a.first_seed + a.per_layout) for v in layouts]

    started = time.monotonic()
    if free:
        original = llm._call_model
        try:
            results = [run_case(v, s, reply="truth", planted=a.plant) for v, s in cases]
        finally:
            llm._call_model = original
    else:
        if not a.replay and a.max_cost is None:
            ap.error("a billed run needs --max-cost")
        model = a.model or settings.anthropic_model
        settings.llm_stub = False
        if a.effort:
            settings.anthropic_effort = a.effort
        saved: dict = {}
        meter = Meter(a.max_cost or 0)
        original = registry.call_provider
        registry.call_provider = replayed(meta["replies"]) if a.replay else metered(original, meter, saved)
        results, stopped = [], None

        def one(case):
            calls = []
            router = ModelRouter([ProviderChoice("anthropic", model)], on_attempt=calls.append,
                                 max_retries=0 if a.replay else None)
            t0 = time.monotonic()
            result = run_case(*case, router=router)
            return {**result, "seconds": time.monotonic() - t0, "cost": sum(c.cost_usd or 0 for c in calls),
                    "answered_by": router.answered_by}

        try:
            with ThreadPoolExecutor(1 if a.replay else a.workers) as pool:
                for future in [pool.submit(one, c) for c in cases]:
                    try:
                        results.append(future.result())
                    except Exception as exc:  # keep what was paid for
                        stopped = stopped or f"{type(exc).__name__}: {exc}"
        finally:
            registry.call_provider = original
        if a.record and saved:
            a.record.parent.mkdir(parents=True, exist_ok=True)
            a.record.write_text(json.dumps({"model": model, "effort": settings.anthropic_effort, "layouts": layouts,
                                            "per_layout": a.per_layout, "first_seed": a.first_seed, "replies": saved}, indent=1))
        print(f"model: {model}   effort: {settings.anthropic_effort}   answered by: "
              f"{', '.join(sorted({m for r in results for m in r['answered_by']})) or 'none'}")
        if results:
            print(f"cost: ${meter.spent:.3f} in {meter.calls} calls   per report: "
                  f"${sum(r['cost'] for r in results) / len(results):.4f}, {sum(r['seconds'] for r in results) / len(results):.0f}s")
        if stopped:
            print(f"INCOMPLETE: {len(cases) - len(results)} report(s) not scored. {stopped}")
        if not results:
            return 1

    print(f"reports: {len(results)}   seeds {a.first_seed} to {a.first_seed + a.per_layout - 1}   "
          f"{time.monotonic() - started:.0f}s\n")
    by_layout = report(results)
    summary = summarise([r["score"] for r in results])
    if a.out:
        a.out.write_text(json.dumps({"summary": summary, "by_layout": by_layout, "cases": [
            {**r, "score": asdict(r["score"])} for r in results]}, indent=1))

    failed = []
    if a.plant:
        kinds, missed = Counter(r["planted"] for r in results), [r for r in results if not r["caught"]]
        print(f"\nplanted errors caught: {len(results) - len(missed)}/{len(results)}")
        lost = Counter(r["planted"] for r in missed)
        for kind, n in sorted(kinds.items()):
            print(f"  {kind:36} {n - lost[kind]}/{n}")
        for r in missed:
            print(f"  MISSED {r['planted']} in {r['variant']} seed {r['seed']}: {r['detail']}")
        failed += ["planted errors got through"] if missed else []
    if a.max_silent_errors is not None and (summary["silent_error_rate"]["rate"] or 0) > a.max_silent_errors:
        failed.append(f"silent error rate above {a.max_silent_errors}")
    if a.min_coverage is not None and (summary["coverage"]["rate"] or 0) < a.min_coverage:
        failed.append(f"coverage below {a.min_coverage}")
    if not free and stopped:
        failed.append("run incomplete")
    for reason in failed:
        print(f"FAIL: {reason}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
