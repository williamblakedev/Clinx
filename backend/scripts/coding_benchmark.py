"""Compare ways of finding the LOINC code for a test name, one step at a time.

    # free: keyword search with and without the checks, plus any model results already in WORK
    python -m scripts.coding_benchmark --loinc LOINC --mimic MIMIC --work WORK --split validation
    # billed: Sonnet chooses from the best candidates
    python -m scripts.coding_benchmark ... --ask --max-cost 2 --record run.json
    # free, needs no downloads: check recorded answers again, as CI does
    python -m scripts.coding_benchmark --replay tests/recorded/coding-sonnet-5-6.json

LOINC is a folder with LoincTable/Loinc.csv and MapTo.csv. MIMIC has D_LABITEMS.csv and LABEVENTS.csv from the
MIMIC-III demo. The locked split needs --open-locked, and is meant to be opened once, after every choice is made.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import sys
import time
from collections import defaultdict
from dataclasses import asdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.coding import choose as chooser  # noqa: E402
from app.coding import codeset, search, service, specimen, units  # noqa: E402
from scripts import coding_data  # noqa: E402

OFFERED = service.OFFERED
MISS = 10_000
LOCKED = Path(__file__).resolve().parents[1] / "benchmarks" / "locked-result.json"


# ------------------------------------------------------------------- scoring
def interval(values: list[float], groups: list[str], resamples: int = 2000) -> tuple[float, float]:
    """95% interval for the mean. Resamples whole substances, because several names for one are not independent."""
    by_group = defaultdict(list)
    for v, g in zip(values, groups, strict=True):
        by_group[g].append(v)
    sets, rng, means = list(by_group.values()), random.Random(7), []
    for _ in range(resamples):
        drawn = [v for s in rng.choices(sets, k=len(sets)) for v in s]
        means.append(sum(drawn) / len(drawn))
    means.sort()
    return means[int(0.025 * resamples)], means[int(0.975 * resamples)]


def line(label: str, ranks: list[int], groups: list[str]) -> dict:
    out = {"n": len(ranks)}
    for k in (1, 5, 10, 20):
        hits = [float(r < k) for r in ranks]
        out[f"top{k}"] = {"hits": int(sum(hits)), "interval": interval(hits, groups)}
    lo, hi = out["top1"]["interval"]
    cells = "  ".join(f"{out[f'top{k}']['hits'] / len(ranks):>5.0%}" for k in (1, 5, 10, 20))
    print(f"  {label:34} {cells}    top 1: {out['top1']['hits']}/{len(ranks)} ({lo:.0%} to {hi:.0%})")
    return out


def rank_of(codes: list[str], answers: tuple[str, ...]) -> int:
    return next((i for i, c in enumerate(codes) if c in answers), MISS)


def fuse(*lists: list[tuple[int, float]], k: int = 60) -> list[tuple[int, float]]:
    """Reciprocal rank fusion: a code high on either list does well, and the two scores need no common scale."""
    total: dict[int, float] = defaultdict(float)
    for found in lists:
        for place, (i, _) in enumerate(found):
            total[i] += 1 / (k + place + 1)
    return sorted(total.items(), key=lambda pair: -pair[1])[:200]


# --------------------------------------------------------------- model answers
def key(prompt: str) -> str:
    return hashlib.sha256(prompt.encode()).hexdigest()[:24]


def test_of(e) -> list[str]:
    """Everything that identifies the measurement except its method. Serum and plasma count as one specimen."""
    system = "Ser/Plas" if e.specimen in ("Ser", "Plas") else e.specimen
    return [e.component, e.property, e.timing, system, e.scale]


def judge(questions: list[dict], answers: list[chooser.Answer]) -> dict:
    """What the app would show: a choice that fails a check is withdrawn, as in coding.service."""
    right = wrong = unsure = withdrawn = same_test = 0
    results = []
    for q, a in zip(questions, answers, strict=True):
        code = None if a.index is None else q["candidates"][a.index]
        if code and (units.fits(q["unit"], code["property"], code["units"]) is False or specimen.fits(q["specimen"], code["system"]) is False):
            withdrawn, code = withdrawn + 1, None
        same_test += bool(code) and code["code"] not in q["answers"] and code["test"] in q["answer_tests"]
        state = "unsure" if code is None else "right" if code["code"] in q["answers"] else "wrong"
        right, wrong, unsure = right + (state == "right"), wrong + (state == "wrong"), unsure + (state == "unsure")
        results.append({"id": q["id"], "name": q["name"], "unit": q["unit"], "specimen": q["specimen"], "state": state,
                        "chose": code and code["code"], "chose_name": code and code["name"], "answers": q["answers"],
                        "same_test": bool(code) and code["test"] in q["answer_tests"], "offered": any(c["code"] in q["answers"] for c in q["candidates"]), "reason": a.reason})
    given = right + wrong
    print(f"  answered {given}/{len(questions)}   right {right}   wrong {wrong} "
          f"({wrong / given if given else 0:.1%} of answers; {same_test} are the same test with another method)   not sure {unsure} (withdrawn by a check: {withdrawn})")
    return {"right": right, "wrong": wrong, "unsure": unsure, "wrong_but_same_test": same_test, "withdrawn": withdrawn, "results": results}


def as_questions(items: list[dict]) -> list[chooser.Question]:
    return [chooser.Question(q["name"], q["unit"], q["specimen"], "", q["candidates"]) for q in items]


def replay(path: Path, min_right: float, max_wrong: float) -> int:
    saved = json.loads(path.read_text())

    def ask(prompt, *, system, schema):
        if key(system + prompt) not in saved["replies"]:
            raise KeyError("no saved reply for this prompt: the prompt or candidates changed, so record again")
        return saved["replies"][key(system + prompt)]

    print(f"recorded {saved['recorded']} with {saved['model']}, prompt {saved['prompt_version']}")
    out = judge(saved["questions"], chooser.choose(as_questions(saved["questions"]), ask))
    n, given = len(saved["questions"]), out["right"] + out["wrong"]
    failed = [f"right below {min_right:.0%}"] * (out["right"] / n < min_right)
    failed += [f"wrong answers above {max_wrong:.0%}"] * (out["wrong"] / max(given, 1) > max_wrong)
    for f in failed:
        print(f"FAIL: {f}")
    return 1 if failed else 0


# ------------------------------------------------------------------------ run
def database(work: Path):
    """A throwaway Postgres in WORK, so the benchmark uses the app's real search."""
    import pgserver
    from sqlalchemy import create_engine

    from app import db

    server = pgserver.get_server(work / "pg", cleanup_mode="stop")
    db.engine = create_engine(server.get_uri().replace("postgresql://", "postgresql+psycopg://"))
    db.SessionLocal.configure(bind=db.engine)
    db.init_db()
    return db.SessionLocal()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--loinc", type=Path)
    ap.add_argument("--mimic", type=Path)
    ap.add_argument("--work", type=Path)
    ap.add_argument("--split", choices=[s for s, _ in coding_data.SPLITS], default="dev")
    ap.add_argument("--open-locked", action="store_true")
    ap.add_argument("--prepare", action="store_true", help="also write the inputs for coding_models.py")
    ap.add_argument("--design", default="keyword+checks", help="'app' is what the app uses with CODE_SEARCH_MODEL set. Whose candidates go to the reranker and to the model")
    ap.add_argument("--ask", action="store_true", help="billed: let the model choose")
    ap.add_argument("--model", default="claude-sonnet-5-6")
    ap.add_argument("--max-cost", type=float)
    ap.add_argument("--record", type=Path, help="save the NZ/UK questions and replies")
    ap.add_argument("--replay", type=Path)
    ap.add_argument("--min-right", type=float, default=0.0)
    ap.add_argument("--max-wrong", type=float, default=1.0)
    ap.add_argument("--out", type=Path)
    a = ap.parse_args(argv)
    if a.replay:
        return replay(a.replay, a.min_right, a.max_wrong)
    if not (a.loinc and a.mimic and a.work):
        ap.error("--loinc, --mimic and --work are needed")
    if a.split == "locked" and not a.open_locked:
        ap.error("the locked split is opened once, after every choice is made: add --open-locked to confirm")
    if a.split == "locked" and LOCKED.exists():
        ap.error(f"the locked split was already opened: the result is in {LOCKED.name}. Make a new test set instead")
    if a.split == "locked" and (not a.ask or a.prepare or a.record or a.out):
        ap.error("the locked split is only for the final --ask run, without --prepare, --record or --out")
    if a.ask and a.max_cost is None:
        ap.error("--ask is billed, so it needs --max-cost")

    if a.split == "locked":  # written first, so a run that stops halfway still counts
        LOCKED.write_text(json.dumps({"opened": time.strftime("%Y-%m-%d"), "finished": False}) + "\n")
    a.work.mkdir(parents=True, exist_ok=True)
    session = database(a.work)
    from sqlalchemy import select

    from app.models import CodeEntry

    release = codeset.active_set(session)
    if release is None:
        _, rows = codeset.read_loinc(a.loinc / "LoincTable" / "Loinc.csv")
        release = codeset.import_set(session, "loinc", json.loads(coding_data.NZ_UK.read_text())["loinc_version"], rows,
                                     codeset.LOINC_NOTICE)
    entries = {e.id: e for e in session.scalars(select(CodeEntry).where(CodeEntry.code_set_id == release.id).order_by(CodeEntry.id))}
    order = list(entries)
    by_code = {e.code: e for e in entries.values()}
    sets = {"MIMIC": coding_data.mimic(a.mimic, a.loinc), "NZ/UK (labels not yet checked)": coding_data.nz_uk(a.loinc)}
    sets = {name: [i for i in items if i.split == a.split] for name, items in sets.items()}

    if a.prepare:
        (a.work / "codes.json").write_text(json.dumps([{"code": e.code, "name": e.name} for e in entries.values()]))
        (a.work / "queries.json").write_text(json.dumps([asdict(i) for items in sets.values() for i in items]))

    def saved(name: str) -> dict[str, list[tuple[int, float]]]:
        path = a.work / f"{name}.json"
        found = json.loads(path.read_text()) if path.exists() else {}
        return {q: [(order[i], s) for i, s in hits] for q, hits in found.items()}

    vectors_ready = bool(search.vector_search(session, release.id, "sodium", None, 1))
    vectors = {name: saved(name) for name in ("qwen", "sapbert")}
    reranked = json.loads((a.work / "reranked.json").read_text()) if (a.work / "reranked.json").exists() else {}
    report: dict = {"split": a.split, "loinc": release.version, "sets": {}}
    questions: list[dict] = []
    to_rerank = []
    for name, items in sets.items():
        groups = [i.group for i in items]
        designs: dict[str, dict[str, list[int]]] = defaultdict(dict)
        started = time.perf_counter()
        for i in items:
            words = search.keyword_search(session, release.id, i.name, i.specimen, 200)

            def checked(found):
                return [e.id for e, _ in search.rerank([(entries[x], s) for x, s in found], i.unit, i.specimen)]

            designs["keyword"][i.id] = [x for x, _ in words]
            designs["keyword+checks"][i.id] = checked(words)
            if vectors_ready:  # exactly what the app offers the model
                designs["app"][i.id] = [e.id for e in search.candidates(session, release.id, i.name, i.unit, i.specimen, 200)]
            for model, hits in vectors.items():
                if i.id in hits:
                    both = fuse(words, hits[i.id])
                    designs[model][i.id] = [x for x, _ in hits[i.id]]
                    designs[f"{model}+checks"][i.id] = checked(search.spread(hits[i.id]))
                    designs[f"keyword+{model}"][i.id] = [x for x, _ in both]
                    designs[f"keyword+{model}+checks"][i.id] = search.alternate(checked(words), checked(search.spread(hits[i.id])))
            chosen = designs[a.design].get(i.id, [])
            to_rerank.append({"id": i.id, "query": asdict(i), "names": [entries[x].name for x in chosen[:30]]})
            # Scores made for another design have other names, so they are left out.
            if i.id in reranked and [n for n, _ in reranked[i.id]] == to_rerank[-1]["names"]:
                scores = [s for _, s in reranked[i.id]]
                pairs = sorted(zip(chosen[:30], scores, strict=True), key=lambda p: -p[1])
                designs[f"{a.design}+reranker"][i.id] = [x for x, _ in pairs]
                # The reranker's score with the same unit, specimen and popularity checks on top.
                designs[f"{a.design}+reranker+checks"][i.id] = checked(pairs)
        print(f"\n{name}, {a.split}: {len(items)} names, {len(set(groups))} substances "
              f"({1000 * (time.perf_counter() - started) / max(len(items), 1):.0f} ms each)")
        print(f"  {'':34} top 1  top 5 top 10 top 20")
        report["sets"][name] = {d: line(d, [rank_of([entries[x].code for x in found.get(i.id, [])], i.answers) for i in items], groups)
                                for d, found in designs.items()}
        for i in items:
            questions.append({**asdict(i), "set": name, "answers": list(i.answers),
                              **{f"first_{d}": next((entries[x].code for x in designs[d][i.id][:1]), None)
                                 for d in ("keyword", "keyword+checks")},
                              "answer_tests": [test_of(by_code[c]) for c in i.answers if c in by_code], "candidates": [
                {"code": entries[x].code, "name": entries[x].name, "units": entries[x].units, "property": entries[x].property,
                 "system": entries[x].specimen, "test": test_of(entries[x])} for x in designs[a.design].get(i.id, [])[:OFFERED]]})
    if a.prepare:
        (a.work / "to_rerank.json").write_text(json.dumps(to_rerank))

    if a.ask:
        from app.pipeline.providers.router import ModelRouter, ProviderChoice
        from scripts.row_benchmark import Meter

        meter, calls, replies = Meter(a.max_cost), [], {}
        router = ModelRouter([ProviderChoice("anthropic", a.model)], on_attempt=calls.append)
        most = most_per_call(a.model)

        def ask(prompt, *, system, schema):
            meter.start(most)
            before = len(calls)
            try:
                reply = router.extract(prompt, system=system, schema=schema)
            finally:
                meter.finish(most, sum(most if c.cost_usd is None and c.outcome == "success" else c.cost_usd or 0 for c in calls[before:]))
            replies[key(system + prompt)] = reply
            return reply

        for name in sets:
            asked = [q for q in questions if q["set"] == name]
            print(f"\n{name}, {a.split}: {a.model} chooses from {OFFERED} candidates ({a.design})")
            first = len(calls)
            out = judge(asked, chooser.choose(as_questions(asked), ask))
            spent = sum(c.cost_usd or 0 for c in calls[first:])
            out |= {"cost_usd": round(spent, 4), "seconds_per_call": round(sum(c.latency_ms for c in calls[first:]) / 1000 / max(len(calls) - first, 1), 1),
                    "right_interval": interval([float(r["state"] == "right") for r in out["results"]], [q["group"] for q in asked])}
            print(f"  right overall: {out['right'] / len(asked):.0%} ({out['right_interval'][0]:.0%} to {out['right_interval'][1]:.0%})   "
                  f"cost ${spent:.3f}, ${spent / len(asked):.4f} a test   {out['seconds_per_call']}s a call   answered by {router.model_label()}")
            for base in ("keyword", "keyword+checks"):
                first_right = [q[f"first_{base}"] in q["answers"] for q in asked]
                gain = [float(r["state"] == "right") - float(b) for r, b in zip(out["results"], first_right, strict=True)]
                lo, hi = interval(gain, [q["group"] for q in asked])
                out[f"gain_over_{base}"] = {"names": int(sum(gain)), "interval": [lo, hi]}
                print(f"  against the first result of {base}: {sum(gain) / len(asked):+.0%} right ({lo:+.0%} to {hi:+.0%})")
            report["sets"][name]["model"] = out
        if a.record:
            kept = [q for q in questions if not q["set"].startswith("MIMIC")]
            texts = {key(chooser.SYSTEM + chooser.prompt_for(as_questions(kept[s:s + chooser.BATCH])))
                     for s in range(0, len(kept), chooser.BATCH)}
            a.record.write_text(json.dumps({
                "recorded": time.strftime("%Y-%m-%d"), "model": router.model_label(), "split": a.split,
                "prompt_version": chooser.CODING_PROMPT_VERSION, "notice": codeset.LOINC_NOTICE, "questions": kept,
                "replies": {k: v for k, v in replies.items() if k in texts}}, indent=1, ensure_ascii=False))
    report |= {"date": time.strftime("%Y-%m-%d"), "design": a.design, "model": a.model if a.ask else None,
               "prompt_version": chooser.CODING_PROMPT_VERSION, "offered": OFFERED, "notice": codeset.LOINC_NOTICE}
    if a.out:
        a.out.write_text(json.dumps(report, indent=1))
    if a.split == "locked":
        for result in report["sets"].values():
            result.get("model", {}).pop("results", None)  # single answers would let later tuning use them
        LOCKED.write_text(json.dumps(report, indent=1, ensure_ascii=False) + "\n")
    session.close()
    return 0


def most_per_call(model: str) -> float:
    """The most one call could cost: a long prompt and every allowed output token."""
    from app.pipeline.providers.completion import cost_usd

    price = cost_usd(model, 12_000, 16_000)
    if price is None:
        raise SystemExit(f"the price of {model} is unknown")
    return price


if __name__ == "__main__":
    sys.exit(main())
