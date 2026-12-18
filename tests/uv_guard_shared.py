"""Shared constants and ordering guards for pinned-uv workflow tests.

Ticket #105 review: the CI-gate and edge-canary observation guards must
agree on the canonical pinned uv environment, so the constants and the
workflow step-matching logic live here instead of being duplicated.
"""

import os
import re
import subprocess
from pathlib import Path

UV_VERSION = "0.14.0"
SETUP_UV_ACTION = "astral-sh/setup-uv@v10"
DEPLOY_SYNC_COMMAND = "uv sync --locked --no-dev"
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
        if uses == "actions/checkout@v5" and indices["checkout"] is None:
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
            and run.strip() == DEPLOY_SYNC_COMMAND
            and indices["sync"] is None
        ):
            indices["sync"] = index
    return indices


def _is_requirements_export(filename):
    lowered = filename.lower()
    return "requirements" in lowered and lowered.endswith(".txt")


def _tracked_paths(repo_root):
    """Return git-tracked paths when repo_root is a git worktree."""
    if not (repo_root / ".git").exists():
        return None
    try:
        completed = subprocess.run(
            ["git", "-C", str(repo_root), "ls-files", "-z"],
            check=True,
            capture_output=True,
            text=True,
        )
    except (OSError, subprocess.CalledProcessError):
        return None
    return [Path(entry) for entry in completed.stdout.split("\0") if entry]


def generated_requirements_exports(repo_root):
    """Return generated requirements exports present in the repository.

    Only git-tracked files count when the repository is available, so a
    developer's untracked scratch files do not fail the guard. A tempdir
    without git (used by negative tests) falls back to a directory walk.
    """
    repo_root = Path(repo_root)
    tracked = _tracked_paths(repo_root)
    if tracked is not None:
        return sorted(
            path
            for path in tracked
            if _is_requirements_export(path.name)
        )
    ignored_dirs = {
        ".git",
        ".venv",
        "__pycache__",
        ".pytest_cache",
        ".ruff_cache",
        ".mypy_cache",
        ".tox",
    }
    exports = []
    for dirpath, dirnames, filenames in os.walk(repo_root):
        dirnames[:] = sorted(
            name for name in dirnames if name not in ignored_dirs
        )
        for filename in sorted(filenames):
            if _is_requirements_export(filename):
                exports.append(
                    Path(dirpath, filename).relative_to(repo_root)
                )
    return sorted(exports)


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
