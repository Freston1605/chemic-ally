#!/usr/bin/env bash
set -euo pipefail

# Canonical agent/PR readiness gate. Mirrors blocking CI checks.
# Run on the exact branch tip you intend to push or open/update a PR from.
# Re-run after every rebase/conflict resolution and for every stacked PR branch.

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

CI_SECRET_KEY="${CI_SECRET_KEY:-ci-only-insecure-key-0123456789-abcdefghij-ABCDEFGHIJ-xyz}"

echo "==> [1/6] Ruff lint"
uv run --locked ruff check .

echo "==> [2/6] Typecheck"
uv run --locked ty check

echo "==> [3/6] Django deploy checks (production posture, fail on warning)"
DJANGO_SETTINGS_MODULE=config.settings.ci SECRET_KEY="$CI_SECRET_KEY" \
  uv run --locked python manage.py check --deploy --fail-level WARNING

echo "==> [4/6] Missing migrations check"
DJANGO_SETTINGS_MODULE=config.settings.ci SECRET_KEY="$CI_SECRET_KEY" \
  uv run --locked python manage.py makemigrations --check --dry-run

echo "==> [5/6] Tests (pytest, CI coverage scope)"
uv run --locked pytest -v \
  --cov=hplc_simulator.views \
  --cov=hplc_simulator.serializers \
  --cov=hplc_simulator.exceptions \
  --cov-report=term-missing \
  --cov-fail-under=90

if [[ "${SKIP_SECURITY_SCAN:-0}" == "1" ]]; then
  echo "==> [6/6] Security scan skipped (SKIP_SECURITY_SCAN=1; CI still enforces it)"
else
  echo "==> [6/6] Security scan (pip-audit + safety)"
  TMP_REQ="$(mktemp)"
  trap 'rm -f "$TMP_REQ"' EXIT
  uv export --locked --format requirements-txt --no-editable --no-emit-project --no-hashes -o "$TMP_REQ"
  uv run --locked --with pip-audit pip-audit -r "$TMP_REQ"
  uv run --locked --with safety safety check -r "$TMP_REQ"
fi

echo "==> PR readiness gate passed"
