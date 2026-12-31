# OPS_PLAYBOOK.md — ChemicAlly Operations Runbook

> **Purpose:** Operate ChemicAlly as a provider-neutral portable container with environment-based configuration and checks-only CI.
>
> **Last updated:** 2026-12-31

---

## 1. Scope and Runtime Architecture

ChemicAlly is one portable container built from the repository `Dockerfile` using `python:3.15-slim` plus a pinned multi-stage uv source. Production configuration is provider-neutral: required `SECRET_KEY` and PostgreSQL `DATABASE_URL` plus optional deployment knobs (`ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS`, `PORT`, and throttle-rate overrides).

**Pipeline flow:** pull request or push to `main` → checks-only GitHub Actions CI. CI has no image build, no registry push, no deploy job, no live-probe job, and no cloud credentials.

### Environment Matrix

| Environment | Branch / Trigger | Settings Module | Database | How it runs |
|---|---|---|---|---|
| **Local Dev** | Any feature branch | `config.settings.development` | SQLite (`db.sqlite3`) | `uv run python manage.py runserver` |
| **CI** | PR / push to `main` | `config.settings.ci` for deploy and missing-migration checks; `config.settings.development` for pytest | Dummy backend for deploy/migration checks; SQLite for pytest | `.github/workflows/ci.yml` checks only |
| **Production / Container** | Any chosen host (manual today) | `config.settings.production` | PostgreSQL via `DATABASE_URL` | Container entrypoint → gunicorn on `PORT` (default `8000`) |

### Container and Startup Contract

- `Dockerfile` copies `pyproject.toml` and `uv.lock` before application source, installs the locked production extra with `uv sync --locked --no-dev --extra production`, copies the app, runs build-time `collectstatic --noinput` under `config.settings.production` with build-only placeholder environment values, and sets `ENV DJANGO_SETTINGS_MODULE=config.settings.production` so entrypoint/gunicorn default to production settings without operator input.
- Production static assets are served by WhiteNoise using compressed manifest storage from the application image. No external static host, CDN, or sidecar web server is required.
- `entrypoint.sh` runs migrations (`migrate --noinput`) and then creates the database cache table (`createcachetable`) idempotently before replacing itself with gunicorn bound to `0.0.0.0:${PORT:-8000}`. If a migration or cache-table step fails, the container exits non-zero before gunicorn starts, so traffic is never served against an incompatible or cache-less schema.
- `seed_hplc_data` is a manual one-time command after the first deployment or new seed migrations. It never runs automatically on restart.
- `compose.yaml` defines a single `web` service (build context `.`, env file `.env`, `PORT=${PORT:-8000}`, matching published port). It requires a reachable PostgreSQL `DATABASE_URL` and assumes a single container instance; multi-replica migration races are a documented caveat for future scaling work.
- Production keeps `CONN_MAX_AGE=0` for scale-to-zero/free-tier safety, signed-cookie sessions for database-free calculators, and database-backed DRF scoped throttles (cache table created at startup).

## 2. Environment Variables and Configuration

No deployment secrets are committed to the repository and CI uses no repository secrets. Supply runtime values through the host environment or an untracked `.env` file for Docker Compose. Secret storage/file layout and provider secret managers are deferred follow-ups.

### Required in Production

| Variable | Behavior |
|---|---|
| `SECRET_KEY` | Required; missing or blank fails production boot fast with `ImproperlyConfigured`. Signs sessions, CSRF tokens, and Result tokens. |
| `DATABASE_URL` | Required; missing or blank fails production boot fast with `ImproperlyConfigured`. PostgreSQL connection URL parsed by `dj-database-url` with `CONN_MAX_AGE=0`; URL options cannot raise `CONN_MAX_AGE` above 0. A reachable database is required for migrations, cache table, seed data, HPLC API/Run recording persistence, and throttle state. |

### Optional Deployment Knobs

