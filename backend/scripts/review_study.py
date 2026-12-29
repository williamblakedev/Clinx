"""Time reviews with and without Clinx, on fictional reports. Runs the whole app locally: no Docker, no API key.

    python -m scripts.review_study --participant 1        # then follow http://localhost:8000/study
    (in frontend/)  npm run dev                           # the review screens, on http://localhost:3000

Each layout appears twice with different patients: one report is reviewed in Clinx, its twin is typed from the PDF.
Which way comes first swaps with each participant and which twin goes where with every second one, so four
participants balance both. The clock runs from
opening a report to finishing it, and the finished rows are compared with the truth, because fast and wrong isn't
better. Results are added to benchmarks/review-time.json with the participant number only.

    # billed, once: save the model's replies, so a session costs nothing and every participant sees the same ones
    python -m scripts.review_study --record --max-cost 1
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

FOLDER = Path(__file__).resolve().parents[1] / "benchmarks"
REPLIES, RESULTS = FOLDER / "review-study-replies.json", FOLDER / "review-time.json"
LAYOUTS = ("panel", "discharge", "scanned", "cumulative")
SEEDS = (900, 901)
MODEL = "claude-sonnet-5-6"
LOGIN = ("reviewer@clinx.test", "review")


def plan(participant: int) -> list[dict]:
    """Eight reports: each layout once in Clinx and once by hand, alternating."""
    out = []
    for n, layout in enumerate(LAYOUTS):
        first = "clinx" if (n + participant) % 2 else "by hand"
        other = "by hand" if first == "clinx" else "clinx"
        swap = (n // 2 + participant // 2) % 2
        out += [{"layout": layout, "seed": SEEDS[swap], "how": first}, {"layout": layout, "seed": SEEDS[1 - swap], "how": other}]
    return out


def record(max_cost: float) -> int:
    from app.config import get_settings
    from app.pipeline import llm
    from app.pipeline.classify import classify_document
    from app.pipeline.extract import extract_text
    from app.pipeline.providers import registry
    from app.pipeline.providers.router import ModelRouter, ProviderChoice
    from scripts.row_benchmark import Meter, metered
    from scripts.synthetic_rows import make_case

    get_settings().llm_stub = False
    meter, saved = Meter(max_cost), {}
    call = registry.call_provider
    for layout in LAYOUTS:
        for seed in SEEDS:
            replies: list[dict] = []

            def keep(provider, model, prompt, replies=replies):
                done = call(provider, model, prompt)
                replies.append({"text": done.text, "model": done.model, "billed": [list(b) for b in done.billed]})
                return done

            registry.call_provider = metered(keep, meter, {})
            pages = extract_text(make_case(layout, seed)[0])
            kind = classify_document(pages.full_text)
            llm.extract_clinical_record(pages.full_text, str(getattr(kind, "value", kind)), router=ModelRouter([ProviderChoice("anthropic", MODEL)]))
            saved[f"{layout}-{seed}"] = replies
            REPLIES.write_text(json.dumps({"model": MODEL, "recorded": time.strftime("%Y-%m-%d"), "replies": saved}, indent=1) + "\n")
    print(f"saved {len(saved)} reports, ${meter.spent:.3f} in {meter.calls} calls")
    return 0


PAGE = """<!doctype html><meta charset=utf-8><title>Clinx timed review</title>
<style>body{font:15px system-ui;margin:0;color:#0f172a}main{max-width:760px;margin:40px auto;padding:0 20px}
button{font:inherit;padding:8px 16px;border-radius:8px;border:0;background:#1d4ed8;color:#fff;cursor:pointer}
.split{display:grid;grid-template-columns:1fr 1fr;height:100vh}.split iframe{width:100%;height:100%;border:0}
.side{overflow:auto;padding:16px}td input,.d input{width:100%;box-sizing:border-box;font:inherit;padding:4px}table{width:100%;border-collapse:collapse}
.d{display:grid;grid-template-columns:1fr 1fr;gap:8px;margin:12px 0}</style><div id=app></div><script>
const app=document.getElementById('app'),esc=s=>String(s).replace(/[&<>"]/g,c=>`&#${c.charCodeAt(0)};`);
const get=(u,b)=>fetch(u,b?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(b)}:{}).then(r=>{if(!r.ok)throw Error(r.status);return r.json()});
const COLS=['test_name','value','unit','date'];
async function next(){const s=await get('/study/state');if(s.done){app.innerHTML=`<main><h1>Finished</h1><p>Thank you. You can close this page.</p><pre>${esc(s.summary)}</pre></main>`;return}
 const clinx=s.how=='clinx';
 app.innerHTML=`<main><h1>Report ${s.number} of ${s.total}: ${clinx?'review it in Clinx':'type it from the PDF'}</h1>
 <p>${clinx?`Clinx opens in a new tab (sign in as <b>${esc(s.login[0])}</b>, password <b>${esc(s.login[1])}</b>, before you start the first one). Check what it asks you to check, correct mistakes, then press <b>Save &amp; Validate</b> and come back here.`:
 'The PDF is on the left and an empty table on the right. Enter the patient details and every current lab result: test, value, unit and collection date. Press Done when finished.'}</p>
 <p>Leave out results the report says are cancelled, replaced or someone else's. The clock starts when you press the button. Take breaks only between reports.</p>
 <button id=go>Start the clock</button></main>`;
 document.getElementById('go').onclick=async()=>{const tab=clinx?window.open('about:blank'):null;const r=await get('/study/start',{});if(clinx){tab.location=r.url;wait()}else hand(r)}}
function wait(){app.innerHTML='<main><h1>Clock running</h1><p>Finish in the Clinx tab with Save &amp; Validate. This page moves on by itself.</p></main>';
 const t=setInterval(async()=>{const s=await get('/study/check',{});if(s.finished){clearInterval(t);next()}},1000)}
function hand(r){const row=()=>'<tr>'+COLS.map(c=>`<td><input data-c=${c} aria-label=${c}>`).join('')+'</tr>';
 app.innerHTML=`<div class=split><iframe src="/study/pdf"></iframe><div class=side><div class=d>${['subject_id','age','sex','date_of_birth'].map(n=>`<label>${n.replace(/_/g,' ')}<input data-d=${n}></label>`).join('')}</div>
 <table><thead><tr><th>Test<th>Value<th>Unit<th>Date (dd/mm/yyyy)</thead><tbody id=rows>${row().repeat(8)}</tbody></table><p>A new line appears when you reach the last one.</p><button id=done>Done</button></div></div>`;
 const body=document.getElementById('rows');body.addEventListener('focusin',e=>{if(e.target.closest('tr')===body.lastElementChild)body.insertAdjacentHTML('beforeend',row())});
 document.getElementById('done').onclick=async()=>{const labs=[...body.rows].map(t=>Object.fromEntries([...t.querySelectorAll('input')].map(i=>[i.dataset.c,i.value.trim()]))).filter(x=>x.test_name||x.value);
 await get('/study/hand',{labs,demographics:Object.fromEntries([...document.querySelectorAll('[data-d]')].map(i=>[i.dataset.d,i.value.trim()]))});next()}}
next()</script>"""


def summary(results: list[dict]) -> str:
    lines = []
    for how in ("clinx", "by hand"):
        mine = [r for r in results if r["how"] == how]
        if mine:
            lines.append(f"{how:8} {len(mine)} reports   median {statistics.median(r['seconds'] for r in mine):.0f}s   "
                         f"rows right {sum(r['rows_right'] for r in mine)}/{sum(r['rows'] for r in mine)}   "
                         f"rows added in error {sum(r['rows_invented'] for r in mine)}")
    return "\n".join(lines)


def serve(participant: int, port: int, web: str) -> int:
    os.environ.update(LLM_STUB="false", ANTHROPIC_API_KEY="replayed-not-a-key", OPENAI_API_KEY="", LLM_FALLBACK_PROVIDERS="",
                      JWT_SECRET="study-only-" + "x" * 40, ADMIN_EMAIL=LOGIN[0], ADMIN_PASSWORD=LOGIN[1])
    import pgserver
    import uvicorn
    from fastapi import Body
    from fastapi.responses import HTMLResponse, Response
    from sqlalchemy import create_engine, select

    from app import db, main, tasks
    from app.models import Document, DocumentStatus, Extraction, ExtractionField, Organization
    from app.pipeline.providers import registry
    from app.pipeline.providers.completion import Completion
    from app.pipeline.unflatten import fields_to_clinical_record
    from app.routers import documents
    from app.schemas import ClinicalRecord
    from scripts.scoring import score
    from scripts.synthetic_rows import make_case, optional_rows

    if not REPLIES.exists():
        print("no saved replies: run with --record first")
        return 1
    replies = json.loads(REPLIES.read_text())["replies"]
    todo, results, blobs, left = plan(participant), [], {}, []
    state = {"at": 0, "started": None}

    def answer(provider, model, prompt):
        done = left.pop(0)
        return Completion(done["text"], done["model"], [tuple(b) for b in done["billed"]])

    registry.call_provider = answer
    main.ensure_bucket = lambda: None
    documents.put_object = lambda key, data, content_type=None: blobs.update({key: data})
    documents.get_object_bytes = tasks.get_object_bytes = blobs.__getitem__
    refuse = lambda doc_id: print("this local app only has the study's reports, so nothing new is processed")  # noqa: E731
    documents.process_document.delay = documents.reprocess_document.delay = refuse

    with tempfile.TemporaryDirectory(prefix="clinx-study-") as folder:
        server = pgserver.get_server(folder, cleanup_mode="delete")
        db.engine = create_engine(server.get_uri().replace("postgresql://", "postgresql+psycopg://"), pool_pre_ping=True)
        db.SessionLocal.configure(bind=db.engine)

        def prepare() -> None:
            with db.SessionLocal() as s:
                org = s.scalar(select(Organization.id))
                for n, item in enumerate(todo, 1):
                    item["pdf"], item["truth"] = make_case(item["layout"], item["seed"])
                    if item["how"] == "clinx":
                        item["id"] = f"study-{participant}-{n}"
                        blobs[item["id"]] = item["pdf"]
                        s.add(Document(id=item["id"], organization_id=org, filename=f"Report {n}.pdf", content_type="application/pdf",
                                       object_key=item["id"], status=DocumentStatus.UPLOADED))
                s.commit()
            for item in todo:
                if "id" in item:
                    left[:] = replies[f"{item['layout']}-{item['seed']}"]
                    tasks._run_pipeline(item["id"])

        def finish(record: ClinicalRecord, seconds: float) -> None:
            item = todo[state["at"]]
            # Vital signs aren't asked for by hand, so they aren't scored either way.
            truth, record = (x.model_copy(update={"vitals": []}) for x in (item["truth"], record))
            s = score(truth, record, optional_rows(item["layout"], item["seed"]))
            results.append({"participant": participant, "layout": item["layout"], "seed": item["seed"], "how": item["how"], "order": state["at"] + 1,
                            "seconds": round(seconds, 1), "rows": s.rows, "rows_right": s.rows_exact, "rows_invented": s.rows_invented,
                            "details_right": s.details_right, "date": time.strftime("%Y-%m-%d")})
            earlier = json.loads(RESULTS.read_text()) if RESULTS.exists() else []
            RESULTS.write_text(json.dumps([*earlier, results[-1]], indent=1) + "\n")
            state.update(at=state["at"] + 1, started=None)

        app = main.app

        @app.get("/study")
        def study():
            return HTMLResponse(PAGE)

        @app.get("/study/state")
        def where():
            if state["at"] == len(todo):
                return {"done": True, "summary": summary(results)}
            return {"done": False, "number": state["at"] + 1, "total": len(todo), "how": todo[state["at"]]["how"], "login": LOGIN}

        @app.post("/study/start")
        def start():
            state["started"] = time.time()
            return {"url": f"{web}/documents/{todo[state['at']].get('id', '')}"}

        @app.post("/study/check")
        def check():
            item = todo[state["at"]]
            with db.SessionLocal() as s:
                doc = s.get(Document, item["id"])
                if doc.status != DocumentStatus.VALIDATED or not state["started"]:
                    return {"finished": False}
                latest = s.scalar(select(Extraction).where(Extraction.document_id == doc.id))
                rows = list(s.scalars(select(ExtractionField).where(ExtractionField.extraction_id == latest.id)))
                finish(fields_to_clinical_record(rows), doc.updated_at.timestamp() - state["started"])
            return {"finished": True}

        @app.get("/study/pdf")
        def pdf():
            return Response(todo[state["at"]]["pdf"], media_type="application/pdf")

        @app.post("/study/hand")
        def by_hand(body: dict = Body()):
            def typed(row: dict) -> dict:
                return {k: {"value": v or None, "confidence": 1.0} for k, v in row.items()}

            record = ClinicalRecord.model_validate({"demographics": typed(body["demographics"]), "labs": [typed(x) for x in body["labs"]]})
            finish(record, time.time() - state["started"])
            return {}

        def when_ready() -> None:
            while not web_server.started:
                time.sleep(0.1)
            prepare()
            print(f"\nready: http://localhost:{port}/study   (review screens must be running at {web})", flush=True)

        web_server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
        threading.Thread(target=when_ready, daemon=True).start()
        try:
            web_server.run()
        finally:
            db.engine.dispose()
            server.cleanup()
    return 0


def main_(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--participant", type=int, default=1)
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--web", default="http://localhost:3000")
    ap.add_argument("--record", action="store_true", help="billed: save the model's replies")
    ap.add_argument("--max-cost", type=float)
    a = ap.parse_args(argv)
    if a.record:
        if a.max_cost is None:
            ap.error("--record is billed, so it needs --max-cost")
        return record(a.max_cost)
    return serve(a.participant, a.port, a.web)


if __name__ == "__main__":
    sys.exit(main_())
