#!/usr/bin/env bash
set -euo pipefail

# Canonical agent/PR readiness gate. Mirrors blocking CI checks.
# Run on the exact branch tip you intend to push or open/update a PR from.
# Re-run after every rebase/conflict resolution and for every stacked PR branch.

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

CI_SECRET_KEY="${CI_SECRET_KEY:-ci-only-insecure-key-0123456789-abcdefghij-ABCDEFGHIJ-xyz}"

echo "==> [1/7] Ruff lint"
uv run --locked ruff check .

echo "==> [2/7] Test style check (class-based Django tests)"
uv run --locked python scripts/check_test_style.py

echo "==> [3/7] Typecheck"
uv run --locked ty check

echo "==> [4/7] Django deploy checks (production posture, fail on warning)"
DJANGO_SETTINGS_MODULE=config.settings.ci SECRET_KEY="$CI_SECRET_KEY" \
  uv run --locked python manage.py check --deploy --fail-level WARNING

echo "==> [5/7] Missing migrations check"
DJANGO_SETTINGS_MODULE=config.settings.ci SECRET_KEY="$CI_SECRET_KEY" \
  uv run --locked python manage.py makemigrations --check --dry-run

echo "==> [6/7] Tests (pytest, CI coverage scope)"
uv run --locked pytest -v \
  --cov=hplc_simulator.views \
  --cov=hplc_simulator.serializers \
  --cov=hplc_simulator.exceptions \
  --cov-report=term-missing \
  --cov-fail-under=90

if [[ "${SKIP_SECURITY_SCAN:-0}" == "1" ]]; then
  echo "==> [7/7] Security scan skipped (SKIP_SECURITY_SCAN=1; CI still enforces it)"
else
  echo "==> [7/7] Security scan (pip-audit + safety)"
  TMP_REQ="$(mktemp)"
  trap 'rm -f "$TMP_REQ"' EXIT
  uv export --locked --no-dev --extra production --no-hashes --no-emit-project --output-file "$TMP_REQ"
  # R008: pip-audit is the blocking dependency gate, exact-pinned and run
  # via uv tool execution against the ephemeral production export.
  uv tool run --from pip-audit==2.10.1 pip-audit -r "$TMP_REQ" --ignore-vuln CVE-2026-137940
  # safety is deprecated and kept explicitly advisory/non-blocking like CI.
  uv tool run safety check -r "$TMP_REQ" || true
fi

echo "==> PR readiness gate passed"
