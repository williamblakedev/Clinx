"""The public upload service: what it refuses, what it spends, what it logs, and that it reads as the app does."""

from __future__ import annotations

import asyncio
import functools
import hashlib
import io
import logging
import re
import threading
import time
import zlib
from pathlib import Path

import fitz
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.live import guard, main, reader
from app.pipeline import llm
from app.pipeline.providers import registry
from app.pipeline.providers.completion import Completion
from app.pipeline.providers.router import AllProvidersFailed
from scripts.synthetic_rows import make_case


REPLY = '{"demographics": {"sex": {"value": "F", "confidence": 0.9, "source_text": "Sex: F"}}, "vitals": [], "labs": []}'


@pytest.fixture
def live(monkeypatch):
    monkeypatch.setattr(main, "budget", guard.Budget(1.0, 10.0))
    monkeypatch.setattr(main, "visitors", guard.Visitors())
    monkeypatch.setattr(main, "puzzle", guard.Puzzle(bits=4))
    return TestClient(main.app)


@pytest.fixture
def quick(monkeypatch):
    """Opens each different file once. For tests about limits, not about reading."""
    monkeypatch.setattr(main, "read_apart", functools.lru_cache(reader.read_apart))


def solve(new: dict) -> str:
    n = 0
    while int.from_bytes(hashlib.sha256(f"{new['puzzle']}.{n}".encode()).digest()) >> (256 - new["bits"]):
        n += 1
    return f"{new['puzzle']}.{n}"


def send(live, data: bytes, **headers):
    return live.post("/read", content=data, headers={"X-Fictional": "yes", "X-Answer": solve(main.puzzle.new()), **headers})


@functools.lru_cache  # the same bytes every time, so `quick` can reuse the reading
def pdf(pages: int = 1, text: str = "Sodium 140 mmol/L (135-145) collected 12/04/2026. Sex: F", size=(595, 842), **save) -> bytes:
    with fitz.open() as doc:
        for _ in range(pages):
            doc.new_page(width=size[0], height=size[1]).insert_textbox(fitz.Rect(30, 30, size[0] - 30, size[1] - 30), text, fontsize=6)
        return doc.tobytes(**save)


def paid(monkeypatch, cost_tokens=(2000, 1000), fail: Exception | None = None):
    """The real path with a pretend model."""
    calls = []

    def call(provider, model, prompt, **_):
        calls.append(prompt)
        if fail:
            raise fail
        return Completion(REPLY, model, [(model, *cost_tokens)])

    monkeypatch.setattr(registry, "call_provider", call)
    monkeypatch.setattr(main.settings, "llm_stub", False)
    monkeypatch.setattr(main.settings, "anthropic_api_key", "not-a-key")
    assert llm.settings is main.settings
    return calls


@pytest.mark.parametrize("variant", ["panel", "letter", "discharge", "attack", "scanned"])
def test_reads_a_report_exactly_as_the_app_does(api, live, variant):
    data = make_case(variant, 4100)[0]
    login = api.post("/auth/login", json={"email": "admin@clinx.test", "password": "pw"}).json()
    auth = {"Authorization": f"Bearer {login['access_token']}"}
    made = api.post("/documents", files={"file": ("r.pdf", data, "application/pdf")}, headers=auth).json()
    from app import tasks

    tasks._run_pipeline(made["id"])
    theirs = api.get(f"/documents/{made['id']}", headers=auth).json()
    answer = send(live, data)
    assert answer.status_code == 200, answer.text
    ours = answer.json()["document"]

    def plain(doc):
        return {f["json_path"]: {k: v for k, v in f.items() if k != "id"} for f in doc["fields"]}

    assert plain(ours) == plain(theirs) and ours["fields"]
    for same in ("warnings", "document_type", "extraction_method", "page_count", "prompt_version"):
        assert ours[same] == theirs[same]
    assert len(answer.json()["pictures"]) == ours["page_count"]


def test_reads_a_photo_of_a_page(live):
    with fitz.open(stream=make_case("panel", 4101)[0], filetype="pdf") as doc:
        shot = Image.open(io.BytesIO(doc[0].get_pixmap(dpi=200).tobytes("png"))).convert("RGB")
    out = io.BytesIO()
    shot.save(out, "JPEG")
    answer = send(live, out.getvalue())
    assert answer.status_code == 200 and answer.json()["document"]["extraction_method"] == "ocr"


def test_says_when_a_file_holds_no_results(live):
    answer = send(live, pdf(text="Minutes of the garden club. The roses were discussed, then the compost, and the meeting closed."))
    assert answer.status_code == 422 and "No patient details" in answer.json()["why"]


