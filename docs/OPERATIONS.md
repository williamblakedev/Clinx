# Running Clinx

Details for running and maintaining the app. The [README](../README.md) says what it is.

## Authentication

A default organization and admin user are seeded on startup from env
(`ADMIN_EMAIL` / `ADMIN_PASSWORD`, see `.env.example`). Log in via
`POST /auth/login` to obtain a JWT, then send `Authorization: Bearer <token>`.
Admins manage users via `POST /auth/users`. **Change `JWT_SECRET` and the admin
password before any real deployment.** If `JWT_SECRET` is unset, the placeholder, or
shorter than 32 characters, the API refuses to sign with it and uses a random
per-process secret instead (logins then end when the API restarts).

## LLM setup (Anthropic)

Set in `.env`:

```env
LLM_PROVIDER=anthropic
ANTHROPIC_MODEL=claude-sonnet-5-6
ANTHROPIC_API_KEY=sk-ant-...
LLM_STUB=false
```

Optional OpenAI fallback if Anthropic fails: set `OPENAI_API_KEY` and
`LLM_FALLBACK_PROVIDERS=openai`.

For offline demo without API keys: `LLM_STUB=true` (regex-based stub extraction).

## Quick start (Docker Compose)

**Prerequisites:** [Docker Desktop](https://www.docker.com/products/docker-desktop/) installed and running.

1. Copy the env template:

   ```powershell
   Copy-Item .env.example .env
   ```

2. Add your Anthropic API key to `.env` (see **LLM setup** above), or use `LLM_STUB=true` for offline demo.

3. Start the stack:

   ```powershell
   .\scripts\start-docker.ps1 -Detached
   ```

   Or: `docker compose up --build -d`

   Services:
   - Frontend: http://localhost:3000
   - API (docs): http://localhost:8000/docs
   - MinIO console: http://localhost:9001 (user/pass from `.env`)

## Docker troubleshooting (Windows)

If `docker compose up --build` fails with **input/output error** or **meta.db** errors, Docker Desktop’s internal disk image is unhealthy. Fix it before retrying:

1. **Quit Docker Desktop** completely (tray icon → Quit).
2. **Restart Docker Desktop** and wait until it reports “Engine running”.
3. If it still fails: Docker Desktop → **Settings → Troubleshoot → Clean / Purge data** (or “Reset to factory defaults” as a last resort), then run `docker compose up --build -d` again.
4. Ensure the drive hosting Docker/WSL has **free disk space** (several GB for images).

After Docker is healthy, from the repo root:

```powershell
docker compose up --build -d
docker compose ps
curl http://localhost:8000/health
```

## Try a sample document

1. Generate the synthetic sample PDF (optional):

   ```bash
   docker compose exec api python -m scripts.make_sample_pdf /tmp/sample_report.pdf
   docker compose cp api:/tmp/sample_report.pdf ./sample_data/sample_report.pdf
   ```

   Or, with a local Python env: `cd backend && python -m scripts.make_sample_pdf ../sample_data/sample_report.pdf`

2. Open http://localhost:3000, sign in, upload a clinical PDF, watch it process, then
   click **Review** to validate the extracted fields.

## Stub mode (no API key)

Set `LLM_STUB=true` for regex-based demo extraction without calling Anthropic.

## Standard lab codes (LOINC)

Each lab result gets a suggested [LOINC](https://loinc.org) code beside the value the report printed.

1. Download a release from loinc.org (free account) and import it. The files stay out of Git:
   `docker compose cp Loinc_2.83.zip api:/tmp/ && docker compose exec api python -m scripts.import_codes /tmp/Loinc_2.83.zip`
   Optional but better: also search by meaning with SapBERT, a small medical model that runs on the CPU. Create it once
   with `scripts/coding_models.py export ../models/sapbert` (its header has the command), set
   `CODE_SEARCH_MODEL=/models/sapbert` in `.env` before importing, and run the import again to add vectors.
2. For each result, search finds candidates by name. Code then reorders them by unit, specimen and how common the test is.
3. The model picks one of those candidates or says "not sure". It answers with a number from the list, so it can't
   invent a code, and a choice whose unit or specimen doesn't fit is withdrawn.
4. A reviewer approves, changes or rejects it. **Only approved codes are exported**, with the LOINC version.
5. An approved name, unit and specimen is reused on later documents in the same organization, until an admin revokes it.
   If the report doesn't make the specimen clear, the earlier code is only suggested, and a person approves it again.

Values are also converted to the code's usual unit (13.2 g/dL is 132 g/L) when that only moves the decimal point. Mass
is never converted to molar. Without an imported release, everything else works and no codes are shown.

The database image is `pgvector/pgvector:pg16`. A volume made with the older `postgres:16-alpine` image sorts text
differently. To switch one, back it up, start only the database (`docker compose up -d postgres`), run
`docker compose exec postgres psql -U clinx -d clinx -c "REINDEX DATABASE clinx"`, then start the rest.

Results are in [PLAN.md](PLAN.md); `scripts/coding_benchmark.py` measures them.

This material contains content from LOINC (http://loinc.org). LOINC is copyright © Regenstrief Institute, Inc. and the
Logical Observation Identifiers Names and Codes (LOINC) Committee and is available at no cost under the license at
http://loinc.org/license. LOINC® is a registered United States trademark of Regenstrief Institute, Inc.

## End-to-end flow

1. **Upload** - PDF stored in MinIO, `documents` row created, Celery task queued.
2. **Extract** - text via PyMuPDF/pdfplumber, OCR fallback for scans, then the
   LLM returns structured JSON with a confidence + source page per field.
   Scanned pages are read twice; a result skips review only when both readings, its unit and its decimals agree
   (`pipeline/review.py`). Set `OCR_SECOND_READ=false` to send everything from a scan to review and halve OCR time.
3. **Review** - the UI shows the page beside editable fields, with the place each value came from marked on it.
   Keys: `N`/`P` next/previous value to check, `C` confirm, `E` edit, `Esc` stop editing, `S` save, `Ctrl`/`⌘`+`Enter` validate.
   Documents processed before this have no marks until they are reprocessed.
4. **Validate** - corrections are persisted, the document is marked validated,
   and every action is recorded in the append-only `audit_log`.

## Data model

| Table              | Purpose                                                        |
| ------------------ | -------------------------------------------------------------- |
| `documents`        | Uploaded file metadata + processing status                     |
| `extractions`      | One machine extraction run (raw text + structured JSON)        |
| `extraction_fields`| Flat per-field rows: value, confidence, place on the page, review decision, correction|
| `corrections`      | History of human edits                                         |
| `code_sets`, `code_entries` | An imported LOINC release and its search index        |
| `result_codes`     | The code for each lab row: status, evidence, version, reviewer |
| `code_mappings`    | Codes an organization approved for a name, unit and specimen   |
| `audit_log`        | Append-only event trail (DB trigger blocks UPDATE/DELETE)      |

## API routes (selected)

- `POST /auth/login`, `GET /auth/me`, `POST /auth/users` (admin)
- `GET /documents/queue?status=&assignee=me` - review queue
- `POST /documents/{id}/assign|lock|unlock|approve` - workflow transitions
- `GET /documents/{id}/pages/{n}` - one page as a picture
- `POST /documents/{id}/rows` - add a result the extraction missed
- `PUT /documents/{id}/codes` - approve or reject the LOINC code for a result
- `GET /codes/search?q=&unit=`, `GET /codes/set`, `GET /codes/mappings`, `DELETE /codes/mappings/{id}` (admin)
- `/assistant/...` - the only routes an AI assistant's login can use (see [mcp_server](../mcp_server/README.md))
- `DELETE /documents/{id}` - soft delete (admin); purge via `scripts/apply_retention.py`
- `GET /documents/{id}/export?format=json|csv|fhir`
- `GET /documents/{id}/audit/export?format=json|pdf`, `GET /audit/verify` (admin)
- `GET /metrics/accuracy`, `GET /metrics/reviewer-efficiency`, `GET /metrics/extraction-quality`
- `GET /metrics/prometheus` (when `ENABLE_PROMETHEUS=true`)

## Public upload service

`backend/app/live/` reads one report for a visitor of the demo and keeps nothing. It is separate from the app: it has no database, sign-in or lab codes.

```bash
cd backend && docker build -f Dockerfile.live -t clinx-live .
docker run -p 8080:8080 -e LLM_STUB=true -e LIVE_ORIGINS=http://localhost:4173 clinx-live
cd ../demo && VITE_LIVE_URL=http://localhost:8080 npm run build   # without VITE_LIVE_URL the page isn't offered
```

| Setting | Default | |
|---|---|---|
| `ANTHROPIC_API_KEY` | | From a workspace used for nothing else, with its own monthly limit |
| `LIVE_ORIGINS` | `https://williamblake.dev` | Sites that may call it, separated by commas |
| `LIVE_DAILY_USD`, `LIVE_MONTHLY_USD` | 1, 10 | It closes before a call that could pass either |
| `LIVE_READS_A_DAY`, `LIVE_TRIES_A_DAY` | 3, 12 | For each visitor. Refused files count as tries |
| `LIVE_BUDGET_FILE` | | Where the amount spent is kept |
| `LIVE_PROXIES` | 1 | How many proxies add to `X-Forwarded-For`. If it's wrong, visitors can dodge their limit or share one |

- Run **one copy at most**, with 4 GB of memory, a request timeout of 10 minutes and about 20 requests at once. A second copy would double every limit.
- Set `LIVE_BUDGET_FILE` to a path on storage that outlives the container. Without it, every restart resets the budget, and hosts that stop idle
  containers restart often. The file holds dollar totals only. Visitor counts always reset. The workspace's own monthly limit is the one that always holds.
- If Anthropic says the account has no credit, has reached its limit or has a bad key, it closes for 10 minutes and the page says so.
- Give the container no other access: no cloud permissions beyond its key and its budget file, no private network.
- Turn off the host's own request logs. They record visitors' addresses, which the service never does.

The public demo's copy runs on Google Cloud Run in a project of its own. The key is in Secret Manager, the budget file is on a mounted storage
bucket, and the service's identity can reach only those two. To release a new version, build `Dockerfile.live` from `main`, tagged with
the commit, then point the service at that image. Restarting it resets the visitor counts but not the budget.

## Schema migrations

Lightweight, explicit versioning (no Alembic): a `schema_version` table plus
ordered steps (v1 to v6) in `backend/app/migrations.py`, run on startup.
Older rows are backfilled into the seeded default organization.

## Data flywheel

```bash
docker compose exec api python -m scripts.export_training_data --format jsonl
docker compose exec api python -m scripts.evaluate_model --provider anthropic --limit 10 --min-accuracy 0.85
```
