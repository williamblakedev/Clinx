# CLAUDE.md

Clinx ingests clinical PDFs, extracts demographics, vitals and labs with an LLM (Anthropic primary, OpenAI fallback), and lets reviewers check each field against the source PDF. The data is PHI, so treat anything under `training/data/` and exported JSONL as sensitive (both are gitignored).

`demo/` is the public demo: the app's own review components over saved data, with no server. `mcp_server/` lets an AI assistant suggest lab codes.

`backend/app/live/` is the public "try your own report" service: no database, sign-in or lab codes, and nothing kept.

## Checks

- `./scripts/check.sh` runs every offline check (no Docker or API key). CI runs the same ones.
- Use the `verify` skill before calling a change done.
- One backend test, from `backend/`: `LLM_STUB=true uv run --no-project --python 3.11 --with-requirements requirements.txt --with-requirements requirements-dev.txt python -m pytest -q tests/test_api.py -k <name>`
- `npm run lint` in `frontend/` isn't set up and stops at an interactive prompt.

## Running the stack

`cp .env.example .env`, set `ANTHROPIC_API_KEY` or `LLM_STUB=true`, then `docker compose up --build -d`. UI :3000, API docs :8000/docs, MinIO console :9001. The admin login comes from `ADMIN_EMAIL` / `ADMIN_PASSWORD`.

- Backend source isn't volume-mounted, so rebuild after changes: `docker compose up --build -d api worker`.
- Backend scripts run as modules: `docker compose exec api python -m scripts.<name>`. `scripts.apply_retention` permanently purges documents past `RETENTION_DAYS`.
- The Anthropic API key goes in `backend/.env` (`ANTHROPIC_API_KEY`). Git ignores the file, so `rg`, `fd` and `git` don't list
  it. Never print it. Check it with `grep -c '^ANTHROPIC_API_KEY=.' backend/.env` (1 = set). Scripts load it only when run
  from `backend/`. Docker Compose reads a separate `.env` in the repo root.
- `scripts.row_benchmark` scores every row. `--oracle` (false alarms), `--plant` (missed errors) and `--replay` are free; `--model` bills and needs `--max-cost`.
- `scripts.coding_benchmark` compares ways of finding LOINC codes. Only `--ask` bills, and it needs `--max-cost`. The locked
  split was opened for the Phase 2 result: don't tune on it.
- `scripts.scan_benchmark` measures which results from a scan can skip review. The `--open-test` scans were opened for the
  Phase 3 result: don't tune on them. Only `--model` bills. `scripts.review_study` runs a timed review session without Docker.
- `scripts.synthetic_eval` and `scripts.evaluate_model` bill the configured provider unless `LLM_STUB=true`.
- A `JWT_SECRET` that is unset, the placeholder, or under 32 characters is replaced at startup, so logins don't survive an API restart.

## Rules the code depends on

- **Tenancy:** scoping is manual, so every query filters by `ctx.organization_id`. Look documents up with `_get_doc_scoped`, which also hides soft-deleted rows. `tests/test_tenant_isolation.py` finds new document routes by itself.
- **Audit log:** write events only with `audit.record(db, ...)`, then commit promptly, because it holds a global lock until the commit. Rows are hash-chained across all organizations and a trigger blocks UPDATE and DELETE. Retention purges remove PHI but keep audit entries.
- **Four-eyes:** the approver can be neither the last validator nor the last corrector. Endpoints that decide on sign-off call `audit.lock_chain(db)` before reading the document, so concurrent requests can't slip past.
- **Reopening:** changing a value on a validated, approved or exported document returns it to `in_review` and clears the approval.
- **Confirmed fields:** `confirmed: true` clears a field's review flags. Metrics recompute those flags from confidence, so confirmations don't change them.
- **Prompts:** bump `PROMPT_VERSION` in `constants.py` when prompts change. It is part of the idempotency key, so without it documents are skipped as already done.
- **Record or export shape:** bump `EXTRACTION_SCHEMA_VERSION` or `EXPORT_SCHEMA_VERSION`, and keep `frontend/lib/types.ts` in step with `schemas.py`.
- **Database schema:** there is no Alembic. Update `models.py`, add an idempotent `migrate_vN` step in `migrations.py`, and bump `SCHEMA_VERSION`.
- **Provider failures:** a section that fails to parse degrades to empty, but `AllProvidersFailed` must propagate so Celery retries the task.
- **Evidence:** `pipeline/evidence.py` checks every value against its quote and works out positions and pages itself; never trust the model's. A new problem type needs a code in `BLOCKING` or `REVIEW` there, which caps the confidence. Nothing may raise confidence afterwards.
- **Scans:** `pipeline/review.py` is the only thing that lets a scanned lab row skip review. After changing it, or OCR in
  `extract.py`, run `scripts.scan_benchmark` and bump `DECISION_VERSION`. Patient details and vital signs on a scan always go to review.
- **Lab codes:** `coding/service.py` writes every `ResultCode`. The model only suggests; a person approves, except when the
  organization already approved the same name, unit and a specimen that is certain (`Row.certain`). Exports include approved codes only. Choosing a code
  counts for four-eyes and reopens a signed-off document. Bump `CODING_PROMPT_VERSION` in `coding/choose.py` when its
  prompt changes, and record the benchmark replies again.
- **AI assistants:** `get_current_user` refuses the `assistant` role, so new routes are closed to it. Open one only by adding it to
  `routers/assistant.py`, without patient details, result values or filenames. It must never approve, reject or correct.
- **Demo:** `demo/src/store.ts` repeats the server's review rules, so change both together. After changing the pipeline or the
  screens' data, run `python -m scripts.build_demo <LOINC zip>` from `backend/` (free). Label what read each report. Never use the
  seeds in `scripts/review_study.py`, because that would show participants the answers.
- **Look:** `frontend/theme.cjs` holds the colours, type and shared classes for the app and the demo. Amber (`signal`) only means "a person
  should look here", so links and buttons are never amber. The report stays black on white. Chart lines have their own colours.
- **Public uploads** (`app/live`): files from strangers are opened only in `reader.py`'s separate process, which has no API key. Never log an exception's
  message or anything from a report. Every model call goes through `MeteredRouter`. `requirements-live.txt` must match `requirements.txt`.
- **LOINC files** never go in Git (the few codes in `demo/public/data` carry the notice), and any screen or export guide that shows LOINC content keeps the notice in `codeset.py`.
- **Few-shot examples** come only from validated documents in the same organization.
- **Ollama** isn't in `registry.py`, so `resolve_chain` skips it even though `training/` packages a model for it.
