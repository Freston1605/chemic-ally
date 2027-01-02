# ChemicAlly

ChemicAlly is a web platform designed to facilitate quick and efficient calculations in the field of chemistry and related disciplines. The platform serves chemists and other professionals, providing tools for essential calculations in various chemical procedures. ChemicAlly acts as a client for the ChemPy library, leveraging its capabilities to deliver precise and reliable solutions.

## Table of Contents

- [Features](#features)
- [Tech Stack](#tech-stack)
- [Project Structure](#project-structure)
- [Getting Started](#getting-started)
- [Environment Variables](#environment-variables)
- [Portable Container and Docker Compose](#portable-container-and-docker-compose)
- [Continuous Integration](#continuous-integration)
- [Live Production Probe (Manual)](#live-production-probe-manual)
- [Deferred Follow-ups](#deferred-follow-ups)

## Features

- **Molecular Weight Calculator** — Calculate molecular weights of one or more chemical compounds by entering their formulas (e.g., `NH4+ CO2 H2O`). Results are displayed alongside each formula.

- **Chemical Reaction Balancer** — Balance the stoichiometry of any chemical reaction. The balanced equation is rendered as LaTeX via MathJax, with support for both reversible and irreversible reactions.

- **Dilution Calculator** — Perform **C₁V₁ = C₂V₂** dilution calculations. Provide any three of the four variables (initial concentration, initial volume, final concentration, final volume) and the missing value is computed automatically. Supports unit-aware arithmetic via **Pint** (mol/L, mmol/L, mL, L, etc.) and optionally calculates the required solute mass when a molecular weight or chemical formula is supplied.

- **Dashboard** — Consolidated single-page interface that combines all three calculators. Results and form values persist across requests via the user session. Includes a "Use MW" button to copy a molecular weight result directly into the dilution calculator.

- **Substance History** — Previously entered chemical formulas are stored in the session and accessible across pages, making re-use of common substances quick.

- **HPLC Chromatography Simulator** — Server-rendered simulator and API (`/hplc/`) backed by PostgreSQL: simulate Runs with a server-signed Result token, record Runs, compute Scores, and persist level progress. The database-driven levels API returns 200 JSON for a seeded database.

- **Dark Mode** — Modern dark-themed UI built with **Bootstrap 5.3**.

- **LaTeX Rendering** — Balanced equations and other chemical expressions are rendered beautifully with **MathJax 3**.

- **Integration with ChemPy** — Utilizes the powerful ChemPy library for molecular parsing and stoichiometric balancing, ensuring accurate and reliable results.

## Tech Stack

| Technology     | Role                                    |
| -------------- | --------------------------------------- |
| Python 3.15 / Django 5.2 | Web framework                  |
| Bootstrap 5.3  | Front-end UI / responsive design        |
| ChemPy         | Chemical formula parsing & balancing    |
| Pint           | Unit-safe arithmetic (concentration/volume) |
| MathJax 3      | LaTeX rendering in the browser          |
| WhiteNoise     | Compressed manifest static file serving |
| Gunicorn       | Production WSGI server (`production` extra) |
| PostgreSQL via `dj-database-url` | Production database (`DATABASE_URL`) |
| DRF (djangorestframework) | HPLC simulator API endpoints |
| numpy + scipy  | HPLC simulation engine (chromatogram generation) |

ChemicAlly is packaged as one **provider-neutral portable container**. Production configuration is entirely environment-based, so the same image can run on a VPS, a PaaS, a serverless container host, or any Docker host with PostgreSQL.

## Project Structure

```
chemic-ally/
├── pyproject.toml          # uv project manifest (deps, production extra, dev group, ruff/ty config)
├── uv.lock                 # Committed universal lockfile
├── Dockerfile              # Portable multi-stage image (python:3.15-slim + pinned uv)
├── compose.yaml            # Single-service Docker Compose definition
├── entrypoint.sh           # Container startup: migrate, createcachetable, exec gunicorn
├── .env.example            # Generic environment variable template
├── scripts/
│   └── live_probe.py       # Manual stdlib-only live production smoke probe
├── apps/chemistry_calculators/ # Main Django application
│   ├── calculations/       # Calculation engine (MolecularWeight, Reaction, Dilution)
│   ├── utils/              # Utility helpers (session persistence, etc.)
│   ├── forms.py            # Django forms (MolecularFormula, ChemicalReaction, Solution)
│   ├── models.py           # Placeholder (no database models yet)
│   ├── urls.py             # URL routing for chemistry_calculators
│   └── views.py            # Class-based views for all calculators + dashboard
├── apps/hplc_simulator/    # HPLC simulator app (models, DRF API, simulation engine)
├── config/                 # Django project configuration
│   ├── settings/           # base.py, development.py, production.py, ci.py, testing.py
│   └── urls.py             # Root URL configuration
├── chemically/             # Additional project-level modules
├── templates/              # Project-level templates for calculators and HPLC simulator
├── static/                 # Static source assets (CSS, JS) collected into staticfiles/ at image build time
├── media/                  # Local media directory (no external upload storage required)
├── tests/                  # Test suite, including repository contract guards
├── manage.py               # Django management script
└── OPS_PLAYBOOK.md         # Operations runbook for the portable container
```

## Getting Started

To run the project on your machine, follow the steps below. All project commands run through `uv run ...`, so they use the synchronized `.venv`.

### Prerequisites

1. **Python 3.15:**
   - ChemicAlly targets Python 3.15 (`>=3.15,<3.16`). You can download it from [Python's official website](https://www.python.org/downloads/).

2. **uv:**
   - Install [uv](https://docs.astral.sh/uv/). `uv sync` creates and manages the project's `.venv` from `pyproject.toml` and `uv.lock`; no manual virtual environment setup is needed.
   - `uv.lock` is the committed dependency source of truth and stays universal across environments.

3. **Docker and Docker Compose (optional, for running the portable container locally):**
   - A reachable PostgreSQL database is required when running under production settings (`config.settings.production`). Local `manage.py` development defaults to SQLite.

### Running the Django Project Locally

1. **Clone the Repository:**

   ```bash
   git clone https://github.com/Freston1605/chemic-ally
   cd chemic-ally
   ```

2. **Install Dependencies:**

   ```bash
   uv sync
   ```

   This creates/updates `.venv` from `pyproject.toml` and `uv.lock`, including the `dev` dependency group.

3. **Create `.env`:**

   ```bash
   cp .env.example .env
   ```

   Set `SECRET_KEY` at minimum for local work; the production container also requires `DATABASE_URL` pointing at a reachable PostgreSQL database. `config.settings.development` seeds an obviously fake local key if none is supplied and uses SQLite (`db.sqlite3`).

4. **Run Database Migrations, Create the Cache Table, and Seed HPLC Data:**

   ```bash
   uv run python manage.py migrate
   uv run python manage.py createcachetable
   uv run python manage.py seed_hplc_data
   ```

   `migrate` creates the HPLC simulator tables and Django framework tables. `createcachetable` creates the database cache table used by the DRF scoped throttles. `seed_hplc_data` is a manual one-time command needed after the first migrate or new seed migrations; routine container restarts never run it automatically.

5. **Create a Superuser (Optional):**
   - If you need access to the Django Admin:

     ```bash
     uv run python manage.py createsuperuser
     ```

6. **Run the Development Server:**

   ```bash
   uv run python manage.py runserver
   ```

7. **Access the Application:**
   - Open your web browser and go to <http://localhost:8000>.

### Additional Local Notes

- **Django Settings:**
  - `config/settings/base.py` — shared config; requires `SECRET_KEY` (fails fast with `ImproperlyConfigured`) and loads the project-root `.env` without overriding existing environment variables.
  - `config/settings/development.py` — local SQLite, `DEBUG=True`, local staticfiles storage.
  - `config/settings/production.py` — production defaults: `DEBUG=False` (hardcoded), `DATABASE_URL` PostgreSQL parsing with `CONN_MAX_AGE=0`, WhiteNoise middleware/storage, HTTPS/HSTS/secure cookies, proxy scheme header, environment-configurable hosts, CSRF origins, and throttle rates.
  - `config/settings/ci.py` — CI-only deploy-check/dummy-database settings; never deployed.
  - The container image defaults to `config.settings.production` (`Dockerfile` sets `ENV DJANGO_SETTINGS_MODULE=config.settings.production`, and `compose.yaml` sets it explicitly), so operators do not need to supply it. `manage.py` and `config/wsgi.py` default to `config.settings.development`; `config/asgi.py` defaults to `config.settings.production`. Set `DJANGO_SETTINGS_MODULE` only to override the selected module explicitly.

- **Static Files:**
  - In production, WhiteNoise serves compressed manifest static files from the application image. The `Dockerfile` runs `collectstatic --noinput` at build time with production settings and build-only placeholder environment values, so no build-time secrets or external file host are needed.
  - Local development keeps the standard staticfiles behavior. You can still run `uv run python manage.py collectstatic --noinput` manually if desired.

- **Logging:**
  - Logs are written to stdout/stderr via a console handler and are visible in the terminal (development) or container logs (`docker compose logs -f web`).

## Environment Variables

ChemicAlly's production contract is provider-neutral and entirely environment-based. `.env.example` is the generic template; copy it to `.env` and fill in values for your host. Never commit `.env`.

### Required in Production

| Variable | Description |
|---|---|
| `SECRET_KEY` | Django's secret key for cryptographic signing (sessions, CSRF, Result tokens). Missing or blank fails fast with `ImproperlyConfigured`. |
| `DATABASE_URL` | PostgreSQL connection URL, e.g. `postgresql://user:password@host:5432/chemically`. Parsed by `dj-database-url` with `CONN_MAX_AGE=0`; missing, blank, or non-PostgreSQL URLs fail fast with `ImproperlyConfigured`. A reachable database is required for migrations, cache-table bootstrap, seed data, and HPLC API/Run recording persistence. |

### Optional Deployment Knobs

| Variable | Default / Behavior |
|---|---|
| `ALLOWED_HOSTS` | Space-separated hosts; production default `.chemic-ally.xyz` plus the base loopback entries (`localhost`, `127.0.0.1`). |
| `CSRF_TRUSTED_ORIGINS` | Space/comma-separated HTTPS origins; production default `https://chemic-ally.xyz https://www.chemic-ally.xyz`. |
| `PORT` | Port gunicorn binds on `0.0.0.0` in the container; default `8000`. Compose maps `${PORT:-8000}` on both sides. |
| `THROTTLE_RATE_SIMULATE` | DRF simulate throttle rate (requests/period), default `60/min`. Malformed values fail production boot fast. |
| `THROTTLE_RATE_SCORES` | DRF scores throttle rate (requests/period), default `30/min`. Malformed values fail production boot fast. |
| `DJANGO_SETTINGS_MODULE` | Container image and `compose.yaml` default to `config.settings.production`; local `manage.py`/`config/wsgi.py` default to `config.settings.development`, while `config/asgi.py` defaults to `config.settings.production`. Override only when intentionally selecting another settings module. |

`DEBUG` is not an environment variable: `config.settings.production` hardcodes `DEBUG=False` and `config.settings.development` hardcodes `DEBUG=True`.

Local development uses SQLite via `config.settings.development`; the portable container requires a reachable PostgreSQL database for the HPLC simulator and throttles. Signed-cookie sessions keep calculator requests database-free, while the HPLC API, Run recording, cache table, and throttle state use the configured database. The database cache table uses the existing configured database (shared across workers) and is created idempotently at container startup.

## Portable Container and Docker Compose

The container contract is deliberately host-agnostic:

- **Build:** `Dockerfile` uses `python:3.15-slim` with a pinned multi-stage uv binary, copies `pyproject.toml`/`uv.lock` before app source for layer caching, installs only the locked production extra with `uv sync --locked --no-dev --extra production`, then runs `collectstatic --noinput` under `config.settings.production` with build-only placeholder values.
- **Startup:** `entrypoint.sh` runs `python manage.py migrate --noinput` then `python manage.py createcachetable` idempotently before `exec gunicorn config.wsgi:application --bind 0.0.0.0:${PORT:-8000}`. If a bootstrap command fails, the container exits non-zero before gunicorn starts. `seed_hplc_data` is never automatic.
- **Static assets:** WhiteNoise serves collected, compressed, manifest-versioned assets from the image; no CDN or sidecar web server is required.
- **Scaling caveat:** startup migrations and cache-table creation assume a single container instance. Multi-replica migration races are a documented caveat for future scaling work.

### Build and Run with Docker

```bash
cp .env.example .env   # set SECRET_KEY and DATABASE_URL (reachable PostgreSQL)
docker build -t chemically .
docker run --env-file .env -p 8000:8000 -e PORT=8000 chemically
```

Then seed HPLC data once in the running standalone container:

```bash
docker exec <container> python manage.py seed_hplc_data
```

If you are using Docker Compose, use `docker compose exec web python manage.py seed_hplc_data` instead.

### Run with Docker Compose

`compose.yaml` defines a single `web` service that builds from the repository root, loads `.env`, passes `PORT` (default `8000`), publishes `${PORT:-8000}:${PORT:-8000}`, and restarts unless stopped. It assumes you provide a reachable PostgreSQL `DATABASE_URL`; no database container is bundled.

```bash
cp .env.example .env   # set SECRET_KEY and DATABASE_URL
docker compose up --build -d
docker compose exec web python manage.py seed_hplc_data   # once after first start
docker compose logs -f web
docker compose down
```

Custom ports work on both sides, for example `PORT=8080 docker compose up --build -d`.

### Manual Deployment Notes

Any host that runs a container and can reach PostgreSQL works: run the image with the environment variables above (the image already defaults to `config.settings.production`), route HTTP traffic to `PORT`, and terminate TLS at the host/reverse proxy while forwarding the original scheme in `X-Forwarded-Proto`. Production enables HTTPS redirect, HSTS, secure cookies, and the proxy scheme header. No provider-specific deployment adapter or workflow is included in this repository.

## Continuous Integration

Automated checks run via the checks-only GitHub Actions workflow `.github/workflows/ci.yml`, triggered on pull requests and pushes to `main` with concurrency cancellation for superseded runs. Allowlisted read-only security workflows (CodeQL, dependency review, gitleaks, OpenSSF Scorecard) may run alongside it; they never build, deploy, or use cloud credentials. CI installs dependencies from `uv.lock`: lint, typecheck, and test jobs use locked `uv sync --locked` and run commands through `uv run --locked`; the security scan exports an ephemeral production requirement set with `uv export --locked` and runs its scan tools through `uv tool run`. Parallel independent jobs are:

- **Lint:** `uv run --locked ruff check .`
- **typecheck:** `uv run --locked ty check`
- **Test:** copies `.env.example` to `.env`, runs Django deploy checks under `config.settings.ci` (`uv run --locked python manage.py check --deploy --fail-level WARNING`), runs the missing-migration check (`uv run --locked python manage.py makemigrations --check --dry-run`), and runs pytest with scoped coverage (`--cov=hplc_simulator.views --cov=hplc_simulator.serializers --cov=hplc_simulator.exceptions --cov-report=term-missing --cov-fail-under=90`).
- **Security Scan:** exports an ephemeral production dependency set from the lockfile (`uv export --locked --no-dev --extra production --no-hashes --no-emit-project`), runs blocking exact-pinned `pip-audit` via `uv tool run` with the documented unfixable Pillow advisory ignore (`CVE-2026-137940`), runs advisory unpinned `safety`, and uploads `security-scan-results`.

CI never builds or pushes container images, never deploys, never runs the live production probe, and requires no cloud credentials. The security scan audits the production ship set rather than development tools; `pip-audit` is the blocking dependency gate and `safety` is advisory only.

### Local Quality Gates and pre-commit Hooks

The repository ships local commit-stage hooks for ruff and ty in `.pre-commit-config.yaml`. They are a local-only developer convenience: CI runs the direct pinned `ruff check .` and `ty check` commands and does not execute or validate the hooks. Hook tool versions come from your synchronized uv environment (`language: system`), matching the exact pins in `pyproject.toml`'s `dev` dependency group and locked in `uv.lock`.

```bash
uv sync                              # create/update .venv from pyproject.toml + uv.lock
uv run pre-commit install            # install the commit-stage git hooks once
uv run pre-commit run --all-files    # run hooks across the whole repository

uv run ruff check .                  # direct lint command (same as CI)
uv run ty check                      # direct type-check command (same as CI)
uv run pytest -v                     # run the test suite in the uv-managed environment
```

Before pushing or opening/updating a pull request, run the canonical readiness gate on the exact branch tip: `./scripts/pr_readiness_gate.sh`. It mirrors the blocking CI checks and additionally runs `scripts/check_test_style.py`, which rejects module-level pytest test functions and `pytest.mark.parametrize` decorators outside the frozen legacy allowlist.

## Live Production Probe (Manual)

`scripts/live_probe.py` is a stdlib-only smoke test for any deployed URL. It is not wired into CI and should be run manually after a deployment to a real, seeded PostgreSQL database. Point it at any host with `CHEMICALLY_PROBE_BASE_URL` (defaults to `https://chemic-ally.xyz`):

```bash
uv run python scripts/live_probe.py
CHEMICALLY_PROBE_BASE_URL=https://your-host.example uv run python scripts/live_probe.py
```

The probe checks the apex and `/hplc/` pages, the DB-backed `/hplc/api/levels/` endpoint (expects HTTP 200 JSON with a usable active level id; a 503 or unseeded database is a failure, not a skip), calculator form round trips with CSRF tokens, and the Result-token flow: simulate returns a server-signed Result token; submitting it through Run recording yields HTTP 201 (Run recorded; API response status "score recorded") when the Run is persisted, or under the production signed-cookie sessions the Result token is accepted but HTTP 400 `session_key` validation means the Run is not persisted (reported truthfully, never claimed as recorded); a tampered Result token is refused with the uniform non-disclosing 400. Each check prints PASS/FAIL with the observed outcome and the process exits non-zero on any failure.

## Deferred Follow-ups

This repository intentionally stops at the provider-neutral container/environment contract and checks-only CI. The following remain deferred until a host is chosen:

- Hosting selection and deployment adapters/workflow (CI does not deploy).
- TLS/reverse-proxy choices and DNS cutover.
- Deployment secrets layout and host secret storage.
- Managed PostgreSQL/database provider setup, production data migration, and backups.
- Live AWS resource teardown and account cleanup.
- Monitoring/alerting, uptime probes, logging infrastructure, and multi-replica migration orchestration.