| Variable | Default | Notes |
|---|---|---|
| `ALLOWED_HOSTS` | `.chemic-ally.xyz` (plus base localhost entries) | Space-separated host list; configure for the chosen domain. |
| `CSRF_TRUSTED_ORIGINS` | `https://chemic-ally.xyz https://www.chemic-ally.xyz` | Space/comma-separated trusted HTTPS origins. |
| `PORT` | `8000` | Port gunicorn binds on `0.0.0.0` in the container; Compose publishes `${PORT:-8000}:${PORT:-8000}`. |
| `THROTTLE_RATE_SIMULATE` | `60/min` | DRF simulate throttle rate (`<requests>/<period>`). Malformed values fail boot fast. |
| `THROTTLE_RATE_SCORES` | `30/min` | DRF scores throttle rate (`<requests>/<period>`). Malformed values fail boot fast. |
| `DJANGO_SETTINGS_MODULE` | `config.settings.production` in the image/Compose | Defaulted by `Dockerfile` `ENV` and set explicitly in `compose.yaml`; local `manage.py` defaults to `config.settings.development`. Override only to intentionally select another settings module. |

Local development continues to use SQLite through `config.settings.development`. Production uses PostgreSQL and `config.settings.production`. If `.env` is used, keep it out of version control; `.env.example` is the generic template only.

## 3. Local Development and Quality Gates

Setup uses `uv sync` (creates and manages `.venv` from `pyproject.toml` and the committed `uv.lock`); no manual virtual environment setup is needed.

```bash
uv sync
cp .env.example .env
uv run python manage.py migrate
uv run python manage.py createcachetable
uv run python manage.py seed_hplc_data
uv run python manage.py runserver
```

Local quality gates and local pre-commit hooks are a local-only developer convenience; CI runs the direct pinned commands and does not execute hooks. `.pre-commit-config.yaml` holds `language: system` commit-stage hooks using the synchronized tool pins.

```bash
uv sync --locked
uv run pre-commit install
uv run pre-commit run --all-files
uv run ruff check .
uv run ty check
uv run pytest -v
```

### Checks-only CI Gates

The checks-only workflow `.github/workflows/ci.yml` triggers on pull requests and pushes to `main` with concurrency cancellation. Allowlisted read-only security workflows (CodeQL, dependency review, gitleaks, OpenSSF Scorecard) may run alongside it and never build, deploy, or use cloud credentials. Its independent jobs run in parallel with pinned Python 3.15 and pinned uv: lint, typecheck, and test use locked sync (`uv sync --locked` / `uv run --locked`); Security Scan uses `uv export --locked` and `uv tool run`.

CI pipeline order (parallel jobs): Lint (ruff), Typecheck (ty), Test (deploy checks, missing-migration check, pytest with scoped coverage), Security Scan (ephemeral production export, blocking pip-audit, advisory safety).

- **Lint:** `uv run --locked ruff check .`
- **Typecheck:** `uv run --locked ty check`
- **Test:** deploys checks under `config.settings.ci` with `uv run --locked python manage.py check --deploy --fail-level WARNING`; missing-migration check with `uv run --locked python manage.py makemigrations --check --dry-run`; full pytest suite with scoped coverage (`hplc_simulator.views`, `hplc_simulator.serializers`, `hplc_simulator.exceptions`) and a 90% floor.
- **Security Scan:** exports the locked production ship set to an ephemeral runner temp file (`uv export --locked --no-dev --extra production --no-hashes --no-emit-project`), runs exact-pinned blocking `pip-audit` via `uv tool run` with the single documented Pillow advisory ignore (`CVE-2026-137940`), runs advisory unpinned `safety` via `uv tool run`, and uploads `pip-audit-results.json` and `safety-results.json` as `security-scan-results` for 30 days.

There is no build, push, deploy, live-probe, or cloud-credential step in CI. The live production probe is manual only.

## 4. Build, Run, and Compose Procedures

The deployment contract requires a reachable PostgreSQL database. The image carries no database server and no host-specific adapter.

### Build and Run Locally

```bash
cp .env.example .env   # set SECRET_KEY and DATABASE_URL
docker build -t chemically .
docker run --env-file .env -p 8000:8000 -e PORT=8000 chemically
```

Seed HPLC data once against a fresh database in the running standalone container:

```bash
docker exec <container> python manage.py seed_hplc_data
```

If you are using Docker Compose, use `docker compose exec web python manage.py seed_hplc_data` instead.

### Docker Compose

