"""Durable guards on CI/CD gate wiring (R007, R008, R020) and pins.

These tests assert the *wiring* -- that the CI test job gates on scoped
coverage, that the dependency scan is a real blocking gate, that the deploy
check runs against CI-only settings, that missing migrations fail the test
job, that the deploy job verifies itself (verify_deploy + live_probe) instead
of the old wildcard/echo escape, and that the migrator stack and calibrated
pins stay put -- not the runtime behavior of the endpoints themselves
(covered by test_endpoints_*).

They read tracked files (``requirements/``, ``.github/workflows/deploy.yml``,
``config/settings/ci.py``, ``.pre-commit-config.yaml`` and ``template.yaml``)
as plain text/regex or TOML, using PyYAML (an existing development
dependency) to validate the pre-commit hook config. ``SimpleTestCase``
blocks all DB access; these checks touch only the filesystem.
"""

import re
import tomllib
from pathlib import Path

import yaml
from django.test import SimpleTestCase

REPO_ROOT = Path(__file__).resolve().parents[1]
DEVELOPMENT_REQUIREMENTS = REPO_ROOT / "requirements" / "development.txt"
BASE_REQUIREMENTS = REPO_ROOT / "requirements" / "base.txt"
CI_SETTINGS = REPO_ROOT / "config" / "settings" / "ci.py"
TEMPLATE = REPO_ROOT / "template.yaml"
DEPLOY_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "deploy.yml"
PYPROJECT = REPO_ROOT / "pyproject.toml"
PYTEST_INI = REPO_ROOT / "pytest.ini"
FLAKE8_CONFIG = REPO_ROOT / ".flake8"
PRECOMMIT_CONFIG = REPO_ROOT / ".pre-commit-config.yaml"
AGENTS_DOC = REPO_ROOT / "AGENTS.md"
README = REPO_ROOT / "README.md"
OPS_PLAYBOOK = REPO_ROOT / "OPS_PLAYBOOK.md"

RUFF_PIN = "ruff==0.17.8"
TY_PIN = "ty==1.5.0"
DJANGO_STUBS_PIN = "django-stubs==6.1.3"
PRECOMMIT_PIN = "pre-commit==4.7.0"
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

# The single-line `run:` for the blocking pip-audit step.
PIP_AUDIT_RUN_RE = re.compile(r"^[ \t]*run: (pip-audit .*)$", re.MULTILINE)

# The single-line `run:` for the advisory safety step.
SAFETY_RUN_RE = re.compile(r"^[ \t]*run: (safety .*)$", re.MULTILINE)

# The exact literal that used to be the committed SECRET_KEY fallback in
# config/settings/base.py (removed by S05-T01 for R016). Duplicated from
# tests/test_secret_key_failfast.py on purpose: this guard must stay
# self-contained so the CI gate file alone fails if the fallback is restored.
OLD_SECRET_KEY_FALLBACK = "hg&fx+3xp@0sf2s^#(hi#tqrbim!q473umn#k+i!ov)55dv5v*"

BASE_SETTINGS = REPO_ROOT / "config" / "settings" / "base.py"


