---
name: verify
description: Check Clinx work before calling it done. Use after changing backend, frontend, pipeline, prompts or CI, and when asked to verify or test the app.
---

# Verify

## 1. Offline checks

```bash
./scripts/check.sh
```

Takes about 2.5 minutes, so allow a 10 minute timeout. It runs the backend tests on a throwaway Postgres, the row, lab-code and synthetic benchmarks on planted or recorded data, and the frontend type check and build. It needs `uv` and `node`, but no Docker or API key. It mirrors `.github/workflows/ci.yml`, so change both together.

If a test about tenancy, four-eyes approval or the audit chain fails, fix the code. Change the test only if the user agreed to change the rule, and say so in the report.

## 2. Exercise the change

- **API or workflow:** call the changed endpoint through the `api` fixture in `backend/tests/conftest.py`. Also try something that should be refused: another organization, a viewer, or the wrong document status.
- **Prompts or extraction:** check that `PROMPT_VERSION` was bumped. The stub does not use the prompts, so a real accuracy check means `scripts.synthetic_eval` without `LLM_STUB`. That bills the provider, so ask first.
- **Schema:** check that `models.py`, a `migrate_vN` step and `SCHEMA_VERSION` changed together.
- **UI:** nothing automated opens the pages. Look at the changed page in Chrome. This needs no Docker or API key:
  1. From `backend/`, in the background: `uv run --no-project --python 3.11 --with-requirements requirements.txt --with-requirements requirements-dev.txt python -m scripts.review_study --participant 0`. It serves the API on port 8000 with four fictional reports to review (its `/study` page adds four typed by hand) and prints `ready` and then the address. The login is `LOGIN` in that script.
  2. From `frontend/`: `npm run dev`, on port 3000.
  3. Check that ports 8000 and 3000 are free first, because another session may be using them. Stop only what you started.
  4. Finishing a report through `/study` adds an entry to `backend/benchmarks/review-time.json`. Remove your own participant 0 entries afterwards, so they don't count as real review times.

  It can't process new uploads. To check uploading, use the Docker stack with `LLM_STUB=true` and `sample_data/sample_report.pdf`, and ask before starting it.

Use only sample or synthetic PDFs. Real documents are PHI.

## 3. Report

Say what was run, what failed, and what was not checked. Do not count a skipped step as a pass.
