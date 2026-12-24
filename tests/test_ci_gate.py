"""Durable guards on CI/CD gate wiring (R007, R008, R020) and pins.

These tests assert the *wiring* -- that the CI test job gates on scoped
coverage, that the dependency scan is a real blocking gate, that the deploy
check runs against CI-only settings, that missing migrations fail the test
job, that the removed AWS/edge deployment artifacts stay absent, and that the
calibrated pins stay put -- not the runtime behavior of the endpoints
themselves (covered by test_endpoints_*).

They read tracked files (``pyproject.toml``, ``uv.lock``,
``.github/workflows/ci.yml``, ``config/settings/ci.py``,
``.pre-commit-config.yaml``) as plain text/regex or TOML, using PyYAML (an
existing development dependency) to validate the workflow, Compose file, and
pre-commit hook config. ``SimpleTestCase`` blocks all DB access; these checks
touch only the filesystem.
"""

import re
import tempfile
import tomllib
from pathlib import Path

import yaml
from django.test import SimpleTestCase

from tests.uv_guard_shared import (
    PIP_INSTALL_RE,
    SETUP_UV_ACTION,
    UV_VERSION,
    generated_requirements_exports as _generated_requirements_exports,
    LOCKED_SYNC_COMMAND,
    pinned_uv_step_indices,
    requirements_cleanup_errors as _requirements_cleanup_errors,
)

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

BASE_DEPENDENCIES = (
    "chempy==0.9.0",
    "Django==5.2.18",
    "Pint==0.24.4",
    "pyparsing==3.2.3",
    "python-dotenv==1.2.4",
    "whitenoise==6.12.0",
    "djangorestframework==3.15.2",
    "numpy>=2.1.0,<3",
    "scipy>=1.14.0,<2",
)
PRODUCTION_EXTRA = (
    "gunicorn==22.0.0",
    "psycopg2-binary",
    "dj-database-url==3.2.0",
)
DEV_DEPENDENCIES = (
    "pytest==8.4.0",
    "pytest-django==4.11.1",
    "pytest-cov==6.1.1",
    "pytest-env==1.1.5",
    "ruff==0.17.8",
    "ty==1.5.0",
    "django-stubs==6.1.3",
    "pre-commit==4.7.0",
    "psycopg2-binary==2.9.13",
    "dj-database-url==3.2.0",
    "pyyaml>=6.0.1",
)
def _requirement_name(requirement):
    """Return the lowercased distribution name of a requirement string."""
    match = re.match(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)", requirement)
    return match.group(1).lower() if match else ""


def _pinned_requirement(requirements, package):
    """Return the single exact-pinned requirement for package."""
    matches = [
        requirement
        for requirement in requirements
        if _requirement_name(requirement) == package.lower()
        and "==" in requirement
    ]
    if len(matches) != 1:
        raise AssertionError(
            f"expected one exact pin for {package}, found {matches!r}"
        )
    return matches[0]


def _lock_expectations(*requirement_sets):
    """Derive lockfile exact pins and bounded ranges from the manifest sets."""
    exact = {}
    ranges = []
    for requirements in requirement_sets:
        for requirement in requirements:
            name = _requirement_name(requirement)
            if "==" in requirement:
                exact[name] = requirement.split("==", 1)[1]
                continue
            match = re.fullmatch(
                r"(?P<name>[A-Za-z0-9][A-Za-z0-9._-]*)"
                r">=(?P<lower>[^,<]+)(?:,<(?P<upper>.+))?",
                requirement,
            )
            if match is not None:
                ranges.append(
                    (
                        match.group("name").lower(),
                        match.group("lower"),
                        match.group("upper"),
                    )
                )
    return exact, tuple(ranges)


RUFF_PIN = _pinned_requirement(DEV_DEPENDENCIES, "ruff")
TY_PIN = _pinned_requirement(DEV_DEPENDENCIES, "ty")
DJANGO_STUBS_PIN = _pinned_requirement(DEV_DEPENDENCIES, "django-stubs")
PRECOMMIT_PIN = _pinned_requirement(DEV_DEPENDENCIES, "pre-commit")
PYTEST_COV_PIN = _pinned_requirement(DEV_DEPENDENCIES, "pytest-cov")
LOCKED_EXACT_VERSIONS, LOCKED_RANGES = _lock_expectations(
    BASE_DEPENDENCIES,
    PRODUCTION_EXTRA,
    DEV_DEPENDENCIES,
)
FORBIDDEN_RUNTIME_PATTERNS = (
    (r"\bmangum\b", "Mangum"),
    (r"\bboto3\b", "boto3"),
    (
        r"(?:['\"]storages['\"]|\b(?:from|import)[ \t]+storages\b|"
        r"S3Boto3Storage|storage_backends)",
        "S3 storage",
    ),
    (
        r"chemically\.middleware|chemically\.metrics|"
        r"OriginHeaderGuardMiddleware|ORIGIN_HEADER_",
        "origin guard",
    ),
    (
        r"\b(?:AWS[A-Z0-9_]*|RDS_[A-Z0-9_]+|CloudFront|CloudWatch|Lambda|S3)\b",
        "AWS/edge coupling",
    ),
)
MANUAL_VENV_ONLY_RE = re.compile(
    r"python3?[ \t]+-m[ \t]+venv|source [^\n]*bin/activate"
)
MANUAL_VENV_RE = re.compile(
    r"(?i)\bpython3?[ \t]+-m[ \t]+venv\b|"
    r"\bsource[ \t]+[^\n]*bin/activate\b|"
    r"(?:^|[\s`])\. [^\n]*bin/activate\b"
)
LOCAL_ONLY_PRECOMMIT_RE = re.compile(
    r"(?i)\blocal[- ]only\b[^.\n]*\bconvenience\b"
)
STRICT_MODE_CLAIM_RE = re.compile(
    r"(?i)\bstrict[\s-]+mode\b|--strict\b|--error-on-warning\b"
)
TY_DOC_WORD_RE = re.compile(r"(?i)\b(?:ty|typecheck)\b")

SCOPED_COV_MODULES = (
    "hplc_simulator.views",
    "hplc_simulator.serializers",
    "hplc_simulator.exceptions",
)

# The two djangorestframework advisories that are deliberately allowlisted
# under the R020/D015 DRF pin (PYSEC-2026-3827, PYSEC-2026-3828).
DRF_ADVISORY_IGNORES = ("PYSEC-2026-3827", "PYSEC-2026-3828")

# The single-line `run:` for the blocking pip-audit step (uv tool run).
PIP_AUDIT_RUN_RE = re.compile(
    r"^[ \t]*run: (uv tool run .*pip-audit .*)$", re.MULTILINE
)

# The single-line `run:` for the advisory safety step (uv tool run).
SAFETY_RUN_RE = re.compile(
    r"^[ \t]*run: (uv tool run .*safety .*)$", re.MULTILINE
)

# Ticket #108: the security-scan job runs against an ephemeral lock-derived
# production ship-set requirement export and exact-pinned pip-audit via uv tool.
PIP_AUDIT_PIN = "pip-audit==2.10.1"
SECURITY_SCAN_EXPORT_STEP = "Export locked production requirements (ephemeral)"
SECURITY_SCAN_PIP_AUDIT_STEP = "pip-audit (blocking dependency gate)"
SECURITY_SCAN_SAFETY_STEP = (
    "Safety check (known vulnerabilities, advisory only)"
)
SECURITY_SCAN_UPLOAD_STEP = "Upload scan results"
PRODUCTION_EXPORT_PATH = "${{ runner.temp }}/requirements-production.txt"
PRODUCTION_EXPORT_RUN_RE = re.compile(
    r"(?m)^[ \t]*run:[ \t]*uv export --locked --no-dev --extra production "
    r"--no-hashes --no-emit-project "
    r'--output-file "'
    + re.escape(PRODUCTION_EXPORT_PATH)
    + r'"[ \t]*$'
)

# The exact literal that used to be the committed SECRET_KEY fallback in
# config/settings/base.py (removed by S05-T01 for R016). Duplicated from
# tests/test_secret_key_failfast.py on purpose: this guard must stay
# self-contained so the CI gate file alone fails if the fallback is restored.
OLD_SECRET_KEY_FALLBACK = "hg&fx+3xp@0sf2s^#(hi#tqrbim!q473umn#k+i!ov)55dv5v*"

BASE_SETTINGS = REPO_ROOT / "config" / "settings" / "base.py"


def _step_env_entries(workflow_text, step_name):
    """Return the env var names a ci.yml step declares, or None.

    Parses the YAML text structurally (step boundary + ``env:`` block) with
    regexes only -- no YAML dependency -- matching the text/regex pattern the
    rest of this file uses. Returns None when the named step is absent.
    """
    start_re = re.compile(
        r"^[ \t]*-[ \t]+name:[ \t]*" + re.escape(step_name) + r"[ \t]*$",
        re.MULTILINE,
    )
    start = start_re.search(workflow_text)
    if start is None:
        return None
    entries = []
    in_env = False
    env_indent = 0
    for line in workflow_text[start.end():].splitlines():
        if not line.strip():
            continue
        indent = len(line) - len(line.lstrip())
        # A subsequent list item ends the step's block.
        if re.match(r"^[ \t]*-[ \t]+name:[ \t]*\S", line):
            break
        if re.match(r"^[ \t]*env:[ \t]*$", line):
            in_env = True
            env_indent = indent
            continue
        if in_env:
            if indent <= env_indent:
                in_env = False
                continue
            entry = re.match(r"^[ \t]*([A-Za-z_][A-Za-z0-9_]*):", line)
            if entry:
                entries.append(entry.group(1))
    return entries


def _step_block(workflow_text, step_name):
    """Return a ci.yml step block starting at its ``- name:`` line.

    Returns None when no step with that exact name exists. The block ends at
    the next list item at the same indentation (the next step) or EOF.
    """
    lines = workflow_text.splitlines(keepends=True)
    start = None
    indent = ""
    for index, line in enumerate(lines):
        match = re.match(
            r"^([ \t]*)-[ \t]+name:[ \t]*"
            + re.escape(step_name)
            + r"[ \t]*$",
            line,
        )
        if match:
            start = index
            indent = match.group(1)
            break
    if start is None:
        return None
    end = len(lines)
    next_step_re = re.compile(r"^" + re.escape(indent) + r"-[ \t]+")
    for index in range(start + 1, len(lines)):
        if next_step_re.match(lines[index]):
            end = index
            break
    return "".join(lines[start:end])


def _job_block(workflow_text, job_name):
    """Return the named top-level workflow job's block, or "" if absent."""
    lines = workflow_text.splitlines(keepends=True)
    start = None
    for index, line in enumerate(lines):
        if re.match(r"^  " + re.escape(job_name) + r":[ \t]*$", line):
            start = index
            break
    if start is None:
        return ""
    end = len(lines)
    for index in range(start + 1, len(lines)):
        if re.match(r"^  [A-Za-z0-9_-]+:[ \t]*$", lines[index]):
            end = index
            break
    return "".join(lines[start:end])


def _active_dependency_files():
    """Return active workflows/docs/config scanned by the #111 guard."""
    return tuple(sorted(WORKFLOWS_DIR.glob("*.yml"))) + ACTIVE_DEPENDENCY_FILES


def _legacy_dependency_reference_errors(text):
    """Return violations for removed requirements/pip/venv references."""
    errors = []
    if "requirements/" in text:
        errors.append(
            "must not reference the removed requirements/ directory"
        )
    if re.search(r"(?i)(?<![\w-])requirements\.txt\b", text):
        errors.append(
            "must not reference the removed root requirements.txt"
        )
    if PIP_INSTALL_RE.search(text):
        errors.append(
            "must not document or run pip installations; use locked uv"
        )
    if MANUAL_VENV_RE.search(text):
        errors.append(
            "must not document manual venv creation or activation; "
            "uv manages .venv"
        )
    return errors


def _runtime_coupling_errors(repo_root):
    """Return violations of the ticket #123 provider-neutral runtime contract."""
    repo_root = Path(repo_root)
    errors = []
    for relative in REMOVED_RUNTIME_MODULES:
        if (repo_root / relative).exists():
            errors.append(
                f"{relative} must stay removed from the runtime package"
            )
    for source_dir in ("config", "chemically", "apps"):
        root = repo_root / source_dir
        if not root.exists():
            continue
        for path in sorted(root.rglob("*.py")):
            if "migrations" in path.parts:
                continue
            text = path.read_text(encoding="utf-8")
            for pattern, label in FORBIDDEN_RUNTIME_PATTERNS:
                match = re.search(pattern, text)
                if match is not None:
                    relative = path.relative_to(repo_root).as_posix()
                    errors.append(
                        f"{relative} must not reference {label} "
                        f"(matched {match.group(0)!r})"
                    )
    asgi = repo_root / "config" / "asgi.py"
    if asgi.exists():
        text = asgi.read_text(encoding="utf-8")
        if re.search(
            r"(?m)^[ \t]*(?:def[ \t]+handler\b|handler[ \t]*=|_mangum\b)",
            text,
        ):
            errors.append(
                "config/asgi.py must not define a Lambda handler"
            )
    return errors


def _development_dependencies_errors(pyproject_text):
    """Return violations of the dev dependency-group contract."""
    try:
        data = tomllib.loads(pyproject_text)
    except tomllib.TOMLDecodeError as exc:
        return [f"pyproject.toml is not valid TOML: {exc}"]
    groups = data.get("dependency-groups", {})
    dev = groups.get("dev") if isinstance(groups, dict) else None
    if not isinstance(dev, list):
        return [
            "pyproject.toml must define a [dependency-groups] dev list"
        ]
    errors = []
    exact_pins = (
        ("ruff", RUFF_PIN),
        ("ty", TY_PIN),
        ("django-stubs", DJANGO_STUBS_PIN),
        ("pre-commit", PRECOMMIT_PIN),
    )
    for package, expected in exact_pins:
        pattern = rf"^{re.escape(package)}(?:$|[<>=!~;\[ ])"
        entries = [
            dep
            for dep in dev
            if isinstance(dep, str) and re.match(pattern, dep)
        ]
        if entries != [expected]:
            errors.append(
                "pyproject.toml [dependency-groups] dev must exact-pin "
                f"{package} as {expected} (found {entries!r})"
            )
    for entry in dev:
        if not isinstance(entry, str):
            errors.append(
                "every pyproject.toml [dependency-groups] dev entry must be "
                "a string"
            )
            continue
        if re.match(r"^(?:django-stubs|types-[\w.-]+)(?:$|[<>=!~;\[ ])", entry):
            if not re.match(
                r"^(?:django-stubs|types-[\w.-]+)==\S+$", entry
            ):
                errors.append(
                    "any type stub in the pyproject.toml dev group must use "
                    f"an exact '==' pin (found {entry!r})"
                )
    if re.search(r"(?i)flake8", pyproject_text):
        errors.append("pyproject.toml dev metadata must not reference flake8")
    return errors


def _manifest_contract_errors(pyproject_text):
    """Return violations of the uv project-manifest contract."""
    try:
        data = tomllib.loads(pyproject_text)
    except tomllib.TOMLDecodeError as exc:
        return [f"pyproject.toml is not valid TOML: {exc}"]
    errors = []
    if "build-system" in data:
        errors.append(
            "pyproject.toml must stay a non-package uv project without a "
            "[build-system] table"
        )
    project = data.get("project")
    if not isinstance(project, dict):
        return errors + ["pyproject.toml must define a [project] table"]
    if project.get("name") != "chemic-ally":
        errors.append("pyproject.toml [project] name must be 'chemic-ally'")
    if project.get("version") != "0.1.0":
        errors.append("pyproject.toml [project] version must be '0.1.0'")
    if project.get("requires-python") != ">=3.14,<3.15":
        errors.append(
            "pyproject.toml [project] requires-python must be "
            "'>=3.14,<3.15'"
        )
    dependencies = project.get("dependencies")
    if not isinstance(dependencies, list) or tuple(dependencies) != (
        BASE_DEPENDENCIES
    ):
        errors.append(
            "pyproject.toml [project] dependencies must preserve the base "
            f"runtime dependency set verbatim: {list(BASE_DEPENDENCIES)!r}"
        )
    optional = project.get("optional-dependencies")
    if not isinstance(optional, dict):
        errors.append(
            "pyproject.toml must define [project.optional-dependencies] with "
            "only the production extra"
        )
    else:
        if set(optional) != {"production"}:
            errors.append(
                "pyproject.toml optional extras must be exactly production "
                f"(found {sorted(optional)})"
            )
        if "lambda" in optional:
            errors.append(
                "pyproject.toml must not retain the removed lambda extra"
            )
        if optional.get("production") != list(PRODUCTION_EXTRA):
            errors.append(
                "pyproject.toml production extra must be "
                f"{list(PRODUCTION_EXTRA)!r} "
                f"(found {optional.get('production')!r})"
            )
    forbidden_base = sorted(
        _requirement_name(dep)
        for dep in dependencies
        if isinstance(dep, str)
        and _requirement_name(dep) in REMOVED_CLOUD_DEPENDENCIES
    )
    if forbidden_base:
        errors.append(
            "pyproject.toml runtime dependencies must not include removed "
            f"cloud packages: {forbidden_base}"
        )
    groups = data.get("dependency-groups")
    dev = groups.get("dev") if isinstance(groups, dict) else None
    if not isinstance(dev, list) or tuple(dev) != DEV_DEPENDENCIES:
        errors.append(
            "pyproject.toml [dependency-groups] dev must preserve the "
            f"development dependency set verbatim: {list(DEV_DEPENDENCIES)!r}"
        )
    if isinstance(dependencies, list) and isinstance(dev, list):
        base_names = {
            _requirement_name(dep)
            for dep in dependencies
            if isinstance(dep, str)
        }
        dev_names = [
            _requirement_name(dep)
            for dep in dev
            if isinstance(dep, str)
        ]
        overlap = sorted(base_names.intersection(dev_names))
        if overlap:
            errors.append(
                "pyproject.toml dev group must not duplicate base project "
                f"dependencies: {overlap}"
            )
        duplicates = sorted(
            {name for name in dev_names if dev_names.count(name) > 1}
        )
        if duplicates:
            errors.append(
                "pyproject.toml dev group must not declare duplicate "
                f"packages: {duplicates}"
            )
        forbidden_dev = sorted(
            name
            for name in dev_names
            if name in REMOVED_CLOUD_DEPENDENCIES
        )
        if forbidden_dev:
            errors.append(
                "pyproject.toml dev group must not include removed cloud "
                f"packages: {forbidden_dev}"
            )
    tool = data.get("tool", {})
    uv_config = tool.get("uv") if isinstance(tool, dict) else None
    if not isinstance(uv_config, dict) or uv_config.get("package") is not False:
        errors.append(
            "pyproject.toml [tool.uv] must set package = false so uv treats "
            "the app as a non-package project"
        )
    elif "environments" in uv_config:
        errors.append(
            "pyproject.toml [tool.uv] must not restrict environments; "
            "uv.lock must stay universal"
        )
    return errors


def _release_tuple(version):
    """Return a numeric release tuple for simple lower/upper bound checks."""
    match = re.match(r"^(\d+(?:\.\d+)*)", version)
    if match is None:
        return ()
    return tuple(int(part) for part in match.group(1).split("."))


def _lockfile_errors(lock_text):
    """Return violations of the committed universal uv.lock contract."""
    try:
        data = tomllib.loads(lock_text)
    except tomllib.TOMLDecodeError as exc:
        return [f"uv.lock is not valid TOML: {exc}"]
    errors = []
    if data.get("version") != 1:
        errors.append("uv.lock version must be 1")
    if not isinstance(data.get("revision"), int):
        errors.append("uv.lock must declare a numeric revision")
    requires_python = data.get("requires-python")
    if not isinstance(requires_python, str) or "3.14" not in requires_python:
        errors.append(
            "uv.lock must record a requires-python bound for Python 3.14"
        )
    package_entries = data.get("package")
    if not isinstance(package_entries, list):
        return errors + ["uv.lock must declare [[package]] entries"]
    packages = {}
    for entry in package_entries:
        if isinstance(entry, dict):
            name = entry.get("name")
            version = entry.get("version")
            if isinstance(name, str) and isinstance(version, str):
                packages[name.lower()] = entry
    root = packages.get("chemic-ally")
    if root is None:
        errors.append("uv.lock must contain the root chemic-ally package")
    else:
        if root.get("version") != "0.1.0":
            errors.append("uv.lock root chemic-ally version must be 0.1.0")
        if root.get("source") != {"virtual": "."}:
            errors.append(
                "uv.lock root chemic-ally must stay a virtual non-package "
                "project"
            )
        optional = root.get("optional-dependencies")
        if not isinstance(optional, dict) or set(optional) != {"production"}:
            errors.append(
                "uv.lock root package must lock only the production "
                "optional extra"
            )
        elif "lambda" in optional:
            errors.append(
                "uv.lock root package must not lock the removed lambda extra"
            )
        root_dev = root.get("dev-dependencies")
        if not isinstance(root_dev, dict) or "dev" not in root_dev:
            errors.append("uv.lock root package must lock the dev group")
        metadata = root.get("metadata")
        if not isinstance(metadata, dict):
            errors.append("uv.lock root package must declare [package.metadata]")
        else:
            requires_dist = metadata.get("requires-dist")
            if not isinstance(requires_dist, list):
                errors.append("uv.lock root metadata must declare requires-dist")
            else:
                declared = {
                    _requirement_name(entry.get("name", ""))
                    for entry in requires_dist
                    if isinstance(entry, dict)
                }
                expected = {
                    _requirement_name(req)
                    for req in (
                        BASE_DEPENDENCIES + PRODUCTION_EXTRA
                    )
                }
                missing = sorted(expected - declared)
                if missing:
                    errors.append(
                        "uv.lock root metadata requires-dist is missing "
                        f"manifest dependencies: {missing}"
                    )
                forbidden_declared = sorted(
                    declared.intersection(REMOVED_CLOUD_DEPENDENCIES)
                )
                if forbidden_declared:
                    errors.append(
                        "uv.lock root metadata must not declare removed "
                        f"cloud dependencies: {forbidden_declared}"
                    )
            provides = metadata.get("provides-extras")
            if not isinstance(provides, list) or set(provides) != {
                "production",
            }:
                errors.append(
                    "uv.lock root metadata must declare only the production "
                    "extra"
                )
            requires_dev = metadata.get("requires-dev")
            dev_entries = (
                requires_dev.get("dev")
                if isinstance(requires_dev, dict)
                else None
            )
            if not isinstance(dev_entries, list):
                errors.append(
                    "uv.lock root metadata must declare the dev dependency "
                    "group"
                )
            else:
                declared_dev = {
                    _requirement_name(entry.get("name", ""))
                    for entry in dev_entries
                    if isinstance(entry, dict)
                }
                expected_dev = {
                    _requirement_name(req) for req in DEV_DEPENDENCIES
                }
                missing_dev = sorted(expected_dev - declared_dev)
                if missing_dev:
                    errors.append(
                        "uv.lock root metadata requires-dev is missing "
                        f"development dependencies: {missing_dev}"
                    )
    forbidden_packages = sorted(
        name
        for name in packages
        if name in REMOVED_CLOUD_DEPENDENCIES
    )
    if forbidden_packages:
        errors.append(
            "uv.lock must not contain removed cloud dependencies: "
            f"{forbidden_packages}"
        )
    for name, expected_version in LOCKED_EXACT_VERSIONS.items():
        entry = packages.get(name)
        if entry is None:
            errors.append(f"uv.lock is missing package {name}")
        elif entry.get("version") != expected_version:
            errors.append(
                f"uv.lock must lock {name} at {expected_version} "
                f"(found {entry.get('version')!r})"
            )
    for name, lower, upper in LOCKED_RANGES:
        entry = packages.get(name)
        if entry is None:
            errors.append(f"uv.lock is missing package {name}")
            continue
        version = entry.get("version")
        if not isinstance(version, str) or not _release_tuple(version):
            errors.append(f"uv.lock has an invalid version for {name}")
            continue
        if _release_tuple(version) < _release_tuple(lower):
            errors.append(
                f"uv.lock locks {name} at {version}, below the manifest "
                f"constraint >={lower}"
            )
        if upper is not None and _release_tuple(version) >= _release_tuple(upper):
            errors.append(
                f"uv.lock locks {name} at {version}, violating the manifest "
                f"constraint <{upper}"
            )
    return errors


