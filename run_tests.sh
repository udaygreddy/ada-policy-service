#!/usr/bin/env bash
# All tests are stdlib-only — no venv or SDK needed for the logic that decides
# what gets served. The SDK smoke test is separate and optional.
set -euo pipefail
cd "$(dirname "$0")"
echo "== invariants (pull-only, no client data) =="
python3 tests/test_invariants.py
echo
echo "== tools + policy loading =="
python3 tests/test_tools.py
echo
echo "== resources (reads, reload, fail-closed) =="
python3 tests/test_resources.py
