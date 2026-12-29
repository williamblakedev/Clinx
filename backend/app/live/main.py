"""The public "try your own report" service: one report in, what the review screen needs out. Nothing is kept.

    uvicorn app.live.main:app        # needs ANTHROPIC_API_KEY from a workspace with its own monthly limit, or LLM_STUB=true

It has no database, sign-in or lab codes, and is deployed apart from the app. Nothing here may log a filename, an address or
anything from a report. Errors are logged by type only, because their messages can quote the text.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from datetime import datetime, timezone

from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic_settings import BaseSettings, SettingsConfigDict

from ..config import get_settings
from ..pipeline import llm
from ..pipeline.classify import classify_document
from ..pipeline.evidence import ISSUE_TEXT
from ..pipeline.extract import ExtractionResult, PageText, Token
from ..pipeline.flatten import flatten
from ..pipeline.results import run_totals, source_boxes
from ..pipeline.review import scan_check
from ..schemas import DocumentDetail, ExtractionRun, FieldOut
from .guard import Budget, LimitReached, MeteredRouter, Puzzle, Unfinished, Visitors, hide_from_other_processes, most
from .reader import MAX_BYTES, MAX_PAGES, Refused, read_apart


class LiveSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="LIVE_", extra="ignore")

    origins: str = "https://williamblake.dev"
    daily_usd: float = 1.0
    monthly_usd: float = 10.0
    reads_a_day: int = 3  # for each visitor
    tries_a_day: int = 12  # refused files included, because opening them takes work too
    calls_a_report: int = 6
    at_once: int = 1
    uploads_at_once: int = 4
    upload_seconds: float = 30
    budget_file: str = ""  # on storage that outlives the process, so a restart doesn't reset the budget. Holds dollars only
    proxies: int = 1  # how many of the last X-Forwarded-For entries our own proxies added. 0 = no proxy


settings = get_settings()
live = LiveSettings()
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
log = logging.getLogger("clinx.live")
budget, visitors, puzzle = Budget(live.daily_usd, live.monthly_usd, file=live.budget_file), Visitors(), Puzzle()
uploads = threading.BoundedSemaphore(live.uploads_at_once)
slots = threading.BoundedSemaphore(live.at_once)
if not settings.llm_stub:
    hide_from_other_processes()
    most(settings.anthropic_model, "")  # refuse to start with a model whose spending can't be limited

app = FastAPI(title="Clinx: try your own report", docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(CORSMiddleware, allow_origins=[o.strip() for o in live.origins.split(",")], allow_methods=["GET", "POST"],
                   allow_headers=["Content-Type", "X-Answer", "X-Fictional"])


class No(Exception):
    def __init__(self, status: int, why: str):
        self.status, self.why = status, why


class Busy(No):
    def __init__(self):
        super().__init__(503, "Another report is being read. Try again in half a minute.")


def closed() -> str | None:
    if not settings.llm_stub and not settings.anthropic_api_key.strip():
        return "Live reading is switched off."
    if budget.paused():
        return "Live reading is closed for now."
    if period := budget.reached(0 if settings.llm_stub else most(settings.anthropic_model, "")):
        return f"This {'month' if period == 'month' else 'day'}'s spending limit is reached."
    return None


def address(request: Request) -> str:
    """The visitor's address as our own proxy saw it. Entries before that can be made up by the visitor."""
    chain = [a.strip() for a in ",".join(request.headers.getlist("x-forwarded-for")).split(",") if a.strip()]
    if live.proxies and len(chain) >= live.proxies:
        return chain[-live.proxies]
    return request.client.host if request.client else ""


async def body(request: Request) -> bytes:
    if not uploads.acquire(blocking=False):
        raise Busy
    data = bytearray()
    try:
        async with asyncio.timeout(live.upload_seconds):
            async for part in request.stream():
                data += part
                if len(data) > MAX_BYTES:
                    raise No(413, "This file is over 5 MB. Try a smaller scan, or fewer pages.")
    except TimeoutError:
        raise No(408, "The upload took too long. Try a smaller file.") from None
    finally:
        uploads.release()
    return bytes(data)