def _uv_workflow_doc_errors(text):
    """Return violations of the active local uv workflow documentation."""
    errors = []
    if "uv sync" not in text:
        errors.append("documentation must document 'uv sync' setup")
    if "uv run " not in text:
        errors.append("documentation must document running commands via 'uv run'")
    if ".venv" not in text:
        errors.append("documentation must explain that uv manages .venv")
    if "uv.lock" not in text:
        errors.append("documentation must reference the committed uv.lock")
    if MANUAL_VENV_ONLY_RE.search(text) or PIP_INSTALL_RE.search(text):
        errors.append(
            "documentation must not keep manual virtualenv/pip setup "
            "instructions for local development"
        )
    return errors


def _ops_runbook_command_errors(text):
    """Return OPS_PLAYBOOK.md Python commands that bypass uv/container exec."""
    errors = []
    for line in text.splitlines():
        match = re.search(
            r"\bpython3?\s+(?:manage\.py|scripts/|-c\b)", line
        )
        if match is None:
            continue
        prefix = line[: match.start()]
        if "uv run " in prefix:
            continue
        if re.search(r"\bdocker (?:compose (?:exec|run)|run)\b", prefix):
            continue
        errors.append(
            "OPS_PLAYBOOK.md Python commands must run through uv or "
            f"inside the container via docker: {line.strip()}"
        )
    return errors


def _ruff_config_errors(pyproject_text):
    """Return violations of the ruff contract in pyproject.toml."""
    try:
        data = tomllib.loads(pyproject_text)
    except tomllib.TOMLDecodeError as exc:
        return [f"pyproject.toml is not valid TOML: {exc}"]
    tool = data.get("tool", {})
    if "pytest" in tool:
        return [
            "pytest configuration must stay in pytest.ini, not pyproject.toml"
        ]
    ruff = tool.get("ruff")
    if not isinstance(ruff, dict):
        return ["pyproject.toml must define a [tool.ruff] table"]
    errors = []
    if ruff.get("target-version") != "py314":
        errors.append("[tool.ruff] target-version must be 'py314'")
    if ruff.get("line-length") != 88:
        errors.append("[tool.ruff] line-length must be 88")
    lint = ruff.get("lint")
    if not isinstance(lint, dict):
        errors.append("pyproject.toml must define a [tool.ruff.lint] table")
    else:
        select = lint.get("select")
        if not isinstance(select, list) or set(select) != {"E", "W", "F"}:
            errors.append(
                "[tool.ruff.lint] select must be exactly E, W, F"
            )
        ignore = lint.get("ignore")
        if not isinstance(ignore, list) or not {"E203", "W503"}.issubset(
            set(ignore)
        ):
            errors.append(
                "[tool.ruff.lint] ignore must cover E203 and W503"
            )
        if lint.get("preview") is True and (
            lint.get("explicit-preview-rules") is not True
        ):
            errors.append(
                "[tool.ruff.lint] preview mode requires "
                "explicit-preview-rules = true so rule selection stays "
                "limited to the stable E/W/F rules"
            )
    exclude = ruff.get("exclude")
    if not isinstance(exclude, list):
        errors.append("[tool.ruff] exclude must be a list")
    else:
        for pattern in (
            ".git",
            "__pycache__",
            "*/migrations/*",
            ".agents",
            "agent",
            "_bmad",
            ".venv",
        ):
            if pattern not in exclude:
                errors.append(f"[tool.ruff] exclude must cover {pattern}")
    return errors



WORKFLOW_FORBIDDEN_PATTERNS = (
    (r"(?i)aws-actions/", "AWS credentials action"),
    (r"(?i)\bAWS_[A-Z0-9_]+", "AWS environment/credential variable"),
    (r"(?i)\bsecrets\.", "GitHub secret reference"),
    (r"(?i)amazonaws\.com|amazon-ecr|ecr-repository|\bECR\b", "ECR"),
    (r"(?i)\bsam[ \t]+deploy\b|\bsetup-sam\b|\bSAM\b", "SAM deploy"),
    (
        r"(?i)\baws[ \t]+(?:cloudformation|lambda|logs|iam|ecs|ecr|s3)\b",
        "AWS CLI command",
    ),
    (
        r"(?i)\bcloudformation[ \t]+"
        r"(?:describe|deploy|create|update|delete)",
        "CloudFormation stack operation",
    ),
    (
        r"(?i)docker/build-push-action|docker[ \t]+"
        r"(?:build|push|login)\b",
        "container build/push",
    ),
    (r"live_probe\.py", "live production probe"),
    (r"scripts/[A-Za-z0-9_./-]+\.py", "deploy helper script"),
)


def _workflow_triggers(document):
    """Return the workflow trigger mapping (PyYAML reads ``on`` as True)."""
    for key in ("on", True):
        if key in document:
            return document[key]
    return None


def _ci_workflow_contract_errors(workflow_text):
    """Return violations of the ticket #119 checks-only CI contract."""
    try:
        document = yaml.safe_load(workflow_text)
    except yaml.YAMLError as exc:
        return [f"ci.yml is not valid YAML: {exc}"]
    if not isinstance(document, dict):
        return ["ci.yml must parse to a mapping"]
    errors = []
    triggers = _workflow_triggers(document)
    expected_triggers = {"push", "pull_request"}
    if not isinstance(triggers, dict) or set(triggers) != expected_triggers:
        errors.append(
            "ci.yml must be triggered by pull_request and push to main only "
            f"(found {triggers!r})"
        )
    else:
        for event in sorted(expected_triggers):
            event_config = triggers.get(event)
            if not isinstance(event_config, dict) or event_config.get(
                "branches"
            ) != ["main"]:
                errors.append(
                    f"ci.yml {event} trigger must target branches: [main]"
                )
    concurrency = document.get("concurrency")
    if not isinstance(concurrency, dict):
        errors.append(
            "ci.yml must declare concurrency cancellation for superseded runs"
        )
    else:
        if not str(concurrency.get("group", "")).strip():
            errors.append("ci.yml concurrency must declare a group")
        if concurrency.get("cancel-in-progress") is not True:
            errors.append(
                "ci.yml concurrency must keep cancel-in-progress: true"
            )
    jobs = document.get("jobs")
    expected_jobs = set(MIGRATED_UV_JOBS)
    if not isinstance(jobs, dict):
        errors.append("ci.yml must define the checks-only CI jobs")
    else:
        job_names = set(jobs)
        missing = sorted(expected_jobs - job_names)
        unexpected = sorted(job_names - expected_jobs)
        if missing:
            errors.append(f"ci.yml is missing required jobs: {missing}")
        if unexpected:
            errors.append(
                "ci.yml must define only the checks-only jobs "
                f"{sorted(expected_jobs)}; found unexpected jobs: {unexpected}"
            )
        for job_name, job in jobs.items():
            if not isinstance(job, dict):
                errors.append(f"ci.yml job {job_name!r} must be a mapping")
                continue
            if "needs" in job:
                errors.append(
                    f"ci.yml job {job_name!r} must stay independent/parallel "
                    "(no needs)"
                )
    for pattern, label in WORKFLOW_FORBIDDEN_PATTERNS:
        if re.search(pattern, workflow_text):
            errors.append(
                f"ci.yml must not reference {label} "
                f"(matched {pattern!r})"
            )
    return errors


def _workflow_inventory_errors(workflows_dir):
    """Return violations of the single-workflow checks-only inventory."""
    workflows_dir = Path(workflows_dir)
    names = sorted(
        {
            path.name
            for pattern in ("*.yml", "*.yaml")
            for path in workflows_dir.glob(pattern)
            if path.is_file()
        }
    )
    if names != ["ci.yml"]:
        return [
            "the repository must have exactly one CI workflow, "
            f".github/workflows/ci.yml (found {names!r})"
        ]
    return []


def _uv_wiring_errors(workflow_text, job_name):
    """Return violations of the pinned Python 3.14 + uv setup in a job."""
    job = _job_block(workflow_text, job_name)
    if not job:
        return [f".github/workflows/ci.yml must define a {job_name} job"]
    errors = []
    if not re.search(
        r'(?m)^  PYTHON_VERSION:[ \t]*["\']3\.14["\'][ \t]*$',
        workflow_text,
    ):
        errors.append(
            'ci.yml workflow env must keep PYTHON_VERSION: "3.14"'
        )
    if not re.search(
        r'(?m)^  UV_VERSION:[ \t]*["\']'
        + re.escape(UV_VERSION)
        + r'["\'][ \t]*$',
        workflow_text,
    ):
        errors.append(
            f'ci.yml workflow env must pin UV_VERSION: "{UV_VERSION}" '
            "as the canonical exact uv release"
        )
    setup_python = re.search(
        r"(?m)^        uses:[ \t]*actions/setup-python@v6[ \t]*$", job
    )
    if setup_python is None:
        errors.append(
            f"the {job_name} job must keep actions/setup-python@v6"
        )
    if not re.search(
        r"(?m)^          python-version:[ \t]*"
        r"\$\{\{ env\.PYTHON_VERSION \}\}[ \t]*$",
        job,
    ):
        errors.append(
            f"the {job_name} job must keep python-version: "
            "${{ env.PYTHON_VERSION }}"
        )
    if not re.search(r"(?m)^      - name:[ \t]*Set up uv[ \t]*$", job):
        errors.append(
            f"the {job_name} job must add a pinned 'Set up uv' step"
        )
    setup_uv = re.search(
        r"(?m)^        uses:[ \t]*" + re.escape(SETUP_UV_ACTION) + r"[ \t]*$",
        job,
    )
    if setup_uv is None:
        errors.append(
            f"the {job_name} job must use the pinned {SETUP_UV_ACTION} "
            "action"
        )
    if (
        setup_python is not None
        and setup_uv is not None
        and setup_uv.start() < setup_python.start()
    ):
        errors.append(
            f"the {job_name} job must set up Python before uv"
        )
    if not re.search(
        r"(?m)^          version:[ \t]*\$\{\{ env\.UV_VERSION \}\}[ \t]*$",
        job,
    ):
        errors.append(
            f"the {job_name} job setup-uv step must pass "
            "version: ${{ env.UV_VERSION }}"
        )
    if not re.search(r"(?m)^          enable-cache:[ \t]*true[ \t]*$", job):
        errors.append(
            f"the {job_name} job setup-uv step must set enable-cache: true"
        )
    if not re.search(
        r"(?m)^          cache-dependency-glob:[ \t]*uv\.lock[ \t]*$", job
    ):
        errors.append(
            f"the {job_name} job setup-uv cache must key on uv.lock"
        )
    if re.search(r"(?m)^[ \t]*cache:[ \t]*[\"']?pip[\"']?[ \t]*$", job):
        errors.append(f"the {job_name} job must not use pip caching")
    if re.search(r"(?m)^[ \t]*cache-dependency-path:", job):
        errors.append(
            f"the {job_name} job must not configure cache-dependency-path"
        )
    if PIP_INSTALL_RE.search(job):
        errors.append(f"the {job_name} job must not run pip installations")
    if "requirements/" in job:
        errors.append(
            f"the {job_name} job must not reference legacy requirements files"
        )
    if "uv python install" in job:
        errors.append(
            f"the {job_name} job must not install a uv-managed interpreter"
        )
    return errors


def _locked_sync_commands(job_text):
    """Return every uv sync command line recorded in a job block."""
    return re.findall(r"(?m)^[ \t]*run:[ \t]*(uv sync[^\n]*)$", job_text)


def _lint_job_errors(workflow_text):
    """Return violations of the blocking uv ruff lint-job wiring."""
    job = _job_block(workflow_text, "lint")
    if not job:
        return [".github/workflows/ci.yml must define a lint job"]
    errors = _uv_wiring_errors(workflow_text, "lint")
    if re.search(r"(?i)flake8", workflow_text):
        errors.append("ci.yml must not reference flake8")
    sync_commands = _locked_sync_commands(job)
    if sync_commands != ["uv sync --locked"]:
        errors.append(
            "the lint job must install dependencies with exactly "
            f"'uv sync --locked' (found {sync_commands!r})"
        )
    run_match = re.search(
        r"(?m)^[ \t]*run:[ \t]*uv run --locked ruff check \.[ \t]*$", job
    )
    if run_match is None:
        errors.append(
            "the lint job must run a blocking "
            "'uv run --locked ruff check .' step"
        )
    if re.search(r"(?m)^[ \t]*run:[ \t]*ruff check \.[ \t]*$", job):
        errors.append(
            "the lint job must not keep an unlocked ruff command"
        )
    if re.search(r"continue-on-error[ \t]*:[ \t]*true", job):
        errors.append("lint job steps must not set continue-on-error: true")
    if "|| true" in job or "|| exit 0" in job:
        errors.append(
            "lint job commands must not be made non-blocking"
        )
    if re.search(r"(?i)cfn-lint", job):
        errors.append(
            "the lint job must not run cfn-lint now that the "
            "CloudFormation/SAM templates are removed"
        )
    if re.search(r"(?i)template\.yaml|edge-template\.yaml", job):
        errors.append(
            "the lint job must not reference the removed "
            "CloudFormation/SAM templates"
        )
    sync_match = re.search(
        r"(?m)^[ \t]*run:[ \t]*uv sync --locked[ \t]*$", job
    )
    if (
        sync_match is not None
        and run_match is not None
        and sync_match.start() > run_match.start()
    ):
        errors.append(
            "the lint job must sync dependencies before running ruff"
        )
    return errors


def _test_job_errors(workflow_text):
    """Return violations of the locked uv test-job wiring."""
    job = _job_block(workflow_text, "test")
    if not job:
        return [".github/workflows/ci.yml must define a test job"]
    errors = _uv_wiring_errors(workflow_text, "test")
    sync_commands = _locked_sync_commands(job)
    if sync_commands != ["uv sync --locked"]:
        errors.append(
            "the test job must install dependencies with exactly "
            f"'uv sync --locked' (found {sync_commands!r})"
        )
    env_step = _step_block(workflow_text, "Set up environment")
    if env_step is None or not re.search(
        r"(?m)^[ \t]*run:[ \t]*cp \.env\.example \.env[ \t]*$", env_step
    ):
        errors.append(
            "the test job must keep the 'Set up environment' step copying "
            ".env.example to .env"
        )
    deploy_step = _step_block(
        workflow_text,
        "Django deploy checks (production settings, fail on warning)",
    )
    if deploy_step is None:
        errors.append(
            "the test job must keep the Django deploy-check step"
        )
    else:
        if not re.search(
            r"(?m)^[ \t]*DJANGO_SETTINGS_MODULE:[ \t]*"
            r"config\.settings\.ci[ \t]*$",
            deploy_step,
        ):
            errors.append(
                "the deploy-check step must run under config.settings.ci"
            )
        if not re.search(r"(?m)^[ \t]*SECRET_KEY:[ \t]*\S", deploy_step):
            errors.append(
                "the deploy-check step must keep an explicit SECRET_KEY env"
            )
        if not re.search(
            r"(?m)^[ \t]*run:[ \t]*uv run --locked python manage\.py "
            r"check --deploy --fail-level WARNING[ \t]*$",
            deploy_step,
        ):
            errors.append(
                "the deploy-check step must run "
                "'uv run --locked python manage.py check --deploy "
                "--fail-level WARNING'"
            )
    migrations_step = _step_block(
        workflow_text, "Manage check (missing migrations)"
    )
    if migrations_step is None:
        errors.append(
            "the test job must keep the missing-migrations check step"
        )
    else:
        if not re.search(
            r"(?m)^[ \t]*SECRET_KEY:[ \t]*\S", migrations_step
        ):
            errors.append(
                "the missing-migrations step must keep an explicit "
                "SECRET_KEY env"
            )
        if not re.search(
            r"(?m)^[ \t]*run:[ \t]*uv run --locked python manage\.py "
            r"makemigrations --check --dry-run[ \t]*$",
            migrations_step,
        ):
            errors.append(
                "the missing-migrations step must run "
                "'uv run --locked python manage.py makemigrations --check "
                "--dry-run'"
            )
    pytest_step = _step_block(workflow_text, "Run tests (pytest)")
    if pytest_step is None:
        errors.append("the test job must keep the pytest step")
    else:
        if not re.search(
            r"(?m)^[ \t]*run:[ \t]*\|[ \t]*\n"
            r"[ \t]+uv run --locked pytest -v \\[ \t]*$",
            pytest_step,
        ):
            errors.append(
                "the pytest step must run 'uv run --locked pytest -v' "
                "in locked mode"
            )
        for module in SCOPED_COV_MODULES:
            if not re.search(
                r"(?m)^[ \t]+--cov="
                + re.escape(module)
                + r"[ \t]*\\?[ \t]*$",
                pytest_step,
            ):
                errors.append(
                    f"the pytest step must measure --cov={module} through "
                    "locked uv"
                )
        if not re.search(
            r"(?m)^[ \t]+--cov-report=term-missing[ \t]*\\?[ \t]*$",
            pytest_step,
        ):
            errors.append(
                "the pytest step must keep --cov-report=term-missing"
            )
        threshold = re.search(
            r"(?m)^[ \t]+--cov-fail-under=(\d+)[ \t]*$", pytest_step
        )
        if threshold is None:
            errors.append(
                "the pytest step must keep a --cov-fail-under threshold"
            )
        elif int(threshold.group(1)) != 90:
            errors.append(
                "the pytest step must keep --cov-fail-under=90"
            )
    return errors


def _typecheck_job_errors(workflow_text):
    """Return violations of the blocking uv ty typecheck-job wiring."""
    job = _job_block(workflow_text, "typecheck")
    if not job:
        return [".github/workflows/ci.yml must define a typecheck job"]
    errors = _uv_wiring_errors(workflow_text, "typecheck")
    sync_commands = _locked_sync_commands(job)
    if sync_commands != ["uv sync --locked"]:
        errors.append(
            "the typecheck job must sync the locked dev environment with "
            f"exactly 'uv sync --locked' (found {sync_commands!r})"
        )
    run_match = re.search(
        r"(?m)^[ \t]*run:[ \t]*uv run --locked ty check[ \t]*$", job
    )
    if run_match is None:
        errors.append(
            "the typecheck job must run a blocking "
            "'uv run --locked ty check' step"
        )
    if re.search(r"(?m)^[ \t]*run:[ \t]*ty check[ \t]*$", job):
        errors.append(
            "the typecheck job must not keep an unlocked ty command"
        )
    sync_match = re.search(
        r"(?m)^[ \t]*run:[ \t]*uv sync --locked[ \t]*$", job
    )
    if (
        sync_match is not None
        and run_match is not None
        and sync_match.start() > run_match.start()
    ):
        errors.append(
            "the typecheck job must sync dependencies before running ty check"
        )
    if re.search(r"continue-on-error[ \t]*:[ \t]*true", job):
        errors.append(
            "typecheck job steps must not set continue-on-error: true"
        )
    if "|| true" in job or "|| exit 0" in job:
        errors.append(
            "typecheck job commands must not be made non-blocking"
        )
    return errors


def _canonical_workflow_uv_version(workflow_text):
    """Return the exact UV_VERSION pinned in ci.yml, or None."""
    match = re.search(
        r'(?m)^  UV_VERSION:[ \t]*["\']([^"\']+)["\'][ \t]*$',
        workflow_text,
    )
    return match.group(1) if match else None


def _docker_instructions(dockerfile_text):
    """Return Dockerfile instructions joined across line continuations."""
    instructions = []
    current = ""
    for raw in dockerfile_text.splitlines():
        line = raw.strip()
        if not current and (not line or line.startswith("#")):
            continue
        if line.endswith("\\"):
            current = f"{current} {line[:-1].strip()}".strip()
            continue
        if current:
            current = f"{current} {line}".strip()
            instructions.append(current)
            current = ""
        else:
            instructions.append(line)
    if current:
        instructions.append(current)
    return instructions