def big_picture() -> bytes:
    out = io.BytesIO()
    Image.new("1", (9000, 9000)).save(out, "PNG")
    return out.getvalue()


def picture_in_the_page_itself() -> bytes:
    with fitz.open() as doc:
        page, xref = doc.new_page(), doc.get_new_xref()
        doc.update_object(xref, "<<>>")
        dots = zlib.compress(bytes(7000 * 6000))
        doc.update_stream(xref, b"q 500 0 0 500 0 0 cm BI /W 7000 /H 6000 /BPC 8 /CS /G /F /Fl ID " + dots + b" EI Q", compress=False)
        page.set_contents(xref)
        return doc.tobytes()


def picture_that_lies(kind: str) -> bytes:
    out = io.BytesIO()
    Image.new("L", (7000, 6000)).save(out, kind)
    with fitz.open() as doc:
        xref = doc.new_page().insert_image(fitz.Rect(0, 0, 500, 500), stream=out.getvalue())
        doc.xref_set_key(xref, "Width", "10")
        doc.xref_set_key(xref, "Height", "10")
        return doc.tobytes()


def pdf_with_big_picture() -> bytes:
    with fitz.open() as doc:
        doc.new_page().insert_image(fitz.Rect(0, 0, 500, 500), stream=big_picture())
        return doc.tobytes(deflate=True)


@pytest.mark.parametrize("make, status, why", [
    (lambda: pdf(4), 422, "has 4 pages"),
    (lambda: pdf(encryption=fitz.PDF_ENCRYPT_AES_256, user_pw="x", owner_pw="y"), 422, "password"),
    (lambda: pdf()[:300], 422, "damaged"),
    (lambda: b"%PDF-1.7 not really", 422, "damaged"),
    (lambda: b"MZ" + b"0" * 100, 422, "Only PDF"),
    (lambda: b"", 422, "Only PDF"),
    (lambda: b"%PDF-" + b"0" * reader.MAX_BYTES, 413, "over 5 MB"),
    (lambda: pdf(size=(3000, 3000)), 422, "larger than A3"),
    (lambda: pdf(text=""), 422, "No text"),
    (lambda: pdf(3, "Sodium 140 mmol/L " * 400), 422, "too much text"),
    (big_picture, 422, "too large"),
    (lambda: pdf(3, "\n".join(f"Sodium {n} mmol/L" for n in range(120, 140))), 422, "too many results"),
    (pdf_with_big_picture, 422, "too large"),
    (picture_in_the_page_itself, 422, "too large"),
    (lambda: picture_that_lies("JPEG2000"), 422, "too large"),
    (lambda: picture_that_lies("JPEG"), 422, "too large"),
])
def test_refuses_before_any_model_call(live, monkeypatch, make, status, why):
    calls = paid(monkeypatch)
    answer = send(live, make())
    assert (answer.status_code, calls) == (status, [])
    assert why in answer.json()["why"]
    assert main.budget.spent.total() == 0


@pytest.mark.parametrize("row", [
    "Sodium 140 mmol/L 135-145", "Sodium 140 mmol/L 135 - 145", "Sodium 140 mmol/L (135 \u2013 145)", "Sodium 140mmol/L 135 to 145",
    "White cells 6.1 x10^9/L 4.0 - 11.0", "Free T4 14.2 pmol/L 10.0-24.0 12/04/2026",
])
def test_counts_results_and_not_their_ranges(row):
    assert reader.numbers("\n".join([row] * 40)) == 40


def test_page_markers_are_not_counted_as_results():
    pages = [f"--- Page {n} ---\n" + "Sodium 140 mmol/L 135-145\n" * 16 for n in (1, 2, 3)]
    assert reader.numbers("\n".join(pages)) == 48


def test_a_slow_file_is_stopped(monkeypatch):
    started = time.perf_counter()
    with pytest.raises(reader.Refused, match="too long"):
        reader.read_apart(make_case("scanned", 4102)[0], seconds=0.2)
    assert time.perf_counter() - started < 3


def test_the_reader_process_cannot_see_the_key(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "secret")
    seen = {}
    real = reader.subprocess.Popen

    def spy(*args, **options):
        seen.update(options["env"])
        return real(*args, **options)

    monkeypatch.setattr(reader.subprocess, "Popen", spy)
    reader.read_apart(pdf())
    assert seen and not any("KEY" in name or value == "secret" for name, value in seen.items())


