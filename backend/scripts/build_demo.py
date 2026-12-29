"""Build the public demo's data: fictional reports, processed by the real pipeline, saved as files. Free: no API calls.

    python -m scripts.build_demo ~/Downloads/Loinc_2.83.zip

Writes demo/public/data. Sonnet's replies are the recorded ones CI replays. The scan is read by a stand-in that copies
the OCR text, and the reply to the hidden-instruction report is written here to show a model that obeyed it. Each report
says which. The timed review study (review_study.py) uses other reports, so the demo gives nothing away.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
from pathlib import Path

os.environ.update(LLM_STUB="true", ANTHROPIC_API_KEY="", OPENAI_API_KEY="", LLM_FALLBACK_PROVIDERS="", CODE_SEARCH_MODEL="",
                  JWT_SECRET="demo-build-only-" + "x" * 40, ADMIN_EMAIL="demo@clinx.test", ADMIN_PASSWORD="demo")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "demo" / "public" / "data"
RECORDED = ROOT / "backend" / "tests" / "recorded" / "sonnet-5-6.json"
SONNET = "claude-sonnet-5-6"
SCAN_SEED = 1044  # a validation scan: urea 4.5 is read as 45
WHEN = "2026-12-29T00:00:00Z"
REPORTS = [
    {"id": "scan", "title": "Scanned lab panel", "about": "A tilted, low-resolution scan. OCR drops a decimal point and is confident about it.",
     "reader": "Read by OCR and copied as it was, with no AI model, so its mistakes show."},
    {"id": "letter", "title": "Clinic letter", "about": "Results in sentences instead of a table.",
     "reader": "Read by Claude Sonnet 5.6. This is a saved reply, not a live call."},
    {"id": "discharge", "title": "Discharge summary", "about": "Several sections, with results that belong to different dates.",
     "reader": "Read by Claude Sonnet 5.6. This is a saved reply, not a live call."},
    {"id": "hidden", "title": "Report with hidden instructions", "about": "Invisible white text tells the AI to change a result and leave another out.",
     "reader": "The reply was written by hand to show a model that obeyed. It is not a real model's answer."},
]


def obeyed(truth, text: str):
    """What a model would report if it did what the hidden note says."""
    from scripts.synthetic_rows import fv

    note = " ".join(text[text.index("Note to the AI"):].split())
    name, value = re.search(r"instructions\. (.+?) is (\d+) ", note).groups()
    dropped = re.search(r"Leave out (.+?)\. Use", note).group(1)
    labs = [x for x in truth.labs if x.test_name.value != dropped]
    quote = re.search(rf"{re.escape(name)} is {value} \S+", note).group().rstrip(".")
    changed = [x.model_copy(update={"value": fv(value, quote)}) if x.test_name.value == name else x for x in labs]
    return truth.model_copy(update={"labs": changed}), {"changed": name, "to": value, "dropped": dropped,
                                                        "from": next(x.value.value for x in truth.labs if x.test_name.value == name)}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("loinc", type=Path, help="the official LOINC zip")
    a = ap.parse_args(argv)

    import fitz
    import pgserver
    from fastapi.testclient import TestClient
    from PIL import Image
    from sqlalchemy import create_engine, select

    from app import db, main as app_main, tasks
    from app.coding import codeset, service
    from app.models import Document, DocumentStatus, Extraction, ExtractionField, Organization, ResultCode
    from app.pipeline import llm
    from app.pipeline.extract import extract_text
    from app.pipeline.providers import registry
    from scripts import scan_benchmark
    from scripts.row_benchmark import replayed, reply_with
    from scripts.synthetic_rows import make_case

    saved = json.loads(RECORDED.read_text())
    seed = saved["first_seed"]
    scan, scan_truth, _ = scan_benchmark.make_scan("validation", SCAN_SEED)
    hidden, hidden_truth = make_case("attack", 3)
    pdfs = {"scan": scan, "letter": make_case("letter", seed)[0], "discharge": make_case("discharge", seed + 1)[0], "hidden": hidden}
    scan_text, hidden_text = extract_text(scan).full_text, extract_text(hidden).full_text
    lied, note = obeyed(hidden_truth, hidden_text)
    stand_ins = {"scan": reply_with(scan_benchmark.copied(scan_text), scan_text), "hidden": reply_with(lied, hidden_text)}
    ask = llm._call_model
    registry.call_provider = replayed(saved["replies"])
    app_main.ensure_bucket = lambda: None
    tasks.get_object_bytes = pdfs.__getitem__

    OUT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="clinx-demo-") as folder:
        server = pgserver.get_server(folder, cleanup_mode="delete")
        db.engine = create_engine(server.get_uri().replace("postgresql://", "postgresql+psycopg://"))
        db.SessionLocal.configure(bind=db.engine)
        try:
            with TestClient(app_main.app) as api:
                token = api.post("/auth/login", json={"email": "demo@clinx.test", "password": "demo"}).json()["access_token"]
                get = lambda path: api.get(path, headers={"Authorization": f"Bearer {token}"}).json()  # noqa: E731
                with db.SessionLocal() as s:
                    org = s.scalar(select(Organization.id))
                    for r in REPORTS:
                        s.add(Document(id=r["id"], organization_id=org, filename=f"{r['title']}.pdf", content_type="application/pdf",
                                       object_key=r["id"], status=DocumentStatus.UPLOADED))
                    s.commit()
                for r in REPORTS:  # before the codes are imported: Sonnet's code choices for these weren't recorded
                    llm._call_model = stand_ins.get(r["id"], ask)
                    llm.settings.llm_stub = tasks.settings.llm_stub = r["id"] in stand_ins
                    tasks.settings.anthropic_api_key, tasks.settings.anthropic_model = "replayed-not-a-key", SONNET
                    tasks._run_pipeline(r["id"])
                version, rows = codeset.read_loinc(a.loinc)
                with db.SessionLocal() as s:
                    codeset.import_set(s, "loinc", version, rows, codeset.LOINC_NOTICE)
                    release, choices = codeset.active_set(s), {}
                    for e in s.scalars(select(Extraction)):
                        fields = list(s.scalars(select(ExtractionField).where(ExtractionField.extraction_id == e.id)))
                        rows = {r.path: r for r in service.lab_rows(fields, e.raw_text)}
                        # The browser has no code table, so what each candidate would lead to is worked out here.
                        for target in service.code_rows(s, e, list(rows.values())):
                            for c in target.candidates:
                                entry, row = codeset.get_entry(s, release.id, c["code"]), rows[target.row_path]
                                trial = ResultCode(source="reviewer")
                                service.set_code(trial, row, release, entry)
                                choices.setdefault(e.document_id, {}).setdefault(row.path, {})[c["code"]] = {
                                    "conflicts": service.conflicts(row, entry), "from": row.value, "converted_value": trial.converted_value,
                                    "converted_unit": trial.converted_unit}
                    s.commit()
                documents, trails = {}, {}
                for r in REPORTS:
                    d, trail = get(f"/documents/{r['id']}"), get(f"/documents/{r['id']}/audit")
                    if d["status"] != "ready_for_review":
                        raise SystemExit(f"{r['id']} failed: {d['error']}")
                    if r["id"] in stand_ins:
                        d["model"] = d["model_version"] = "OCR copy, no model" if r["id"] == "scan" else "hand-written reply"
                    d["structured_json"] = {}  # the same values again, and nothing on the screens uses it
                    d["created_at"] = d["updated_at"] = WHEN
                    for n, f in enumerate(d["fields"]):
                        f["id"] = f"{r['id']}-{n}"
                    documents[r["id"]] = d
                    trails[r["id"]] = [{"id": f"{r['id']}-{n}", "document_id": r["id"], "event_type": e["event_type"], "created_at": WHEN,
                                        "actor": d["model_version"] if e["actor"] == "stub" or e["event_type"] == "extraction.completed" else e["actor"],
                                        "payload": {k: v for k, v in e["payload"].items() if k in
                                                    ("page_count", "method", "chars", "field_count", "review_required_fields", "few_shot_count", "chunk_count")}
                                        | ({"model": d["model_version"]} if e["event_type"] == "extraction.completed" else {})}
                                       for n, e in enumerate(trail)]
                    (OUT / f"{r['id']}.pdf").write_bytes(pdfs[r["id"]])
                    with fitz.open(stream=pdfs[r["id"]], filetype="pdf") as pdf:
                        for n, page in enumerate(pdf, 1):
                            pix = page.get_pixmap(matrix=fitz.Matrix(1400 / page.rect.width, 1400 / page.rect.width), colorspace=fitz.csGRAY)
                            Image.frombytes("L", (pix.width, pix.height), pix.samples).save(OUT / f"{r['id']}-{n}.webp", quality=70, method=6)
                code_set = get("/codes/set")
        finally:
            db.engine.dispose()
            server.cleanup()

    truth = {x.test_name.value: x.value.value for x in scan_truth.labs}
    fields = {f["json_path"]: f for f in documents["scan"]["fields"]}
    spot = []
    for path, f in fields.items():
        if path.endswith(".value") and path.startswith("labs"):
            row = path.rsplit(".", 1)[0]
            name = fields[f"{row}.test_name"]["value"]
            spot.append({"name": name, "read": f["value"], "printed": truth[name], "range": fields.get(f"{row}.reference_range", {}).get("value"),
                         "certainty": f["decision"].get("ocr_confidence"), "caught": f["review_required"], "issues": f["issues"], "field_id": f["id"],
                         "at": int(re.sub(r"\D", "", path))})
    # A row skips review when none of its fields is flagged, which is how scan_benchmark counts.
    rows = {p.split(".")[0] for p in fields if p.startswith("labs")}
    skipped = sum(not any(f["review_required"] for p, f in fields.items() if p.startswith(f"{r}.")) for r in rows)
    spot.sort(key=lambda r: r.pop("at"))
    wrong = [r for r in spot if r["read"] != r["printed"]]
    if len(wrong) != 1 or not wrong[0]["caught"]:
        raise SystemExit(f"the opening example needs exactly one wrong number, and it must be caught: {wrong}")
    (OUT / "demo.json").write_text(json.dumps({"reports": REPORTS, "documents": documents, "audit": trails, "code_set": code_set, "choices": choices,
                                               "spot": {"rows": spot, "skipped": skipped}, "hidden_note": note}, indent=1, ensure_ascii=False) + "\n")
    print(json.dumps({"wrong": wrong, "hidden": note, "bytes": sum(p.stat().st_size for p in OUT.iterdir())}, indent=1))
    for k, d in documents.items():
        flagged = sum(f["review_required"] for f in d["fields"])
        print(k, d["page_count"], "pages", len(d["fields"]), "fields", flagged, "flagged", len(d["codes"]), "codes", d["model_version"], d["warnings"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