def _dockerfile_errors(dockerfile_text, workflow_text):
    """Return violations of the #121 portable container contract."""
    errors = []
    canonical_uv = _canonical_workflow_uv_version(workflow_text)
    if canonical_uv is None:
        errors.append(
            "ci.yml must pin the canonical UV_VERSION consumed by the "
            "container's uv source check"
        )

    instructions = _docker_instructions(dockerfile_text)
    if not instructions:
        return errors + ["Dockerfile must define container instructions"]

    from_entries = []
    for position, line in enumerate(instructions):
        match = re.match(
            r"(?i)^FROM[ \t]+(\S+)(?:[ \t]+AS[ \t]+(\S+))?[ \t]*$",
            line,
        )
        if match:
            from_entries.append(
                (position, match.group(1), match.group(2))
            )
    if not from_entries:
        return errors + ["Dockerfile must define a base image with FROM"]

    final_pos, final_image, _final_alias = from_entries[-1]
    if final_image != PORTABLE_BASE_IMAGE:
        errors.append(
            "Dockerfile final runtime image must be the portable Python "
            f"3.14 slim base image {PORTABLE_BASE_IMAGE!r} (found "
            f"{final_image!r})"
        )

    uv_stages = [
        entry
        for entry in from_entries
        if entry[1] == UV_SOURCE_IMAGE_REPO
        or entry[1].startswith(UV_SOURCE_IMAGE_REPO + ":")
        or entry[1].startswith(UV_SOURCE_IMAGE_REPO + "@")
    ]
    if len(uv_stages) != 1:
        errors.append(
            "Dockerfile must define exactly one multi-stage source from "
            "the pinned ghcr.io/astral-sh/uv image"
        )
    uv_stage = uv_stages[0] if len(uv_stages) == 1 else None
    if uv_stage is not None:
        uv_pos, uv_image, uv_alias = uv_stage
        if uv_pos >= final_pos:
            errors.append(
                "the pinned uv source must be a multi-stage build stage "
                "before the final runtime stage"
            )
        if not uv_alias:
            errors.append(
                "the pinned uv FROM stage must be aliased (e.g. AS uv) so "
                "the final stage can copy the uv binary from it"
            )
        if re.search(r"(?i):latest\b", uv_image):
            errors.append(
                "the uv source image must be pinned to an exact release "
                "tag, never a floating :latest tag"
            )
        else:
            last_segment = uv_image.rsplit("/", 1)[-1]
            tag = (
                last_segment.split(":", 1)[1]
                if ":" in last_segment
                else ""
            )
            if not re.fullmatch(r"\d+\.\d+\.\d+", tag):
                errors.append(
                    "the uv source image must use an exact x.y.z release "
                    f"tag (found {uv_image!r})"
                )
            elif canonical_uv is not None and tag != canonical_uv:
                errors.append(
                    "Dockerfile uv source image must match the workflow "
                    f"canonical UV_VERSION "
                    f"({UV_SOURCE_IMAGE_REPO}:{canonical_uv}); found "
                    f"{uv_image!r}"
                )
    if re.search(r"(?i):latest\b", dockerfile_text):
        errors.append("Dockerfile must not use a floating :latest tag")

    final_lines = instructions[final_pos + 1:]

    if uv_stage is not None and uv_stage[2]:
        alias = re.escape(uv_stage[2])
        copy_uv_pattern = re.compile(
            r"(?i)^COPY[ \t]+--from="
            + alias
            + r"[ \t]+/uv[ \t]+/\S+[ \t]*$"
        )
        if not any(copy_uv_pattern.match(line) for line in final_lines):
            errors.append(
                "the final stage must copy the pinned /uv binary from the "
                "uv stage (e.g. COPY --from=uv /uv /usr/local/bin/uv)"
            )

    if not any(
        re.match(
            r"(?i)^ENV[ \t]+UV_PROJECT_ENVIRONMENT[ \t=]+/opt/venv[ \t]*$",
            line,
        )
        for line in final_lines
    ):
        errors.append(
            "Dockerfile must configure ENV UV_PROJECT_ENVIRONMENT=/opt/venv "
            "so the locked runtime environment lives outside the app tree"
        )
    if not any(
        re.match(r"(?i)^ENV[ \t]+PATH[ \t=]+", line)
        and "/opt/venv/bin" in line
        for line in final_lines
    ):
        errors.append(
            "Dockerfile must put /opt/venv/bin on PATH so entrypoint "
            "python and gunicorn resolve to the locked runtime"
        )

    if not any(
        re.match(r"(?i)^WORKDIR[ \t]+/app[ \t]*$", line)
        for line in final_lines
    ):
        errors.append("Dockerfile must keep WORKDIR /app")

    metadata_requirements = ("pyproject.toml", "uv.lock")
    metadata_positions = {name: [] for name in metadata_requirements}
    app_copy_positions = []
    sync_positions = []
    collectstatic_positions = []
    for pos, line in enumerate(final_lines):
        if re.match(r"(?i)^COPY[ \t]", line):
            if re.search(r"(?i)--from=", line):
                continue
            copied = [
                name
                for name in metadata_requirements
                if re.search(
                    r"(?<![\w.-])"
                    + re.escape(name)
                    + r"(?![\w.-])",
                    line,
                )
            ]
            if copied:
                for name in copied:
                    metadata_positions[name].append(pos)
            elif re.match(r"(?i)^COPY[ \t]+\.(?:/)?[ \t]+", line):
                app_copy_positions.append(pos)
        if re.match(r"(?i)^RUN[ \t]", line) and re.search(
            r"\buv sync\b", line
        ):
            sync_positions.append((pos, line))
        if re.match(r"(?i)^RUN[ \t]", line) and "collectstatic" in line:
            collectstatic_positions.append((pos, line))

    for name, positions in metadata_positions.items():
        if not positions:
            errors.append(
                f"the final stage must COPY {name} before installing "
                "dependencies and before application source for layer "
                "caching"
            )
    if not app_copy_positions:
        errors.append(
            "the final stage must COPY the application source (e.g. "
            "COPY . .) after the dependency install"
        )
    if not sync_positions:
        errors.append(
            "the final stage must install dependencies with 'uv sync'"
        )
    if len(sync_positions) > 1:
        errors.append(
            "the final stage must run a single locked 'uv sync' install"
        )
    metadata_all = [
        pos
        for positions in metadata_positions.values()
        for pos in positions
    ]
    first_app = min(app_copy_positions) if app_copy_positions else None
    first_sync = (
        min(pos for pos, _line in sync_positions)
        if sync_positions
        else None
    )
    last_sync = (
        max(pos for pos, _line in sync_positions)
        if sync_positions
        else None
    )
    if metadata_all and first_sync is not None:
        if max(metadata_all) > first_sync:
            errors.append(
                "the final stage must COPY pyproject.toml and uv.lock "
                "before running uv sync"
            )
    if metadata_all and first_app is not None:
        if max(metadata_all) > first_app:
            errors.append(
                "the final stage must COPY pyproject.toml and uv.lock "
                "before application source for layer caching"
            )
    if last_sync is not None and first_app is not None:
        if last_sync > first_app:
            errors.append(
                "the final stage must install dependencies before copying "
                "application source for layer caching"
            )

    for _pos, line in sync_positions:
        tokens = line.replace("=", " ").split()
        if "--locked" not in tokens:
            errors.append(
                "the container dependency install must use "
                "'uv sync --locked'"
            )
        if "--no-dev" not in tokens:
            errors.append(
                "the container dependency install must exclude development "
                "tools with '--no-dev'"
            )
        if "--inexact" in tokens:
            errors.append(
                "the portable container must not use the Lambda-era "
                "'--inexact' sync flag"
            )
        extras = re.findall(r"--extra[ \t=]+([A-Za-z0-9_.-]+)", line)
        if extras != ["production"]:
            errors.append(
                "the container dependency install must include exactly the "
                f"'--extra production' ship set (found extras: {extras!r})"
            )
        if re.search(r"--all-extras\b", line):
            errors.append(
                "the container dependency install must not use "
                "--all-extras"
            )
        if re.search(r"--no-locked\b", line):
            errors.append(
                "the container dependency install must not disable locked "
                "mode"
            )

    if len(collectstatic_positions) != 1:
        errors.append(
            "Dockerfile must run exactly one build-time collectstatic step"
        )
    else:
        collectstatic_pos, collectstatic_run = collectstatic_positions[0]
        if not re.search(
            r"manage\.py[ \t]+collectstatic[ \t]+--noinput(?:\s|$)",
            collectstatic_run,
        ):
            errors.append(
                "build-time static collection must run "
                "'manage.py collectstatic --noinput'"
            )
        if "DJANGO_SETTINGS_MODULE=config.settings.production" not in (
            collectstatic_run
        ):
            errors.append(
                "build-time collectstatic must use the production settings "
                "module"
            )
        if not re.search(r"(?:^|\s)SECRET_KEY=[^\s]+", collectstatic_run):
            errors.append(
                "build-time collectstatic must supply a build-only "
                "placeholder SECRET_KEY"
            )
        if not re.search(r"(?:^|\s)DATABASE_URL=[^\s]+", collectstatic_run):
            errors.append(
                "build-time collectstatic must supply a build-only "
                "placeholder DATABASE_URL"
            )
        if re.search(r"(?i)\b(?:AWS|RDS)_[A-Z0-9_]+", collectstatic_run):
            errors.append(
                "build-time collectstatic must use only placeholder values, "
                "not cloud credentials"
            )
        if first_app is not None and collectstatic_pos < first_app:
            errors.append(
                "build-time collectstatic must run after COPY . . so the "
                "application static assets are present"
            )

    if any(
        re.match(
            r"(?i)^ENV[ \t]+(?:SECRET_KEY|DATABASE_URL)[ \t=]",
            line,
        )
        for line in instructions
    ):
        errors.append(
            "Dockerfile must not bake SECRET_KEY or DATABASE_URL into ENV; "
            "use inline build-only placeholders for collectstatic"
        )

    if PIP_INSTALL_RE.search(dockerfile_text) or re.search(
        r"(?i)\bpip(?:3)?\b", dockerfile_text
    ):
        errors.append(
            "Dockerfile must not install or reference pip; dependencies "
            "come from locked uv sync"
        )
    if re.search(r"(?i)requirements", dockerfile_text):
        errors.append(
            "Dockerfile must not reference legacy requirements files"
        )
    if re.search(
        r"(?i)public\.ecr\.aws/lambda|\bconfig\.asgi\b|\bmangum\b|"
        r"--extra[ \t=]+lambda\b",
        dockerfile_text,
    ):
        errors.append(
            "Dockerfile must not retain the Lambda runtime, handler, or "
            "lambda extra"
        )

    entrypoint_lines = [
        line
        for line in final_lines
        if re.match(r"(?i)^ENTRYPOINT[ \t]", line)
    ]
    if len(entrypoint_lines) != 1:
        errors.append("Dockerfile must define exactly one ENTRYPOINT")
    elif not re.match(
        r'(?i)^ENTRYPOINT[ \t]+\[[ \t]*"/app/entrypoint\.sh"[ \t]*\]$',
        entrypoint_lines[0],
    ):
        errors.append(
            "Dockerfile ENTRYPOINT must exec /app/entrypoint.sh"
        )
    cmd_lines = [
        line for line in final_lines if re.match(r"(?i)^CMD[ \t]", line)
    ]
    if cmd_lines:
        errors.append(
            "Dockerfile must not define a CMD; the entrypoint execs gunicorn "
            "using the runtime PORT"
        )
    return errors


def _compose_errors(compose_text):
    """Return violations of the #121 single-service Compose contract."""
    errors = []
    try:
        data = yaml.safe_load(compose_text)
    except yaml.YAMLError as exc:
        return [f"compose.yaml is not valid YAML: {exc}"]
    if not isinstance(data, dict):
        return ["compose.yaml must be a YAML mapping"]
    services = data.get("services")
    if not isinstance(services, dict):
        return ["compose.yaml must define a services mapping"]
    if len(services) != 1:
        errors.append(
            "compose.yaml must define exactly one service "
            f"(found {len(services)})"
        )
    service = next(iter(services.values())) if services else None
    if not isinstance(service, dict):
        return errors + ["compose.yaml service must be a mapping"]

    build = service.get("build")
    if build != "." and not (
        isinstance(build, dict) and build.get("context") == "."
    ):
        errors.append(
            "compose.yaml service must build the local image from the "
            "repository root context '.'"
        )

    env_file = service.get("env_file")
    env_entries = []
    if isinstance(env_file, str):
        env_entries.append(env_file)
    elif isinstance(env_file, list):
        for entry in env_file:
            if isinstance(entry, str):
                env_entries.append(entry)
            elif isinstance(entry, dict) and isinstance(entry.get("path"), str):
                env_entries.append(entry["path"])
    if ".env" not in env_entries:
        errors.append(
            "compose.yaml service must load runtime configuration from the "
            ".env environment file"
        )

    ports = service.get("ports")
    normalized_ports = []
    if isinstance(ports, list):
        for entry in ports:
            if isinstance(entry, str):
                normalized_ports.append(entry.strip())
            elif isinstance(entry, dict):
                normalized_ports.append(
                    f"{entry.get('published')}:{entry.get('target')}"
                )
    if "${PORT:-8000}:${PORT:-8000}" not in normalized_ports:
        errors.append(
            "compose.yaml must publish '${PORT:-8000}:${PORT:-8000}' so a "
            "custom PORT is honored on both sides of the container boundary"
        )

    environment = service.get("environment")
    port_set = False
    if isinstance(environment, dict):
        port_set = environment.get("PORT") == "${PORT:-8000}"
    elif isinstance(environment, list):
        port_set = "PORT=${PORT:-8000}" in [
            entry.strip() for entry in environment if isinstance(entry, str)
        ]
    if not port_set:
        errors.append(
            "compose.yaml service must pass PORT=${PORT:-8000} to the "
            "container"
        )

    if re.search(
        r"(?i)(?<![a-z0-9])(?:aws|lambda|cloudfront|rds|s3|ecr|sam|cloudformation)(?![a-z0-9])",
        compose_text,
    ):
        errors.append(
            "compose.yaml must stay host-agnostic with no AWS-specific "
            "references"
        )
    if "seed_hplc_data" not in compose_text:
        errors.append(
            "compose.yaml must document the manual one-time "
            "seed_hplc_data command"
        )
    for forbidden_key in ("command", "entrypoint"):
        value = service.get(forbidden_key)
        if value is not None and "seed_hplc_data" in str(value):
            errors.append(
                f"compose.yaml must not run seed_hplc_data automatically "
                f"through service {forbidden_key}"
            )
    return errors


def _env_example_errors(text):
    """Return violations of the #121 generic environment template contract."""
    errors = []
    required_keys = (
        "SECRET_KEY",
        "DEBUG",
        "ALLOWED_HOSTS",
        "CSRF_TRUSTED_ORIGINS",
        "DATABASE_URL",
        "PORT",
        "THROTTLE_RATE_SIMULATE",
        "THROTTLE_RATE_SCORES",
    )
    for key in required_keys:
        if not re.search(rf"(?m)^{re.escape(key)}=.+$", text):
            errors.append(
                f".env.example must define generic variable {key}"
            )
    if not re.search(r"(?m)^PORT=8000$", text):
        errors.append(".env.example must default PORT=8000")
    if not re.search(r"(?m)^DATABASE_URL=postgres(?:ql)?://\S+$", text):
        errors.append(
            ".env.example must document a PostgreSQL DATABASE_URL placeholder"
        )
    forbidden = re.search(
        r"(?i)(?<![a-z0-9])(?:aws|s3|rds|lambda|cloudfront|ecr|sam|cloudformation)(?![a-z0-9])",
        text,
    )
    if forbidden is not None:
        errors.append(
            ".env.example must not mention provider-specific variable or "
            f"service names (found {forbidden.group(0)!r})"
        )
    return errors


def _security_scan_job_errors(workflow_text):
    """Return violations of the #108 locked-export security-scan wiring."""
    job = _job_block(workflow_text, "security-scan")
    if not job:
        return [
            ".github/workflows/ci.yml must define a security-scan job"
        ]
    errors = _uv_wiring_errors(workflow_text, "security-scan")

    export_step = _step_block(workflow_text, SECURITY_SCAN_EXPORT_STEP)
    if export_step is None:
        errors.append(
            "the security-scan job must keep the ephemeral lock-derived "
            f"'{SECURITY_SCAN_EXPORT_STEP}' step"
        )
    elif PRODUCTION_EXPORT_RUN_RE.search(export_step) is None:
        errors.append(
            "the security-scan job must export the production ship set from "
            "the committed lockfile with 'uv export --locked --no-dev "
            "--extra production --no-hashes --no-emit-project --output-file "
            f'"{PRODUCTION_EXPORT_PATH}"\''
        )

    pip_audit_step = _step_block(
        workflow_text, SECURITY_SCAN_PIP_AUDIT_STEP
    )
    if pip_audit_step is None:
        errors.append(
            "the security-scan job must keep the blocking pip-audit step"
        )
    else:
        match = PIP_AUDIT_RUN_RE.search(pip_audit_step)
        if match is None:
            errors.append(
                "pip-audit must run via uv tool execution with the exact "
                f"pin: uv tool run --from {PIP_AUDIT_PIN} pip-audit ..."
            )
        else:
            run = match.group(1)
            if not run.startswith(
                f"uv tool run --from {PIP_AUDIT_PIN} pip-audit "
            ):
                errors.append(
                    "pip-audit must run via uv tool execution with the "
                    f"exact pin --from {PIP_AUDIT_PIN}"
                )
            if "|| true" in run or "|| exit 0" in run:
                errors.append(
                    "the pip-audit step must remain blocking (R008): no "
                    "'|| true' or '|| exit 0'"
                )
            if f'-r "{PRODUCTION_EXPORT_PATH}"' not in run:
                errors.append(
                    "pip-audit must audit the ephemeral production export "
                    f'in declaration mode (-r "{PRODUCTION_EXPORT_PATH}")'
                )
            if "requirements/" in run:
                errors.append(
                    "pip-audit must not scan a legacy requirements path"
                )
            if "--format json" not in run:
                errors.append("pip-audit must keep --format json")
            if "--output pip-audit-results.json" not in run:
                errors.append(
                    "pip-audit must keep writing pip-audit-results.json"
                )
            for advisory in DRF_ADVISORY_IGNORES:
                if f"--ignore-vuln {advisory}" not in run:
                    errors.append(
                        f"pip-audit must allowlist {advisory} (deliberate "
                        "DRF pin, R020/D015)"
                    )
            if run.count("--ignore-vuln") != 2:
                errors.append(
                    "the pip-audit allowlist must stay exactly the two DRF "
                    "advisories; widening it weakens R008"
                )

    safety_step = _step_block(workflow_text, SECURITY_SCAN_SAFETY_STEP)
    if safety_step is None:
        errors.append(
            "the security-scan job must keep the advisory safety step"
        )
    else:
        match = SAFETY_RUN_RE.search(safety_step)
        if match is None:
            errors.append(
                "safety must run via uv tool execution against the "
                "production export"
            )
        else:
            run = match.group(1)
            if not run.startswith("uv tool run safety check "):
                errors.append(
                    "safety must run unpinned via 'uv tool run safety check'"
                )
            if "safety==" in run or re.search(r"--from[ \t]+safety==", run):
                errors.append("safety must remain unpinned")
            if f'-r "{PRODUCTION_EXPORT_PATH}"' not in run:
                errors.append(
                    "safety must scan the ephemeral production export with "
                    f'-r "{PRODUCTION_EXPORT_PATH}"'
                )
            if "--output json" not in run:
                errors.append("safety must keep --output json")
            if "> safety-results.json" not in run:
                errors.append("safety must keep writing safety-results.json")
            if "|| true" not in run:
                errors.append(
                    "the safety step must stay explicitly advisory with "
                    "'|| true' (deprecated scanner; R008 is pip-audit)"
                )

    upload_step = _step_block(workflow_text, SECURITY_SCAN_UPLOAD_STEP)
    if upload_step is None:
        errors.append(
            "the security-scan job must keep the 'Upload scan results' step"
        )
    else:
        if not re.search(
            r"(?m)^[ \t]*uses:[ \t]*actions/upload-artifact@v5[ \t]*$",
            upload_step,
        ):
            errors.append(
                "security scan results must upload via "
                "actions/upload-artifact@v5"
            )
        if not re.search(
            r"(?m)^[ \t]*name:[ \t]*security-scan-results[ \t]*$",
            upload_step,
        ):
            errors.append(
                "the scan artifact name must remain security-scan-results"
            )
        for artifact in (
            "pip-audit-results.json",
            "safety-results.json",
        ):
            if not re.search(
                r"(?m)^[ \t]*" + re.escape(artifact) + r"[ \t]*$",
                upload_step,
            ):
                errors.append(
                    "the scan artifact must keep including "
                    f"{artifact}"
                )
        if not re.search(
            r"(?m)^[ \t]*retention-days:[ \t]*30[ \t]*$", upload_step
        ):
            errors.append(
                "the scan artifact must keep retention-days: 30"
            )

    if re.search(r"continue-on-error[ \t]*:[ \t]*true", job):
        errors.append(
            "security-scan steps must not use continue-on-error: true; "
            "pip-audit is blocking and safety uses '|| true'"
        )

    positions = []
    for marker in (
        export_step,
        pip_audit_step,
        safety_step,
        upload_step,
    ):
        positions.append(job.find(marker) if marker else -1)
    if all(position >= 0 for position in positions):
        export_pos, pip_pos, safety_pos, upload_pos = positions
        if not (
            export_pos < pip_pos
            and export_pos < safety_pos
            and pip_pos < upload_pos
            and safety_pos < upload_pos
        ):
            errors.append(
                "the security-scan job must export before scanning and "
                "upload after both scanners"
            )
    return errors


def _ty_config_errors(pyproject_text):
    """Return violations of the ty contract in pyproject.toml."""
    try:
        data = tomllib.loads(pyproject_text)
    except tomllib.TOMLDecodeError as exc:
        return [f"pyproject.toml is not valid TOML: {exc}"]
    tool = data.get("tool", {})
    if "pytest" in tool:
        return [
            "pytest configuration must stay in pytest.ini, not pyproject.toml"
        ]
    ty = tool.get("ty")
    if not isinstance(ty, dict):
        return ["pyproject.toml must define a [tool.ty] configuration"]
    errors = []
    environment = ty.get("environment")
    if not isinstance(environment, dict):
        errors.append(
            "pyproject.toml must define [tool.ty.environment] settings"
        )
    else:
        if environment.get("python-version") != "3.14":
            errors.append("[tool.ty.environment] python-version must be '3.14'")
        root = environment.get("root")
        if not isinstance(root, list) or not {".", "apps", "chemically"}.issubset(
            set(root)
        ):
            errors.append(
                "[tool.ty.environment] root must include '.', 'apps', and "
                "'chemically' so all project packages resolve"
            )
    src = ty.get("src")
    if not isinstance(src, dict):
        errors.append("pyproject.toml must define [tool.ty.src] settings")
    else:
        exclude = src.get("exclude")
        if not isinstance(exclude, list):
            errors.append("[tool.ty.src] exclude must be a list")
        else:
            for pattern in (
                ".git",
                "__pycache__",
                "*/migrations/*",
                "**/migrations/**",
                ".agents",
                "agent",
                "_bmad",
                ".venv",
            ):
                if pattern not in exclude:
                    errors.append(f"[tool.ty.src] exclude must cover {pattern}")
    terminal = ty.get("terminal")
    if not isinstance(terminal, dict):
        errors.append(
            "pyproject.toml must define [tool.ty.terminal] with "
            "error-on-warning = false"
        )
    elif terminal.get("error-on-warning") is not False:
        errors.append(
            "[tool.ty.terminal] error-on-warning must be false so warning "
            "diagnostics stay visible and non-blocking"
        )
    rules = ty.get("rules")
    if isinstance(rules, dict) and rules.get("all") == "ignore":
        errors.append(
            "[tool.ty.rules] must not globally ignore all diagnostics"
        )
    return errors


