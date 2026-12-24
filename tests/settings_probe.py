"""Shared hermetic subprocess helpers for Django settings-boot tests.

Settings tests boot real settings modules in child processes so ambient shell
variables, pytest-env injection, or a stray ``.env`` cannot turn a probe into
a false pass. The environment scrubbing and subprocess invocation live here so
``test_settings_matrix``, ``test_production_settings``, and
``test_production_throttle_rates`` agree on one hermetic contract.
"""

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parent.parent
PRODUCTION_SETTINGS_PATH = REPO_ROOT / "config" / "settings" / "production.py"

# Deliberately long and obviously fake: production's security.W009 heuristic
# needs >=50 characters with >=5 unique characters, and probes must prove a
# *well-formed* environment boots, not a degenerate one.
DUMMY_PRODUCTION_SECRET_KEY = (
    "probe-only-insecure-key-0123456789-abcdefghij-ABCDEFGHIJ-xyz"
)
DUMMY_DATABASE_URL = (
    "postgres://ally:secret@db.example.com:6543/chemically"
    "?sslmode=require&connect_timeout=5"
)
DUMMY_PRODUCTION_ENV = {
    "SECRET_KEY": DUMMY_PRODUCTION_SECRET_KEY,
    "DATABASE_URL": DUMMY_DATABASE_URL,
}

# Environment variables a test may be probing; scrub them from the inherited
# parent environment so only the explicit extra_env values can reach the child.
SCRUBBED_ENV_KEYS = (
    "SECRET_KEY",
    "DATABASE_URL",
    "ALLOWED_HOSTS",
    "CSRF_TRUSTED_ORIGINS",
    "THROTTLE_RATE_SIMULATE",
    "THROTTLE_RATE_SCORES",
    "DJANGO_SETTINGS_MODULE",
    "DEBUG",
)

# Boots Django under the chosen settings module and prints "OK" iff
# settings.SECRET_KEY is truthy.
BOOT_SNIPPET = (
    "import django; django.setup(); "
    "from django.conf import settings; "
    'print(settings.SECRET_KEY and "OK")'
)


def child_env(settings_module, extra_env=None):
    """Build the explicit, hermetic environment for one settings probe."""
    env = {
        key: value
        for key, value in os.environ.items()
        if key not in SCRUBBED_ENV_KEYS
    }
    env["DJANGO_SETTINGS_MODULE"] = settings_module
    env["PATH"] = os.environ.get("PATH", "")
    env["PYTHONPATH"] = str(REPO_ROOT)
    # DOTENV_PATH="" disables base.py's .env loading entirely, so a stray
    # .env in this checkout or an ancestor directory cannot supply values and
    # turn a behavioral probe into a false pass.
    env["DOTENV_PATH"] = ""
    for noisy in ("PYTEST_CURRENT_TEST", "PYTEST_VERSION"):
        env.pop(noisy, None)
    if extra_env:
        env.update(extra_env)
    return env


def run_settings_probe(snippet, settings_module, extra_env=None):
    """Run *snippet* in a child process booting *settings_module*."""
    return subprocess.run(
        [sys.executable, "-c", snippet],
        cwd=REPO_ROOT,
        env=child_env(settings_module, extra_env),
        capture_output=True,
        text=True,
    )


def boot_probe(settings_module, extra_env=None):
    """Boot Django in a subprocess under *settings_module*."""
    return run_settings_probe(BOOT_SNIPPET, settings_module, extra_env)


def booted_settings(snippet, settings_module, extra_env=None):
    """Run a JSON-emitting settings probe and return its parsed output."""
    result = run_settings_probe(snippet, settings_module, extra_env)
    if result.returncode != 0:
        raise AssertionError(
            f"{settings_module} could not boot; output:\n"
            + (result.stdout or "")
            + (result.stderr or "")
        )
    return json.loads(result.stdout)


def load_module_from_path(module_path, module_name, env=None):
    """Load a module by file path under an optional environment overlay."""
    with patch.dict(os.environ, env or {}, clear=False):
        spec = importlib.util.spec_from_file_location(
            module_name, module_path
        )
        assert spec is not None
        assert spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        sys.modules[module_name] = module
        spec.loader.exec_module(module)
    return module


def load_production_settings_module(
    module_name="config.settings.production_under_test", env=None
):
    """Execute production.py in-process under the shared hermetic env."""
    return load_module_from_path(
        PRODUCTION_SETTINGS_PATH,
        module_name,
        env or DUMMY_PRODUCTION_ENV,
    )
