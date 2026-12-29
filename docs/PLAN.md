# Clinx plan

**Closed 30 December 2026: built, not fully tested with people.** Started 26 December 2026. Phases 1 to 6 are built and public,
except for the NZPOCS codes. The checks that need people haven't been done: see [What's still open](#whats-still-open). Phase 7 is ideas, not
commitments.

## In one sentence

Clinx turns lab reports from any source into coded, structured data, and **shows the evidence for every value or
asks a person**.

Example: three labs send PDFs that say `Hb 132 g/L`, `Haemoglobin 13.2` and `HGB 13.2 g/dL`. Clinx extracts each
result, links it to its place on the page, converts the units, gives each the right standard code, and sends
anything doubtful to a reviewer.

## The goal

A public demo that shows, with measured results, how to build AI that says when it might be wrong. It's a showcase, not a
product: no real patient data goes into it.

### The number that matters most

**Silent error rate:** of all values Clinx says need no review, how many are wrong? Accuracy alone hides this. A
tool that is 95% accurate and flags the other 5% is useful; one that is 98% accurate and hides the 2% is dangerous.

Always report it with **coverage**, the share of values that skipped review. Flagging everything would otherwise
score perfectly.

## Where Clinx started (26 December 2026)

**Strong:** review screens, two-person approval, tamper-evident audit log, roles, separate organisations, FHIR
export, job queue, provider fallback, CI. All 61 backend tests passed on 26 December.

**Problems found in review:**

| # | Problem | Evidence |
|---|---|---|
| 1 | Wrong values can look trustworthy | A haemoglobin of 19.9 quoting "Haemoglobin 13.2 g/dL" passed at 0.95 with no flag. So did a value with no quote |
| 2 | Source positions from the model aren't checked | Wrong offsets were kept and pointed at the page header |
| 3 | Long documents lose patient details | Only the first chunk is searched for demographics; a date of birth on page 2 was lost |
| 4 | Reviewers can't add a missed row | Rows are only created by the pipeline, so missed results aren't counted |
| 5 | The hard benchmark is saturated | Three Claude models each scored 269/270 |
| 6 | OCR certainty is thrown away | `5.1` was read as `54`; only plain text is kept from Tesseract |
| 7 | Saved-document evaluation compares rows by position | One extra row can make every later row look wrong |
| 8 | Few-shot examples are the newest, not the most similar | Approved documents are also left out, and long examples are cut mid-JSON |
| 9 | The model that answered may not be the one recorded | Server-side fallback is on, but the response's model isn't saved |
| 10 | No token or cost record per document | Totals exist only in process memory |
| 11 | No tests for instructions hidden in documents | No injection cases in the test suite |

## What we're building

```mermaid
flowchart TD
    A[PDF or scan] --> B[Read text, positions and OCR certainty]
    B --> C[Extract results with quotes]
    C --> D{Evidence check in code}
    D -->|fails| H[Reviewer]
    D -->|passes| E[Find candidate codes: keyword + embedding search]
    E --> F[Rerank, then check units and specimen]
    F --> G{Choose a code or abstain}
    G -->|unsure| H
    G -->|confident| I[Coded result]
    H --> I
    H -->|approved mappings| M[(Mapping memory per organisation)]
    M --> E
    I --> J[FHIR, CSV and API]
```

### Design rules

- **Code checks what code can check.** The value must appear in its quote, and the quote must appear on the page. A
  model's own confidence is never enough.
- **The model picks from real codes.** It chooses from retrieved candidates or says "not sure"; it can't invent one.
- **Original values are never overwritten.** Conversions and codes sit beside what the document said.
- **Mappings are versioned.** Record the code-set version, evidence, models used and approver.
- **Memory stays inside one organisation.** A person approves a mapping before it is reused.
- **Document text is data, never instructions.**
- **Simple first.** Each AI component must beat a simpler baseline on held-out data or it is left out.

### AI skills this shows

| Skill | Where | Proof |
|---|---|---|
| Structured extraction | Results with quotes and positions | Field precision and recall by document type |
| RAG and search | Finding lab codes | Recall@10 for keyword, embedding and combined search |
| Hugging Face models | Embeddings, reranking, OCR | Accuracy, speed and cost against the baseline |
| Evaluation | Locked test set, error analysis | Results with uncertainty, including failures |
| Uncertainty | Deciding when to ask a person | Silent error rate against coverage |
| Agents | Hard coding cases only | Compared with a single model call |
| MCP | Clinx tools for AI assistants | Can propose a mapping, cannot approve one |
| AI safety | Hidden instructions, data separation | Attack tests in CI |
| LLMOps | Traces, cost, versions, release checks | Dashboard and a change blocked by CI |
| Fine-tuning | Small reranker or embedding model | Ships only if it beats the original |
| Human-centred AI | Review screen | Review time and corrections per document |

### Technology

| Need | Start with | Notes |
|---|---|---|
| App | Existing FastAPI, Celery, Postgres, Next.js | No rewrite |
| Search | Postgres full-text search + pgvector | One database; no separate vector service |
| Embeddings | [Qwen3-Embedding-0.6B](https://huggingface.co/Qwen/Qwen3-Embedding-0.6B) | Apache-2.0; compare at least one medical model |
| Reranking | [Qwen3-Reranker-0.6B](https://huggingface.co/Qwen/Qwen3-Reranker-0.6B) | Apache-2.0 |
| Scans | Tesseract against [GLM-OCR](https://huggingface.co/zai-org/GLM-OCR) and [DeepSeek-OCR](https://huggingface.co/deepseek-ai/DeepSeek-OCR) | Both list MIT; may need a rented GPU |
| Extraction and choice | Claude, selected by benchmark | Use [structured outputs](https://platform.claude.com/docs/en/build-with-claude/structured-outputs) instead of parsing free text |
| Agent | A plain bounded loop | LangGraph only if the loop becomes hard to manage |
| Traces | Langfuse or OpenTelemetry | Must not store patient text by default |

## How we'll measure it

### Data

| Set | Use | Limits |
|---|---|---|
| Rebuilt synthetic lab reports | Extraction, evidence, scans | Easy to make unrealistic; vary layouts and hold whole layouts back |
| [MIMIC-III demo](https://physionet.org/content/mimiciii-demo/1.4/) lab list | Coding: 585 items with LOINC codes | One US hospital, older codes, open database licence (ODbL) with conditions |
| Hand-labelled NZ and UK names | Coding for NZ and UK reports | Needs a second, qualified person to check it |
| Attack documents | Hidden instructions, contradictory values | Written by us |

Split before tuning: development, validation, and a locked test set opened only for release results. Models may have
seen public lab lists in training, so report the hand-labelled names separately.

### Starting point

On 80 random MIMIC lab items (seed 7), the free
[NLM LOINC lookup](https://clinicaltables.nlm.nih.gov/apidoc/loinc/v3/doc.html) put the listed code first for
**9 (11%)**, in the top 5 for **29 (36%)** and in the top 10 for **37 (46%)**. It is an autocomplete service, so
this shows room to improve, not a fair competitor. Phase 2 needs a proper keyword-search baseline. The one-off script
is not in the repo; Phase 2 rebuilds it here.

### Rules

- Compare every step separately: keyword, embedding, combined, + reranker, + model, + agent.
- Report exact-code accuracy, abstentions, silent error rate, coverage, latency and cost.
- Show counts and 95% intervals. Zero errors in 300 independent values still allows a true rate of about 1%.
- Resample by document, since values in one report aren't independent.
- Set targets from validation results, write them down, then open the test set once.
- Record model responses so CI can replay them without a key or cost.

## Phases

### Phase 1: Make values trustworthy

- [x] Fix problems 1 to 4, 7 and 9, starting each with a failing test
- [x] Check value, unit and date against the quote and page, allowing for legitimate reformatting
- [x] Build the harder benchmark and score every extracted row, not nine chosen fields
- [x] Add contradictory, invented and hidden-instruction cases to CI
- [x] Record tokens, cost, latency and the model that answered for each document

**Done when** every planted contradiction or missing quote is flagged, no long-document details are lost in the test
set, and the new benchmark leaves clear room between models.

**Result (28 December 2026):** three models read the same ten synthetic reports, five clinic letters and five discharge
summaries, at low effort. A report is fully right when every row is there, none is invented, and every name, value,
unit and date is correct.

| Model | Cost per report | Reports fully right | Rows exactly right | Wrong among values that skip review |
|---|---|---|---|---|
| Haiku 5.5 | $0.003 | 2 of 10 | 147 of 160 | 6 of 421 |
| Sonnet 5.6 | $0.05 | 10 of 10 | 160 of 160 | 0 of 426 |
| Opus 5.6 | $0.11 | 10 of 10 | 160 of 160 | 0 of 426 |

- The benchmark separates Haiku from the other two. It does not separate Sonnet from Opus: both got everything right.
  So "clear room between models" is only partly met, and harder reports are still needed to rank the top two.
- Haiku's failures come mostly from two traps: results a note says were swapped, and a result that was later withdrawn.
- These two layouts were chosen because Haiku struggled with them in a trial, so they are not a typical mix. The ten
  reports themselves were new. No real model has read
  the other layouts since the checks were finished; those are tested with prepared answers.
- An earlier, easier set of 18 reports did not separate the models. It did show that the PDF reader dropped empty table
  cells. Tables are now rebuilt with them, and a result with no date is flagged.

**What this doesn't show:** everything here is synthetic. The checks flag the kinds of error the benchmark plants, and
each review so far has found a new layout or sentence that slipped through, so expect real reports to find more. A
second, different result that the model never reports also goes unnoticed, and an age is not compared with the date of
birth. In dense notes and letters about four in ten values go to review. Rotated pages are read one cell per line, so
most of their dates go to review too; adding that layout lowered the CI coverage limit from 88% to 87%. Everything
read from a scan goes to review, because OCR can drop a decimal point or a "not" and nothing in the text would show
it; Phase 3 can relax that using OCR certainty.

**Closed on 28 December 2026** with the third goal partly met: the benchmark shows the cheap model isn't good enough on
these reports, but ranking Sonnet against Opus is left until there are harder reports and a budget for them.

### Phase 2: Standard lab codes

- [x] Import a versioned LOINC release; keep it out of Git
- [ ] Import NZ's NZPOCS set after checking its terms. Not started: Health NZ's site refuses automated reads, so a person
      has to check them first
- [x] Build keyword, embedding and combined search, then add reranking
- [x] Add unit and specimen checks, model choice and "not sure"
- [x] Add codes and unit conversions to review screens, database and FHIR export
- [x] Save approved mappings for reuse within the organisation

**Done when** the full comparison is published in the repo, the chosen design beats keyword search on the locked set,
and every coded value shows its evidence and version.

**Target, written before the locked set was opened (28 December 2026):** the design chosen on validation gets more
names exactly right than the first keyword result on both sets, with the whole 95% interval of the difference above
zero.

**Result (28 December 2026, LOINC 2.83, Sonnet 5.6 at low effort): the target was met on both sets.** The design is
keyword and SapBERT search, unit, specimen and popularity checks, then Sonnet choosing from 20 candidates or saying
"not sure". Ranges are 95% intervals that resample whole substances.

| Locked set, opened once | MIMIC, 169 names | NZ/UK, 43 names |
|---|---|---|
| Keyword search, first result right | 29 (17%) | 1 (2%) |
| With the checks, first result right | 94 (56%) | 30 (70%) |
| **Chosen design, exactly right** | **116 (69%, 61 to 75%)** | **41 (95%, 89 to 100%)** |
| Gain over keyword search | +51 points (42 to 61) | +93 points (87 to 100) |
| Not sure | 19 | 0 |
| Wrong, of those answered (silent errors) | 34 of 150 (23%), of which 10 are the same test with another method | 2 of 43 (5%) |
| Answered (coverage) | 150 of 169 (89%) | 43 of 43 (100%) |

Every step, compared on the validation set (133 MIMIC and 56 NZ/UK names), as names right with 95% intervals:

| Search step | MIMIC first | MIMIC top 20 | NZ/UK first | NZ/UK top 20 | Kept |
|---|---|---|---|---|---|
| Keyword | 21 (8 to 24%) | 103 (69 to 85%) | 5 (0 to 17%) | 24 (28 to 57%) |  |
| Keyword + checks | 75 (46 to 66%) | 119 (84 to 95%) | 33 (42 to 76%) | 47 (77 to 92%) |  |
| Qwen3 | 24 (10 to 26%) | 81 (48 to 73%) | 4 (0 to 14%) | 33 (44 to 73%) |  |
| Qwen3 + checks | 45 (22 to 45%) | 105 (71 to 87%) | 22 (22 to 54%) | 47 (73 to 93%) |  |
| Keyword + Qwen3 | 25 (10 to 28%) | 109 (73 to 90%) | 9 (3 to 30%) | 36 (52 to 77%) |  |
| Keyword + Qwen3 + checks | 75 (46 to 66%) | 123 (87 to 97%) | 33 (42 to 76%) | 51 (84 to 98%) | No |
| SapBERT | 40 (19 to 43%) | 106 (70 to 88%) | 11 (6 to 35%) | 47 (73 to 94%) |  |
| SapBERT + checks | 71 (42 to 65%) | 120 (85 to 95%) | 34 (44 to 77%) | 52 (85 to 100%) |  |
| Keyword + SapBERT | 36 (18 to 37%) | 114 (79 to 92%) | 8 (0 to 28%) | 43 (67 to 88%) |  |
| Keyword + SapBERT + checks | 75 (46 to 66%) | 122 (87 to 96%) | 33 (42 to 76%) | 52 (85 to 100%) | **Yes** |
| The same + Qwen3 reranker | 36 (16 to 38%) | 124 (89 to 97%) | 20 (23 to 49%) | 52 (85 to 100%) |  |
| The same + reranker + checks | 49 (27 to 46%) | 124 (89 to 97%) | 37 (47 to 87%) | 52 (85 to 100%) | No |

| Then Sonnet, from 20 candidates | Set | Right | Wrong, of those answered (silent errors) | Not sure | Answered (coverage) | Cost a test |
|---|---|---|---|---|---|---|
| Keyword + checks | MIMIC | 79 of 133 (48 to 69%) | 29 of 108 (27%) | 25 | 81% | $0.0025 |
| Keyword + checks | NZ/UK | 44 of 56 (69 to 89%) | 4 of 48 (8%) | 8 | 86% | $0.0025 |
| Keyword + SapBERT + checks | MIMIC | 84 of 133 (53 to 73%) | 30 of 114 (26%) | 19 | 86% | $0.0024 |
| Keyword + SapBERT + checks | NZ/UK | 48 of 56 (74 to 96%) | 4 of 52 (8%) | 4 | 93% | $0.0024 |
| The same, in the app | MIMIC | 81 of 133 (51 to 70%) | 30 of 111 (27%) | 22 | 83% | $0.0024 |
| The same, in the app | NZ/UK | 48 of 56 (74 to 96%) | 4 of 52 (8%) | 4 | 93% | $0.0024 |
| Keyword + Qwen3 + checks | MIMIC | 73 of 133 (45 to 64%) | 33 of 106 (31%) | 27 | 80% | $0.0026 |
| Keyword + Qwen3 + checks | NZ/UK | 47 of 56 (73 to 94%) | 5 of 52 (10%) | 4 | 93% | $0.0025 |

- **Why SapBERT and not Qwen3:** with keywords and checks, both put about the same number of right codes in the top 20.
  SapBERT was chosen because it is far lighter: about 1 ms a query against 21 ms
  for the full models on the same Mac. The app uses a 110 MB version that runs on the CPU in about 3 ms.
  The Sonnet run on Qwen3's candidates was added after the locked set was opened, and it agrees with that choice.
- **Why no reranker:** it made MIMIC's first result worse and took 2.5 seconds a name.
- Sonnet takes about 5 seconds for a batch of 8 tests. The app's search takes about 0.3 seconds a test.
- All figures, without single answers, are in `backend/benchmarks/validation-result.json` and `locked-result.json`.
- The agent in the rules above is a Phase 7 experiment.

**What this doesn't show:**

- **Nobody qualified has checked the NZ/UK labels.** Claude drafted all 68 tests, and a Claude model was then scored on
  them, so treat 95% as an upper guide. The MIMIC labels are independent, though some contradict their own units.
- **About 1 in 4 MIMIC answers is wrong** (34 of 150), so a person approves every code. Phase 3 looks for a safe threshold.
- The benchmark is told the specimen. The app has to work it out from the test name or the nearest heading, so real
  documents will do worse.
- SapBERT's gain with Sonnet on validation was 2 to 5 MIMIC names and 4 NZ/UK names: helpful, but not proven, and Sonnet
  was not run without it on the locked set.
- An approved code is reused without asking only when the report makes the specimen clear. Many reports don't, so there the
  code is suggested and a person approves it again.
- Every name here is a real abbreviation or lab list entry, but no real report has been coded.

### Phase 3: Know when to ask

- [x] Combine evidence checks, OCR certainty, search scores and model agreement into one review decision. Evidence and OCR
      decide; search scores only order the lab codes, and model agreement was left out (reasons below)
- [x] Tune it on validation data and draw the silent-error against coverage curve
- [x] Highlight the exact source on the page and make review possible by keyboard
- [ ] Time reviews with and without Clinx, on fictional documents. The session is ready (`scripts/review_study.py`);
      nobody has done it yet

**Done when** there is a defensible review threshold and measured review time. If nothing can safely skip review, say
so and aim for faster review instead.

**Target, written before the test scans were opened (28 December 2026):** with the rule fixed on validation scans, at
most 1% of the rows that skip review have anything wrong in them (value, unit, name, range or date), counted at the top
of the 95% interval, on fonts, scan damage and remarks never used for tuning. If it misses, everything read from a scan
goes back to review. A code review before opening made this stricter: it first counted only wrong values.

**Result (28 December 2026): the target was met on synthetic scans.** Of the 4,669 rows on 300 test scans, 1,443 (31%)
skipped review and none had anything wrong. The 95% interval tops out at 0.27%, which treats rows as independent. That
is how the target was met: rows on one page aren't fully independent, and counted by report, no errors in 300 can't rule out
errors in 1 report in 80 or worse, since some scans had no row that skipped.

The rule was tightened once after the test: a whole number five or more times its upper limit now goes to review, because
limits such as 3-5 can't show a lost decimal point. That can only send more rows to review, so a little less than 31% would
skip now. Repeated on the same scans on 29 December (`--recheck`), the current rule let 1,357 rows (29%) through with none wrong. Counting
single values, 1 of 13,056 that weren't flagged was wrong, in a row that went to review for another reason.

A scanned lab row skips review only when two differently prepared OCR readings agree on it, the first is at least 80%
certain, the unit is a real one, nothing unexplained is on the line, and the decimals and size fit the reference range. Patient
details and vital signs on a scan always go to review. Text PDFs keep the Phase 1 checks.

The curve on 160 validation scans (2,482 rows, seeds 1000 to 1159, with the tightened rule), as rows that skip review and how many of those are wrong:

| OCR certainty at least | Certainty only | Two readings agree | Two readings and decimals |
|---|---|---|---|
| 70 | 954, 44 wrong | 684, 6 wrong | 619, 1 wrong |
| **80** | 848, 29 wrong | 633, 4 wrong | **573, 0 wrong** |
| 90 | 532, 12 wrong | 412, 0 wrong | 370, 0 wrong |
| 95 | 168, 0 wrong | 141, 0 wrong | 123, 0 wrong |

- **OCR certainty is not enough.** Tesseract was 91% sure of a 4.4 it had read as 44 (validation scan 1008). Lost decimal points are the
  commonest confident mistake, and the reference range gives them away.
- **A second model was left out.** On the ten Phase 1 reports Sonnet had no silent errors, so a second model had nothing to
  catch and would only add cost. It could help a weaker model: comparing with Sonnet's answers, all right there, exposes all
  6 of Haiku's. This was a one-off check on text PDFs; agreement between models was not measured on scans.
- **Every lab code still needs a person.** There was no unused, independent set to prove a threshold on. On the 56 NZ/UK
  validation names, 3 of 20 suggestions were wrong where the model overruled the search, against 1 of 32 where they agreed.
  That is too few to skip review on, so it only decides which codes are shown first.
- The code review before the test was opened found that a printed `>` could vanish, so that "> 1000" skipped review as 1000,
  and that the benchmark hid wrong units. Both were fixed, and limits, remarks and two-date tables were added.
- After the test, the other misread fields of a row under review were flagged too. The same validation rows skipped before and after that change.
- All figures are in `backend/benchmarks/scan-validation-result.json`, `scan-test-result.json` and `scan-test-sonnet.json`.

**What this doesn't show:**

- **No real scan has been read.** Fonts, layouts and damage are synthetic, and all rows come from three simple table layouts.
- The 300 scans were read by a stand-in that copies the OCR text, so they test OCR and the rule, not the model. With Sonnet
  only 10 of 24 planned scans were scored, because the API credit ran out: 57 of 145 rows skipped review, none wrong.
- About a quarter of the rows (1,100 of 4,669 on the test) weren't found by the stand-in at all. A missed row is not a silent error in these
  figures, but a reviewer still has to notice it.
- A remark on the line below a result is noticed only if its wording is known, such as "haemolysed". "Specimen mislabelled"
  there is missed.
- With whole-number limits, a lost decimal point still passes if the result stays under five times the upper limit: 4.7 read
  as 47 is caught with a range of 3-5, but not with 3-10.
- Shadowed pages hardly benefit: 9 of 1,039 rows skipped review. Rows without a reference range never do.
- The second reading makes each scanned page take longer to read.
- **Review time is not measured**, so the phase isn't closed. `scripts/review_study.py` times eight fictional reports, half in
  Clinx and half typed from the PDF, and scores both against the truth. It leaves out lab codes. The clean panel and cumulative reports have nothing flagged, so in
  Clinx those two only time a look and a click.

### Phase 4: Showcase release

- [x] Demo with fictional documents (`demo/`). It is a static page with saved results, so there are no uploads and no model calls,
      and it needs no cost limit
- [x] MCP server (`mcp_server/`): search codes, explain a mapping, list the review queue, propose a mapping. No approve tool, and the
      API refuses the assistant's login everywhere else
- [x] Results page and architecture page (in the demo), and a 48-second captioned video
- [x] Clean the repo, rewrite the README, choose AGPL-3.0 and scan for secrets with gitleaks
- [x] Publish the repo
- [x] Put the demo online and publish the write-up
- [ ] Watch two or three people use it cold

**Done when** a stranger can understand it in two minutes, try it without an account and reproduce the free results.

**What the demo leaves out:** lab codes have no model suggestion, because Sonnet's choices for these reports were never recorded, and
code search covers only the codes already listed. The scan is read by the OCR-copying stand-in, and the reply to the
hidden-instruction report was written by hand. The page says all of this.

**Why AGPL-3.0:** PyMuPDF already has that licence. Replacing it could change the text extraction behind the measured results.

### Phase 5: Redesign

One look for the demo, the app and williamblake.dev, so that Clinx reads as part of the same work.

- [x] Shared colours, type and spacing, used by both `demo/` and `frontend/`. The frame takes the site's warm black, bone and
      amber; the report stays black on white paper, because that is what people compare against
- [x] Amber already means "check this" in review, so links and buttons need a different treatment. Red stays for "must be fixed"
- [x] Demo: opening challenge, report list, review, results and how it works, with a way back to williamblake.dev
- [x] App: sign-in, documents, upload, review, lab codes, approval, history, users and metrics
- [x] The first screen on a phone shows both the report and the values, without a long scroll between them.
      A report with a warning shows the warning first
- [x] New share image, README picture and video

**Status:** built and checked by script in Chrome. Nobody new to both sites has compared them yet.

**Done when** every screen has been looked at in Chrome at desktop and phone width, text contrast meets WCAG AA, the whole review
still works by keyboard, all existing checks pass, and someone who knows neither site says they belong together.

### Phase 6: Try your own report

A visitor uploads a report of up to 3 pages and sees the real pipeline read it live, in the same review screen.

**Running on Google Cloud, in a project of its own.** The code is `backend/app/live/` and `demo/src/Try.tsx`. The open box needs an API
workspace used for nothing else: until then the service shares a prepaid key, and its own daily and monthly budget is the limit.

- [x] One small service with one route: it takes a PDF, PNG or JPEG, runs the existing reading, extraction and checks, and
      returns what the review screen needs. No sign-in, database, queue or lab-code import
- [x] Limits checked by the server before any model call: 3 pages, 5 MB, image size, text length and a time limit. More pages are refused with
      a reason, never cut off quietly
- [x] Nothing is kept: the file is read in memory, and filenames, text and values never reach the logs. The page says
      the text goes to Anthropic, and what their terms say about keeping it
- [x] "Fictional or fully anonymised reports only", with a box to tick and three sample reports to download and try
- [ ] Spending stops by itself: a separate API workspace with a monthly limit, a daily limit in the service, a limit per visitor
      and a bot check. When a limit is reached, the page says so and offers the saved reports
- [x] The service runs apart from any private system, because it opens files from strangers. The container has no other access and
      a fixed maximum number of copies
- [x] The answer shows which model read the report, how long it took and what it cost

**Done when** 20 new synthetic reports give the same result through the live page as through the pipeline; oversized,
damaged, password-protected and hidden-instruction files are all refused or flagged; a test proves that the spending limit
stops new calls; and a search of the logs after those runs finds no report text.

**So far:** 20 new reports gave the same fields, places and flags through the service as through the pipeline, with the same pretend model
replies for both. The refusals, the spending stop and the log search are tests in `tests/test_live.py`. The refusals and the log search
were repeated on the deployed service, where the memory limit stopped a 400-megapixel picture written into the page itself.

With the real model, on fictional reports: all 46 results of a 3-page report were right (82 seconds, $0.14, 13,414 of the 16,000
tokens a reply can have), and so were all 16 of the sample panel. The poor scan gave 14 of 16. Potassium 5.7 was read as 57 and flagged. The
neutrophils value was lost, and nothing said so: a test without a result now shows an empty value, to fill in or confirm before sign-off. These are a few reports, not a measurement. The 20
haven't been repeated with the real model.

**What this can't prove:** a visitor's report has no known answers, so the live page adds nothing to the measured results.

### Phase 7: Experiments

Each runs only if Phases 1 to 3 show a gap it could close.

| Experiment | Compare with | Ship if |
|---|---|---|
| Document models for scans | Tesseract | Fewer wrong values at acceptable cost |
| Agent with search, unit and document tools | One model call on the same hard cases | Better accuracy for its extra cost |
| Fine-tuned reranker or embeddings | The original model | Better on held-out labs, not only familiar ones |
| Fully local processing | Claude pipeline | Good enough where documents can't go to a cloud model |

## Not in scope

- Diagnosis, treatment advice or telling patients what results mean
- Medications, imaging or every type of clinical document
- Enterprise compliance claims, such as 21 CFR Part 11
- Multi-agent features added for show
- Rewriting the current stack

## Main risks

| Risk | Response |
|---|---|
| Synthetic results don't hold on real documents | Say so beside every result |
| Model picks a plausible but wrong code | Retrieved candidates, unit checks, abstaining and human approval |
| Reviewers approve without looking | Highlight evidence, plant known errors in tests, measure catches |
| Scope grows | One document type: lab reports |

## What's still open

The plan is closed, but these five things were never done. Most need people or an account, not code:

| Still open | Needs | Until then |
|---|---|---|
| Timed reviews (Phase 3) | About four people and `scripts/review_study.py` | Nothing here shows that Clinx saves time |
| Two or three people using it cold (Phase 4), and saying whether it belongs with williamblake.dev (Phase 5) | Anyone new to both | Nobody knows whether a stranger understands it in two minutes |
| The 68 names in `backend/benchmarks/nz_uk_tests.json` (Phase 2) | A qualified person | The NZ/UK coding result rests on unchecked answers |
| NZPOCS codes (Phase 2) | Someone to read Health NZ's terms, then an import | Only LOINC is supported |
| An API workspace of its own (Phase 6) | The account owner | Uploads share a prepaid key and are limited only by the service's own budget |

Known gaps in the code: a vital sign without a value is dropped without a warning, and so is a lab test without a value whose name looks like
imaging, such as "Chlamydia (CT) PCR". On typed reports a stray word or dash in the result column can pass as the value.