def _precommit_config_errors(text):
    """Return violations of the #102 local pre-commit hook contract."""
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        return [f".pre-commit-config.yaml is not valid YAML: {exc}"]
    if not isinstance(data, dict):
        return [".pre-commit-config.yaml must parse to a mapping"]
    errors = []
    repos = data.get("repos")
    if not isinstance(repos, list) or not repos:
        return errors + [".pre-commit-config.yaml must define repos"]
    hooks_by_id = {}
    for repo in repos:
        if not isinstance(repo, dict):
            errors.append("each pre-commit repo entry must be a mapping")
            continue
        if repo.get("repo") != "local":
            errors.append(
                "pre-commit repos must be local (no remote repo downloads)"
            )
        if "rev" in repo:
            errors.append("local pre-commit repos must not declare rev")
        if "additional_dependencies" in repo:
            errors.append(
                "pre-commit repos must not declare additional_dependencies"
            )
        hooks = repo.get("hooks")
        if not isinstance(hooks, list) or not hooks:
            errors.append("each local pre-commit repo must define hooks")
            continue
        for hook in hooks:
            if not isinstance(hook, dict):
                errors.append("each pre-commit hook must be a mapping")
                continue
            hook_id = hook.get("id")
            if hook.get("language") != "system":
                errors.append(
                    f"pre-commit hook {hook_id!r} must use language: system"
                )
            if hook.get("stages") != ["pre-commit"]:
                errors.append(
                    f"pre-commit hook {hook_id!r} must run on the "
                    "pre-commit (commit) stage only"
                )
            if "additional_dependencies" in hook:
                errors.append(
                    f"pre-commit hook {hook_id!r} must not declare "
                    "additional_dependencies"
                )
            if not isinstance(hook_id, str) or hook_id in hooks_by_id:
                errors.append(
                    f"pre-commit hook id {hook_id!r} must be unique"
                )
                continue
            hooks_by_id[hook_id] = hook
    expected_ids = {"ruff-check-fix", "ty-check"}
    if set(hooks_by_id) != expected_ids:
        errors.append(
            "pre-commit hooks must be exactly ruff-check-fix and ty-check "
            f"(found {sorted(hooks_by_id)})"
        )
    ruff_hook = hooks_by_id.get("ruff-check-fix")
    if ruff_hook is not None:
        entry = str(ruff_hook.get("entry", "")).split()
        if entry != ["ruff", "check", "--fix"]:
            errors.append("ruff-check-fix entry must run 'ruff check --fix'")
        if ruff_hook.get("pass_filenames") is False:
            errors.append(
                "ruff-check-fix must receive staged filenames "
                "(pass_filenames cannot be false)"
            )
        ruff_exclude = ruff_hook.get("exclude")
        if not isinstance(ruff_exclude, str) or "migrations" not in ruff_exclude:
            errors.append(
                "ruff-check-fix must exclude Django migrations to match "
                "[tool.ruff] for explicitly passed staged filenames"
            )
    ty_hook = hooks_by_id.get("ty-check")
    if ty_hook is not None:
        entry = str(ty_hook.get("entry", "")).split()
        if entry != ["ty", "check"]:
            errors.append("ty-check entry must run 'ty check'")
        if ty_hook.get("pass_filenames") is not False:
            errors.append(
                "ty-check must run whole-project 'ty check' with "
                "pass_filenames: false"
            )
    return errors


def _common_gate_doc_errors(text):
    """Return violations shared by every developer doc's gate contract."""
    errors = []
    if re.search(r"(?i)flake8", text):
        errors.append("documentation must not reference flake8")
    if "ruff check ." not in text:
        errors.append("documentation must retain 'ruff check .'")
    if "ty check" not in text:
        errors.append("documentation must retain 'ty check'")
    if STRICT_MODE_CLAIM_RE.search(text):
        errors.append("documentation must not claim ty strict-mode enforcement")
    return errors


def _precommit_doc_errors(text):
    """Return violations of the #102 local pre-commit documentation contract."""
    errors = _common_gate_doc_errors(text)
    if "pre-commit install" not in text:
        errors.append("documentation must include 'pre-commit install'")
    if "pre-commit run --all-files" not in text:
        errors.append(
            "documentation must include 'pre-commit run --all-files'"
        )
    if not LOCAL_ONLY_PRECOMMIT_RE.search(text):
        errors.append(
            "documentation must explain that pre-commit hooks are a "
            "local-only convenience"
        )
    return errors


def _precommit_workflow_errors(workflow_text):
    """Return violations of the #102 local-only pre-commit CI boundary."""
    if re.search(r"(?i)pre-commit", workflow_text):
        return [
            "ci.yml must not execute or validate pre-commit hooks"
        ]
    return []


def _agents_doc_errors(text):
    """Return violations of the developer-doc ruff/Python 3.14 contract."""
    errors = _common_gate_doc_errors(text)
    if "Python 3.14" not in text:
        errors.append("AGENTS.md must state Python 3.14")
    if re.search(r"\b3\.1[12]\b", text):
        errors.append("AGENTS.md must not claim Python 3.11/3.12")
    if "pytest" not in text:
        errors.append("AGENTS.md must document pytest as the CI test command")
    if "CI runs both" in text:
        errors.append(
            "AGENTS.md must not claim CI runs both test runners "
            "(python manage.py test is local-only)"
        )
    ci_order_lines = [
        line for line in text.splitlines() if "CI order" in line
    ]
    if not ci_order_lines or not any(
        "ruff" in line.lower() for line in ci_order_lines
    ):
        errors.append(
            "AGENTS.md CI order must document the ruff lint gate"
        )
    if not any(TY_DOC_WORD_RE.search(line) for line in ci_order_lines):
        errors.append(
            "AGENTS.md CI order must document the ty typecheck gate"
        )
    return errors


def _readme_doc_errors(text):
    """Return violations of the README quality-gate and CI-test contract."""
    errors = _common_gate_doc_errors(text)
    if "typecheck" not in text.lower():
        errors.append("README.md must document the typecheck CI job")
    if "makemigrations --check" not in text:
        errors.append(
            "README.md must document the missing-migration CI check"
        )
    if not text.endswith("\n"):
        errors.append("README.md must end with a trailing newline")
    return errors


def _ops_playbook_doc_errors(text):
    """Return violations of the OPS_PLAYBOOK quality-gate contract."""
    errors = _common_gate_doc_errors(text)
    pipeline_lines = [
        line
        for line in text.splitlines()
        if "Security Scan" in line and "Lint" in line
    ]
    if not pipeline_lines:
        errors.append(
            "OPS_PLAYBOOK.md must keep a documented CI pipeline order."
        )
    else:
        if not any("ruff" in line.lower() for line in pipeline_lines):
            errors.append(
                "OPS_PLAYBOOK.md CI order must name the ruff lint gate."
            )
        if not any(
            TY_DOC_WORD_RE.search(line) for line in pipeline_lines
        ):
            errors.append(
                "OPS_PLAYBOOK.md CI order must name the ty typecheck gate."
            )
        if not any("parallel" in line.lower() for line in pipeline_lines):
            errors.append(
                "OPS_PLAYBOOK.md CI order must describe the independent "
                "lint/typecheck/test jobs as parallel."
            )
    return errors


ACTIVE_DOCS = {
    "AGENTS.md": AGENTS_DOC,
    "README.md": README,
    "OPS_PLAYBOOK.md": OPS_PLAYBOOK,
}

OBSOLETE_DOC_DEPLOYMENT_PATTERNS = (
    (
        r"\b(?:Lambda|CloudFront|CloudWatch|CloudFormation|WAFv2?|RDS|"
        r"ECR|SAM|S3)\b",
        "obsolete cloud service name",
    ),
    (
        r"\bAWS_(?:ACCESS_KEY_ID|SECRET_ACCESS_KEY|STORAGE_BUCKET_NAME|"
        r"S3_[A-Z0-9_]+|REGION|ACCOUNT_ID)\b",
        "obsolete AWS credential or bucket variable",
    ),
    (r"\bRDS_[A-Z0-9_]+\b", "obsolete RDS variable"),
    (
        r"(?i)\bsam[ \t]+(?:deploy|build)\b|"
        r"\baws[ \t]+(?:cloudformation|lambda|logs|iam|ecs|ecr|s3|rds|"
        r"cloudwatch)\b",
        "obsolete AWS/SAM CLI deployment command",
    ),
    (
        r"template\.yaml|edge-template\.yaml|deploy\.yml|"
        r"diagnose-guard\.yml|edge_canary_observe\.yml",
        "obsolete deployment template or workflow",
    ),
    (
        r"\bORIGIN_(?:HEADER_)?(?:NAME|SECRET)\b|OriginSecret|"
        r"X-ChemicAlly-Origin|origin[- ]guard|\btwo-stack\b|\bcanary\b|"
        r"\bedge stack\b|\bedge rate\b",
        "obsolete edge/origin-guard operation",
    ),
    (
        r"\.ebextensions\b|\.platform\b|Elastic Beanstalk",
        "obsolete Elastic Beanstalk artifact",
    ),
    (
        r"\bus-east-[12]\b|768125641662|"
        r"Live AWS Resource Inventory|Function URL|Live Lambda|"
        r"Docker build/push|SAM deploy",
        "obsolete AWS deployment runbook detail",
    ),
    (r"(?i)secrets? matrix", "obsolete secrets matrix"),
)

ACTIVE_DOC_CONTRACT_TERMS = (
    ("provider-neutral contract", r"(?i)provider[- ]neutral"),
    ("portable container", r"(?i)portable(?: OCI)? container"),
    ("Dockerfile", r"\bDockerfile\b"),
    ("Docker Compose", r"(?i)\b(?:Docker )?Compose\b"),
    ("SECRET_KEY", r"\bSECRET_KEY\b"),
    ("DATABASE_URL", r"\bDATABASE_URL\b"),
    ("ALLOWED_HOSTS", r"\bALLOWED_HOSTS\b"),
    ("CSRF_TRUSTED_ORIGINS", r"\bCSRF_TRUSTED_ORIGINS\b"),
    ("PORT", r"\bPORT\b"),
    ("THROTTLE_RATE_SIMULATE", r"\bTHROTTLE_RATE_SIMULATE\b"),
    ("THROTTLE_RATE_SCORES", r"\bTHROTTLE_RATE_SCORES\b"),
    ("production settings module", r"config\.settings\.production"),
    ("WhiteNoise", r"\bWhiteNoise\b"),
    ("build-time collectstatic", r"collectstatic"),
    ("entrypoint migrate", r"migrate --noinput"),
    ("cache table bootstrap", r"createcachetable"),
    ("manual seed command", r"seed_hplc_data"),
    ("checks-only CI", r"(?i)checks[- ]only"),
    ("live probe script", r"scripts/live_probe\.py"),
    ("live probe base URL", r"CHEMICALLY_PROBE_BASE_URL"),
    ("deferred follow-ups", r"(?i)\bdeferred\b"),
    ("TLS deferred topic", r"(?i)\bTLS\b"),
    ("DNS deferred topic", r"(?i)\bDNS\b"),
    (
        "secrets layout deferred topic",
        r"(?i)secrets? (?:layout|placement|storage|file layout)",
    ),
    (
        "database provider deferred topic",
        r"(?i)database provider|managed Postgres|PostgreSQL provider",
    ),
    (
        "hosting adapter deferred topic",
        r"(?i)hosting (?:selection|provider|adapter)|"
        r"deploy(?:ment)? (?:adapter|workflow)",
    ),
    ("AWS teardown deferred topic", r"(?i)AWS(?: resource)? teardown"),
)


def _active_doc_contract_errors(text):
    """Return violations of the ticket #125 provider-neutral docs contract."""
    errors = []
    for pattern, label in OBSOLETE_DOC_DEPLOYMENT_PATTERNS:
        match = re.search(pattern, text)
        if match is not None:
            errors.append(
                f"active documentation must not retain {label} "
                f"(matched {match.group(0)!r})"
            )
    for label, pattern in ACTIVE_DOC_CONTRACT_TERMS:
        if re.search(pattern, text) is None:
            errors.append(
                "active documentation must document the provider-neutral "
                f"contract item: {label}"
            )
    return errors


class ProviderNeutralDocumentationTests(SimpleTestCase):
    """Ticket #125: active docs describe the portable container contract."""

    def test_active_docs_satisfy_provider_neutral_contract(self):
        for name, doc in ACTIVE_DOCS.items():
            with self.subTest(doc=name):
                text = doc.read_text(encoding="utf-8")
                self.assertEqual(
                    _active_doc_contract_errors(text),
                    [],
                    f"{name} must document the provider-neutral container "
                    "and checks-only CI contract without obsolete AWS runbooks",
                )


class ProviderNeutralDocumentationNegativeTests(SimpleTestCase):
    """Mutation negatives prove the ticket #125 docs guard bites."""

    def test_doc_contract_mutations_are_detected(self):
        obsolete_mutations = (
            "CloudFront distribution",
            "AWS_ACCESS_KEY_ID=example",
            "sam deploy --stack-name chemically",
            "aws cloudformation deploy --stack-name chemically",
            "ORIGIN_HEADER_SECRET=example",
            "Docker build/push to ECR",
        )
        contract_mutations = (
            (
                "missing-database-url",
                "DATABASE_URL",
                "DB_URL",
            ),
            (
                "missing-whitenoise",
                "WhiteNoise",
                "staticfiles",
            ),
            (
                "missing-deferred",
                "deferred",
                "handled",
            ),
            (
                "missing-live-probe",
                "scripts/live_probe.py",
                "scripts/smoke.py",
            ),
            (
                "missing-cache-table",
                "createcachetable",
                "migrate",
            ),
            (
                "missing-manual-seed",
                "seed_hplc_data",
                "seed_data",
            ),
            (
                "missing-checks-only",
                "checks-only",
                "build-and-deploy",
            ),
        )
        for name, doc in ACTIVE_DOCS.items():
            text = doc.read_text(encoding="utf-8")
            for injection in obsolete_mutations:
                with self.subTest(doc=name, mutation=injection):
                    mutated = text + f"\n# {injection}\n"
                    self.assertNotEqual(mutated, text)
                    self.assertTrue(
                        _active_doc_contract_errors(mutated),
                        f"{name} docs guard missed obsolete injection: "
                        f"{injection}",
                    )
            for label, old, new in contract_mutations:
                with self.subTest(doc=name, mutation=label):
                    self.assertIn(old, text)
                    if old == "deferred":
                        mutated = re.sub(
                            r"(?i)deferred", new, text
                        )
                    elif old == "checks-only":
                        mutated = re.sub(
                            r"(?i)checks[- ]only", new, text
                        )
                    else:
                        mutated = text.replace(old, new)
                    self.assertNotEqual(mutated, text)
                    self.assertTrue(
                        _active_doc_contract_errors(mutated),
                        f"{name} docs guard missed contract mutation: {label}",
                    )


class ProjectManifestTests(SimpleTestCase):
    """Ticket #106: uv project manifest preserves dependency declarations."""

    def _data(self):
        return tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))

    def test_pyproject_is_valid_toml_and_matches_manifest_contract(self):
        self.assertTrue(
            PYPROJECT.is_file(),
            "pyproject.toml must be the uv project manifest.",
        )
        text = PYPROJECT.read_text(encoding="utf-8")
        tomllib.loads(text)
        self.assertEqual(_manifest_contract_errors(text), [])
        self.assertEqual(_development_dependencies_errors(text), [])

    def test_project_metadata_and_non_package_uv_setting(self):
        data = self._data()
        project = data["project"]
        self.assertEqual(project["name"], "chemic-ally")
        self.assertEqual(project["version"], "0.1.0")
        self.assertEqual(project["requires-python"], ">=3.14,<3.15")
        self.assertEqual(data["tool"]["uv"]["package"], False)
        self.assertNotIn(
            "build-system",
            data,
            "the app must stay a non-package project without a build backend",
        )

    def test_base_dependencies_preserve_exact_constraints(self):
        dependencies = self._data()["project"]["dependencies"]
        self.assertEqual(tuple(dependencies), BASE_DEPENDENCIES)
        for requirement in BASE_DEPENDENCIES:
            with self.subTest(requirement=requirement):
                self.assertIn(requirement, dependencies)
        self.assertEqual(len(dependencies), len(BASE_DEPENDENCIES))

    def test_optional_extras_match_production_set_only(self):
        optional = self._data()["project"]["optional-dependencies"]
        self.assertEqual(set(optional), {"production"})
        self.assertNotIn("lambda", optional)
        self.assertEqual(optional["production"], list(PRODUCTION_EXTRA))

    def test_removed_cloud_dependencies_are_absent_from_manifest(self):
        data = self._data()
        declared = [
            _requirement_name(dep)
            for dep in data["project"]["dependencies"]
        ]
        declared += [
            _requirement_name(dep)
            for deps in data["project"].get("optional-dependencies", {}).values()
            for dep in deps
        ]
        declared += [
            _requirement_name(dep)
            for dep in data["dependency-groups"]["dev"]
        ]
        for package in REMOVED_CLOUD_DEPENDENCIES:
            with self.subTest(package=package):
                self.assertNotIn(package, declared)

    def test_dev_group_preserves_dependencies_without_base_duplicates(self):
        data = self._data()
        dev = data["dependency-groups"]["dev"]
        self.assertEqual(tuple(dev), DEV_DEPENDENCIES)
        for requirement in DEV_DEPENDENCIES:
            with self.subTest(requirement=requirement):
                self.assertIn(requirement, dev)
        base_names = {
            _requirement_name(req)
            for req in data["project"]["dependencies"]
        }
        dev_names = [_requirement_name(req) for req in dev]
        self.assertEqual(len(dev_names), len(set(dev_names)))
        self.assertEqual(base_names.intersection(dev_names), set())

    def test_relevant_requirements_comments_are_preserved(self):
        text = PYPROJECT.read_text(encoding="utf-8")
        comments = (
            "# R016: base.py requires SECRET_KEY (no hard-coded fallback); "
            "pytest-env",
            "# Lint gate: behavior-parity rules live in pyproject.toml.",
            "# Typecheck gate: ty config lives in pyproject.toml. "
            "django-stubs supplies",
            "# Local-only commit-stage hooks (optional convenience; CI runs "
            "the direct",
            "# S05-T06 settings matrix: booting config.settings.production "
            "in a subprocess",
            "# tests/test_ci_gate.py parses the CI workflow, Compose file, "
            "and",
        )
        for comment in comments:
            with self.subTest(comment=comment):
                self.assertIn(comment, text)

    def test_no_python_version_file_or_managed_interpreter_config(self):
        self.assertFalse(
            (REPO_ROOT / ".python-version").exists(),
            "do not commit a .python-version file; CI/Lambda keep Python 3.14",
        )
        uv_config = self._data()["tool"]["uv"]
        self.assertNotIn(
            "python-downloads",
            uv_config,
            "do not add uv-managed interpreter download configuration",
        )


class ProjectManifestNegativeTests(SimpleTestCase):
    """Mutation negatives prove the uv manifest guards are not vacuous."""

    def test_manifest_contract_mutations_are_detected(self):
        text = PYPROJECT.read_text(encoding="utf-8")
        mutations = (
            (
                "project-name",
                'name = "chemic-ally"',
                'name = "chemically"',
            ),
            (
                "requires-python",
                'requires-python = ">=3.14,<3.15"',
                'requires-python = ">=3.12"',
            ),
            ("package-true", "package = false", "package = true"),
            (
                "base-pin-drift",
                '"Django==5.2.18"',
                '"Django==5.2.19"',
            ),
            (
                "base-relaxed-constraint",
                '"numpy>=2.1.0,<3"',
                '"numpy>=2.1.0"',
            ),
            (
                "base-cloud-dependency",
                '"whitenoise==6.12.0",\n',
                '"whitenoise==6.12.0",\n    "boto3==1.38.7",\n',
            ),
            (
                "lambda-extra-restored",
                'production = [\n',
                'lambda = [\n    "psycopg2-binary",\n'
                '    "mangum>=0.19",\n]\nproduction = [\n',
            ),
            (
                "dev-cloud-dependency",
                '    "pytest==8.4.0",\n',
                '    "pytest==8.4.0",\n    "mangum>=0.19",\n',
            ),
            (
                "production-extra",
                '"gunicorn==22.0.0"',
                '"gunicorn==22.0.1"',
            ),
            (
                "dev-duplicates-base",
                '    "pytest==8.4.0",\n',
                '    "pytest==8.4.0",\n    "Django==5.2.18",\n',
            ),
            (
                "build-system-added",
                "[project]\n",
                '[build-system]\nrequires = ["setuptools"]\n\n[project]\n',
            ),
        )
        for label, old, new in mutations:
            with self.subTest(mutation=label):
                self.assertIn(old, text)
                mutated = text.replace(old, new, 1)
                self.assertNotEqual(mutated, text)
                tomllib.loads(mutated)
                self.assertTrue(
                    _manifest_contract_errors(mutated),
                    f"manifest contract guard missed mutation: {label}",
                )


class UVLockfileTests(SimpleTestCase):
    """Ticket #106: universal uv.lock is committed and matches manifest pins."""

    def test_uv_lock_is_committed_valid_toml_and_satisfies_contract(self):
        self.assertTrue(
            UV_LOCK.is_file(),
            "uv.lock must be committed as the universal lockfile.",
        )
        text = UV_LOCK.read_text(encoding="utf-8")
        tomllib.loads(text)
        self.assertEqual(_lockfile_errors(text), [])

    def test_uv_lock_requires_python_matches_manifest_baseline(self):
        lock = tomllib.loads(UV_LOCK.read_text(encoding="utf-8"))
        self.assertIn("3.14", lock["requires-python"])
        self.assertNotIn("3.15", lock["requires-python"])

    def test_uv_lock_pins_key_dependencies_to_manifest_constraints(self):
        lock = tomllib.loads(UV_LOCK.read_text(encoding="utf-8"))
        packages = {
            entry["name"].lower(): entry["version"]
            for entry in lock["package"]
            if isinstance(entry, dict)
            and isinstance(entry.get("name"), str)
            and isinstance(entry.get("version"), str)
        }
        for name, expected in LOCKED_EXACT_VERSIONS.items():
            with self.subTest(package=name):
                self.assertEqual(packages.get(name), expected)
        for name, lower, upper in LOCKED_RANGES:
            with self.subTest(package=name):
                self.assertIn(name, packages)
                release = _release_tuple(packages[name])
                self.assertGreaterEqual(release, _release_tuple(lower))
                if upper is not None:
                    self.assertLess(release, _release_tuple(upper))

    def test_uv_lock_is_universal_and_locks_extras_and_dev_group(self):
        manifest = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))
        self.assertNotIn("environments", manifest["tool"]["uv"])
        lock = tomllib.loads(UV_LOCK.read_text(encoding="utf-8"))
        root = next(
            entry
            for entry in lock["package"]
            if entry.get("name") == "chemic-ally"
        )
        self.assertEqual(root["source"], {"virtual": "."})
        self.assertEqual(set(root["optional-dependencies"]), {"production"})
        self.assertEqual(set(root["dev-dependencies"]), {"dev"})


