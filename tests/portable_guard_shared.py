"""Shared paths and constants for portable deployment guard tests.

The provider-neutral workflow/runtime-cleanup/documentation guards and the
portable container/compose/env guards live in focused test modules; the file
paths and deployment constants they share with the remaining CI-gate tests are
defined here once.
"""

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
CI_SETTINGS = REPO_ROOT / "config" / "settings" / "ci.py"
CI_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "ci.yml"
WORKFLOWS_DIR = REPO_ROOT / ".github" / "workflows"
PYPROJECT = REPO_ROOT / "pyproject.toml"
UV_LOCK = REPO_ROOT / "uv.lock"
DOCKERFILE = REPO_ROOT / "Dockerfile"
COMPOSE_FILE = REPO_ROOT / "compose.yaml"
ENV_EXAMPLE = REPO_ROOT / ".env.example"
ENTRYPOINT_SCRIPT = REPO_ROOT / "entrypoint.sh"
PYTEST_INI = REPO_ROOT / "pytest.ini"
FLAKE8_CONFIG = REPO_ROOT / ".flake8"
PRECOMMIT_CONFIG = REPO_ROOT / ".pre-commit-config.yaml"
AGENTS_DOC = REPO_ROOT / "AGENTS.md"
README = REPO_ROOT / "README.md"
OPS_PLAYBOOK = REPO_ROOT / "OPS_PLAYBOOK.md"
LEGACY_REQUIREMENTS_DIR = REPO_ROOT / "requirements"
ROOT_REQUIREMENTS = REPO_ROOT / "requirements.txt"
ACTIVE_DEPENDENCY_FILES = (
    DOCKERFILE,
    COMPOSE_FILE,
    ENV_EXAMPLE,
    README,
    AGENTS_DOC,
    OPS_PLAYBOOK,
    CI_SETTINGS,
    PRECOMMIT_CONFIG,
)

PORTABLE_BASE_IMAGE = "python:3.14-slim"
UV_SOURCE_IMAGE_REPO = "ghcr.io/astral-sh/uv"
MIGRATED_UV_JOBS = (
    "lint",
    "test",
    "typecheck",
    "security-scan",
)
REMOVED_JOBS = ("build", "deploy", "live-probe")
REMOVED_WORKFLOWS = (
    "diagnose-guard.yml",
    "edge_canary_observe.yml",
)
SECURITY_WORKFLOW_FILES = (
    "security-codeql.yml",
    "security-dependency-review.yml",
    "security-gitleaks.yml",
    "security-scorecard.yml",
)
REMOVED_AWS_EDGE_ARTIFACTS = (
    "template.yaml",
    "edge-template.yaml",
    "config/migrate.py",
    "scripts/cloudflare_deploy.py",
    "scripts/ensure_origin_header.py",
    "scripts/review_edge_budget.py",
    "scripts/run_migrator.py",
    "scripts/verify_deploy.py",
    "scripts/verify_distribution_identity.py",
    "scripts/verify_edge.py",
    "scripts/verify_edge_block.py",
    "scripts/verify_edge_canary.py",
    "scripts/verify_origin_guard.py",
)
REMOVED_EDGE_DIRECTORIES = (".ebextensions", ".platform")
REMOVED_RUNTIME_MODULES = (
    "chemically/chemically/middleware.py",
    "chemically/chemically/metrics.py",
    "config/storage_backends.py",
)
REMOVED_CLOUD_DEPENDENCIES = ("boto3", "django-storages", "mangum")

BASE_SETTINGS = REPO_ROOT / "config" / "settings" / "base.py"