```bash
cp .env.example .env   # set SECRET_KEY and DATABASE_URL
docker compose up --build -d
docker compose exec web python manage.py seed_hplc_data
docker compose logs -f web
docker compose down
```

Custom port example:

```bash
PORT=8080 docker compose up --build -d
```

### Running Management Commands Manually

Use a one-off container exec for a running Compose stack:

```bash
docker compose exec web python manage.py <command>
```

Or run locally with the production settings and production extra (requires network access to the database):

```bash
DJANGO_SETTINGS_MODULE=config.settings.production uv run --locked --no-dev --extra production python manage.py <command>
```

For example, seed HPLC data explicitly:

```bash
docker compose exec web python manage.py seed_hplc_data
```

Startup migrations and cache-table creation run on every container start and stop startup on failure. Do not enable `seed_hplc_data` as an entrypoint step; restarts must not mutate seed content unexpectedly. For risky schema changes, take a provider-level database backup first; reversing Django migrations that drop or alter data is not inherently reversible.

## 5. Operational Procedures

### Deploying a New Version (Manual Today)

1. Merge reviewed changes to `main`; CI runs the checks-only gates.
2. Build the container image from the repository `Dockerfile` on the chosen host or local machine.
3. Supply runtime environment variables (`SECRET_KEY`, `DATABASE_URL`, `ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS`, `PORT`, optional throttle rates). The image defaults to `config.settings.production`; override `DJANGO_SETTINGS_MODULE` only if intentionally selecting another module. Never bake secrets into the image.
4. Start the container; verify startup logs show migrations and cache-table creation succeeded and gunicorn is listening on the configured `PORT`.
5. Seed HPLC data once if the target database is new or seed content changed:
   `docker compose exec web python manage.py seed_hplc_data` (or the provider's equivalent one-off container command).
6. Run the manual live probe against the deployed base URL.

Rollback is manual: redeploy the previous known-good image tag and keep database migrations backward-compatible where possible. Hosting automation, deployment adapters/workflows, and orchestration remain deferred.

### Viewing Logs

The app logs to stdout/stderr via a console handler. Read container logs from the chosen host; locally with Compose:

```bash
docker compose logs -f web
```

### Rotating Secrets

`SECRET_KEY` can be generated with the Django helper or a strong random token:

```bash
uv run python -c "import secrets; print(secrets.token_urlsafe(50))"
```

Update the host environment (or untracked Compose `.env`), restart the container, and note that rotating `SECRET_KEY` invalidates signed-cookie sessions, CSRF tokens, and issued Result tokens. There is no deployment secret store in the repository: deployment secret placement is host-specific and deferred.

For `DATABASE_URL`, rotate credentials with the chosen PostgreSQL provider, update the host environment, and restart the container. Verify the live probe and startup logs after rotation.

### Live Production Probe (Manual)

`scripts/live_probe.py` is a stdlib-only smoke test for any deployment URL. It is not wired into CI. Set `CHEMICALLY_PROBE_BASE_URL` to target a host (defaults to `https://chemic-ally.xyz`):

```bash
uv run python scripts/live_probe.py
CHEMICALLY_PROBE_BASE_URL=https://your-host.example uv run python scripts/live_probe.py
```

The probe verifies the apex and `/hplc/` pages return 200, the DB-backed `/hplc/api/levels/` returns 200 JSON with a usable active level id (503 or unseeded data fails, never skips), calculator forms round-trip with CSRF and origin headers, and the Result-token flow: simulate returns a server-signed Result token; submitting it through Run recording reports HTTP 201 (Run recorded; API response status "score recorded") when the Run is persisted, while under the production signed-cookie sessions HTTP 400 with only `session_key` validation errors is reported truthfully as "Result token accepted; Run not persisted under signed-cookie sessions"; a tampered Result token is refused with the uniform non-disclosing 400. Run it against a seeded PostgreSQL deployment; each check prints PASS/FAIL with the observed outcome and the process exits non-zero on failure.

### Edge budget-review outcome (retired)

The edge request ceiling, its observation window, and the deployment spanning two stacks were retired by the provider-neutral container migration (#126); the complete outcome and historical record are in `docs/edge-budget-review.md`. There is no observation record in the repository, so the budget review outcome is structural only: verdict `keep`, with observed traffic recorded as `null` (absence of an observation, not zero traffic). The shipped in-app throttle budgets remain unchanged at `60/min` for `simulate` (`THROTTLE_RATE_SIMULATE`) and `30/min` for `scores` (`THROTTLE_RATE_SCORES`). Do not run or restore the retired edge tooling; current production is the single provider-neutral container with the in-app scoped throttles documented above.

**Retired two-stack operation (historical record, not an active procedure).** Before the provider-neutral migration, the AWS deployment ran as two stacks in two regions:

- **App stack** `chemically` in `us-east-2`: application runtime, database, and the distribution (taking `EdgeWebACLArn`, exporting `DistributionArn`).
- **Edge stack** `chemically-edge` in `us-east-1`: the web ACL and its rate-based rule (exporting `WebACLArn`).

The retired deploy order was:

1. Deploy the edge stack `chemically-edge` in `us-east-1`, which creates the web ACL and exports `WebACLArn`.
2. Deploy the app stack `chemically` in `us-east-2` with that ARN; the distribution attaches the rule through its `WebACLId` (the association API rejects a distribution ARN directly).
3. Verify the attachment and the distribution identity after the deploy: the distribution identity was captured before the app-stack deploy and compared after it, so an in-place update that changed the distribution ID or ARN failed the run instead of silently detaching the rule.

The observation window used `Count mode` first (measure without refusing traffic), then switched to `Block` once the counters were reviewed; the switch and its rollback were a single parameter change, and no data was never treated as zero traffic. The deploy job owned the action parameter on every run, so a manual change was reverted by the next CI run unless the workflow setting was changed with it. Deploy credentials required WAFv2 and CloudFormation access in both `us-east-1` and `us-east-2`; the two stacks were otherwise independent, so an edge-stack failure left the app serving under the in-app throttles and could be retried without touching the app stack. The origin header check was rolled out header first, enforcement second. Evidence kept for each run: the CI run URL, the observer and block-probe output, the count/block records, the counter readings, and the green live probe.

All of that tooling — templates, edge scripts, deploy and observation workflows, runtime middleware/metrics, and their tests — was removed in commit `3b82855` (#126). No active two-stack, edge-rule, or origin-header procedure remains; only this historical record and the git history at `3b82855^` are kept.

### Troubleshooting Checklist

| Symptom | Check |
|---|---|
| Container exits before gunicorn starts | Inspect startup logs: migration or cache-table bootstrap failed; verify `DATABASE_URL` reachability and credentials. |
| `ImproperlyConfigured` for `SECRET_KEY` or `DATABASE_URL` | Set both required variables in the host environment/Compose `.env`; blank values fail fast. |
| App runs with development defaults / wrong settings | The image defaults to `config.settings.production`; check that an explicit `DJANGO_SETTINGS_MODULE` override was not set to `config.settings.development` or another module. |
| Static assets 404 or unstyled | Rebuild the image so build-time `collectstatic --noinput` runs; production WhiteNoise serves collected manifest files from the image. |
| HPLC APIs 503 / missing tables / cache errors | Confirm PostgreSQL connectivity, migrations ran, and the cache table exists (`createcachetable` runs at startup); confirm `seed_hplc_data` was run once for a new database. |
| CSRF/HTTPS redirect loops or host errors | Match `ALLOWED_HOSTS` and `CSRF_TRUSTED_ORIGINS` to the real domain; ensure the TLS-terminating proxy forwards `X-Forwarded-Proto: https`. |
| Throttle boot failure naming `THROTTLE_RATE_*` | Use `<requests>/<period>` format (for example `30/min`). |

## 6. Deferred Follow-ups

The following are deliberately out of scope until a host is chosen, and this repository ships no provider-specific automation for them:

- Hosting selection and deployment adapters/workflow.
- TLS/reverse-proxy choices and DNS cutover.
- Deployment secrets layout and host secret management.
- Database provider selection/provisioning (managed PostgreSQL or local Postgres container), production data migration, and backups.
- Live AWS resource teardown and account cleanup.
- Monitoring/alerting, uptime probes, logging infrastructure, and multi-replica migration orchestration.

---

*Last updated: 2026-12-31 | Maintained by: Engineering Team*