class UVLockfileNegativeTests(SimpleTestCase):
    """Mutation negatives prove the uv lockfile guards are not vacuous."""

    def test_lock_mutations_are_detected(self):
        text = UV_LOCK.read_text(encoding="utf-8")
        mutations = (
            (
                "lock-version",
                "version = 1\nrevision = 5",
                "version = 2\nrevision = 5",
            ),
            (
                "root-version",
                'name = "chemic-ally"\nversion = "0.1.0"',
                'name = "chemic-ally"\nversion = "0.2.0"',
            ),
            (
                "root-not-virtual",
                'source = { virtual = "." }',
                'source = { registry = "https://pypi.org/simple" }',
            ),
            (
                "django-drift",
                'name = "django"\nversion = "5.2.18"',
                'name = "django"\nversion = "5.2.19"',
            ),
            (
                "ruff-drift",
                'name = "ruff"\nversion = "0.17.8"',
                'name = "ruff"\nversion = "0.17.9"',
            ),
            (
                "production-extra-dropped",
                'provides-extras = ["production"]',
                "provides-extras = []",
            ),
        )
        for label, old, new in mutations:
            with self.subTest(mutation=label):
                self.assertIn(old, text)
                mutated = text.replace(old, new, 1)
                self.assertNotEqual(mutated, text)
                tomllib.loads(mutated)
                self.assertTrue(
                    _lockfile_errors(mutated),
                    f"lockfile guard missed mutation: {label}",
                )

    def test_removed_cloud_packages_in_lock_are_detected(self):
        text = UV_LOCK.read_text(encoding="utf-8")
        for package in REMOVED_CLOUD_DEPENDENCIES:
            with self.subTest(package=package):
                injected = (
                    text
                    + f'\n[[package]]\nname = "{package}"\n'
                    + 'version = "1.0.0"\n'
                )
                tomllib.loads(injected)
                self.assertTrue(_lockfile_errors(injected))


class UVLocalWorkflowDocsTests(SimpleTestCase):
    """Ticket #106: active developer docs use the uv local workflow."""

    COMMANDS_BY_DOC = {
        AGENTS_DOC: (
            "uv sync",
            "uv run python manage.py migrate",
            "uv run python manage.py runserver",
            "uv run pytest -v",
            "uv run ruff check .",
            "uv run ty check",
            "uv run pre-commit install",
            "uv run pre-commit run --all-files",
        ),
        README: (
            "uv sync",
            "uv run python manage.py migrate",
            "uv run python manage.py runserver",
            "uv run pytest -v",
            "uv run ruff check .",
            "uv run ty check",
            "uv run pre-commit install",
            "uv run pre-commit run --all-files",
        ),
        OPS_PLAYBOOK: (
            "uv sync",
            "uv run pytest -v",
            "uv run ruff check .",
            "uv run ty check",
            "uv run pre-commit install",
            "uv run pre-commit run --all-files",
        ),
    }

    def test_active_developer_docs_document_uv_workflow(self):
        for doc, commands in self.COMMANDS_BY_DOC.items():
            text = doc.read_text(encoding="utf-8")
            with self.subTest(doc=doc.name):
                self.assertEqual(_uv_workflow_doc_errors(text), [])
            for command in commands:
                with self.subTest(doc=doc.name, command=command):
                    self.assertIn(command, text)

    def test_readme_documents_python_314_baseline(self):
        text = README.read_text(encoding="utf-8")
        self.assertIn("Python 3.14", text)

    def test_ops_runbook_script_commands_use_locked_uv(self):
        text = OPS_PLAYBOOK.read_text(encoding="utf-8")
        self.assertEqual(_ops_runbook_command_errors(text), [])

    def test_ops_runbook_container_exec_commands_are_allowed(self):
        text = (
            "docker compose exec web python manage.py seed_hplc_data\n"
            "docker run --rm chemically python manage.py seed_hplc_data\n"
        )
        self.assertEqual(_ops_runbook_command_errors(text), [])

    def test_ops_runbook_bare_python_command_mutations_are_detected(self):
        text = OPS_PLAYBOOK.read_text(encoding="utf-8")
        for label, old, new in (
            (
                "script",
                "uv run python scripts/live_probe.py",
                "python scripts/live_probe.py",
            ),
            (
                "manage",
                "uv run python manage.py runserver",
                "python manage.py runserver",
            ),
            (
                "inline",
                'uv run python -c "import secrets',
                'python -c "import secrets',
            ),
        ):
            with self.subTest(mutation=label):
                mutated = text.replace(old, new, 1)
                self.assertNotEqual(mutated, text)
                self.assertTrue(_ops_runbook_command_errors(mutated))


class UVLocalWorkflowDocsNegativeTests(SimpleTestCase):
    """Mutation negatives prove the uv workflow docs guards are not vacuous."""

    def test_uv_workflow_doc_mutations_are_detected(self):
        mutations = (
            ("missing-uv-sync", "uv sync", "sync"),
            ("missing-uv-run", "uv run ", ""),
            ("missing-venv", ".venv", "virtualenv-dir"),
            ("missing-lockfile", "uv.lock", "lockfile"),
            (
                "manual-setup",
                "uv sync",
                "python -m venv venv && "
                "pip install -r requirements/development.txt",
            ),
        )
        for doc in (AGENTS_DOC, README, OPS_PLAYBOOK):
            text = doc.read_text(encoding="utf-8")
            for label, old, new in mutations:
                with self.subTest(doc=doc.name, mutation=label):
                    self.assertIn(old, text)
                    mutated = text.replace(old, new)
                    self.assertNotEqual(mutated, text)
                    self.assertTrue(
                        _uv_workflow_doc_errors(mutated),
                        f"{doc.name} uv workflow guard missed mutation: "
                        f"{label}",
                    )


class FinalUVContractTests(SimpleTestCase):
    """Ticket #111: legacy requirements removed and active docs finalized."""

    def test_legacy_requirements_directory_and_manifest_are_absent(self):
        self.assertFalse(
            LEGACY_REQUIREMENTS_DIR.exists(),
            "the legacy requirements/ directory must be deleted.",
        )
        self.assertFalse(
            ROOT_REQUIREMENTS.exists(),
            "the legacy root requirements.txt must be deleted.",
        )
        self.assertEqual(_requirements_cleanup_errors(REPO_ROOT), [])

    def test_no_generated_requirements_exports_are_committed(self):
        self.assertEqual(_generated_requirements_exports(REPO_ROOT), [])
        self.assertFalse(
            (REPO_ROOT / "requirements-production.txt").exists(),
            "the generated Lambda requirements export must stay ephemeral.",
        )

    def test_active_workflows_docs_and_config_have_no_legacy_setup(self):
        files = _active_dependency_files()
        self.assertTrue(
            list(WORKFLOWS_DIR.glob("*.yml")),
            ".github/workflows must contain active workflow files",
        )
        for expected in ACTIVE_DEPENDENCY_FILES:
            self.assertIn(expected, files)
        for path in files:
            with self.subTest(file=path.relative_to(REPO_ROOT).as_posix()):
                self.assertTrue(path.is_file())
                text = path.read_text(encoding="utf-8")
                self.assertEqual(
                    _legacy_dependency_reference_errors(text),
                    [],
                    f"{path.relative_to(REPO_ROOT)} must not reference "
                    "removed requirements files, pip installs, or manual "
                    "venv setup",
                )


class FinalUVContractNegativeTests(SimpleTestCase):
    """Mutation negatives prove the #111 cleanup guards are not vacuous."""

    def test_legacy_dependency_reference_mutations_are_detected(self):
        clean = (
            "uv sync --locked\n"
            "uv run --locked pytest -v\n"
            "uv tool run --from pip-audit==2.10.1 pip-audit "
            '-r "${{ runner.temp }}/requirements-production.txt"\n'
        )
        self.assertEqual(_legacy_dependency_reference_errors(clean), [])
        mutations = (
            (
                "requirements-dir",
                "pip install -r requirements/development.txt",
            ),
            ("requirements-manifest", "pip install -r requirements.txt"),
            ("requirements-mention", "see requirements/development.txt"),
            ("requirements-root-mention", "see requirements.txt"),
            ("pip-install", "pip install boto3"),
            ("pip3-install", "pip3 install boto3"),
            (
                "python-m-pip",
                "python -m pip install --upgrade pip",
            ),
            ("python3-m-venv", "python3 -m venv .venv"),
            ("python-m-venv", "python -m venv .venv"),
            ("source-activate", "source .venv/bin/activate"),
            ("dot-activate", ". .venv/bin/activate"),
        )
        for label, sample in mutations:
            with self.subTest(mutation=label):
                self.assertTrue(
                    _legacy_dependency_reference_errors(sample),
                    f"legacy dependency guard missed mutation: {label}",
                )

    def test_active_files_reject_injected_legacy_setup(self):
        injected = "\n# legacy\npip install -r requirements.txt\n"
        for path in _active_dependency_files():
            text = path.read_text(encoding="utf-8")
            mutated = text + injected
            self.assertNotEqual(mutated, text)
            with self.subTest(file=path.name):
                self.assertTrue(
                    _legacy_dependency_reference_errors(mutated),
                    f"active dependency guard missed injection in {path.name}",
                )

    def test_requirements_cleanup_mutations_are_detected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertEqual(_requirements_cleanup_errors(root), [])
            (root / "README.txt").write_text("notes\n", encoding="utf-8")
            self.assertEqual(_requirements_cleanup_errors(root), [])
            generated = root / "requirements-production.txt"
            generated.write_text("Django==5.2.18\n", encoding="utf-8")
            self.assertTrue(_requirements_cleanup_errors(root))
            generated.unlink()
            legacy_dir = root / "requirements"
            legacy_dir.mkdir()
            (legacy_dir / "development.txt").write_text(
                "pytest\n", encoding="utf-8"
            )
            self.assertTrue(_requirements_cleanup_errors(root))
            (legacy_dir / "development.txt").unlink()
            legacy_dir.rmdir()
            manifest = root / "requirements.txt"
            manifest.write_text(
                "-r requirements/production.txt\n", encoding="utf-8"
            )
            self.assertTrue(_requirements_cleanup_errors(root))


class ChecksOnlyCIWorkflowTests(SimpleTestCase):
    """Ticket #119: PR/main CI runs checks only, never build/push/deploy."""

    def test_single_checks_only_workflow_is_configured(self):
        self.assertEqual(_workflow_inventory_errors(WORKFLOWS_DIR), [])
        self.assertTrue(
            CI_WORKFLOW.is_file(),
            ".github/workflows/ci.yml must be the single CI workflow.",
        )
        text = CI_WORKFLOW.read_text(encoding="utf-8")
        self.assertEqual(_ci_workflow_contract_errors(text), [])

    def test_aws_only_auxiliary_workflows_are_removed(self):
        for workflow_name in REMOVED_WORKFLOWS:
            with self.subTest(workflow=workflow_name):
                self.assertFalse(
                    (WORKFLOWS_DIR / workflow_name).exists(),
                    f".github/workflows/{workflow_name} must be removed.",
                )

    def test_removed_build_deploy_and_probe_jobs_are_absent(self):
        text = CI_WORKFLOW.read_text(encoding="utf-8")
        document = yaml.safe_load(text)
        for job_name in REMOVED_JOBS:
            with self.subTest(job=job_name):
                self.assertNotIn(job_name, document.get("jobs", {}))
        self.assertNotIn("scripts/", text)
        self.assertNotIn("live_probe", text)

    def test_every_ci_job_uses_pinned_uv_and_locked_sync(self):
        document = yaml.safe_load(CI_WORKFLOW.read_text(encoding="utf-8"))
        jobs = document["jobs"]
        synced_jobs = ("lint", "test", "typecheck")
        for job_name in MIGRATED_UV_JOBS:
            with self.subTest(job=job_name):
                steps = jobs[job_name]["steps"]
                indices = pinned_uv_step_indices(steps)
                required = ["checkout", "setup-python", "setup-uv"]
                if job_name in synced_jobs:
                    required.append("sync")
                for step_kind in required:
                    self.assertIsNotNone(
                        indices[step_kind],
                        f"the {job_name} job must keep the pinned uv "
                        f"setup step {step_kind!r}",
                    )
                self.assertLess(indices["checkout"], indices["setup-python"])
                self.assertLess(indices["setup-python"], indices["setup-uv"])
                if job_name in synced_jobs:
                    self.assertLess(indices["setup-uv"], indices["sync"])
                    sync_runs = [
                        step.get("run", "").strip()
                        for step in steps
                        if isinstance(step, dict)
                        and isinstance(step.get("run"), str)
                        and re.match(r"^uv sync\b", step["run"].strip())
                    ]
                    self.assertEqual(sync_runs, [LOCKED_SYNC_COMMAND])
                if job_name == "security-scan":
                    export_runs = [
                        step.get("run", "").strip()
                        for step in steps
                        if isinstance(step, dict)
                        and isinstance(step.get("run"), str)
                        and step["run"].strip().startswith("uv export ")
                    ]
                    self.assertEqual(len(export_runs), 1)
                    self.assertIn("--locked", export_runs[0])


class ChecksOnlyCIWorkflowNegativeTests(SimpleTestCase):
    """Mutation negatives prove the checks-only workflow guards bite."""

    def _assert_contract_mutations_rejected(self, mutations):
        text = CI_WORKFLOW.read_text(encoding="utf-8")
        for label, old, new in mutations:
            with self.subTest(mutation=label):
                self.assertIn(old, text)
                mutated = text.replace(old, new, 1)
                self.assertNotEqual(mutated, text)
                self.assertTrue(
                    _ci_workflow_contract_errors(mutated),
                    f"checks-only workflow guard missed mutation: {label}",
                )

    def test_trigger_concurrency_and_job_mutations_are_detected(self):
        self._assert_contract_mutations_rejected(
            (
                (
                    "pull-request-trigger-dropped",
                    "  pull_request:\n    branches: [main]\n",
                    "",
                ),
                (
                    "push-branch-drift",
                    "  push:\n    branches: [main]",
                    "  push:\n    branches: [develop]",
                ),
                (
                    "workflow-dispatch-added",
                    "on:\n  push:",
                    "on:\n  workflow_dispatch:\n  push:",
                ),
                (
                    "concurrency-cancellation-disabled",
                    "  cancel-in-progress: true",
                    "  cancel-in-progress: false",
                ),
                (
                    "job-not-parallel",
                    "  test:\n    name: Test\n",
                    "  test:\n    name: Test\n    needs: [lint]\n",
                ),
                (
                    "build-job-restored",
                    "  lint:\n",
                    "  build:\n"
                    "    name: Build\n"
                    "    runs-on: ubuntu-latest\n"
                    "    steps:\n"
                    "      - run: echo build\n\n"
                    "  lint:\n",
                ),
                (
                    "deploy-job-restored",
                    "  lint:\n",
                    "  deploy:\n"
                    "    name: Deploy\n"
                    "    runs-on: ubuntu-latest\n"
                    "    steps:\n"
                    "      - run: echo deploy\n\n"
                    "  lint:\n",
                ),
                (
                    "live-probe-job-restored",
                    "  lint:\n",
                    "  live-probe:\n"
                    "    name: Live probe\n"
                    "    runs-on: ubuntu-latest\n"
                    "    steps:\n"
                    "      - run: echo probe\n\n"
                    "  lint:\n",
                ),
            )
        )

    def test_aws_and_deploy_reference_mutations_are_detected(self):
        self._assert_contract_mutations_rejected(
            (
                (
                    "aws-credentials-action-restored",
                    "      - name: Lint (ruff)\n",
                    "      - name: Configure AWS credentials\n"
                    "        uses: aws-actions/configure-aws-credentials@v5\n\n"
                    "      - name: Lint (ruff)\n",
                ),
                (
                    "aws-secret-reference-restored",
                    "        run: uv sync --locked\n",
                    "        run: uv sync --locked\n"
                    "        env:\n"
                    "          TOKEN: ${{ secrets.DEPLOY_TOKEN }}\n",
                ),
                (
                    "sam-deploy-restored",
                    "      - name: Lint (ruff)\n",
                    "      - name: Deploy\n"
                    "        run: sam deploy --stack-name chemically\n\n"
                    "      - name: Lint (ruff)\n",
                ),
                (
                    "aws-cli-restored",
                    "      - name: Lint (ruff)\n",
                    "      - name: Deploy\n"
                    "        run: aws cloudformation deploy --stack-name x\n\n"
                    "      - name: Lint (ruff)\n",
                ),
                (
                    "docker-push-restored",
                    "      - name: Lint (ruff)\n",
                    "      - uses: docker/build-push-action@v6\n\n"
                    "      - name: Lint (ruff)\n",
                ),
                (
                    "deploy-script-restored",
                    "      - name: Lint (ruff)\n",
                    "      - name: Deploy\n"
                    "        run: uv run --locked --no-dev python "
                    "scripts/verify_deploy.py\n\n"
                    "      - name: Lint (ruff)\n",
                ),
                (
                    "live-probe-restored",
                    "      - name: Lint (ruff)\n",
                    "      - name: Live probe\n"
                    "        run: python scripts/live_probe.py\n\n"
                    "      - name: Lint (ruff)\n",
                ),
            )
        )

    def test_workflow_inventory_mutations_are_detected(self):
        with tempfile.TemporaryDirectory() as tmp:
            workflows_dir = Path(tmp)
            (workflows_dir / "ci.yml").write_text(
                "name: CI\n", encoding="utf-8"
            )
            self.assertEqual(
                _workflow_inventory_errors(workflows_dir), []
            )
            (workflows_dir / "diagnose-guard.yml").write_text(
                "name: Diagnose\n", encoding="utf-8"
            )
            self.assertTrue(_workflow_inventory_errors(workflows_dir))
            (workflows_dir / "diagnose-guard.yml").unlink()
            (workflows_dir / "ci.yml").unlink()
            self.assertTrue(_workflow_inventory_errors(workflows_dir))


class RemovedAWSEdgeArtifactTests(SimpleTestCase):
    """Ticket #122: AWS/edge deployment templates and scripts stay removed."""

    def test_aws_and_edge_artifacts_are_removed(self):
        for relative in REMOVED_AWS_EDGE_ARTIFACTS:
            with self.subTest(artifact=relative):
                self.assertFalse(
                    (REPO_ROOT / relative).exists(),
                    f"{relative} must remain removed from the repository.",
                )
        for directory in REMOVED_EDGE_DIRECTORIES:
            with self.subTest(directory=directory):
                self.assertFalse(
                    (REPO_ROOT / directory).exists(),
                    f"{directory} must be deleted from the repository.",
                )

    def test_live_probe_is_retained(self):
        self.assertTrue(
            (REPO_ROOT / "scripts" / "live_probe.py").is_file(),
            "scripts/live_probe.py must stay until the live-probe ticket.",
        )


class RemovedRuntimeCouplingTests(SimpleTestCase):
    """Ticket #123: the runtime has no AWS/Lambda/edge coupling."""

    def test_removed_runtime_modules_are_absent(self):
        for relative in REMOVED_RUNTIME_MODULES:
            with self.subTest(module=relative):
                self.assertFalse(
                    (REPO_ROOT / relative).exists(),
                    f"{relative} must stay removed from the runtime package.",
                )

    def test_runtime_source_has_no_cloud_or_edge_coupling(self):
        self.assertEqual(_runtime_coupling_errors(REPO_ROOT), [])

    def test_asgi_module_has_no_lambda_handler_or_path_rewrite(self):
        text = (REPO_ROOT / "config" / "asgi.py").read_text(encoding="utf-8")
        for token in (
            "mangum",
            "Mangum",
            "_mangum",
            "def handler",
            "rawPath",
            "Lambda",
            "CloudFront",
        ):
            with self.subTest(token=token):
                self.assertNotIn(token, text)

    def test_removed_cloud_dependencies_are_absent_from_lockfile(self):
        lock = tomllib.loads(UV_LOCK.read_text(encoding="utf-8"))
        packages = {
            entry["name"].lower()
            for entry in lock["package"]
            if isinstance(entry, dict)
            and isinstance(entry.get("name"), str)
        }
        for package in REMOVED_CLOUD_DEPENDENCIES:
            with self.subTest(package=package):
                self.assertNotIn(package, packages)


class RemovedRuntimeCouplingNegativeTests(SimpleTestCase):
    """Mutation negatives prove the runtime-coupling guard can fail."""

    def _minimal_repo(self, root):
        (root / "config").mkdir()
        (root / "config" / "asgi.py").write_text(
            "from django.core.asgi import get_asgi_application\n"
            "application = get_asgi_application()\n",
            encoding="utf-8",
        )

    def test_runtime_coupling_mutations_are_detected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._minimal_repo(root)
            self.assertEqual(_runtime_coupling_errors(root), [])

            base = root / "config" / "settings" / "base.py"
            base.parent.mkdir()
            base.write_text(
                "INSTALLED_APPS = ['storages']\n",
                encoding="utf-8",
            )
            self.assertTrue(_runtime_coupling_errors(root))
            base.unlink()

            removed = root / "chemically" / "chemically" / "middleware.py"
            removed.parent.mkdir(parents=True)
            removed.write_text("", encoding="utf-8")
            self.assertTrue(_runtime_coupling_errors(root))
            removed.unlink()

            asgi = root / "config" / "asgi.py"
            for label, content in (
                (
                    "mangum-wrapper",
                    "from mangum import Mangum\n"
                    "application = object()\n"
                    "_mangum = Mangum(application)\n",
                ),
                (
                    "origin-setting",
                    "ORIGIN_HEADER_SECRET = 'x'\n",
                ),
                (
                    "lambda-handler",
                    "def handler(event, context):\n    return event\n",
                ),
                (
                    "cloud-reference",
                    "AWS_ACCESS_KEY_ID = 'x'\n",
                ),
            ):
                with self.subTest(mutation=label):
                    asgi.write_text(content, encoding="utf-8")
                    self.assertTrue(_runtime_coupling_errors(root))


class UVWorkflowWiringTests(SimpleTestCase):
    """Ticket #107: migrated CI jobs run in locked uv environments."""

    def test_workflow_pins_python_314_and_canonical_uv_version(self):
        text = CI_WORKFLOW.read_text(encoding="utf-8")
        self.assertRegex(
            text,
            r'(?m)^  PYTHON_VERSION:[ \t]*"3\.14"[ \t]*$',
            'ci.yml workflow env must keep PYTHON_VERSION: "3.14".',
        )
        self.assertRegex(
            text,
            r'(?m)^  UV_VERSION:[ \t]*"0\.14\.0"[ \t]*$',
            "ci.yml workflow env must pin the canonical "
            'UV_VERSION: "0.14.0".',
        )
        self.assertNotIn(
            "uv python install",
            text,
            "CI must keep Python from setup-python, not uv-managed "
            "interpreter downloads.",
        )

    def test_migrated_jobs_use_pinned_uv_setup_without_pip(self):
        text = CI_WORKFLOW.read_text(encoding="utf-8")
        for job_name in MIGRATED_UV_JOBS:
            with self.subTest(job=job_name):
                self.assertEqual(
                    _uv_wiring_errors(text, job_name),
                    [],
                    f"the {job_name} job must retain setup-python 3.14 and "
                    "use pinned setup-uv with uv.lock-keyed cache",
                )

    def test_lint_job_uses_locked_uv_commands(self):
        text = CI_WORKFLOW.read_text(encoding="utf-8")
        self.assertEqual(_lint_job_errors(text), [])

    def test_test_job_uses_locked_uv_commands(self):
        text = CI_WORKFLOW.read_text(encoding="utf-8")
        self.assertEqual(_test_job_errors(text), [])

    def test_typecheck_job_uses_locked_uv_commands(self):
        text = CI_WORKFLOW.read_text(encoding="utf-8")
        self.assertEqual(_typecheck_job_errors(text), [])