def read_report(data: bytes, may_ask) -> dict:
    """The same steps as tasks._run_pipeline, without anything that saves."""
    file = read_apart(data)
    result = ExtractionResult(page_count=len(file["pages"]), pages=[
        PageText(**{**p, "tokens": [Token(**{**t, "box": tuple(t["box"])}) for t in p["tokens"]]}) for p in file["pages"]])
    text = result.full_text
    may_ask()
    attempts: list[dict] = []

    def note(info) -> None:
        attempts.append({"outcome": info.outcome, "latency_ms": info.latency_ms, "answered_model": info.answered_model,
                         "input_tokens": info.input_tokens, "output_tokens": info.output_tokens, "cost_usd": info.cost_usd})

    router = None if settings.llm_stub else MeteredRouter(settings.anthropic_model, budget, live.calls_a_report, note)
    kind, warnings = classify_document(text), []
    record, model, prompt, chunks = llm.extract_clinical_record(
        text, document_type=kind, router=router, warnings=warnings, scanned_pages=result.scanned_pages,
        scan_check=scan_check(result) if settings.ocr_second_read else None)
    fields = [FieldOut(id=f"live-{n}", json_path=f.json_path, label=f.label, value=f.value, corrected_value=f.value, is_corrected=False,
                       confidence=f.confidence, source_page=f.source_page, source_text=f.source_text, char_start=f.char_start,
                       char_end=f.char_end, review_required=f.review_required, correction_required=f.correction_required,
                       issues=[ISSUE_TEXT.get(code, code) for code in f.issues or []], boxes=source_boxes(result, f), decision=f.decision or {})
              for n, f in enumerate(flatten(record))]
    if any("could not be read" in w for w in warnings):  # llm.py leaves a failed section empty, which a visitor could take for a full report
        raise Refused("The AI model couldn't read all of this report, so nothing is shown rather than part of it.")
    if not fields:
        raise Refused("No patient details, vital signs or lab results were found in this file.")
    now = datetime.now(timezone.utc)
    document = DocumentDetail(
        id="live", filename="Your report", status="ready_for_review", page_count=result.page_count, created_at=now, updated_at=now,
        model=model, model_version=model, prompt_version=prompt, document_type=kind, extraction_method=result.method, warnings=warnings,
        run=ExtractionRun(answered_by=list(dict.fromkeys(a["answered_model"] for a in attempts if a["answered_model"])),
                          llm_calls=len(attempts), **run_totals(attempts)),
        fields=sorted(fields, key=lambda f: f.confidence))
    return {"document": document.model_dump(mode="json"), "pictures": file["pictures"], "characters": len(text), "chunks": chunks}


@app.get("/status")
def status() -> dict:
    why = closed()
    return {"open": why is None, "why": why, "pages": MAX_PAGES, "bytes": MAX_BYTES, **({} if why else puzzle.new())}


@app.post("/read")
async def read(request: Request) -> JSONResponse:
    started, outcome = time.perf_counter(), "read"
    try:
        if why := closed():
            raise No(503, why)
        if request.headers.get("x-fictional") != "yes":
            raise No(400, "Confirm that the report is fictional or anonymised.")
        if not puzzle.solved(request.headers.get("x-answer", "")):
            raise No(403, "The check that you're not a bot ran out. Try again.")
        who = address(request)
        if not visitors.allow(who, "try", live.tries_a_day):
            raise No(429, "You've reached today's limit for trying files.")

        def may_ask() -> None:
            if not visitors.allow(who, "read", live.reads_a_day):
                raise No(429, f"You've had {live.reads_a_day} reports read today, which is the limit.")

        try:
            data = await body(request)
            if not slots.acquire(blocking=False):
                raise Busy
        except Busy:
            visitors.give_back(who, "try")
            raise

        def work() -> dict:
            try:  # released here and not in the request, which can end first if the visitor leaves
                return read_report(data, may_ask)
            finally:
                slots.release()

        return JSONResponse(await run_in_threadpool(work), headers={"Cache-Control": "no-store"})
    except No as no:
        outcome, status_code, why = f"no {no.status}", no.status, no.why
    except Refused as refused:
        outcome, status_code, why = "refused", 422, str(refused)
    except Unfinished:
        outcome, status_code, why = "unfinished", 422, "The AI model stopped before it finished, so nothing is shown. Try a report with fewer results."
    except LimitReached:
        outcome, status_code, why = "limit", 503, closed() or "Clinx stopped here to stay within its spending limit."
    except Exception as exc:  # noqa: BLE001 - never the message, which can quote the report
        outcome, status_code, why = f"failed {type(exc).__name__}", 502, "The AI model couldn't read this report. Nothing was kept."
    finally:
        log.info("%s in %.1f s", outcome, time.perf_counter() - started)
    return JSONResponse({"why": why}, status_code=status_code, headers={"Cache-Control": "no-store"})
