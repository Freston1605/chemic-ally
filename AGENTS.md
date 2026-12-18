# AGENTS.md — ChemicAlly

## Project

Django 5.2 web app providing chemistry calculators (molecular weight, reaction balancing, dilution, equilibria) and an HPLC chromatography simulator. Deployed on AWS Lambda (container image, Python 3.14) behind CloudFront. Domain: chemic-ally.xyz.

## Commands

```bash
# Setup (uv sync creates and manages .venv from pyproject.toml + uv.lock)
uv sync
cp .env.example .env          # set SECRET_KEY at minimum

# Migrate and seed HPLC simulator data
uv run python manage.py migrate      # creates HPLC simulator tables + Django framework tables
uv run python manage.py createcachetable  # creates the Django cache table (M006/S02: the DB-backed cache the DRF throttles use)
uv run python manage.py seed_hplc_data   # required after first migrate or new migrations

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
uv run python manage.py test chemistry_calculators   # local-only Django runner, chemistry_calculators only (no HPLC tests)

# CI order: parallel lint (ruff + cfn-lint) / test (deploy checks, missing-migration check, pytest) / typecheck (ty) / security scan → Docker build → SAM deploy
```

Pre-commit hooks are a local-only developer convenience: `.pre-commit-config.yaml` defines commit-stage `language: system` hooks that run `ruff check --fix` on staged files and whole-project `ty check` using the pinned tools in your development environment. CI runs the direct pinned `ruff check .` and `ty check` commands and does not execute or validate the hooks.

## Settings

- `config/settings/base.py` — shared config. Loads `.env` via `python-dotenv`. Adds `rest_framework` and `hplc_simulator` to INSTALLED_APPS.
- `config/settings/development.py` — SQLite, DEBUG=True, local file storage.
- `config/settings/production.py` — PostgreSQL (RDS env vars), S3 storage, strict HTTPS, `CONN_MAX_AGE=0` (Lambda-compatible). **Raises `ImproperlyConfigured** if required env vars are missing. Uses `ALLOWED_HOSTS` from env var.
- `config/asgi.py` — ASGI application with Mangum handler for Lambda (`handler = Mangum(application)`).
- `manage.py` defaults to `config.settings.development`.
- `pytest.ini` also uses `config.settings.development`.
- Lambda sets `DJANGO_SETTINGS_MODULE=config.settings.production`.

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
  chemically/                   # Non-app package on sys.path
    context_processors.py       # Injects previous_substances into templates
config/                       # Django project config
  settings/                   # base.py, development.py, production.py
  storage_backends.py         # StaticStorage (public) + MediaStorage (signed URLs)
  urls.py                     # Includes chemistry_calculators (root) + hplc_simulator (/hplc/)
tests/
  chemistry_calculators/      # chemistry_calculators tests
  hplc_simulator/             # hplc_simulator tests (engine, models, validation)
```

- `base.py` adds `apps/` and `chemically/` to `sys.path` so imports work as `chemistry_calculators` and `hplc_simulator`.
- **HPLC simulator is the first app with real database models.** `uv run python manage.py migrate` is no longer a no-op — it creates Analyte, Level, UserScore, LevelProgress tables.
- DRF is used for the HPLC simulator API (`/hplc/api/*`). Webapp remains server-rendered.
- No Celery, no Redis. App is server-rendered Django with Bootstrap 5.3.

## Key Libraries

| Library | Purpose |
|---------|---------|
| ChemPy  | Chemical formula parsing, reaction balancing, equilibria (EqSystem) |
| Pint    | Unit-safe arithmetic (concentration/volume) |
| MathJax 3 | Browser-side LaTeX rendering |
| django-storages + boto3 | S3 static/media in production |
| DRF (djangorestframework) | HPLC simulator API endpoints |
| numpy + scipy | HPLC simulation engine (chromatogram generation) |

## Deploy (AWS Lambda + CloudFront)

- **Compute:** Lambda (container image, 1024MB, 30s timeout, Python 3.14) via Mangum ASGI adapter. Region: us-east-2.
- **Deploy branch:** `main`
- **CI/CD pipeline** (`.github/workflows/deploy.yml`): push to `main` → parallel lint (ruff + cfn-lint) / test (deploy checks, missing-migration check, pytest) / typecheck (ty) / security scan (pip-audit, safety) → Docker build/push to ECR → SAM deploy
- Manual fallback: `docker build && docker push && sam deploy` (see OPS_PLAYBOOK.md)
- **Infrastructure:** managed via SAM (`template.yaml`): Lambda + Function URL + CloudFront + ACM + Route 53
- Production requires RDS env vars (`RDS_DB_NAME`, `RDS_HOSTNAME`, etc.) set as Lambda environment variables
- S3 access: Lambda execution role grants S3 access to the `chemically-env` bucket
- **OPS_PLAYBOOK.md** at repo root has full infrastructure runbook: AWS resource inventory, secrets matrix, disaster recovery, rollback procedures, security hardening priorities

## Conventions

- uv: dependencies are declared in `pyproject.toml` (base project dependencies, `lambda`/`production` extras, and the `dev` group) and pinned in the committed universal `uv.lock`. Run commands through `uv run ...`; `uv sync` creates and manages `.venv`.
- Ruff: config in `pyproject.toml`, targets Python 3.14, max line length 88, selects E/W/F, ignores E203/W503 (Black-compatible)
- ty: config in `pyproject.toml`, targets Python 3.14, checks apps/chemically/config/scripts/tests/manage.py with the same exclusions as ruff; errors block, warnings remain visible but non-blocking
- pre-commit: root `.pre-commit-config.yaml` holds local `language: system` commit-stage hooks (`ruff check --fix` on staged files, whole-project `ty check` with `pass_filenames: false`); local-only convenience, not run by CI
- Python 3.14 in CI
- Tests use `pytest-django` with Django `TestCase` classes (not pytest-style functions)
- Session stores substance history and calculator form state
- Templates live in `templates/chemistry_calculators/` and `templates/hplc_simulator/` (project-level `TEMPLATES.DIRS`)
- HPLC simulator has a `SCIENTIFIC_LOGIC.md` documenting physical invariants — any changes to the simulation engine must respect these constraints

## Agent Conduct

- **Branch guard**: Before committing to any pre-existing branch (`main`, `eb`, or any branch that already exists before the current session), ask the user to confirm the target branch. Use worktrees (`createworktree`) for new feature branches.