class UVWorkflowWiringNegativeTests(SimpleTestCase):
    """Mutation negatives prove the #107 uv workflow guards are not vacuous."""

    def _assert_mutations_rejected(self, mutations, guard):
        text = CI_WORKFLOW.read_text(encoding="utf-8")
        for label, old, new in mutations:
            with self.subTest(mutation=label):
                self.assertIn(old, text)
                mutated = text.replace(old, new)
                self.assertNotEqual(mutated, text)
                self.assertTrue(
                    guard(mutated),
                    f"uv workflow guard missed mutation: {label}",
                )

    def test_setup_and_pin_mutations_are_detected(self):
        def guard(text):
            return any(
                _uv_wiring_errors(text, job)
                for job in MIGRATED_UV_JOBS
            )

        self._assert_mutations_rejected(
            (
                (
                    "python-version-drift",
                    '  PYTHON_VERSION: "3.14"',
                    '  PYTHON_VERSION: "3.12"',
                ),
                (
                    "uv-version-missing",
                    '  UV_VERSION: "0.14.0"\n',
                    "",
                ),
                (
                    "uv-version-drift",
                    '  UV_VERSION: "0.14.0"',
                    '  UV_VERSION: "0.13.7"',
                ),
                (
                    "setup-uv-action-drift",
                    f"uses: {SETUP_UV_ACTION}",
                    "uses: astral-sh/setup-uv@v9",
                ),
                (
                    "setup-python-action-drift",
                    "uses: actions/setup-python@v6",
                    "uses: actions/setup-python@v5",
                ),
                (
                    "setup-uv-version-unpinned",
                    "          version: ${{ env.UV_VERSION }}",
                    "          version: latest",
                ),
                (
                    "setup-uv-cache-disabled",
                    "          enable-cache: true",
                    "          enable-cache: false",
                ),
                (
                    "setup-uv-cache-glob-drift",
                    "          cache-dependency-glob: uv.lock",
                    "          cache-dependency-glob: requirements/*.txt",
                ),
                (
                    "uv-managed-interpreter-added",
                    "        run: uv sync --locked\n",
                    "        run: |\n"
                    "          uv python install 3.14\n"
                    "          uv sync --locked\n",
                ),
            ),
            guard,
        )

    def test_pip_regression_mutations_are_detected(self):
        def guard(text):
            return any(
                _uv_wiring_errors(text, job)
                for job in MIGRATED_UV_JOBS
            )

        self._assert_mutations_rejected(
            (
                (
                    "pip-cache-restored",
                    "          python-version: "
                    "${{ env.PYTHON_VERSION }}\n",
                    "          python-version: "
                    "${{ env.PYTHON_VERSION }}\n"
                    "          cache: pip\n",
                ),
                (
                    "cache-dependency-path-restored",
                    "          python-version: "
                    "${{ env.PYTHON_VERSION }}\n",
                    "          python-version: "
                    "${{ env.PYTHON_VERSION }}\n"
                    "          cache-dependency-path: "
                    "requirements/*.txt\n",
                ),
                (
                    "pip-install-restored",
                    "        run: uv sync --locked\n",
                    "        run: |\n"
                    "          python -m pip install --upgrade pip\n"
                    "          pip install -r "
                    "requirements/development.txt\n",
                ),
            ),
            guard,
        )

    def test_lint_job_mutations_are_detected(self):
        self._assert_mutations_rejected(
            (
                (
                    "ruff-unlocked",
                    "run: uv run --locked ruff check .",
                    "run: uv run ruff check .",
                ),
                (
                    "ruff-sync-unlocked",
                    "        run: uv sync --locked\n",
                    "        run: uv sync\n",
                ),
                (
                    "ruff-nonblocking-suffix",
                    "run: uv run --locked ruff check .",
                    "run: uv run --locked ruff check . || true",
                ),
                (
                    "ruff-continue-on-error",
                    "        run: uv run --locked ruff check .",
                    "        continue-on-error: true\n"
                    "        run: uv run --locked ruff check .",
                ),
                (
                    "cfn-lint-reintroduced",
                    "      - name: Lint (ruff)\n",
                    "      - name: Lint templates (cfn-lint)\n"
                    "        run: uv run --locked cfn-lint template.yaml "
                    "edge-template.yaml\n\n"
                    "      - name: Lint (ruff)\n",
                ),
            ),
            _lint_job_errors,
        )

    def test_test_job_mutations_are_detected(self):
        deploy_run = (
            "run: uv run --locked python manage.py check --deploy "
            "--fail-level WARNING"
        )
        migrations_run = (
            "run: uv run --locked python manage.py makemigrations "
            "--check --dry-run"
        )
        pytest_run = "          uv run --locked pytest -v \\\n"
        self._assert_mutations_rejected(
            (
                (
                    "sync-unlocked",
                    "        run: uv sync --locked\n",
                    "        run: uv sync\n",
                ),
                (
                    "env-setup-removed",
                    "run: cp .env.example .env",
                    "run: true",
                ),
                (
                    "deploy-check-not-uv",
                    deploy_run,
                    "run: python manage.py check --deploy "
                    "--fail-level WARNING",
                ),
                (
                    "deploy-check-unlocked-uv",
                    deploy_run,
                    "run: uv run python manage.py check --deploy "
                    "--fail-level WARNING",
                ),
                (
                    "deploy-settings-wrong",
                    "DJANGO_SETTINGS_MODULE: config.settings.ci",
                    "DJANGO_SETTINGS_MODULE: config.settings.development",
                ),
                (
                    "deploy-secret-key-removed",
                    "          DJANGO_SETTINGS_MODULE: "
                    "config.settings.ci\n"
                    "          SECRET_KEY: "
                    "ci-only-insecure-key-0123456789-abcdefghij-"
                    "ABCDEFGHIJ-xyz\n"
                    "        run: uv run --locked python manage.py check "
                    "--deploy --fail-level WARNING",
                    "          DJANGO_SETTINGS_MODULE: "
                    "config.settings.ci\n"
                    "        run: uv run --locked python manage.py check "
                    "--deploy --fail-level WARNING",
                ),
                (
                    "migrations-not-uv",
                    migrations_run,
                    "run: python manage.py makemigrations --check "
                    "--dry-run",
                ),
                (
                    "migrations-secret-key-removed",
                    "        env:\n"
                    "          SECRET_KEY: "
                    "ci-only-insecure-key-0123456789-abcdefghij-"
                    "ABCDEFGHIJ-xyz\n"
                    "        run: uv run --locked python manage.py "
                    "makemigrations --check --dry-run",
                    "        run: uv run --locked python manage.py "
                    "makemigrations --check --dry-run",
                ),
                (
                    "pytest-not-uv",
                    pytest_run,
                    "          pytest -v \\\n",
                ),
                (
                    "pytest-unlocked-uv",
                    "uv run --locked pytest -v",
                    "uv run pytest -v",
                ),
                (
                    "coverage-module-dropped",
                    "            --cov=hplc_simulator.exceptions \\\n",
                    "",
                ),
                (
                    "coverage-threshold-drift",
                    "--cov-fail-under=90",
                    "--cov-fail-under=80",
                ),
            ),
            _test_job_errors,
        )



class PortableContainerContractTests(SimpleTestCase):
    """Ticket #121: portable Python slim image, Compose, and env template."""

    def _dockerfile_text(self):
        return DOCKERFILE.read_text(encoding="utf-8")

    def test_dockerfile_exists_and_passes_all_guards(self):
        self.assertTrue(
            DOCKERFILE.is_file(),
            "Dockerfile must exist at the repository root.",
        )
        text = self._dockerfile_text()
        workflow = CI_WORKFLOW.read_text(encoding="utf-8")
        self.assertEqual(_dockerfile_errors(text, workflow), [])

    def test_final_stage_uses_portable_python_314_slim_base(self):
        text = self._dockerfile_text()
        from_lines = [
            line.strip()
            for line in _docker_instructions(text)
            if re.match(r"(?i)^FROM[ \t]", line)
        ]
        self.assertTrue(from_lines, "Dockerfile must define FROM stages.")
        final_image = from_lines[-1].split()[1]
        self.assertEqual(
            final_image,
            PORTABLE_BASE_IMAGE,
            "the final runtime stage must use the portable Python 3.14 "
            "slim base image.",
        )
        self.assertNotRegex(
            text,
            r"(?i)public\.ecr\.aws/lambda|\bconfig\.asgi\b|\bmangum\b",
            "the portable image must not retain the Lambda runtime.",
        )

    def test_uv_source_is_pinned_to_canonical_workflow_version(self):
        text = self._dockerfile_text()
        workflow = CI_WORKFLOW.read_text(encoding="utf-8")
        canonical = _canonical_workflow_uv_version(workflow)
        self.assertEqual(canonical, UV_VERSION)
        self.assertIn(
            f"FROM {UV_SOURCE_IMAGE_REPO}:{canonical} AS uv",
            text,
            "the multi-stage uv source must match the workflow canonical "
            "UV_VERSION exactly.",
        )
        self.assertNotRegex(
            text,
            r"(?i):latest\b",
            "the container build must not use a floating :latest tag.",
        )

    def test_locked_sync_installs_only_production_extra_without_pip(self):
        text = self._dockerfile_text()
        self.assertIn(
            "RUN uv sync --locked --no-dev --extra production",
            text,
            "the image must install only the locked production extra with "
            "uv sync --locked --no-dev --extra production.",
        )
        self.assertNotRegex(
            text,
            r"(?i)\bpip(?:3)?\b",
            "the container build must not install or reference pip.",
        )
        self.assertNotRegex(
            text,
            r"(?i)requirements",
            "the container build must not reference legacy requirements "
            "files.",
        )
        self.assertNotRegex(
            text,
            r"(?i)--extra[ \t=]+lambda\b|--inexact\b",
            "the container build must exclude the Lambda extra and flag.",
        )

    def test_metadata_and_lockfile_are_copied_before_app_source(self):
        text = self._dockerfile_text()
        metadata = text.index("COPY pyproject.toml uv.lock ./")
        sync = text.index("RUN uv sync --locked --no-dev --extra production")
        app_copy = text.index("COPY . .")
        self.assertLess(
            metadata,
            sync,
            "pyproject.toml and uv.lock must be copied before uv sync for "
            "dependency-layer caching.",
        )
        self.assertLess(
            sync,
            app_copy,
            "application source must be copied after the dependency install "
            "for dependency-layer caching.",
        )

    def test_collectstatic_uses_build_only_placeholder_env(self):
        text = self._dockerfile_text()
        instructions = _docker_instructions(text)
        collectstatic = [
            line for line in instructions if "collectstatic" in line
        ]
        self.assertEqual(len(collectstatic), 1)
        run = collectstatic[0]
        self.assertIn(
            "DJANGO_SETTINGS_MODULE=config.settings.production", run
        )
        self.assertIn(
            "SECRET_KEY=build-only-placeholder-key-0123456789-abcdefghij",
            run,
        )
        self.assertIn(
            "DATABASE_URL=postgres://build:build@localhost:5432/build",
            run,
        )
        self.assertIn("python manage.py collectstatic --noinput", run)
        self.assertNotRegex(
            run,
            r"(?i)\b(?:AWS|RDS)_[A-Z0-9_]+",
            "build-time static collection must not require cloud credentials.",
        )
        self.assertLess(
            text.index("COPY . ."),
            text.index("collectstatic --noinput"),
            "static collection must happen after the application source is "
            "copied into the image.",
        )

    def test_entrypoint_execs_gunicorn_without_lambda_handler(self):
        text = self._dockerfile_text()
        self.assertRegex(
            text,
            r'(?m)^ENTRYPOINT \["/app/entrypoint\.sh"\]$',
            "the container must start through entrypoint.sh.",
        )
        self.assertNotRegex(
            text,
            r"(?m)^CMD[ \t]",
            "the portable image must not keep a CMD handler command.",
        )
        entrypoint_text = ENTRYPOINT_SCRIPT.read_text(encoding="utf-8")
        self.assertIn(
            "exec gunicorn config.wsgi:application",
            entrypoint_text,
            "the entrypoint must exec gunicorn against the WSGI application.",
        )
        command_lines = [
            line.strip()
            for line in entrypoint_text.splitlines()
            if line.strip() and not line.strip().startswith("#")
        ]
        self.assertFalse(
            any("seed_hplc_data" in line for line in command_lines),
            "the entrypoint must not run seed_hplc_data automatically.",
        )

    def test_compose_is_single_service_from_env_file_with_port(self):
        self.assertTrue(COMPOSE_FILE.is_file(), "compose.yaml must exist")
        text = COMPOSE_FILE.read_text(encoding="utf-8")
        self.assertEqual(_compose_errors(text), [])
        data = yaml.safe_load(text)
        self.assertEqual(list(data["services"]), ["web"])
        service = data["services"]["web"]
        self.assertEqual(service["build"], ".")
        self.assertIn(".env", service["env_file"])
        self.assertEqual(service["environment"]["PORT"], "${PORT:-8000}")
        self.assertIn(
            "${PORT:-8000}:${PORT:-8000}", service["ports"]
        )

    def test_env_example_documents_only_generic_variables(self):
        self.assertTrue(ENV_EXAMPLE.is_file(), ".env.example must exist")
        text = ENV_EXAMPLE.read_text(encoding="utf-8")
        self.assertEqual(_env_example_errors(text), [])
        for key in (
            "SECRET_KEY",
            "DEBUG",
            "ALLOWED_HOSTS",
            "CSRF_TRUSTED_ORIGINS",
            "DATABASE_URL",
            "PORT",
            "THROTTLE_RATE_SIMULATE",
            "THROTTLE_RATE_SCORES",
        ):
            with self.subTest(variable=key):
                self.assertRegex(text, rf"(?m)^{key}=.+$")


class PortableContainerContractNegativeTests(SimpleTestCase):
    """Mutation negatives prove the #121 container guards are not vacuous."""

    def _assert_dockerfile_mutations_rejected(self, mutations):
        text = DOCKERFILE.read_text(encoding="utf-8")
        workflow = CI_WORKFLOW.read_text(encoding="utf-8")
        for label, old, new in mutations:
            with self.subTest(mutation=label):
                self.assertIn(old, text)
                mutated = text.replace(old, new, 1)
                self.assertNotEqual(mutated, text)
                self.assertTrue(
                    _dockerfile_errors(mutated, workflow),
                    f"container guard missed Dockerfile mutation: {label}",
                )

    def test_legacy_pip_requirements_dockerfile_is_rejected(self):
        legacy = (
            "FROM public.ecr.aws/lambda/python:3.14\n\n"
            "COPY requirements/ /tmp/requirements/\n"
            "RUN pip install --no-cache-dir -r "
            "/tmp/requirements/requirements-production.txt\n\n"
            "COPY . .\n\n"
            'CMD ["config.asgi.handler"]\n'
        )
        workflow = CI_WORKFLOW.read_text(encoding="utf-8")
        errors = _dockerfile_errors(legacy, workflow)
        self.assertTrue(errors)
        self.assertTrue(any("uv" in error for error in errors))
        self.assertTrue(
            any("pip" in error or "requirements" in error for error in errors)
        )

    def test_base_image_mutations_are_detected(self):
        self._assert_dockerfile_mutations_rejected(
            (
                (
                    "final-base-python-drift",
                    "FROM python:3.14-slim",
                    "FROM python:3.14",
                ),
                (
                    "final-base-image-swapped-to-lambda",
                    "FROM python:3.14-slim",
                    "FROM public.ecr.aws/lambda/python:3.14",
                ),
                (
                    "final-base-stage-missing",
                    "FROM python:3.14-slim",
                    "# final stage removed",
                ),
            )
        )

    def test_uv_source_pin_mutations_are_detected(self):
        uv_from = "FROM ghcr.io/astral-sh/uv:0.14.0 AS uv"
        self._assert_dockerfile_mutations_rejected(
            (
                (
                    "uv-source-version-drift",
                    uv_from,
                    "FROM ghcr.io/astral-sh/uv:0.13.7 AS uv",
                ),
                (
                    "uv-source-latest",
                    uv_from,
                    "FROM ghcr.io/astral-sh/uv:latest AS uv",
                ),
                (
                    "uv-source-floating-minor",
                    uv_from,
                    "FROM ghcr.io/astral-sh/uv:0.14 AS uv",
                ),
                (
                    "uv-source-untagged",
                    uv_from,
                    "FROM ghcr.io/astral-sh/uv AS uv",
                ),
                (
                    "uv-source-unaliased",
                    uv_from,
                    "FROM ghcr.io/astral-sh/uv:0.14.0",
                ),
                (
                    "uv-source-stage-removed",
                    uv_from,
                    "# multi-stage uv source removed",
                ),
                (
                    "uv-source-duplicated-floating",
                    uv_from,
                    uv_from + "\nFROM ghcr.io/astral-sh/uv:latest AS uv2",
                ),
            )
        )

    def test_workflow_uv_version_drift_or_removal_is_detected(self):
        dockerfile = DOCKERFILE.read_text(encoding="utf-8")
        workflow = CI_WORKFLOW.read_text(encoding="utf-8")
        old = '  UV_VERSION: "0.14.0"'
        self.assertIn(old, workflow)
        drifted = workflow.replace(
            old, '  UV_VERSION: "0.13.7"', 1
        )
        self.assertNotEqual(drifted, workflow)
        self.assertTrue(_dockerfile_errors(dockerfile, drifted))
        removed = workflow.replace(old + "\n", "", 1)
        self.assertNotEqual(removed, workflow)
        self.assertTrue(_dockerfile_errors(dockerfile, removed))

    def test_uv_binary_copy_mutations_are_detected(self):
        copy_line = "COPY --from=uv /uv /usr/local/bin/uv"
        self._assert_dockerfile_mutations_rejected(
            (
                (
                    "uv-binary-not-copied",
                    copy_line,
                    "RUN true",
                ),
                (
                    "uv-copy-wrong-binary",
                    copy_line,
                    "COPY --from=uv /uvx /usr/local/bin/uv",
                ),
                (
                    "uv-copy-drops-from",
                    copy_line,
                    "COPY /uv /usr/local/bin/uv",
                ),
                (
                    "uv-copy-wrong-source-alias",
                    copy_line,
                    "COPY --from=other /uv /usr/local/bin/uv",
                ),
            )
        )

    def test_metadata_lockfile_ordering_mutations_are_detected(self):
        metadata = "COPY pyproject.toml uv.lock ./"
        sync = "RUN uv sync --locked --no-dev --extra production"
        self._assert_dockerfile_mutations_rejected(
            (
                (
                    "metadata-copy-removed",
                    metadata,
                    "# metadata copy removed",
                ),
                (
                    "lockfile-dropped",
                    metadata,
                    "COPY pyproject.toml ./",
                ),
                (
                    "pyproject-dropped",
                    metadata,
                    "COPY uv.lock ./",
                ),
                (
                    "sync-before-metadata",
                    metadata + "\n" + sync,
                    sync + "\n" + metadata,
                ),
                (
                    "app-source-copy-removed",
                    "COPY . .",
                    "RUN true",
                ),
            )
        )

    def test_locked_production_sync_mutations_are_detected(self):
        sync = "RUN uv sync --locked --no-dev --extra production"
        self._assert_dockerfile_mutations_rejected(
            (
                (
                    "sync-unlocked",
                    sync,
                    "RUN uv sync --no-dev --extra production",
                ),
                (
                    "sync-includes-dev",
                    sync,
                    "RUN uv sync --locked --extra production",
                ),
                (
                    "sync-drops-production",
                    sync,
                    "RUN uv sync --locked --no-dev",
                ),
                (
                    "sync-lambda-extra",
                    sync,
                    "RUN uv sync --locked --no-dev --extra lambda",
                ),
                (
                    "sync-adds-all-extras",
                    sync,
                    "RUN uv sync --locked --no-dev --all-extras "
                    "--extra production",
                ),
                (
                    "sync-drops-locked",
                    sync,
                    "RUN uv sync --locked --no-locked --no-dev "
                    "--extra production",
                ),
                (
                    "sync-adds-inexact",
                    sync,
                    "RUN uv sync --locked --no-dev --extra production "
                    "--inexact",
                ),
                (
                    "sync-removed",
                    sync,
                    "RUN echo skipped",
                ),
                (
                    "sync-duplicated",
                    sync,
                    sync + "\n" + sync,
                ),
            )
        )

    def test_pip_requirements_and_lambda_mutations_are_detected(self):
        self._assert_dockerfile_mutations_rejected(
            (
                (
                    "pip-install-restored",
                    "COPY . .",
                    "RUN pip install --no-cache-dir -r "
                    "/tmp/requirements/requirements-production.txt",
                ),
                (
                    "python-m-pip-restored",
                    "COPY . .",
                    "RUN python -m pip install boto3\n\nCOPY . .",
                ),
                (
                    "bare-pip-reference-added",
                    "COPY . .",
                    "RUN pip --version\n\nCOPY . .",
                ),
                (
                    "legacy-requirements-reference-added",
                    "COPY . .",
                    "COPY requirements/ /tmp/requirements/\n\nCOPY . .",
                ),
                (
                    "lambda-handler-cmd-added",
                    'ENTRYPOINT ["/app/entrypoint.sh"]',
                    'ENTRYPOINT ["/app/entrypoint.sh"]\n'
                    'CMD ["config.asgi.handler"]',
                ),
                (
                    "lambda-reference-added",
                    "COPY . .",
                    "# mangum lambda handler\n\nCOPY . .",
                ),
            )
        )

    def test_collectstatic_placeholder_mutations_are_detected(self):
        secret = "SECRET_KEY=build-only-placeholder-key-0123456789-abcdefghij"
        database = "DATABASE_URL=postgres://build:build@localhost:5432/build"
        settings = "DJANGO_SETTINGS_MODULE=config.settings.production"
        self._assert_dockerfile_mutations_rejected(
            (
                (
                    "collectstatic-skipped",
                    "python manage.py collectstatic --noinput",
                    "python manage.py check",
                ),
                (
                    "collectstatic-secret-missing",
                    secret,
                    "# secret missing",
                ),
                (
                    "collectstatic-database-missing",
                    database,
                    "# database missing",
                ),
                (
                    "collectstatic-development-settings",
                    settings,
                    "DJANGO_SETTINGS_MODULE=config.settings.development",
                ),
                (
                    "collectstatic-aws-placeholder",
                    database,
                    "AWS_ACCESS_KEY_ID=build-only",
                ),
                (
                    "collectstatic-env-baked-into-image",
                    "COPY . .",
                    "ENV SECRET_KEY=build-only\n\nCOPY . .",
                ),
            )
        )

    def test_environment_path_and_entrypoint_mutations_are_detected(self):
        self._assert_dockerfile_mutations_rejected(
            (
                (
                    "uv-project-environment-wrong",
                    "ENV UV_PROJECT_ENVIRONMENT=/opt/venv",
                    "ENV UV_PROJECT_ENVIRONMENT=/tmp/venv",
                ),
                (
                    "uv-project-environment-removed",
                    "ENV UV_PROJECT_ENVIRONMENT=/opt/venv",
                    "# UV_PROJECT_ENVIRONMENT removed",
                ),
                (
                    "venv-path-removed",
                    'ENV PATH="/opt/venv/bin:$PATH"',
                    'ENV PATH="$PATH"',
                ),
                (
                    "workdir-changed",
                    "WORKDIR /app",
                    "WORKDIR /var/task",
                ),
                (
                    "entrypoint-changed",
                    'ENTRYPOINT ["/app/entrypoint.sh"]',
                    'ENTRYPOINT ["/app/other.sh"]',
                ),
                (
                    "entrypoint-removed",
                    'ENTRYPOINT ["/app/entrypoint.sh"]',
                    "RUN echo no entrypoint",
                ),
                (
                    "entrypoint-duplicated",
                    'ENTRYPOINT ["/app/entrypoint.sh"]',
                    'ENTRYPOINT ["/app/entrypoint.sh"]\n'
                    'ENTRYPOINT ["/app/other.sh"]',
                ),
            )
        )

    def test_compose_mutations_are_detected(self):
        text = COMPOSE_FILE.read_text(encoding="utf-8")
        self.assertEqual(_compose_errors(text), [])

        mutations = (
            (
                "multi-service-added",
                "services:\n  web:\n",
                "services:\n  db:\n    image: postgres:17\n  web:\n",
            ),
            (
                "env-file-removed",
                "    env_file:\n      - .env\n",
                "    # env file removed\n",
            ),
            (
                "build-context-changed",
                "    build: .\n",
                "    build: ./other\n",
            ),
            (
                "port-mapping-static",
                '      - "${PORT:-8000}:${PORT:-8000}"\n',
                '      - "8000:8000"\n',
            ),
            (
                "container-port-env-removed",
                "    environment:\n      PORT: ${PORT:-8000}\n",
                "",
            ),
            (
                "cloud-reference-injected",
                "    restart: unless-stopped\n",
                "    restart: unless-stopped\n    # AWS ECS reference\n",
            ),
            (
                "manual-seed-doc-removed",
                "# After the first start, seed HPLC data once manually:\n"
                "#   docker compose exec web python manage.py "
                "seed_hplc_data\n",
                "",
            ),
            (
                "seed-made-automatic",
                "    restart: unless-stopped\n",
                "    restart: unless-stopped\n"
                "    command: python manage.py seed_hplc_data\n",
            ),
        )
        for label, old, new in mutations:
            with self.subTest(mutation=label):
                self.assertIn(old, text)
                mutated = text.replace(old, new, 1)
                self.assertNotEqual(mutated, text)
                self.assertTrue(
                    _compose_errors(mutated),
                    f"compose guard missed mutation: {label}",
                )
        self.assertTrue(_compose_errors("services: [\n"))

    def test_env_example_mutations_are_detected(self):
        text = ENV_EXAMPLE.read_text(encoding="utf-8")
        self.assertEqual(_env_example_errors(text), [])
        for key in (
            "SECRET_KEY",
            "DEBUG",
            "ALLOWED_HOSTS",
            "CSRF_TRUSTED_ORIGINS",
            "DATABASE_URL",
            "PORT",
            "THROTTLE_RATE_SIMULATE",
            "THROTTLE_RATE_SCORES",
        ):
            with self.subTest(mutation=f"missing-{key}"):
                mutated = re.sub(
                    rf"(?m)^{re.escape(key)}=.*\n?",
                    "",
                    text,
                    count=1,
                )
                self.assertNotEqual(mutated, text)
                self.assertTrue(_env_example_errors(mutated))
        database_url_line = next(
            line for line in text.splitlines() if line.startswith("DATABASE_URL=")
        )
        mutations = (
            (
                "non-postgres-database-url",
                database_url_line,
                "DATABASE_URL=sqlite:///db.sqlite3",
            ),
            (
                "port-default-changed",
                "PORT=8000",
                "PORT=9000",
            ),
            (
                "aws-variable-added",
                "PORT=8000",
                "PORT=8000\nAWS_ACCESS_KEY_ID=example",
            ),
            (
                "rds-variable-added",
                "PORT=8000",
                "PORT=8000\nRDS_HOSTNAME=db.internal",
            ),
            (
                "lambda-comment-added",
                "PORT=8000",
                "PORT=8000\n# Lambda runtime",
            ),
            (
                "s3-comment-added",
                "PORT=8000",
                "PORT=8000\n# S3 static storage",
            ),
        )
        for label, old, new in mutations:
            with self.subTest(mutation=label):
                self.assertIn(old, text)
                mutated = text.replace(old, new, 1)
                self.assertNotEqual(mutated, text)
                self.assertTrue(
                    _env_example_errors(mutated),
                    f"env example guard missed mutation: {label}",
                )