def test_needs_the_tick_and_a_fresh_puzzle(live, quick):
    assert send(live, pdf(), **{"X-Fictional": "no"}).status_code == 400
    assert send(live, pdf(), **{"X-Answer": "1.2.3.4"}).status_code == 403
    once = solve(main.puzzle.new())
    assert send(live, pdf(), **{"X-Answer": once}).status_code == 200
    assert send(live, pdf(), **{"X-Answer": once}).status_code == 403


def test_puzzles_expire_and_cannot_be_forged():
    now = [1000.0]
    p = guard.Puzzle(bits=4, lasts=60, clock=lambda: now[0])
    late = solve(p.new())
    now[0] += 61
    assert not p.solved(late)
    assert not guard.Puzzle(bits=4, clock=lambda: now[0]).solved(solve(p.new()))


def test_each_visitor_has_a_daily_limit_that_a_header_cannot_reset(live, quick, monkeypatch):
    calls = paid(monkeypatch)
    monkeypatch.setattr(main.live, "proxies", 1)
    codes = [send(live, pdf(), **{"X-Forwarded-For": f"9.9.9.{n}, 5.5.5.5"}).status_code for n in range(5)]
    assert codes == [200, 200, 200, 429, 429] and len(calls) == 3
    assert send(live, pdf(), **{"X-Forwarded-For": "5.5.5.5, 6.6.6.6"}).status_code == 200
    two_lines = [("X-Fictional", "yes"), ("X-Answer", solve(main.puzzle.new())), ("X-Forwarded-For", "9.9.9.9"), ("X-Forwarded-For", "5.5.5.5")]
    assert live.post("/read", content=pdf(), headers=two_lines).status_code == 429


@pytest.mark.parametrize("full", ["slots", "uploads"])
def test_being_told_it_is_busy_costs_no_try(live, quick, monkeypatch, full):
    taken = threading.BoundedSemaphore(1)
    taken.acquire()
    monkeypatch.setattr(main.live, "tries_a_day", 2)
    monkeypatch.setattr(main, full, taken)
    assert [send(live, pdf()).status_code for _ in range(4)] == [503] * 4
    taken.release()
    assert send(live, pdf()).status_code == 200


def test_an_upload_that_never_ends_is_dropped(monkeypatch):
    monkeypatch.setattr(main.live, "upload_seconds", 0.05)

    class Slow:
        async def stream(self):
            yield b"%PDF-"
            await asyncio.sleep(5)

    with pytest.raises(main.No, match="") as no:
        asyncio.run(main.body(Slow()))
    assert no.value.status == 408 and main.uploads._value == main.live.uploads_at_once


def test_the_spending_limit_stops_new_calls(live, quick, monkeypatch):
    calls = paid(monkeypatch)
    worst = guard.most(main.settings.anthropic_model, "")
    monkeypatch.setattr(main, "budget", guard.Budget(worst + 0.05, 10))
    monkeypatch.setattr(main.live, "reads_a_day", 100)
    monkeypatch.setattr(main.live, "tries_a_day", 100)
    codes = [send(live, pdf()).status_code for _ in range(12)]
    assert codes[0] == 200 and codes[-1] == 503 and codes == sorted(codes)
    assert main.budget.spent.total() / 2 <= worst + 0.05
    made = len(calls)
    assert send(live, pdf()).status_code == 503 and len(calls) == made
    assert live.get("/status").json()["open"] is False


def test_the_budget_survives_a_restart(tmp_path):
    file = str(tmp_path / "spent.json")
    guard.Budget(1, 10, file=file).set_aside(0.8)
    after = guard.Budget(1, 10, file=file)
    with pytest.raises(guard.LimitReached):
        after.set_aside(0.3)
    after.set_aside(0.1)(0.05)
    assert guard.Budget(1, 10, file=file).spent == after.spent


def test_what_is_set_aside_covers_rare_characters_and_only_known_models():
    assert guard.most("claude-sonnet-5-6", "\U00020000" * 12_000) >= guard.cost_usd("claude-sonnet-5-6", 48_000, guard.MAX_OUTPUT)
    for model in ("claude-opus-5-5", "no-such-model"):
        with pytest.raises(ValueError):
            guard.most(model, "")


def test_no_call_starts_after_the_report_ran_out_of_time(monkeypatch):
    calls = paid(monkeypatch)
    with pytest.raises(guard.LimitReached):
        guard.MeteredRouter("claude-sonnet-5-6", guard.Budget(1, 10), 6, lambda _: None, seconds=-1).extract("x")
    assert calls == []


