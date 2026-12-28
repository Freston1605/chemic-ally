# AGENTS.md — ChemicAlly

## Project

Django 5.2 web app providing chemistry calculators (molecular weight, reaction balancing, dilution, equilibria) and an HPLC chromatography simulator. Packaged as one portable container with a provider-neutral environment contract; production uses PostgreSQL via `DATABASE_URL` and serves static files through WhiteNoise. Domain: chemic-ally.xyz.

## Commands

```bash
# Setup (uv sync creates and manages .venv from pyproject.toml + uv.lock)
uv sync
cp .env.example .env          # set SECRET_KEY at minimum; container runs also need DATABASE_URL

# Migrate, create the DB-backed cache table, and seed HPLC simulator data
uv run python manage.py migrate            # creates HPLC simulator tables + Django framework tables
uv run python manage.py createcachetable    # creates the Django cache table used by the DRF throttles
uv run python manage.py seed_hplc_data     # required once after first migrate or new migrations

# Dev server (defaults to config.settings.development)
uv run python manage.py runserver

# Lint
uv run ruff check .

# Type check
uv run ty check

# Local commit-stage hooks (local-only convenience; CI does not run them)
uv run pre-commit install
uv run pre-commit run --all-files

# Tests (pytest runs in CI; the Django runner is local-only)
uv run pytest -v                      # preferred, covers chemistry_calculators + hplc_simulator
uv run python manage.py test chemistry_calculators   # local-only Django runner, chemistry_calculators only

# Portable container / Docker Compose (manual; needs SECRET_KEY and a reachable PostgreSQL DATABASE_URL)
docker build -t chemically .
docker compose up --build -d
docker compose exec web python manage.py seed_hplc_data   # once after the first start
docker compose logs -f web
docker compose down

# Manual live probe against any deployment URL (not wired into CI)
CHEMICALLY_PROBE_BASE_URL=https://example.com uv run python scripts/live_probe.py

# CI order: parallel lint (ruff) / typecheck (ty) / test (deploy checks, missing-migration check, pytest) / security scan; checks-only, no build/deploy
```

Pre-commit hooks are a local-only developer convenience: `.pre-commit-config.yaml` defines commit-stage `language: system` hooks that run `ruff check --fix` on staged files and whole-project `ty check` using the pinned tools in your development environment, plus a `commit-msg` hook that rejects Claude/Anthropic authorship attribution. CI runs the direct pinned `ruff check .` and `ty check` commands and does not execute or validate the hooks.

## Settings

- `config/settings/base.py` — shared config. Loads the project-root `.env` via `python-dotenv` (override disabled; `DOTENV_PATH` can redirect or disable it) and requires `SECRET_KEY` (raises `ImproperlyConfigured` when missing). Adds `rest_framework` and `hplc_simulator` to `INSTALLED_APPS`; configures the database-backed cache (`DatabaseCache`, table created by `createcachetable`) and DRF scoped throttle defaults.
- `config/settings/development.py` — SQLite, `DEBUG=True`, local staticfiles storage; seeds an obviously fake local `SECRET_KEY` when none is supplied.
- `config/settings/production.py` — provider-neutral production contract: requires `SECRET_KEY` and `DATABASE_URL` and fails fast with `ImproperlyConfigured` when either is missing or blank; parses PostgreSQL from `DATABASE_URL` with `dj-database-url` and `CONN_MAX_AGE=0`; keeps `DEBUG=False` hardcoded; configures WhiteNoise middleware after `SecurityMiddleware` with `CompressedManifestStaticFilesStorage` and `STATIC_ROOT`; environment-configurable `ALLOWED_HOSTS` (default `.chemic-ally.xyz` plus base loopback hosts), `CSRF_TRUSTED_ORIGINS` (default apex/www HTTPS origins), `THROTTLE_RATE_SIMULATE`, and `THROTTLE_RATE_SCORES`; keeps HTTPS redirect, HSTS, secure cookies, proxy scheme header (`HTTP_X_FORWARDED_PROTO`), and signed-cookie sessions.
- `config/settings/ci.py` — CI-only settings: seeds placeholder `SECRET_KEY`/`DATABASE_URL` before importing production and swaps the database to Django's `dummy` backend so `check --deploy --fail-level WARNING` and `makemigrations --check --dry-run` run without a database. Never deployed.
- `config/settings/testing.py` — pytest-only settings escape hatch; never deployed.
- Container runtime — `Dockerfile` sets `ENV DJANGO_SETTINGS_MODULE=config.settings.production` (and `compose.yaml` sets it explicitly), so the image defaults to production settings; provide the required/optional variables above in the host environment or Compose `.env`. `manage.py` and `config/wsgi.py` default to `config.settings.development`; `config/asgi.py` defaults to `config.settings.production` (plain ASGI, no serverless handler); `pytest.ini` also uses development settings with a test `SECRET_KEY`.