class CoverageGateWiringTests(SimpleTestCase):
    """R007: the CI test job fails below the scoped coverage threshold."""

    def test_manifest_pins_pytest_cov(self):
        """pytest-cov must be pinned (exact ==) so CI cannot drift."""
        data = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))
        dev = data.get("dependency-groups", {}).get("dev", [])
        matches = [
            dep
            for dep in dev
            if isinstance(dep, str) and dep.startswith("pytest-cov")
        ]
        self.assertEqual(matches, [PYTEST_COV_PIN])
        self.assertRegex(
            matches[0],
            r"^pytest-cov==\S+$",
            "pyproject.toml dev group must pin pytest-cov with '==' so the "
            "coverage tool cannot drift in CI.",
        )

    def test_deploy_workflow_gates_on_scoped_coverage(self):
        text = CI_WORKFLOW.read_text(encoding="utf-8")

        threshold = re.search(r"--cov-fail-under=(\S+)", text)
        self.assertIsNotNone(
            threshold,
            ".github/workflows/ci.yml must pass --cov-fail-under= so the "
            "test job fails below the scoped coverage threshold.",
        )
        assert threshold is not None
        self.assertGreater(
            int(threshold.group(1)),
            0,
            "--cov-fail-under must be a positive integer threshold.",
        )

        for module in SCOPED_COV_MODULES:
            self.assertIn(
                f"--cov={module}",
                text,
                f".github/workflows/ci.yml must measure --cov={module} "
                "so the gate is scoped to the API surface, not the whole repo.",
            )


class DependencyPinTests(SimpleTestCase):
    """R020: DRF is pinned and must not drift."""

    def test_djangorestframework_stays_pinned(self):
        data = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))
        self.assertIn(
            "djangorestframework==3.15.2",
            data["project"]["dependencies"],
            "pyproject.toml must keep djangorestframework==3.15.2 "
            "(R020 pin guard).",
        )


class DependencyAuditGateTests(SimpleTestCase):
    """R008: pip-audit is a blocking dependency gate over the production set."""

    def _pip_audit_run(self):
        text = CI_WORKFLOW.read_text(encoding="utf-8")
        match = PIP_AUDIT_RUN_RE.search(text)
        self.assertIsNotNone(
            match,
            ".github/workflows/ci.yml must run a pip-audit step so the "
            "dependency scan is wired into CI (R008).",
        )
        assert match is not None
        return match.group(1)

    def test_pip_audit_step_cannot_be_swallowed(self):
        """A trailing `|| true` would make the gate non-blocking again."""
        run = self._pip_audit_run()
        self.assertNotIn(
            "|| true",
            run,
            "the pip-audit step must not be made non-blocking with '|| true' "
            "(R008); a vulnerable dependency has to fail the pipeline.",
        )

    def test_pip_audit_audits_the_production_ship_set(self):
        """Declaration mode audits only what production ships, not tool deps."""
        run = self._pip_audit_run()
        self.assertIn(
            f'-r "{PRODUCTION_EXPORT_PATH}"',
            run,
            "pip-audit must audit the ephemeral lock-derived production ship "
            "set in declaration mode (-r), otherwise it also flags the scan "
            "tools' own deps.",
        )
        self.assertNotIn(
            "requirements/",
            run,
            "pip-audit must not scan a legacy requirements path.",
        )

    def test_pip_audit_allowlist_is_exactly_the_two_drf_advisories(self):
        run = self._pip_audit_run()
        for advisory in DRF_ADVISORY_IGNORES:
            self.assertIn(
                f"--ignore-vuln {advisory}",
                run,
                f"pip-audit must allowlist {advisory} (deliberate DRF pin, "
                "R020/D015) or the blocking gate goes red for an unused code "
                "path (AdminRenderer / multipart uploads).",
            )
        self.assertEqual(
            run.count("--ignore-vuln"),
            2,
            "the pip-audit allowlist must stay minimal (only the two DRF "
            "advisories); widening it silently weakens R008.",
        )

    def test_pip_audit_tool_is_pinned(self):
        text = CI_WORKFLOW.read_text(encoding="utf-8")
        job = _job_block(text, "security-scan")
        self.assertIn(
            f"uv tool run --from {PIP_AUDIT_PIN} pip-audit",
            job,
            "pip-audit must run through uv tool execution at its exact "
            f"pinned version {PIP_AUDIT_PIN} so the blocking gate cannot "
            "shift under the workflow unnoticed.",
        )
        self.assertIsNone(
            PIP_INSTALL_RE.search(job),
            "the security-scan job must not install scanners with pip.",
        )

    def test_security_scan_exports_ephemeral_production_requirements(self):
        text = CI_WORKFLOW.read_text(encoding="utf-8")
        step = _step_block(text, SECURITY_SCAN_EXPORT_STEP)
        self.assertIsNotNone(
            step,
            "the security-scan job must export the production ship set from "
            "the committed lockfile into a temporary location.",
        )
        assert step is not None
        self.assertRegex(step, PRODUCTION_EXPORT_RUN_RE)
        self.assertNotIn("requirements/", step)
        self.assertFalse(
            (REPO_ROOT / "requirements-production.txt").exists(),
            "the generated production requirements export must stay ephemeral "
            "and never be committed to the repository.",
        )

    def test_safety_runs_via_uv_against_the_production_export(self):
        text = CI_WORKFLOW.read_text(encoding="utf-8")
        step = _step_block(text, SECURITY_SCAN_SAFETY_STEP)
        self.assertIsNotNone(step, "the safety step should remain wired.")
        assert step is not None
        self.assertIn("uv tool run safety check", step)
        self.assertNotIn("safety==", step)
        self.assertIn(f'-r "{PRODUCTION_EXPORT_PATH}"', step)
        self.assertIn("--output json", step)
        self.assertIn("> safety-results.json", step)
        self.assertIn("|| true", step)

    def test_security_scan_job_passes_all_guards(self):
        text = CI_WORKFLOW.read_text(encoding="utf-8")
        self.assertEqual(_security_scan_job_errors(text), [])

    def test_security_scan_artifact_upload_is_preserved(self):
        text = CI_WORKFLOW.read_text(encoding="utf-8")
        step = _step_block(text, SECURITY_SCAN_UPLOAD_STEP)
        self.assertIsNotNone(
            step,
            "the security-scan job must keep the 'Upload scan results' step.",
        )
        assert step is not None
        self.assertIn("uses: actions/upload-artifact@v5", step)
        self.assertIn("name: security-scan-results", step)
        self.assertIn("pip-audit-results.json", step)
        self.assertIn("safety-results.json", step)
        self.assertIn("retention-days: 30", step)

    def test_safety_step_stays_advisory_only(self):
        """`safety check` is deprecated and exits 64; R008 is pip-audit."""
        text = CI_WORKFLOW.read_text(encoding="utf-8")
        match = SAFETY_RUN_RE.search(text)
        self.assertIsNotNone(match, "the safety step should remain wired.")
        assert match is not None
        self.assertIn(
            "|| true",
            match.group(1),
            "the safety step must stay explicitly non-blocking (it is "
            "deprecated and exits 64); only pip-audit gates R008.",
        )


class SecurityScanWorkflowNegativeTests(SimpleTestCase):
    """Mutation negatives prove the #108 security-scan guards are not vacuous."""

    def _assert_mutations_rejected(self, mutations):
        text = CI_WORKFLOW.read_text(encoding="utf-8")
        for label, old, new in mutations:
            with self.subTest(mutation=label):
                self.assertIn(old, text)
                mutated = text.replace(old, new)
                self.assertNotEqual(mutated, text)
                self.assertTrue(
                    _security_scan_job_errors(mutated),
                    f"security-scan guard missed mutation: {label}",
                )

    def test_export_step_mutations_are_detected(self):
        self._assert_mutations_rejected(
            (
                (
                    "export-unlocked",
                    "uv export --locked --no-dev --extra production",
                    "uv export --no-dev --extra production",
                ),
                (
                    "export-includes-dev",
                    "uv export --locked --no-dev --extra production",
                    "uv export --locked --extra production",
                ),
                (
                    "export-wrong-extra",
                    "uv export --locked --no-dev --extra production",
                    "uv export --locked --no-dev --extra lambda",
                ),
                (
                    "export-legacy-path",
                    f'--output-file "{PRODUCTION_EXPORT_PATH}"',
                    "--output-file requirements/requirements-production.txt",
                ),
                (
                    "export-repo-root-path",
                    f'--output-file "{PRODUCTION_EXPORT_PATH}"',
                    "--output-file requirements-production.txt",
                ),
                ("export-hashes-emitted", " --no-hashes", ""),
                ("export-project-emitted", " --no-emit-project", ""),
                (
                    "export-step-renamed",
                    "      - name: Export locked production requirements "
                    "(ephemeral)\n",
                    "      - name: Export requirements\n",
                ),
            )
        )

    def test_pip_audit_mutations_are_detected(self):
        self._assert_mutations_rejected(
            (
                (
                    "pip-audit-unpinned",
                    "uv tool run --from pip-audit==2.10.1 pip-audit",
                    "uv tool run pip-audit",
                ),
                (
                    "pip-audit-version-drift",
                    "pip-audit==2.10.1",
                    "pip-audit==2.10.2",
                ),
                (
                    "pip-audit-not-uv-tool",
                    "uv tool run --from pip-audit==2.10.1 pip-audit -r",
                    "pip-audit -r",
                ),
                (
                    "pip-audit-nonblocking",
                    "--ignore-vuln PYSEC-2026-3828\n",
                    "--ignore-vuln PYSEC-2026-3828 || true\n",
                ),
                (
                    "pip-audit-continue-on-error",
                    "      - name: pip-audit (blocking dependency gate)\n",
                    "      - name: pip-audit (blocking dependency gate)\n"
                    "        continue-on-error: true\n",
                ),
                (
                    "pip-audit-extra-ignore",
                    "--ignore-vuln PYSEC-2026-3828\n",
                    "--ignore-vuln PYSEC-2026-3828 "
                    "--ignore-vuln PYSEC-2026-9999\n",
                ),
                (
                    "pip-audit-missing-ignore",
                    " --ignore-vuln PYSEC-2026-3828\n",
                    "\n",
                ),
                (
                    "pip-audit-legacy-path",
                    f'pip-audit -r "{PRODUCTION_EXPORT_PATH}"',
                    "pip-audit -r requirements/requirements-production.txt",
                ),
                (
                    "pip-audit-drops-declaration-mode",
                    f'pip-audit -r "{PRODUCTION_EXPORT_PATH}"',
                    f'pip-audit "{PRODUCTION_EXPORT_PATH}"',
                ),
                (
                    "pip-audit-format-not-json",
                    "--format json --output pip-audit-results.json",
                    "--format columns --output pip-audit-results.json",
                ),
                (
                    "pip-audit-output-renamed",
                    "--output pip-audit-results.json",
                    "--output audit.json",
                ),
            )
        )

    def test_safety_mutations_are_detected(self):
        self._assert_mutations_rejected(
            (
                (
                    "safety-nonblocking-removed",
                    "--output json > safety-results.json || true",
                    "--output json > safety-results.json",
                ),
                (
                    "safety-not-uv",
                    "uv tool run safety check",
                    "safety check",
                ),
                (
                    "safety-pinned",
                    "uv tool run safety check",
                    "uv tool run --from safety==3.0.0 safety check",
                ),
                (
                    "safety-legacy-path",
                    f'safety check -r "{PRODUCTION_EXPORT_PATH}"',
                    "safety check -r requirements/requirements-production.txt",
                ),
                (
                    "safety-drops-export",
                    f'uv tool run safety check -r "{PRODUCTION_EXPORT_PATH}"',
                    "uv tool run safety check",
                ),
                (
                    "safety-drops-json-report",
                    "--output json > safety-results.json || true",
                    "--output json || true",
                ),
                (
                    "safety-continue-on-error",
                    "      - name: Safety check (known vulnerabilities, "
                    "advisory only)\n",
                    "      - name: Safety check (known vulnerabilities, "
                    "advisory only)\n"
                    "        continue-on-error: true\n",
                ),
            )
        )

    def test_artifact_and_no_pip_mutations_are_detected(self):
        self._assert_mutations_rejected(
            (
                (
                    "artifact-name-changed",
                    "          name: security-scan-results\n",
                    "          name: scan-results\n",
                ),
                (
                    "artifact-drops-pip-audit",
                    "            pip-audit-results.json\n",
                    "",
                ),
                (
                    "artifact-drops-safety",
                    "            safety-results.json\n",
                    "",
                ),
                (
                    "artifact-retention-changed",
                    "            safety-results.json\n"
                    "          retention-days: 30",
                    "            safety-results.json\n"
                    "          retention-days: 7",
                ),
                (
                    "artifact-action-drift",
                    "uses: actions/upload-artifact@v5",
                    "uses: actions/upload-artifact@v4",
                ),
                (
                    "security-scan-pip-install-restored",
                    "      - name: Export locked production requirements "
                    "(ephemeral)\n",
                    "      - name: Install legacy requirements\n"
                    "        run: pip install -r "
                    "requirements/requirements-production.txt\n\n"
                    "      - name: Export locked production requirements "
                    "(ephemeral)\n",
                ),
            )
        )


class DeploySettingsGateTests(SimpleTestCase):
    """The workflow must run Django's deploy checklist as a real gate.

    A violating production setting (e.g. DEBUG=True, missing HTTPS config)
    has to fail the pipeline via `check --deploy --fail-level WARNING`,
    executed under the CI-only settings module (dummy DB backend).
    """

    def test_workflow_runs_deploy_check_under_ci_settings(self):
        text = CI_WORKFLOW.read_text(encoding="utf-8")
        self.assertIn(
            "DJANGO_SETTINGS_MODULE: config.settings.ci",
            text,
            ".github/workflows/ci.yml must run the deploy check under "
            "config.settings.ci (not development or production) so the CI "
            "job can load without an RDS instance.",
        )
        self.assertIn(
            "python manage.py check --deploy --fail-level WARNING",
            text,
            ".github/workflows/ci.yml must run 'check --deploy "
            "--fail-level WARNING' so a production deploy-settings "
            "violation fails the pipeline.",
        )

    def test_ci_settings_module_exists_with_dummy_backend(self):
        self.assertTrue(
            CI_SETTINGS.is_file(),
            "config/settings/ci.py must exist: the deploy-settings gate "
            "imports config.settings.ci.",
        )
        text = CI_SETTINGS.read_text(encoding="utf-8")
        self.assertIn(
            "django.db.backends.dummy",
            text,
            "config/settings/ci.py must use django.db.backends.dummy so the "
            "CI test job can run check --deploy and makemigrations --check "
            "without a database connection.",
        )


class R016WiringGuardTests(SimpleTestCase):
    """R016 wiring cannot silently regress (S05-T06).

    S05-T01 removed the committed SECRET_KEY fallback from base.py and gave
    the two CI settings gates explicit per-step SECRET_KEY entries so they
    no longer depend on the checked-out .env.example. These assertions pin
    both halves: base.py must still raise (not default) when the key is
    unset, and the workflow's deploy-check and makemigrations steps must
    keep their explicit SECRET_KEY env entries or the gates would silently
    start keying off a file that is meant to be user documentation.
    """

    def test_base_settings_have_no_hardcoded_fallback(self):
        text = BASE_SETTINGS.read_text(encoding="utf-8")
        self.assertNotIn(
            OLD_SECRET_KEY_FALLBACK,
            text,
            "config/settings/base.py still contains the committed SECRET_KEY "
            "fallback (R016); restore is blocked, not just discouraged.",
        )

    def test_base_settings_still_raise_improperly_configured(self):
        text = BASE_SETTINGS.read_text(encoding="utf-8")
        self.assertIn(
            "from django.core.exceptions import ImproperlyConfigured",
            text,
        )
        self.assertIn(
            "SECRET_KEY environment variable must be set",
            text,
            "base.py must raise ImproperlyConfigured naming SECRET_KEY when "
            "the key is unset (R016 fail-fast wiring).",
        )

    def test_deploy_check_step_declares_secret_key_env(self):
        entries = _step_env_entries(
            CI_WORKFLOW.read_text(encoding="utf-8"),
            "Django deploy checks (production settings, fail on warning)",
        )
        self.assertIsNotNone(
            entries,
            "the deploy-check step must exist in ci.yml.",
        )
        self.assertIn(
            "SECRET_KEY",
            entries,
            "the deploy-check step must carry an explicit SECRET_KEY env "
            "entry so it cannot silently key off .env.example (R016).",
        )

    def test_makemigrations_step_declares_secret_key_env(self):
        entries = _step_env_entries(
            CI_WORKFLOW.read_text(encoding="utf-8"),
            "Manage check (missing migrations)",
        )
        self.assertIsNotNone(
            entries,
            "the makemigrations-check step must exist in ci.yml.",
        )
        self.assertIn(
            "SECRET_KEY",
            entries,
            "the makemigrations-check step must carry an explicit "
            "SECRET_KEY env entry so it cannot silently key off "
            ".env.example (R016).",
        )


class MigrationGateTests(SimpleTestCase):
    """A missing migration must fail the CI test job, not only prod boot."""

    def test_test_job_gates_on_missing_migrations(self):
        text = CI_WORKFLOW.read_text(encoding="utf-8")
        self.assertRegex(
            text,
            r"python manage\.py makemigrations --check",
            ".github/workflows/ci.yml must run 'makemigrations --check' "
            "so a model change without a migration fails the pipeline.",
        )


class CalibrationPinsTests(SimpleTestCase):
    """The pip-audit calibration pins must stay put."""

    def test_django_pin_matches_pip_audit_calibration(self):
        data = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))
        self.assertIn(
            "Django==5.2.18",
            data["project"]["dependencies"],
            "pyproject.toml must pin Django==5.2.18 (the pip-audit "
            "calibration): drift re-opens advisories the allowlist does not "
            "cover and turns the blocking scan red.",
        )

    def test_python_dotenv_pin_matches_pip_audit_calibration(self):
        data = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))
        self.assertIn(
            "python-dotenv==1.2.4",
            data["project"]["dependencies"],
            "pyproject.toml must pin python-dotenv==1.2.4 (the "
            "pip-audit calibration): drift re-opens advisories the "
            "allowlist does not cover and turns the blocking scan red.",
        )


