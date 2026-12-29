# Clinx MCP server

Lets an AI assistant help with lab codes. A person still approves every one.

| Tool | What it does |
|---|---|
| `list_review_queue` | Documents with lab codes to decide |
| `explain_mappings` | Why each result has the code it has, and the other candidates |
| `search_codes` | Finds LOINC codes by name, unit or code |
| `propose_mapping` | Suggests a code, with a reason the reviewer sees |

## Set it up

1. In Clinx, an admin creates a user with the **assistant** role. The server won't start with a person's login.
2. Add it to your assistant. For Claude Code:

   ```bash
   claude mcp add clinx -e CLINX_URL=http://localhost:8000 -e CLINX_EMAIL=... -e CLINX_PASSWORD=... -- uv run /path/to/Clinx/mcp_server/server.py
   ```

## What stops it doing more

The API does, so the limits hold even if the assistant is tricked or this server is changed:

- The assistant role is refused on every route except its own. `backend/tests/test_assistant.py` tries them all.
- It never gets patient details, result values or filenames. Test names do come from documents.
- It can't change a code that a person has approved or rejected, or suggest one whose unit or specimen doesn't fit.
- Every suggestion is in the audit log under the assistant's own login.

Run its tests with `uv run mcp_server/test_server.py`.