@pytest.mark.parametrize("reply, asked, why", [("", 1, "stopped before it finished"), ("not json", 3, "couldn't read all")])
def test_an_incomplete_reading_is_never_shown(live, quick, monkeypatch, reply, asked, why):
    paid(monkeypatch)
    calls = []

    def call(provider, model, prompt, **_):
        calls.append(prompt)
        wanted = REPLY if reply and len(calls) == asked else reply
        return Completion(wanted, model, [(model, 1000, 1000)])

    monkeypatch.setattr(registry, "call_provider", call)
    monkeypatch.setattr(main.live, "calls_a_report", 9)
    answer = send(live, pdf())
    assert answer.status_code == 422 and why in answer.json()["why"]
    assert len(calls) == 1 or reply


def test_the_month_has_its_own_limit():
    now = [time.mktime((2026, 12, 1, 12, 0, 0, 0, 0, 0))]
    b = guard.Budget(1, 2.5, clock=lambda: now[0])
    for _ in range(2):
        b.set_aside(1.0)(1.0)
        with pytest.raises(guard.LimitReached):
            b.set_aside(0.5)
        now[0] += 86400
    with pytest.raises(guard.LimitReached, match="month"):
        b.set_aside(0.6)
    now[0] += 31 * 86400
    b.set_aside(0.6)


def test_an_unanswered_call_stays_charged_and_a_refused_one_does_not(monkeypatch):
    class Refusal(Exception):
        status_code = 529

    for fail, charged in ((TimeoutError(), True), (Refusal(), False)):
        paid(monkeypatch, fail=fail)
        budget = guard.Budget(1, 10)
        with pytest.raises(AllProvidersFailed):
            guard.MeteredRouter("claude-sonnet-5-6", budget, 6, lambda _: None).extract("x")
        assert (budget.spent.total() > 0) is charged


@pytest.mark.parametrize("status, said, closes", [
    (400, "Your credit balance is too low to access the Anthropic API.", True), (401, "invalid x-api-key", True),
    (400, "You have reached your specified API usage limits.", True), (400, "prompt is too long", False), (529, "Overloaded", False),
])
def test_closes_when_the_account_says_no(live, quick, monkeypatch, status, said, closes):
    class Refusal(Exception):
        status_code = status

    calls = paid(monkeypatch, fail=Refusal(said))
    answer = send(live, pdf())
    assert answer.status_code == (503 if closes else 502) and said not in answer.text
    assert live.get("/status").json()["open"] is not closes
    assert send(live, pdf()).status_code == (503 if closes else 502) and len(calls) == (1 if closes else 2)
    assert main.budget.spent.total() == 0


def test_a_report_cannot_make_endless_calls(live, quick, monkeypatch):
    calls = paid(monkeypatch)
    monkeypatch.setattr(registry, "call_provider", lambda p, m, text, **_: calls.append(text) or Completion("not json", m, [(m, 1, 1)]))
    monkeypatch.setattr(main.live, "calls_a_report", 3)
    assert send(live, pdf()).status_code == 503
    assert len(calls) == 3


def test_nothing_from_a_report_reaches_the_logs(live, quick, monkeypatch, caplog, capfd):
    caplog.set_level(logging.DEBUG)
    secret = "Zebedee Quux 4711"
    text = f"Patient {secret}. Sex: F. Sodium 140 mmol/L (135-145) collected 12/04/2026"
    assert send(live, pdf(text=text)).status_code == 200
    paid(monkeypatch, fail=ValueError(f"bad reply about {secret}"))
    failed = send(live, pdf(text=text), **{"X-Forwarded-For": "203.0.113.77"})
    assert failed.status_code == 502 and secret not in failed.text
    seen = caplog.text + "".join(capfd.readouterr())
    assert "read in" in seen and "failed AllProvidersFailed" in seen
    assert not any(word in seen for word in ("Zebedee", "4711", "203.0.113.77"))


def test_other_sites_cannot_use_it(live):
    ask = {"Origin": "https://evil.example", "Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "x-answer"}
    assert "access-control-allow-origin" not in live.options("/read", headers=ask).headers
    ask["Origin"] = "https://williamblake.dev"
    assert live.options("/read", headers=ask).headers["access-control-allow-origin"] == "https://williamblake.dev"


def test_its_packages_are_the_versions_the_app_is_tested_with():
    def pins(name):
        lines = (Path(__file__).parents[1] / name).read_text().splitlines()
        return dict(re.split(r"(?:\[\w+\])?==", line.split("#")[0].strip()) for line in lines if "==" in line)

    ours, theirs = pins("requirements-live.txt"), pins("requirements.txt")
    assert ours and ours.items() <= theirs.items()