## Environment Variables

- Required by production: `SECRET_KEY`, `DATABASE_URL` (PostgreSQL connection URL; a reachable database is required for migrations, cache table, seed data, sessions-backed HPLC APIs, and Run recording).
- Optional deployment knobs: `ALLOWED_HOSTS` (space-separated), `CSRF_TRUSTED_ORIGINS` (space/comma-separated), `PORT` (container gunicorn bind port on `0.0.0.0`, default `8000`), `THROTTLE_RATE_SIMULATE` (default `60/min`), `THROTTLE_RATE_SCORES` (default `30/min`).
- `.env.example` documents the generic template values; `DEBUG` is not an environment variable (settings modules hardcode production `False` and development `True`). Local development uses SQLite by default through `config.settings.development`, while the container requires PostgreSQL.

## Container and Environment Contract

- `Dockerfile` is a standard OCI image on `python:3.14-slim` with a pinned multi-stage uv source. It copies `pyproject.toml`/`uv.lock` first for caching, installs the locked production extra (`uv sync --locked --no-dev --extra production`), copies the app, runs build-time `collectstatic --noinput` under production settings with build-only placeholder env values, and sets `ENV DJANGO_SETTINGS_MODULE=config.settings.production` so the runtime defaults to production settings.
- `entrypoint.sh` runs `python manage.py migrate --noinput` then `python manage.py createcachetable`, then `exec gunicorn config.wsgi:application --bind 0.0.0.0:${PORT:-8000}`. A failed migration or cache-table step stops before gunicorn starts. `seed_hplc_data` is always a manual one-time command, never automatic.
- `compose.yaml` builds the local image from the repository root, loads `.env`, passes `PORT`, and publishes the matching port. It assumes a reachable PostgreSQL database and a single container instance; multi-replica migration races are a known caveat for future scaling.
- WhiteNoise serves compressed manifest static assets from the application image; no external static host or sidecar web server is required. Local development keeps the normal staticfiles behavior.
- Active docs: `README.md` is the developer/operator guide, `OPS_PLAYBOOK.md` is the operations runbook. Use `scripts/live_probe.py` (stdlib-only, `CHEMICALLY_PROBE_BASE_URL` override) manually against a seeded deployment; it is not part of CI. The probe reports HTTP 201 (Run recorded; API response status "score recorded") versus the signed-cookie HTTP 400 `session_key` shape as "Result token accepted; Run not persisted under signed-cookie sessions".
- The following follow-ups are deferred (not implemented here): hosting selection and deployment adapters/workflow, TLS/reverse-proxy choices and DNS cutover, deployment secrets layout, managed PostgreSQL/database provider setup and data migration, live AWS resource teardown, and backups/monitoring/alerting/multi-replica migration orchestration.

## Architecture

```
apps/
  chemistry_calculators/      # Original Django app — chemistry calculators
    calculations/             # Engine: MolecularWeight, Reaction, Dilution, Equilibria
      units.py                # Pint unit helpers (moved here from utils/)
    utils/                    # Session persistence helpers
    forms.py, views.py, urls.py
  hplc_simulator/             # HPLC chromatography simulator (has real DB models)
    models.py                 # Analyte, Level, UserScore, LevelProgress
    simulation/engine.py      # LSS model, gradient elution, van Deemter, EMG peaks
    serializers.py            # DRF serializers
    views.py                  # TemplateViews + DRF APIViews
    management/commands/      # seed_hplc_data
    SCIENTIFIC_LOGIC.md       # Physical constraints — DO NOT violate
    tests/
  chemically/                 # Non-app package on sys.path
    context_processors.py     # Injects previous_substances into templates
config/                       # Django project config
  settings/                   # base.py, development.py, production.py, ci.py, testing.py
  urls.py                     # Includes chemistry_calculators (root) + hplc_simulator (/hplc/)
Dockerfile                    # Portable multi-stage container image
compose.yaml                  # Single-service local Docker Compose definition
entrypoint.sh                 # Startup migrate + createcachetable + gunicorn exec
scripts/live_probe.py         # Manual stdlib-only live smoke probe
static/                       # Static source assets collected into staticfiles/ by build-time collectstatic
templates/                    # Project-level templates
tests/                        # chemistry_calculators, hplc_simulator, and contract guard tests
```

- `base.py` adds `apps/` and `chemically/` to `sys.path` so imports work as `chemistry_calculators` and `hplc_simulator`.
- **HPLC simulator is the first app with real database models.** `migrate` creates Analyte, Level, UserScore, LevelProgress tables; `createcachetable` creates the database cache table used by DRF scoped throttles.
- DRF is used for the HPLC simulator API (`/hplc/api/*`). Webapp remains server-rendered.
- No Celery, no Redis. App is server-rendered Django with Bootstrap 5.3.
- When a refactor moves a function or helper out of a module, update callers and imports to the new owner instead of re-exporting the old name from the old module; module-qualified imports (for example `from . import pressure`) avoid re-exposing moved symbols as attributes of the importing module and keep seam-guard tests passing. See `docs/adr/0001-framework-free-seams.md`.

