"""Portable workflow, runtime-cleanup, and provider-neutral docs guards.

Ticket #119 replaced the deploy pipeline with a checks-only CI workflow,
tickets #122/#123 removed AWS/edge deployment artifacts and runtime coupling,
and ticket #125 rewrote active docs for the provider-neutral container
contract. These focused guards keep those changes from silently regressing,
with mutation-negative tests proving the guards bite.
"""

import re
import tempfile
import tomllib
from pathlib import Path

import yaml
from django.test import SimpleTestCase

from tests.portable_guard_shared import (
    AGENTS_DOC,
    CI_WORKFLOW,
    OPS_PLAYBOOK,
    README,
    REMOVED_AWS_EDGE_ARTIFACTS,
    REMOVED_CLOUD_DEPENDENCIES,
    REMOVED_EDGE_DIRECTORIES,
    REMOVED_JOBS,
    REMOVED_RUNTIME_MODULES,
    REMOVED_WORKFLOWS,
    SECURITY_WORKFLOW_FILES,
    REPO_ROOT,
    UV_LOCK,
    WORKFLOWS_DIR,
    MIGRATED_UV_JOBS,
)
from tests.mutation_helpers import assert_mutations_rejected

from tests.uv_guard_shared import (
    LOCKED_SYNC_COMMAND,
    pinned_uv_step_indices,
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


SECURITY_WORKFLOW_EVENTS = {
    "push",
    "pull_request",
    "schedule",
    "workflow_dispatch",
    "branch_protection_rule",
}
SECURITY_WORKFLOW_PERMISSIONS = {
    "contents": {"read"},
    "pull-requests": {"read", "write"},
    "security-events": {"read", "write"},
    "id-token": {"write"},
    "actions": {"read"},
    "packages": {"read"},
    "checks": {"read"},
}
PINNED_ACTION_RE = re.compile(r"^[^@\s]+@[0-9a-f]{40}$")


def _security_permissions_errors(permissions, where):
    errors = []
    if isinstance(permissions, str):
        if permissions != "read-all":
            errors.append(
                f"{where} permissions must be read-all or a mapping of "
                f"allowed scopes (found {permissions!r})"
            )
        return errors
    if not isinstance(permissions, dict):
        return [f"{where} permissions must be a mapping or read-all"]
    for scope, level in permissions.items():
        allowed = SECURITY_WORKFLOW_PERMISSIONS.get(scope)
        if allowed is None:
            errors.append(
                f"{where} permission {scope!r} is not on the security "
                "workflow allowlist"
            )
        elif level not in allowed:
            errors.append(
                f"{where} permission {scope}: {level} is not allowed "
                f"(allowed: {sorted(allowed)})"
            )
    return errors


def _security_workflow_errors(workflow_text, workflow_name):
    """Allowlisted security workflows stay read-only and never deploy."""
    try:
        document = yaml.safe_load(workflow_text)
    except yaml.YAMLError as exc:
        return [f"{workflow_name} is not valid YAML: {exc}"]
    if not isinstance(document, dict):
        return [f"{workflow_name} must parse to a mapping"]
    errors = []
    triggers = _workflow_triggers(document)
    if isinstance(triggers, str):
        events = {triggers}
    elif isinstance(triggers, list):
        events = {str(event) for event in triggers}
    elif isinstance(triggers, dict):
        events = set(triggers)
    else:
        events = set()
    if not events:
        errors.append(f"{workflow_name} must declare workflow triggers")
    unexpected_events = sorted(events - SECURITY_WORKFLOW_EVENTS)
    if unexpected_events:
        errors.append(
            f"{workflow_name} uses disallowed trigger(s): {unexpected_events}"
        )
    if "permissions" in document:
        errors.extend(
            _security_permissions_errors(
                document.get("permissions"), f"{workflow_name} workflow"
            )
        )
    jobs = document.get("jobs")
    if not isinstance(jobs, dict) or not jobs:
        errors.append(f"{workflow_name} must define jobs")
    else:
        for job_name, job in jobs.items():
            if not isinstance(job, dict):
                errors.append(
                    f"{workflow_name} job {job_name!r} must be a mapping"
                )
                continue
            if "permissions" not in document and "permissions" not in job:
                errors.append(
                    f"{workflow_name} job {job_name!r} must declare "
                    "permissions explicitly"
                )
            if "permissions" in job:
                errors.extend(
                    _security_permissions_errors(
                        job.get("permissions"),
                        f"{workflow_name} job {job_name!r}",
                    )
                )
            steps = job.get("steps")
            if steps is not None:
                if not isinstance(steps, list):
                    errors.append(
                        f"{workflow_name} job {job_name!r} steps must be a list"
                    )
                else:
                    for step in steps:
                        if not isinstance(step, dict):
                            continue
                        uses = step.get("uses")
                        if isinstance(uses, str) and not uses.startswith("./"):
                            if not PINNED_ACTION_RE.match(uses):
                                errors.append(
                                    f"{workflow_name} uses unpinned action "
                                    f"{uses!r}; pin to a full commit SHA"
                                )
            uses = job.get("uses")
            if isinstance(uses, str) and not uses.startswith("./"):
                if not PINNED_ACTION_RE.match(uses):
                    errors.append(
                        f"{workflow_name} reusable workflow {uses!r} is not "
                        "pinned to a full commit SHA"
                    )
    for pattern, label in WORKFLOW_FORBIDDEN_PATTERNS:
        if re.search(pattern, workflow_text):
            errors.append(
                f"{workflow_name} must not reference {label} "
                f"(matched {pattern!r})"
            )
    return errors


def _workflow_inventory_errors(workflows_dir):
    """Return violations of the checks-only CI + allowlisted security inventory."""
    workflows_dir = Path(workflows_dir)
    names = sorted(
        {
            path.name
            for pattern in ("*.yml", "*.yaml")
            for path in workflows_dir.glob(pattern)
            if path.is_file()
        }
    )
    errors = []
    if "ci.yml" not in names:
        errors.append(
            "the repository must keep the checks-only CI workflow, "
            f".github/workflows/ci.yml (found {names!r})"
        )
    allowed = {"ci.yml", *SECURITY_WORKFLOW_FILES}
    unexpected = sorted(set(names) - allowed)
    if unexpected:
        errors.append(
            "unexpected workflow file(s) "
            f"{unexpected}; only ci.yml and allowlisted read-only security "
            f"workflows {sorted(SECURITY_WORKFLOW_FILES)} are permitted"
        )
    for workflow_name in SECURITY_WORKFLOW_FILES:
        path = workflows_dir / workflow_name
        if not path.is_file():
            continue
        errors.extend(
            _security_workflow_errors(
                path.read_text(encoding="utf-8"), workflow_name
            )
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
    ("signed-cookie Run persistence caveat", r"(?i)Run (?:is )?not persisted"),
)

INACCURATE_PROBE_CLAIMS = (
    r"(?i)valid Run recording is accepted",
    r"(?i)Run recording is accepted",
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
    for pattern in INACCURATE_PROBE_CLAIMS:
        match = re.search(pattern, text)
        if match is not None:
            errors.append(
                "active documentation must not claim a valid Run recording is "
                f"accepted (matched {match.group(0)!r})"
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

    def test_inaccurate_run_recording_claims_are_rejected(self):
        for name, doc in ACTIVE_DOCS.items():
            text = doc.read_text(encoding="utf-8")
            for claim in (
                "valid Run recording is accepted",
                "Run recording is accepted",
            ):
                with self.subTest(doc=name, claim=claim):
                    mutated = text + f"\n# {claim}\n"
                    self.assertTrue(_active_doc_contract_errors(mutated))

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



class ChecksOnlyCIWorkflowTests(SimpleTestCase):
    """Ticket #119: PR/main CI runs checks only, never build/push/deploy."""

    def test_checks_only_workflow_and_security_allowlist_are_configured(self):
        self.assertEqual(_workflow_inventory_errors(WORKFLOWS_DIR), [])
        self.assertTrue(
            CI_WORKFLOW.is_file(),
            ".github/workflows/ci.yml must remain the checks-only CI workflow.",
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
        assert_mutations_rejected(
            self,
            CI_WORKFLOW.read_text(encoding="utf-8"),
            mutations,
            _ci_workflow_contract_errors,
            "checks-only workflow guard missed mutation",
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
        valid_security = (
            "name: Security\n"
            "on: [pull_request]\n"
            "permissions:\n"
            "  contents: read\n"
            "jobs:\n"
            "  scan:\n"
            "    runs-on: ubuntu-latest\n"
            "    steps:\n"
            "      - uses: actions/checkout@"
            f"{'a' * 40}\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            workflows_dir = Path(tmp)
            (workflows_dir / "ci.yml").write_text(
                "name: CI\n", encoding="utf-8"
            )
            self.assertEqual(
                _workflow_inventory_errors(workflows_dir), []
            )
            (workflows_dir / "security-gitleaks.yml").write_text(
                valid_security, encoding="utf-8"
            )
            self.assertEqual(
                _workflow_inventory_errors(workflows_dir), []
            )
            (workflows_dir / "diagnose-guard.yml").write_text(
                "name: Diagnose\n", encoding="utf-8"
            )
            self.assertTrue(_workflow_inventory_errors(workflows_dir))
            (workflows_dir / "diagnose-guard.yml").unlink()
            (workflows_dir / "deploy.yml").write_text(
                "name: Deploy\n", encoding="utf-8"
            )
            self.assertTrue(_workflow_inventory_errors(workflows_dir))
            (workflows_dir / "deploy.yml").unlink()
            (workflows_dir / "security-gitleaks.yml").write_text(
                valid_security.replace("contents: read", "contents: write"),
                encoding="utf-8",
            )
            self.assertTrue(_workflow_inventory_errors(workflows_dir))
            (workflows_dir / "security-gitleaks.yml").write_text(
                valid_security.replace(
                    "actions/checkout@" + "a" * 40,
                    "actions/checkout@v7",
                ),
                encoding="utf-8",
            )
            self.assertTrue(_workflow_inventory_errors(workflows_dir))
            (workflows_dir / "security-gitleaks.yml").write_text(
                valid_security.replace(
                    "on: [pull_request]", "on: [pull_request_target]"
                ),
                encoding="utf-8",
            )
            self.assertTrue(_workflow_inventory_errors(workflows_dir))
            (workflows_dir / "security-gitleaks.yml").write_text(
                valid_security.replace(
                    "      - uses: actions/checkout@" + "a" * 40,
                    "      - name: Deploy\n        run: sam deploy --stack-name x",
                ),
                encoding="utf-8",
            )
            self.assertTrue(_workflow_inventory_errors(workflows_dir))
            (workflows_dir / "security-gitleaks.yml").unlink()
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


