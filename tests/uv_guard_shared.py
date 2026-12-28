"""Shared constants and ordering guards for pinned-uv workflow tests.

Ticket #105 review: the CI-gate and workflow guards must agree on the
canonical pinned uv environment, so the constants and the workflow
step-matching logic live here instead of being duplicated. Ticket #119
retargeted the helper at the checks-only CI workflow, whose jobs all use
the locked dev sync.
"""

import re
from pathlib import Path

UV_VERSION = "0.14.0"


def canonical_workflow_uv_version(workflow_text):
    """Return the exact UV_VERSION pinned in ci.yml, or None."""
    match = re.search(
        r'(?m)^  UV_VERSION:[ \t]*["\']([^"\']+)["\'][ \t]*$',
        workflow_text,
    )
    return match.group(1) if match else None


CHECKOUT_ACTION = "actions/checkout@v7"
SETUP_UV_ACTION = "astral-sh/setup-uv@v10.4.2"
LOCKED_SYNC_COMMAND = "uv sync --locked"
PIP_INSTALL_RE = re.compile(
    r"(?i)\bpip3?[ \t]+install\b|\bpython3?[ \t]+-m[ \t]+pip\b"
)


def pinned_uv_step_indices(steps):
    """Return first matching step indices for the pinned uv setup contract.

    The mapping keys are ``checkout``, ``setup-python``, ``setup-uv`` and
    ``sync``. A value is None when no step matches that part of the
    contract.
    """
    indices = {
        "checkout": None,
        "setup-python": None,
        "setup-uv": None,
        "sync": None,
    }
    for index, step in enumerate(steps):
        if not isinstance(step, dict):
            continue
        uses = step.get("uses")
        with_block = step.get("with")
        run = step.get("run")
        if uses == CHECKOUT_ACTION and indices["checkout"] is None:
            indices["checkout"] = index
        if (
            uses == "actions/setup-python@v6"
            and isinstance(with_block, dict)
            and with_block.get("python-version")
            == "${{ env.PYTHON_VERSION }}"
            and indices["setup-python"] is None
        ):
            indices["setup-python"] = index
        if (
            uses == SETUP_UV_ACTION
            and isinstance(with_block, dict)
            and with_block.get("version") == "${{ env.UV_VERSION }}"
            and with_block.get("enable-cache") is True
            and with_block.get("cache-dependency-glob") == "uv.lock"
            and indices["setup-uv"] is None
        ):
            indices["setup-uv"] = index
        if (
            isinstance(run, str)
            and run.strip() == LOCKED_SYNC_COMMAND
            and indices["sync"] is None
        ):
            indices["sync"] = index
    return indices


def generated_requirements_exports(repo_root):
    """Return generated requirements exports at the repository root.

    Export artifacts are only ever generated at the repository root by
    ad-hoc tooling (CI writes to the runner temp directory); nested source
    files such as documentation notes are not dependency artifacts.
    """
    repo_root = Path(repo_root)
    return sorted(
        path.relative_to(repo_root)
        for path in repo_root.glob("*requirements*.txt")
        if path.is_file()
    )


def requirements_cleanup_errors(repo_root):
    """Return violations of the #111 legacy requirements cleanup."""
    repo_root = Path(repo_root)
    errors = []
    if (repo_root / "requirements").exists():
        errors.append("legacy requirements/ directory must be deleted")
    if (repo_root / "requirements.txt").exists():
        errors.append("legacy root requirements.txt must be deleted")
    for relative in generated_requirements_exports(repo_root):
        errors.append(
            "generated requirements export must not be committed: "
            f"{relative.as_posix()}"
        )
    return errors