## Key Libraries

| Library | Purpose |
|---------|---------|
| ChemPy  | Chemical formula parsing, reaction balancing, equilibria (EqSystem) |
| Pint    | Unit-safe arithmetic (concentration/volume) |
| MathJax 3 | Browser-side LaTeX rendering |
| WhiteNoise | Compressed manifest static file serving from the app/container |
| DRF (djangorestframework) | HPLC simulator API endpoints |
| numpy + scipy | HPLC simulation engine (chromatogram generation) |
| dj-database-url + psycopg2-binary | Generic PostgreSQL `DATABASE_URL` configuration (production extra) |
| gunicorn | Production WSGI server (production extra) |

## Conventions

- uv: dependencies are declared in `pyproject.toml` (base project dependencies, the `production` extra, and the `dev` group) and pinned in the committed universal `uv.lock`. Run commands through `uv run ...`; `uv sync` creates and manages `.venv`.
- Ruff: config in `pyproject.toml`, targets Python 3.14, max line length 88, selects E/W/F, ignores E203/W503 (Black-compatible)
- ty: config in `pyproject.toml`, targets Python 3.14, checks apps/chemically/config/scripts/tests/manage.py with the same exclusions as ruff; errors block, warnings remain visible but non-blocking
- pre-commit: root `.pre-commit-config.yaml` holds local `language: system` hooks: commit-stage `ruff check` on staged Python files, whole-project `ty check` with `pass_filenames: false`, and a `commit-msg` guard (`scripts/check_commit_message.py`) that rejects Claude/Anthropic attribution trailers; local-only fast guard, not run by CI. Do not bypass with `--no-verify`.
- Python 3.14 in CI
- CI is checks-only: `.github/workflows/ci.yml` runs parallel lint (ruff), typecheck (ty), test (deploy checks under `config.settings.ci`, missing-migration check, pytest with a 90% scoped coverage floor), and security-scan (ephemeral lock export, blocking pinned pip-audit, advisory safety). It never builds/pushes images, deploys, runs the live probe, or uses cloud credentials. Allowlisted read-only security workflows (CodeQL, dependency review, gitleaks, OpenSSF Scorecard) may run alongside it under the same read-only/no-deploy contract.
- Tests use `pytest-django` with Django `SimpleTestCase` (no database) or `TestCase` (database) classes, including new tests for pure calculation modules; do not add pytest-style test functions or `@pytest.mark.parametrize`. Existing pytest-style tests in a file you expand (for example `tests/chemistry_calculators/test_equations.py`) are legacy: convert them to class-based tests rather than copying their style.
- Domain terms and avoided synonyms live in `GLOSSARY.md`; use them in module and API names, and update the glossary when a term is resolved. Record hard-to-reverse architectural decisions as short ADRs in `docs/adr/` (create lazily when the first decision qualifies).
- Session stores substance history and calculator form state; production uses signed-cookie sessions and database-backed DRF throttle state.
- Templates live in `templates/chemistry_calculators/` and `templates/hplc_simulator/` (project-level `TEMPLATES.DIRS`)
- HPLC simulator has a `SCIENTIFIC_LOGIC.md` documenting physical invariants — any changes to the simulation engine must respect these constraints

## Agent / PR readiness gate

- **Canonical gate:** Before pushing or opening/updating a PR, run `./scripts/pr_readiness_gate.sh` on the exact branch tip. It mirrors blocking CI (ruff, ty, deploy check, missing-migrations check, pytest coverage scope, security scan).
- **Rerun required:** Run it again after every rebase/conflict resolution and for every stacked PR branch tip you push.
- **No bypass:** Do not use `--no-verify` to bypass local hooks. Pre-commit is a fast local guard; this script and CI are the blocking gates.
- **CI backstop:** `.github/workflows/ci.yml` is the authoritative blocker. If CI and local differ, fix the failure and rerun the gate.

## Agent Conduct

- **No AI authorship attribution**: Never add Claude Code, Claude, Anthropic, or other AI-agent attribution lines or trailers (for example `Co-authored-by: Claude ... <noreply@anthropic.com>` or "Generated with Claude Code") to commit messages. The `commit-msg` hook enforces this; fix the message, do not bypass with `--no-verify`.
- **Branch guard**: Before committing to any pre-existing branch (`main`, `eb`, or any branch that already exists before the current session), ask the user to confirm the target branch. Use worktrees (`createworktree`) for new feature branches.
