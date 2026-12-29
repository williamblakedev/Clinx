#!/usr/bin/env bash
# Every offline check, the same ones CI runs. Needs uv and node; no Docker, no API key.
# Runs them all, lists what failed, and exits 1 if anything did.
set -uo pipefail
cd "$(dirname "$0")/.."
export LLM_STUB=true NEXT_PUBLIC_API_BASE_URL=http://localhost:8000 NEXT_TELEMETRY_DISABLED=1
failed=()

run() { # name, directory, command...
  local name="$1" dir="$2"; shift 2
  printf '\n== %s\n' "$name"
  (cd "$dir" && "$@") || failed+=("$name")
}
py() { uv run --no-project --python 3.11 --with-requirements requirements.txt --with-requirements requirements-dev.txt python "$@"; }

run "backend tests" backend py -m pytest -q
run "false alarms" backend py -m scripts.row_benchmark --oracle --per-layout 10 --max-silent-errors 0 --min-coverage 0.87
run "planted errors" backend py -m scripts.row_benchmark --plant --per-layout 30
run "recorded haiku-5-5" backend py -m scripts.row_benchmark --replay tests/recorded/haiku-5-5.json --max-silent-errors 0.02 --min-coverage 0.58
run "recorded sonnet-5-6" backend py -m scripts.row_benchmark --replay tests/recorded/sonnet-5-6.json --max-silent-errors 0.02 --min-coverage 0.58
run "recorded opus-5-6" backend py -m scripts.row_benchmark --replay tests/recorded/opus-5-6.json --max-silent-errors 0.02 --min-coverage 0.58
run "recorded lab codes" backend py -m scripts.coding_benchmark --replay tests/recorded/coding-sonnet-5-6.json --min-right 0.75 --max-wrong 0.12
run "synthetic benchmark" backend py -m scripts.synthetic_eval --n 30 --min-accuracy 0.45
[ -d frontend/node_modules ] || run "frontend install" frontend npm ci
run "frontend types" frontend npx tsc --noEmit
run "frontend build" frontend npm run build
[ -d demo/node_modules ] || run "demo install" demo npm ci
run "demo rules" demo npm run check
run "demo build" demo npm run build
run "MCP server" . uv run -q mcp_server/test_server.py

if [ ${#failed[@]} -gt 0 ]; then
  printf '\nFAILED: %s\n' "${failed[@]}"
  exit 1
fi
printf '\nAll checks passed\n'