def _step_env_entries(workflow_text, step_name):
    """Return the env var names a deploy.yml step declares, or None.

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


def _development_requirements_errors(text):
    """Return violations of the #99/#100 developer-requirements contract."""
    errors = []
    ruff_lines = re.findall(r"(?m)^ruff\b.*$", text)
    if ruff_lines != [RUFF_PIN]:
        errors.append(
            "requirements/development.txt must exact-pin ruff as "
            f"{RUFF_PIN} (found {ruff_lines!r})"
        )
    ty_lines = re.findall(r"(?m)^ty\b.*$", text)
    if ty_lines != [TY_PIN]:
        errors.append(
            "requirements/development.txt must exact-pin ty as "
            f"{TY_PIN} (found {ty_lines!r})"
        )
    stub_lines = re.findall(r"(?m)^django-stubs\b.*$", text)
    if stub_lines != [DJANGO_STUBS_PIN]:
        errors.append(
            "requirements/development.txt must exact-pin django-stubs as "
            f"{DJANGO_STUBS_PIN} (found {stub_lines!r})"
        )
    precommit_lines = re.findall(r"(?m)^pre-commit\b.*$", text)
    if precommit_lines != [PRECOMMIT_PIN]:
        errors.append(
            "requirements/development.txt must exact-pin pre-commit as "
            f"{PRECOMMIT_PIN} (found {precommit_lines!r})"
        )
    for pinned in re.findall(
        r"(?m)^(?:django-stubs|types-[\w.-]+).*$", text
    ):
        if not re.match(r"^(?:django-stubs|types-[\w.-]+)==\S+$", pinned):
            errors.append(
                "any type stub in requirements/development.txt must use an "
                f"exact '==' pin (found {pinned!r})"
            )
    if re.search(r"(?i)flake8", text):
        errors.append("requirements/development.txt must not reference flake8")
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


def _lint_job_errors(workflow_text):
    """Return violations of the blocking ruff lint-job wiring."""
    job = _job_block(workflow_text, "lint")
    if not job:
        return [".github/workflows/deploy.yml must define a lint job"]
    errors = []
    if re.search(r"(?i)flake8", workflow_text):
        errors.append("deploy.yml must not reference flake8")
    if not re.search(
        r"^[ \t]*run:[ \t]*ruff check \.[ \t]*$", job, re.MULTILINE
    ):
        errors.append(
            "the lint job must run a blocking 'ruff check .' step"
        )
    if re.search(r"continue-on-error[ \t]*:[ \t]*true", job):
        errors.append("lint job steps must not set continue-on-error: true")
    if "|| true" in job:
        errors.append(
            "lint job commands must not be made non-blocking with '|| true'"
        )
    if not re.search(
        r"^[ \t]*run:[ \t]*cfn-lint template\.yaml edge-template\.yaml"
        r"[ \t]*$",
        job,
        re.MULTILINE,
    ):
        errors.append(
            "the lint job must keep the cfn-lint template check"
        )
    return errors