class RuffLintGateTests(SimpleTestCase):
    """#99/#100: ruff replaces flake8 as the single lint gate.

    The lint contract lives in a root pyproject.toml and is exercised by
    both local developers and the CI lint job; flake8 must not silently
    return through requirements, config, workflow, or documentation.
    """

    def test_manifest_pins_ruff_exactly_without_flake8(self):
        text = PYPROJECT.read_text(encoding="utf-8")
        self.assertEqual(_development_dependencies_errors(text), [])

    def test_flake8_config_is_removed(self):
        self.assertFalse(
            FLAKE8_CONFIG.exists(),
            ".flake8 must be deleted now that ruff owns the lint contract.",
        )

    def test_pyproject_is_valid_toml_and_expresses_ruff_contract(self):
        self.assertTrue(
            PYPROJECT.is_file(),
            "pyproject.toml must hold the root [tool.ruff] configuration.",
        )
        text = PYPROJECT.read_text(encoding="utf-8")
        data = tomllib.loads(text)
        self.assertIn("ruff", data.get("tool", {}))
        self.assertEqual(_ruff_config_errors(text), [])

    def test_pytest_configuration_stays_in_pytest_ini(self):
        self.assertTrue(
            PYTEST_INI.is_file(),
            "pytest.ini must remain the pytest configuration home.",
        )
        self.assertIn(
            "[pytest]",
            PYTEST_INI.read_text(encoding="utf-8"),
        )
        data = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))
        self.assertNotIn(
            "pytest",
            data.get("tool", {}),
            "pytest configuration must not migrate into pyproject.toml.",
        )

    def test_lint_job_runs_blocking_ruff_without_cfn_lint(self):
        text = CI_WORKFLOW.read_text(encoding="utf-8")
        self.assertEqual(_lint_job_errors(text), [])

    def test_agents_docs_reflect_ruff_and_python_314(self):
        text = AGENTS_DOC.read_text(encoding="utf-8")
        self.assertEqual(_agents_doc_errors(text), [])

    def test_developer_docs_have_no_flake8_references(self):
        for doc in (AGENTS_DOC, README, OPS_PLAYBOOK):
            text = doc.read_text(encoding="utf-8")
            self.assertNotRegex(
                text,
                r"(?i)flake8",
                f"{doc.name} must not reference flake8.",
            )

    def test_readme_documents_the_ruff_lint_gate(self):
        text = README.read_text(encoding="utf-8")
        self.assertIn(
            "ruff check .",
            text,
            "README.md must document the ruff lint gate.",
        )

    def test_ops_playbook_ci_order_includes_ruff(self):
        text = OPS_PLAYBOOK.read_text(encoding="utf-8")
        pipeline_lines = [
            line
            for line in text.splitlines()
            if "Security Scan" in line and "Lint" in line
        ]
        self.assertTrue(
            pipeline_lines,
            "OPS_PLAYBOOK.md must keep a documented CI pipeline order.",
        )
        self.assertTrue(
            any("ruff" in line.lower() for line in pipeline_lines),
            "OPS_PLAYBOOK.md CI order must name the ruff lint gate.",
        )


class TyTypecheckGateTests(SimpleTestCase):
    """#99/#101: ty is a blocking type-check gate over all project code.

    The ty contract lives next to ruff in the root pyproject.toml, the
    exact-pinned ty release (and any required stubs) live in the dev
    dependency group, and a dedicated CI typecheck job gates the build.
    """

    def test_manifest_pins_ty_and_stubs_exactly(self):
        text = PYPROJECT.read_text(encoding="utf-8")
        self.assertEqual(_development_dependencies_errors(text), [])

    def test_pyproject_expresses_ty_contract(self):
        self.assertTrue(
            PYPROJECT.is_file(),
            "pyproject.toml must hold the root [tool.ty] configuration.",
        )
        text = PYPROJECT.read_text(encoding="utf-8")
        data = tomllib.loads(text)
        self.assertIn("ty", data.get("tool", {}))
        self.assertEqual(_ty_config_errors(text), [])

    def test_typecheck_job_runs_blocking_ty_and_gates_build(self):
        text = CI_WORKFLOW.read_text(encoding="utf-8")
        self.assertEqual(_typecheck_job_errors(text), [])


class TyTypecheckGateNegativeTests(SimpleTestCase):
    """Mutation negatives prove the ty guards are not vacuous."""

    def test_loose_ty_pin_is_rejected(self):
        text = PYPROJECT.read_text(encoding="utf-8")
        mutated = text.replace(TY_PIN, "ty>=1.5.0")
        self.assertNotEqual(mutated, text)
        self.assertTrue(_development_dependencies_errors(mutated))

    def test_ty_version_drift_is_rejected(self):
        text = PYPROJECT.read_text(encoding="utf-8")
        mutated = text.replace(TY_PIN, "ty==1.5.1")
        self.assertNotEqual(mutated, text)
        self.assertTrue(_development_dependencies_errors(mutated))

    def test_loose_django_stubs_pin_is_rejected(self):
        text = PYPROJECT.read_text(encoding="utf-8")
        mutated = text.replace(DJANGO_STUBS_PIN, "django-stubs>=6.1.3")
        self.assertNotEqual(mutated, text)
        self.assertTrue(_development_dependencies_errors(mutated))

    def test_ty_config_contract_mutations_are_detected(self):
        text = PYPROJECT.read_text(encoding="utf-8")
        mutations = (
            (
                "python-version",
                'python-version = "3.14"',
                'python-version = "3.12"',
            ),
            (
                "root",
                'root = [".", "apps", "chemically"]',
                'root = ["."]',
            ),
            (
                "exclude-venv",
                '    ".venv",\n]\n\n[tool.ty.terminal]',
                '    ".env",\n]\n\n[tool.ty.terminal]',
            ),
            (
                "exclude-migrations",
                '    "**/migrations/**",',
                '    "**/migration/**",',
            ),
            (
                "error-on-warning",
                "error-on-warning = false",
                "error-on-warning = true",
            ),
        )
        for label, old, new in mutations:
            with self.subTest(mutation=label):
                self.assertIn(old, text)
                mutated = text.replace(old, new, 1)
                self.assertNotEqual(mutated, text)
                self.assertTrue(
                    _ty_config_errors(mutated),
                    f"ty contract guard missed mutation: {label}",
                )

    def test_ty_config_vendored_exclusion_mutations_are_detected(self):
        text = PYPROJECT.read_text(encoding="utf-8")
        marker = text.index("[tool.ty.src]")
        for label, pattern in (
            ("exclude-agents", ".agents"),
            ("exclude-agent", "agent"),
            ("exclude-bmad", "_bmad"),
        ):
            with self.subTest(mutation=label):
                old = f'    "{pattern}",'
                self.assertIn(old, text[marker:])
                mutated = (
                    text[:marker]
                    + text[marker:].replace(
                        old, f'    "{pattern}-missing",', 1
                    )
                )
                self.assertNotEqual(mutated, text)
                self.assertTrue(
                    _ty_config_errors(mutated),
                    f"ty contract guard missed mutation: {label}",
                )

    def test_typecheck_job_mutations_are_detected(self):
        text = CI_WORKFLOW.read_text(encoding="utf-8")
        mutations = (
            (
                "skip-ty-command",
                "run: uv run --locked ty check",
                "run: echo uv run --locked ty check",
            ),
            (
                "nonblocking-suffix",
                "run: uv run --locked ty check",
                "run: uv run --locked ty check || true",
            ),
            (
                "unlocked-ty",
                "run: uv run --locked ty check",
                "run: uv run ty check",
            ),
            (
                "continue-on-error",
                "        run: uv run --locked ty check",
                "        continue-on-error: true\n"
                "        run: uv run --locked ty check",
            ),
            (
                "missing-dev-sync",
                "        run: uv sync --locked\n\n"
                "      - name: Typecheck (ty)",
                "        run: uv sync --no-dev\n\n"
                "      - name: Typecheck (ty)",
            ),
            (
                "missing-dev-requirements",
                "        run: uv sync --locked\n\n"
                "      - name: Typecheck (ty)",
                "        run: pip install -r "
                "requirements/development.txt\n\n"
                "      - name: Typecheck (ty)",
            ),
            (
                "typecheck-job-dropped",
                "  typecheck:\n    name: Typecheck\n",
                "  typecheck-removed:\n    name: Typecheck\n",
            ),
        )
        for label, old, new in mutations:
            with self.subTest(mutation=label):
                self.assertIn(old, text)
                mutated = text.replace(old, new)
                self.assertNotEqual(mutated, text)
                self.assertTrue(
                    _typecheck_job_errors(mutated),
                    f"typecheck wiring guard missed mutation: {label}",
                )


class TyTypecheckDocsGuardTests(SimpleTestCase):
    """#99/#101: developer docs document ty check and the typecheck gate."""

    def test_readme_documents_ty_check_and_typecheck_gate(self):
        text = README.read_text(encoding="utf-8")
        self.assertEqual(_readme_doc_errors(text), [])

    def test_ops_playbook_ci_order_includes_typecheck(self):
        text = OPS_PLAYBOOK.read_text(encoding="utf-8")
        self.assertEqual(_ops_playbook_doc_errors(text), [])


class TyTypecheckDocsNegativeTests(SimpleTestCase):
    """Mutation negatives prove the ty documentation guards are not vacuous."""

    def _assert_mutations_rejected(self, text, mutations, guard):
        for label, old, new in mutations:
            with self.subTest(mutation=label):
                self.assertIn(old, text)
                mutated = text.replace(old, new)
                self.assertNotEqual(mutated, text)
                self.assertTrue(
                    guard(mutated),
                    f"docs guard missed mutation: {label}",
                )

    def test_agents_docs_ty_guards(self):
        text = AGENTS_DOC.read_text(encoding="utf-8")
        self._assert_mutations_rejected(
            text,
            (
                ("missing-ty-command", "ty check", "mypy ."),
                ("missing-ty-ci-order", " / typecheck (ty)", ""),
                ("strict-mode-claim", "ty check", "ty check --strict"),
                (
                    "stale-ci-runs-both",
                    "# Tests (pytest runs in CI; the Django runner is "
                    "local-only)",
                    "# Tests (CI runs both)",
                ),
            ),
            _agents_doc_errors,
        )

    def test_readme_ty_guards(self):
        text = README.read_text(encoding="utf-8")
        self._assert_mutations_rejected(
            text,
            (
                ("missing-ty-command", "ty check", "mypy ."),
                ("missing-typecheck-job", "typecheck", "lint"),
                ("strict-mode-claim", "ty check", "ty check --strict"),
                (
                    "missing-migration-check",
                    "makemigrations --check",
                    "migrate --check",
                ),
            ),
            _readme_doc_errors,
        )

    def test_readme_missing_trailing_newline_is_rejected(self):
        text = README.read_text(encoding="utf-8")
        self.assertTrue(text.endswith("\n"))
        mutated = text.rstrip("\n")
        self.assertNotEqual(mutated, text)
        self.assertTrue(_readme_doc_errors(mutated))

    def test_ops_playbook_ty_guards(self):
        text = OPS_PLAYBOOK.read_text(encoding="utf-8")
        self._assert_mutations_rejected(
            text,
            (
                ("missing-typecheck-order", "Typecheck (ty), ", ""),
                (
                    "strict-mode-claim",
                    "Typecheck (ty)",
                    "Typecheck (ty strict mode)",
                ),
                ("missing-parallelism", "parallel jobs", "serial jobs"),
            ),
            _ops_playbook_doc_errors,
        )


class RuffLintGateNegativeTests(SimpleTestCase):
    """Mutation negatives prove the ruff guards are not vacuous."""

    def test_loose_ruff_pin_is_rejected(self):
        text = PYPROJECT.read_text(encoding="utf-8")
        mutated = text.replace(RUFF_PIN, "ruff>=0.17.8")
        self.assertNotEqual(mutated, text)
        self.assertTrue(_development_dependencies_errors(mutated))

    def test_ruff_version_drift_is_rejected(self):
        text = PYPROJECT.read_text(encoding="utf-8")
        mutated = text.replace(RUFF_PIN, "ruff==0.17.9")
        self.assertNotEqual(mutated, text)
        self.assertTrue(_development_dependencies_errors(mutated))

    def test_reintroduced_flake8_pin_is_rejected(self):
        text = PYPROJECT.read_text(encoding="utf-8")
        anchor = '    "pytest==8.4.0",\n'
        self.assertIn(anchor, text)
        mutated = text.replace(
            anchor, anchor + '    "flake8==7.0.0",\n', 1
        )
        self.assertNotEqual(mutated, text)
        tomllib.loads(mutated)
        self.assertTrue(_development_dependencies_errors(mutated))

    def test_pyproject_contract_mutations_are_detected(self):
        text = PYPROJECT.read_text(encoding="utf-8")
        mutations = (
            (
                "target-version",
                'target-version = "py314"',
                'target-version = "py312"',
            ),
            ("line-length", "line-length = 88", "line-length = 100"),
            (
                "select",
                'select = ["E", "W", "F"]',
                'select = ["E", "W"]',
            ),
            (
                "select-widened",
                'select = ["E", "W", "F"]',
                'select = ["E", "W", "F", "B"]',
            ),
            (
                "preview-explicit-rules",
                "preview = true\nexplicit-preview-rules = true\n",
                "preview = true\nexplicit-preview-rules = false\n",
            ),
            (
                "ignore",
                'ignore = ["E203", "W503"]',
                'ignore = ["W503"]',
            ),
            ("exclude", '    ".venv",', '    ".env",'),
            ("exclude-agents", '    ".agents",', '    ".agents-old",'),
            ("exclude-agent", '    "agent",', '    "agent-old",'),
            ("exclude-bmad", '    "_bmad",', '    "_bmad-old",'),
            (
                "pytest-table",
                "[tool.ruff]",
                "[tool.pytest.ini_options]\ntestpaths = [\"tests\"]\n"
                "[tool.ruff]",
            ),
            (
                "invalid-toml",
                "line-length = 88",
                "line-length =",
            ),
        )
        for label, old, new in mutations:
            with self.subTest(mutation=label):
                self.assertIn(old, text)
                mutated = text.replace(old, new, 1)
                self.assertNotEqual(mutated, text)
                self.assertTrue(
                    _ruff_config_errors(mutated),
                    f"ruff contract guard missed mutation: {label}",
                )

    def test_flake8_step_reintroduction_is_rejected(self):
        text = CI_WORKFLOW.read_text(encoding="utf-8")
        mutated = text.replace(
            "run: uv run --locked ruff check .",
            "run: flake8 .",
            1,
        )
        self.assertNotEqual(mutated, text)
        self.assertTrue(_lint_job_errors(mutated))

    def test_flake8_step_added_alongside_ruff_is_rejected(self):
        text = CI_WORKFLOW.read_text(encoding="utf-8")
        mutated = text.replace(
            "run: uv run --locked ruff check .",
            "run: uv run --locked ruff check .\n"
            "      - name: Lint (Flake8)\n"
            "        run: flake8 .",
            1,
        )
        self.assertNotEqual(mutated, text)
        self.assertTrue(_lint_job_errors(mutated))

    def test_nonblocking_ruff_step_is_rejected(self):
        text = CI_WORKFLOW.read_text(encoding="utf-8")
        for suffix in (" || true", " || exit 0"):
            with self.subTest(suffix=suffix):
                mutated = text.replace(
                    "run: uv run --locked ruff check .",
                    "run: uv run --locked ruff check ." + suffix,
                    1,
                )
                self.assertNotEqual(mutated, text)
                self.assertTrue(_lint_job_errors(mutated))

    def test_continue_on_error_ruff_step_is_rejected(self):
        text = CI_WORKFLOW.read_text(encoding="utf-8")
        mutated = text.replace(
            "        run: uv run --locked ruff check .",
            "        continue-on-error: true\n"
            "        run: uv run --locked ruff check .",
            1,
        )
        self.assertNotEqual(mutated, text)
        self.assertTrue(_lint_job_errors(mutated))

    def test_cfn_lint_reintroduction_is_rejected(self):
        text = CI_WORKFLOW.read_text(encoding="utf-8")
        mutated = text.replace(
            "      - name: Lint (ruff)\n"
            "        run: uv run --locked ruff check .\n",
            "      - name: Lint (ruff)\n"
            "        run: uv run --locked ruff check .\n"
            "      - name: Lint templates (cfn-lint)\n"
            "        run: uv run --locked cfn-lint template.yaml "
            "edge-template.yaml\n",
            1,
        )
        self.assertNotEqual(mutated, text)
        self.assertTrue(_lint_job_errors(mutated))

    def test_agents_docs_mutations_are_detected(self):
        text = AGENTS_DOC.read_text(encoding="utf-8")
        mutations = (
            (
                "flake8-command",
                "ruff check .",
                "flake8 .",
            ),
            (
                "stale-python-version",
                "- Python 3.14 in CI",
                "- Python 3.11/3.12 in CI",
            ),
        )
        for label, old, new in mutations:
            with self.subTest(mutation=label):
                self.assertIn(old, text)
                mutated = text.replace(old, new, 1)
                self.assertNotEqual(mutated, text)
                self.assertTrue(
                    _agents_doc_errors(mutated),
                    f"docs guard missed mutation: {label}",
                )
        ci_line = next(
            line for line in text.splitlines() if "CI order" in line
        )
        mutated = text.replace(ci_line, ci_line.replace("ruff", "lint"))
        self.assertNotEqual(mutated, text)
        self.assertTrue(_agents_doc_errors(mutated))


class PreCommitHooksGuardTests(SimpleTestCase):
    """#102: local-only commit-stage pre-commit hooks for ruff and ty.

    The framework is exact-pinned in the pyproject dev dependency group, the
    root hook configuration is valid YAML with local system hooks resolving
    tool versions from the developer environment, and CI keeps running the
    direct pinned commands without executing or validating hooks.
    """

    def test_manifest_pins_precommit_exactly(self):
        text = PYPROJECT.read_text(encoding="utf-8")
        self.assertEqual(_development_dependencies_errors(text), [])

    def test_precommit_config_exists_and_is_valid_yaml(self):
        self.assertTrue(
            PRECOMMIT_CONFIG.is_file(),
            ".pre-commit-config.yaml must be committed at the repo root.",
        )
        text = PRECOMMIT_CONFIG.read_text(encoding="utf-8")
        parsed = yaml.safe_load(text)
        self.assertIsInstance(parsed, dict)
        self.assertEqual(_precommit_config_errors(text), [])

    def test_ci_workflow_does_not_run_or_validate_precommit(self):
        text = CI_WORKFLOW.read_text(encoding="utf-8")
        self.assertEqual(_precommit_workflow_errors(text), [])

    def test_docs_document_precommit_commands_and_local_only_role(self):
        for doc in (AGENTS_DOC, README, OPS_PLAYBOOK):
            with self.subTest(doc=doc.name):
                text = doc.read_text(encoding="utf-8")
                self.assertEqual(
                    _precommit_doc_errors(text),
                    [],
                    f"{doc.name} must document the local pre-commit hooks.",
                )


class PreCommitHooksNegativeTests(SimpleTestCase):
    """Mutation negatives prove the #102 pre-commit guards are not vacuous."""

    def test_loose_or_drifted_precommit_pin_is_rejected(self):
        text = PYPROJECT.read_text(encoding="utf-8")
        for mutated_pin in ("pre-commit>=4.7.0", "pre-commit==4.7.1"):
            with self.subTest(pin=mutated_pin):
                mutated = text.replace(PRECOMMIT_PIN, mutated_pin)
                self.assertNotEqual(mutated, text)
                self.assertTrue(_development_dependencies_errors(mutated))

    def test_invalid_yaml_config_is_rejected(self):
        self.assertIn(
            "repos:",
            PRECOMMIT_CONFIG.read_text(encoding="utf-8"),
        )
        mutated = "repos: [\n  - repo: local\n"
        self.assertTrue(_precommit_config_errors(mutated))

    def test_config_mutations_are_detected(self):
        text = PRECOMMIT_CONFIG.read_text(encoding="utf-8")
        mutations = (
            (
                "remote-repo",
                "repo: local",
                "repo: https://example.com/hooks",
            ),
            (
                "rev-download",
                "repo: local\n",
                "repo: local\n    rev: v1.0.0\n",
            ),
            (
                "repo-additional-dependencies",
                "repo: local\n",
                "repo: local\n    additional_dependencies: [ruff]\n",
            ),
            (
                "hook-additional-dependencies",
                "        language: system\n",
                "        language: system\n"
                "        additional_dependencies: [ruff]\n",
            ),
            (
                "non-system-language",
                "        language: system",
                "        language: python",
            ),
            (
                "wrong-stage",
                "stages: [pre-commit]",
                "stages: [pre-push]",
            ),
            (
                "ruff-missing-fix",
                "entry: ruff check --fix",
                "entry: ruff check",
            ),
            (
                "ruff-extra-args",
                "entry: ruff check --fix",
                "entry: ruff check --fix --exit-zero",
            ),
            (
                "ruff-no-filenames",
                "pass_filenames: true",
                "pass_filenames: false",
            ),
            (
                "ruff-migrations-not-excluded",
                "exclude: '(^|/)migrations/'",
                "exclude: '^nothing$'",
            ),
            (
                "ty-wrong-command",
                "entry: ty check",
                "entry: ty check --fix",
            ),
            (
                "ty-pass-filenames",
                "pass_filenames: false",
                "pass_filenames: true",
            ),
            (
                "missing-ty-hook",
                "- id: ty-check",
                "- id: not-ty-check",
            ),
        )
        for label, old, new in mutations:
            with self.subTest(mutation=label):
                self.assertIn(old, text)
                mutated = text.replace(old, new, 1)
                self.assertNotEqual(mutated, text)
                self.assertTrue(
                    _precommit_config_errors(mutated),
                    f"pre-commit config guard missed mutation: {label}",
                )

    def test_workflow_precommit_reference_is_rejected(self):
        text = CI_WORKFLOW.read_text(encoding="utf-8")
        mutated = text.replace(
            "run: uv run --locked ruff check .",
            "run: pre-commit run --all-files\n"
            "      - name: Lint (ruff)\n"
            "        run: uv run --locked ruff check .",
            1,
        )
        self.assertNotEqual(mutated, text)
        self.assertTrue(_precommit_workflow_errors(mutated))

    def test_docs_mutations_are_detected(self):
        mutations = (
            (
                "missing-install",
                "pre-commit install",
                "git hook install",
            ),
            (
                "missing-run-all-files",
                "pre-commit run --all-files",
                "pre-commit run",
            ),
            ("not-local-only", "local-only", "remote"),
            ("missing-ruff-command", "ruff check .", "lint ."),
            ("missing-ty-command", "ty check", "mypy ."),
        )
        for doc in (AGENTS_DOC, README, OPS_PLAYBOOK):
            text = doc.read_text(encoding="utf-8")
            for label, old, new in mutations:
                with self.subTest(doc=doc.name, mutation=label):
                    self.assertIn(old, text)
                    mutated = text.replace(old, new)
                    self.assertNotEqual(mutated, text)
                    self.assertTrue(
                        _precommit_doc_errors(mutated),
                        f"{doc.name} docs guard missed mutation: {label}",
                    )
