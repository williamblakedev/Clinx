---
name: verify
description: Check Clinx work before calling it done. Use after changing backend, frontend, pipeline, prompts or CI, and when asked to verify or test the app.
---

# Verify

## 1. Offline checks

```bash
./scripts/check.sh
```

Takes about 2.5 minutes once packages are cached. It runs the backend tests on a throwaway Postgres, the synthetic benchmark in stub mode, and the frontend type check and build. It needs `uv` and `node`, but no Docker or API key. It mirrors `.github/workflows/ci.yml`, so change both together.

If a test about tenancy, four-eyes approval or the audit chain fails, fix the code. Change the test only if the user agreed to change the rule, and say so in the report.

## 2. Exercise the change

- **API or workflow:** call the changed endpoint through the `api` fixture in `backend/tests/conftest.py`. Also try something that should be refused: another organization, a viewer, or the wrong document status.
- **Prompts or extraction:** check that `PROMPT_VERSION` was bumped. The stub does not use the prompts, so a real accuracy check means `scripts.synthetic_eval` without `LLM_STUB`. That bills the provider, so ask first.
- **Schema:** check that `models.py`, a `migrate_vN` step and `SCHEMA_VERSION` changed together.
- **UI:** nothing automated opens the pages. Look at the changed page in Chrome against a running stack with `LLM_STUB=true` and `sample_data/sample_report.pdf`. Ask before starting the stack.

Use only sample or synthetic PDFs. Real documents are PHI.

## 3. Report

Say what was run, what failed, and what was not checked. Do not count a skipped step as a pass.
