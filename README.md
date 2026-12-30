# Clinx

**Clinx turns lab reports into structured data, shows where every value came from, and says when it might be wrong.**

In the demo, one of 16 lab results is wrong, and the software that read it was 88% sure. Can you find it?
**[Find the mistake](https://williamblake.dev/clinx#/challenge)**, [try your own anonymised report](https://williamblake.dev/clinx), or watch the [45-second video](demo/public/clinx-demo.mp4). The example reports are all fictional.

To run the demo yourself you need [Node 24](https://nodejs.org), but no account or API key:

```bash
cd demo && npm ci && npx vite --open
```

![A scanned lab report beside the values read from it, with the doubtful one marked on the page](docs/review.png)

> Clinx is a demonstration, not a medical device. It has only been tested on synthetic reports. Don't use it for care.

## Why

A tool that's 98% accurate and hides the other 2% is more dangerous than one that's 95% accurate and tells you which 5% to check. So the number
Clinx is built around is the **silent error rate**: of the values it says need no review, how many are wrong? It's always reported with
**coverage**, the share that skipped review, because flagging everything would score perfectly.

## Results

| Test | Silent errors | Skipped review |
|---|---|---|
| 300 synthetic scans, counted by row, with fonts and damage not used for tuning | **0 of 1,443 rows** (95% interval: up to 0.27%) | 31% of rows |
| 10 synthetic letters and discharge summaries, Claude Sonnet 5.6 and Opus 5.6 | 0 of 426 values each | 63% |
| The same 10 documents, Claude Haiku 5.5 | 6 of 421 values | 60% |

For lab codes, Clinx suggested the right LOINC code for 69% of 169 held-out test names from a US hospital, against 17% for keyword search and 56% for
keyword search with Clinx's unit and specimen checks. It was wrong on 34 of them, so a person approves every code.

What these don't show:

- **No real report has been tested.**
- The scan rule was tightened once after that test. Run again on the same scans, the current code lets 1,357 rows (29%) through, and still none are wrong. Counting
  single values in that repeat, 1 of the 13,056 that weren't flagged was wrong. Its row went to review for another reason.
- The scans were read by a stand-in that copies the OCR text, so they test the checks and not the model. With Sonnet, only 10 scans were scored
  before the API credit ran out.
- The interval treats rows as independent, and rows on one page aren't. The stand-in also missed 1,100 of the 4,669 rows, which don't count as silent errors.
- The 10 letters and summaries aren't a typical mix. Their layouts were chosen because Haiku struggled with them.
- New Zealand and UK test names have no score here, because no qualified person has checked the answers.
- Nobody has timed reviews with and without Clinx.

[docs/PLAN.md](docs/PLAN.md) has the full results, including what failed.

## How it works

```mermaid
flowchart LR
    A[PDF or scan] --> B[Read text and positions<br/>scans are read twice]
    B --> C[Model extracts values<br/>with their quotes]
    C --> D{Code checks<br/>the evidence}
    D -->|holds up| F[Reviewer signs off]
    D -->|any doubt| E[Marked on the page<br/>for a person] --> F
    C --> G[Search finds lab codes,<br/>model picks or abstains] --> E
    F --> H[JSON, CSV, FHIR]
```

- **The model's confidence isn't trusted.** Each quote must be on the page, and each value, unit and date must be in its quote.
- **Scans are read twice**, prepared differently. A row skips review only if the readings, its unit and its decimal places all agree.
- **Instructions hidden in a document** are looked for by their wording. A value taken from one that's recognised is blocked, but unusual wording can get past.
- **The model can't invent a lab code.** It picks from search results or says it isn't sure.
- **Sign-off is tracked.** Nobody can approve their own review, and the audit log shows if it has been altered.

## Use it from an AI assistant

The [MCP server](mcp_server/README.md) lets an assistant search codes, see what's waiting, explain a code and suggest one. It can't approve anything.
The API enforces that, not the prompt.

## Run it

You need [Docker](https://www.docker.com/products/docker-desktop/).

```bash
cp .env.example .env      # then set ANTHROPIC_API_KEY, or LLM_STUB=true to try it without one
docker compose up --build -d
```

Open http://localhost:3000 and sign in with `ADMIN_EMAIL` and `ADMIN_PASSWORD` from `.env`. [docs/OPERATIONS.md](docs/OPERATIONS.md) covers lab
codes, exports, API routes and troubleshooting.

## Check the results

```bash
./scripts/check.sh        # needs uv, Node 24 and tesseract; no Docker, no API key
```

This runs the tests, replays saved model replies, and plants errors to prove they get caught. It fails if silent errors go up.

It doesn't repeat the scan test, which takes a few minutes and needs macOS for its fonts. OCR versions differ, so your numbers may too (these used
Tesseract 5.5). From `backend/`:

```bash
uv run --no-project --python 3.11 --with-requirements requirements.txt python -m scripts.scan_benchmark --reports 300 --open-test --recheck
```

| Folder | What's there |
|---|---|
| `backend/` | API, processing pipeline, tests and benchmarks |
| `frontend/` | Review screens |
| `demo/` | The public demo: the same review screens over saved data |
| `backend/app/live/` | Optional service that lets demo visitors [read their own report](docs/OPERATIONS.md#public-upload-service) |
| `mcp_server/` | Tools for AI assistants |
| `training/` | Optional fine-tuning scripts, not used in the results above |

## Licence

[AGPL-3.0](LICENSE). If you run a changed version as a service, you have to share your changes. Clinx uses
[PyMuPDF](https://pypi.org/project/PyMuPDF/), which has the same licence.

This material contains content from LOINC (http://loinc.org). LOINC is copyright © Regenstrief Institute, Inc. and the
Logical Observation Identifiers Names and Codes (LOINC) Committee and is available at no cost under the license at
http://loinc.org/license. LOINC® is a registered United States trademark of Regenstrief Institute, Inc.

The lab-code benchmark uses test names from the [MIMIC-III Clinical Database Demo](https://physionet.org/content/mimiciii-demo/1.4/)
(Open Database License). Built by [William Blake](https://williamblake.dev).