def _typecheck_job_errors(workflow_text):
    """Return violations of the blocking ty typecheck-job wiring."""
    job = _job_block(workflow_text, "typecheck")
    if not job:
        return [".github/workflows/deploy.yml must define a typecheck job"]
    errors = []
    install_re = re.compile(
        r"(?m)^[ \t]*(?:run:[ \t]*)?pip install -r "
        r"requirements/development\.txt[ \t]*$"
    )
    run_re = re.compile(r"(?m)^[ \t]*run:[ \t]*ty check[ \t]*$")
    install_match = install_re.search(job)
    if install_match is None:
        errors.append(
            "the typecheck job must install requirements/development.txt"
        )
    run_match = run_re.search(job)
    if run_match is None:
        errors.append(
            "the typecheck job must run a blocking 'ty check' step"
        )
    elif install_match is not None and install_match.start() > run_match.start():
        errors.append(
            "the typecheck job must install development requirements before "
            "running ty check"
        )
    if re.search(r"continue-on-error[ \t]*:[ \t]*true", job):
        errors.append(
            "typecheck job steps must not set continue-on-error: true"
        )
    if "|| true" in job or "|| exit 0" in job:
        errors.append(
            "typecheck job commands must not be made non-blocking"
        )
    build = _job_block(workflow_text, "build")
    if not build:
        errors.append(".github/workflows/deploy.yml must define a build job")
    else:
        needs_match = re.search(
            r"^[ \t]*needs:[ \t]*\[([^\]]*)\][ \t]*$", build, re.MULTILINE
        )
        if needs_match is None:
            errors.append(
                "the build job must declare an inline needs list including "
                "typecheck"
            )
        else:
            needs = [
                item.strip()
                for item in needs_match.group(1).split(",")
                if item.strip()
            ]
            for required in ("lint", "test", "typecheck", "security-scan"):
                if required not in needs:
                    errors.append(
                        f"the build job needs list must include {required}"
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
            "deploy.yml must not execute or validate pre-commit hooks"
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


class CoverageGateWiringTests(SimpleTestCase):
    """R007: the CI test job fails below the scoped coverage threshold."""

    def test_development_requirements_pin_pytest_cov(self):
        """pytest-cov must be pinned (exact ==) so CI cannot drift."""
        text = DEVELOPMENT_REQUIREMENTS.read_text(encoding="utf-8")
        match = re.search(r"^pytest-cov==(\S+)$", text, re.MULTILINE)
        self.assertIsNotNone(
            match,
            "requirements/development.txt must pin pytest-cov with '==' "
            "so the coverage tool cannot drift in CI.",
        )

    def test_deploy_workflow_gates_on_scoped_coverage(self):
        text = DEPLOY_WORKFLOW.read_text(encoding="utf-8")

        threshold = re.search(r"--cov-fail-under=(\S+)", text)
        self.assertIsNotNone(
            threshold,
            ".github/workflows/deploy.yml must pass --cov-fail-under= so the "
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
                f".github/workflows/deploy.yml must measure --cov={module} "
                "so the gate is scoped to the API surface, not the whole repo.",
            )


class DependencyPinTests(SimpleTestCase):
    """R020: DRF is pinned and must not drift."""

    def test_djangorestframework_stays_pinned(self):
        text = BASE_REQUIREMENTS.read_text(encoding="utf-8")
        self.assertIn(
            "djangorestframework==3.15.2",
            text,
            "requirements/base.txt must keep djangorestframework==3.15.2 "
            "(R020 pin guard).",
        )


class DependencyAuditGateTests(SimpleTestCase):
    """R008: pip-audit is a blocking dependency gate over the Lambda ship set."""

    def _pip_audit_run(self):
        text = DEPLOY_WORKFLOW.read_text(encoding="utf-8")
        match = PIP_AUDIT_RUN_RE.search(text)
        self.assertIsNotNone(
            match,
            ".github/workflows/deploy.yml must run a pip-audit step so the "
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

    def test_pip_audit_audits_the_lambda_ship_set(self):
        """Declaration mode audits only what the image ships, not tool deps."""
        run = self._pip_audit_run()
        self.assertIn(
            "-r requirements/requirements-lambda.txt",
            run,
            "pip-audit must audit the Lambda ship set in declaration mode "
            "(-r), otherwise it also flags the scan tools' own deps.",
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
        text = DEPLOY_WORKFLOW.read_text(encoding="utf-8")
        self.assertRegex(
            text,
            r"pip install pip-audit==\S+",
            "pip-audit must be installed at a pinned version so the blocking "
            "gate cannot shift under the workflow unnoticed.",
        )

    def test_safety_step_stays_advisory_only(self):
        """`safety check` is deprecated and exits 64; R008 is pip-audit."""
        text = DEPLOY_WORKFLOW.read_text(encoding="utf-8")
        match = SAFETY_RUN_RE.search(text)
        self.assertIsNotNone(match, "the safety step should remain wired.")
        assert match is not None
        self.assertIn(
            "|| true",
            match.group(1),
            "the safety step must stay explicitly non-blocking (it is "
            "deprecated and exits 64); only pip-audit gates R008.",
        )


class DeploySettingsGateTests(SimpleTestCase):
    """The workflow must run Django's deploy checklist as a real gate.

    A violating production setting (e.g. DEBUG=True, missing HTTPS config)
    has to fail the pipeline via `check --deploy --fail-level WARNING`,
    executed under the CI-only settings module (dummy DB backend).
    """

    def test_workflow_runs_deploy_check_under_ci_settings(self):
        text = DEPLOY_WORKFLOW.read_text(encoding="utf-8")
        self.assertIn(
            "DJANGO_SETTINGS_MODULE: config.settings.ci",
            text,
            ".github/workflows/deploy.yml must run the deploy check under "
            "config.settings.ci (not development or production) so the CI "
            "job can load without an RDS instance.",
        )
        self.assertIn(
            "python manage.py check --deploy --fail-level WARNING",
            text,
            ".github/workflows/deploy.yml must run 'check --deploy "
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
            DEPLOY_WORKFLOW.read_text(encoding="utf-8"),
            "Django deploy checks (production settings, fail on warning)",
        )
        self.assertIsNotNone(
            entries,
            "the deploy-check step must exist in deploy.yml.",
        )
        self.assertIn(
            "SECRET_KEY",
            entries,
            "the deploy-check step must carry an explicit SECRET_KEY env "
            "entry so it cannot silently key off .env.example (R016).",
        )

    def test_makemigrations_step_declares_secret_key_env(self):
        entries = _step_env_entries(
            DEPLOY_WORKFLOW.read_text(encoding="utf-8"),
            "Manage check (missing migrations)",
        )
        self.assertIsNotNone(
            entries,
            "the makemigrations-check step must exist in deploy.yml.",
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
        text = DEPLOY_WORKFLOW.read_text(encoding="utf-8")
        self.assertRegex(
            text,
            r"python manage\.py makemigrations --check",
            ".github/workflows/deploy.yml must run 'makemigrations --check' "
            "so a model change without a migration fails the pipeline.",
        )


class DeployVerificationGateTests(SimpleTestCase):
    """The deploy job must verify itself and lose its silent-success escape."""

    def test_deploy_job_runs_verify_deploy(self):
        text = DEPLOY_WORKFLOW.read_text(encoding="utf-8")
        self.assertIn(
            "python scripts/verify_deploy.py",
            text,
            ".github/workflows/deploy.yml must reference "
            "scripts/verify_deploy.py so the deployed LastUpdateStatus is "
            "checked after the SAM deploy.",
        )

    def test_deploy_job_runs_live_probe(self):
        text = DEPLOY_WORKFLOW.read_text(encoding="utf-8")
        self.assertIn(
            "python scripts/live_probe.py",
            text,
            ".github/workflows/deploy.yml must reference scripts/live_probe.py "
            "so a deploy that never serves a live 200 fails the pipeline.",
        )

    def test_deploy_job_no_longer_waits_for_wildcard(self):
        text = DEPLOY_WORKFLOW.read_text(encoding="utf-8")
        self.assertNotIn(
            "chemically-DjangoFunction-*",
            text,
            "the deploy job must not fall back to a wildcard "
            "chemically-DjangoFunction-* lookup; verification goes through "
            "scripts/verify_deploy.py.",
        )

    def test_deploy_job_has_no_still_updating_echo_escape(self):
        text = DEPLOY_WORKFLOW.read_text(encoding="utf-8")
        self.assertNotIn(
            '|| echo "Function still updating',
            text,
            "the deploy job must not swallow an incomplete stack update with "
            "'|| echo \"Function still updating...'; an unfinished update "
            "has to fail scripts/verify_deploy.py and the pipeline.",
        )


class MigratorAndCalibrationPinsTests(SimpleTestCase):
    """The migrator stack and the pip-audit calibration pins must stay put."""

    def test_template_declares_migrate_function(self):
        text = TEMPLATE.read_text(encoding="utf-8")
        self.assertIn(
            "MigrateFunction:",
            text,
            "template.yaml must declare the MigrateFunction resource so "
            "migrations ship with the stack.",
        )
        self.assertIn(
            "config.migrate.handler",
            text,
            "template.yaml must point MigrateFunction at the "
            "config.migrate.handler command (migrate --noinput + "
            "createcachetable).",
        )

    def test_django_pin_matches_pip_audit_calibration(self):
        text = BASE_REQUIREMENTS.read_text(encoding="utf-8")
        self.assertIn(
            "Django==5.2.18",
            text,
            "requirements/base.txt must pin Django==5.2.18 (the pip-audit "
            "calibration): drift re-opens advisories the allowlist does not "
            "cover and turns the blocking scan red.",
        )

    def test_python_dotenv_pin_matches_pip_audit_calibration(self):
        text = BASE_REQUIREMENTS.read_text(encoding="utf-8")
        self.assertIn(
            "python-dotenv==1.2.4",
            text,
            "requirements/base.txt must pin python-dotenv==1.2.4 (the "
            "pip-audit calibration): drift re-opens advisories the "
            "allowlist does not cover and turns the blocking scan red.",
        )


class RuffLintGateTests(SimpleTestCase):
    """#99/#100: ruff replaces flake8 as the single lint gate.

    The lint contract lives in a root pyproject.toml and is exercised by
    both local developers and the CI lint job; flake8 must not silently
    return through requirements, config, workflow, or documentation.
    """

    def test_development_requirements_pin_ruff_exactly_without_flake8(self):
        text = DEVELOPMENT_REQUIREMENTS.read_text(encoding="utf-8")
        self.assertEqual(_development_requirements_errors(text), [])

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

    def test_lint_job_runs_blocking_ruff_and_keeps_cfn_lint(self):
        text = DEPLOY_WORKFLOW.read_text(encoding="utf-8")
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
    exact-pinned ty release (and any required stubs) live in the developer
    requirements, and a dedicated CI typecheck job gates the build.
    """

    def test_development_requirements_pin_ty_and_stubs_exactly(self):
        text = DEVELOPMENT_REQUIREMENTS.read_text(encoding="utf-8")
        self.assertEqual(_development_requirements_errors(text), [])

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
        text = DEPLOY_WORKFLOW.read_text(encoding="utf-8")
        self.assertEqual(_typecheck_job_errors(text), [])


class TyTypecheckGateNegativeTests(SimpleTestCase):
    """Mutation negatives prove the ty guards are not vacuous."""

    def test_loose_ty_pin_is_rejected(self):
        text = DEVELOPMENT_REQUIREMENTS.read_text(encoding="utf-8")
        mutated = text.replace(TY_PIN, "ty>=1.5.0")
        self.assertNotEqual(mutated, text)
        self.assertTrue(_development_requirements_errors(mutated))

    def test_ty_version_drift_is_rejected(self):
        text = DEVELOPMENT_REQUIREMENTS.read_text(encoding="utf-8")
        mutated = text.replace(TY_PIN, "ty==1.5.1")
        self.assertNotEqual(mutated, text)
        self.assertTrue(_development_requirements_errors(mutated))

    def test_loose_django_stubs_pin_is_rejected(self):
        text = DEVELOPMENT_REQUIREMENTS.read_text(encoding="utf-8")
        mutated = text.replace(DJANGO_STUBS_PIN, "django-stubs>=6.1.3")
        self.assertNotEqual(mutated, text)
        self.assertTrue(_development_requirements_errors(mutated))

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
        text = DEPLOY_WORKFLOW.read_text(encoding="utf-8")
        mutations = (
            (
                "skip-ty-command",
                "run: ty check",
                "run: echo ty check",
            ),
            (
                "nonblocking-suffix",
                "run: ty check",
                "run: ty check || true",
            ),
            (
                "continue-on-error",
                "        run: ty check",
                "        continue-on-error: true\n"
                "        run: ty check",
            ),
            (
                "missing-dev-requirements",
                "pip install -r requirements/development.txt",
                "pip install -r requirements/base.txt",
            ),
            (
                "build-drops-typecheck",
                "needs: [lint, test, typecheck, security-scan]",
                "needs: [lint, test, security-scan]",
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
        text = DEVELOPMENT_REQUIREMENTS.read_text(encoding="utf-8")
        mutated = text.replace(RUFF_PIN, "ruff>=0.17.8")
        self.assertNotEqual(mutated, text)
        self.assertTrue(_development_requirements_errors(mutated))

    def test_ruff_version_drift_is_rejected(self):
        text = DEVELOPMENT_REQUIREMENTS.read_text(encoding="utf-8")
        mutated = text.replace(RUFF_PIN, "ruff==0.17.9")
        self.assertNotEqual(mutated, text)
        self.assertTrue(_development_requirements_errors(mutated))

    def test_reintroduced_flake8_pin_is_rejected(self):
        text = DEVELOPMENT_REQUIREMENTS.read_text(encoding="utf-8")
        mutated = text + "flake8==7.0.0\n"
        self.assertTrue(_development_requirements_errors(mutated))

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
        text = DEPLOY_WORKFLOW.read_text(encoding="utf-8")
        mutated = text.replace(
            "run: ruff check .",
            "run: flake8 .",
            1,
        )
        self.assertNotEqual(mutated, text)
        self.assertTrue(_lint_job_errors(mutated))

    def test_flake8_step_added_alongside_ruff_is_rejected(self):
        text = DEPLOY_WORKFLOW.read_text(encoding="utf-8")
        mutated = text.replace(
            "run: ruff check .",
            "run: ruff check .\n"
            "      - name: Lint (Flake8)\n"
            "        run: flake8 .",
            1,
        )
        self.assertNotEqual(mutated, text)
        self.assertTrue(_lint_job_errors(mutated))

    def test_nonblocking_ruff_step_is_rejected(self):
        text = DEPLOY_WORKFLOW.read_text(encoding="utf-8")
        for suffix in (" || true", " || exit 0"):
            with self.subTest(suffix=suffix):
                mutated = text.replace(
                    "run: ruff check .",
                    "run: ruff check ." + suffix,
                    1,
                )
                self.assertNotEqual(mutated, text)
                self.assertTrue(_lint_job_errors(mutated))

    def test_continue_on_error_ruff_step_is_rejected(self):
        text = DEPLOY_WORKFLOW.read_text(encoding="utf-8")
        mutated = text.replace(
            "        run: ruff check .",
            "        continue-on-error: true\n"
            "        run: ruff check .",
            1,
        )
        self.assertNotEqual(mutated, text)
        self.assertTrue(_lint_job_errors(mutated))

    def test_cfn_lint_removal_is_rejected(self):
        text = DEPLOY_WORKFLOW.read_text(encoding="utf-8")
        mutated = text.replace(
            "run: cfn-lint template.yaml edge-template.yaml",
            "run: echo skipped",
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

    The framework is exact-pinned in developer requirements, the root hook
    configuration is valid YAML with local system hooks resolving tool
    versions from the developer environment, and CI keeps running the direct
    pinned commands without executing or validating hooks.
    """

    def test_development_requirements_pin_precommit_exactly(self):
        text = DEVELOPMENT_REQUIREMENTS.read_text(encoding="utf-8")
        self.assertEqual(_development_requirements_errors(text), [])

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
        text = DEPLOY_WORKFLOW.read_text(encoding="utf-8")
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
        text = DEVELOPMENT_REQUIREMENTS.read_text(encoding="utf-8")
        for mutated_pin in ("pre-commit>=4.7.0", "pre-commit==4.7.1"):
            with self.subTest(pin=mutated_pin):
                mutated = text.replace(PRECOMMIT_PIN, mutated_pin)
                self.assertNotEqual(mutated, text)
                self.assertTrue(_development_requirements_errors(mutated))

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
        text = DEPLOY_WORKFLOW.read_text(encoding="utf-8")
        mutated = text.replace(
            "run: ruff check .",
            "run: pre-commit run --all-files\n"
            "      - name: Lint (ruff)\n"
            "        run: ruff check .",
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
