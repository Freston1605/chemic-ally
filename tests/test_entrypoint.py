"""Container entrypoint behavior verified through stubbed commands on PATH."""

import os
import stat
import subprocess
import tempfile
from pathlib import Path

from django.test import SimpleTestCase

from tests.settings_probe import REPO_ROOT

ENTRYPOINT = REPO_ROOT / "entrypoint.sh"


def _write_executable(path, text):
    path.write_text(text, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


class EntrypointTests(SimpleTestCase):
    """Entrypoint migrates, creates the cache table, then execs gunicorn."""

    def _run_entrypoint(self, extra_env=None, fail_command=None, args=()):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bin_dir = tmp_path / "bin"
            bin_dir.mkdir()
            log_path = tmp_path / "commands.log"
            _write_executable(
                bin_dir / "python",
                "#!/bin/sh\n"
                'printf \'python %s\\n\' "$*" >> "$STUB_LOG"\n'
                'if [ "${STUB_FAIL_COMMAND:-}" = "${2:-}" ]; then\n'
                '  printf \'stub failure: %s\\n\' "$2" >&2\n'
                "  exit 1\n"
                "fi\n"
                "exit 0\n",
            )
            _write_executable(
                bin_dir / "gunicorn",
                "#!/bin/sh\n"
                'printf \'gunicorn %s\\n\' "$*" >> "$STUB_LOG"\n'
                "exit 0\n",
            )
            env = {
                "PATH": f"{bin_dir}:{os.environ.get('PATH', '')}",
                "STUB_LOG": str(log_path),
            }
            if fail_command is not None:
                env["STUB_FAIL_COMMAND"] = fail_command
            if extra_env:
                env.update(extra_env)
            result = subprocess.run(
                [str(ENTRYPOINT), *args],
                cwd=REPO_ROOT,
                env=env,
                capture_output=True,
                text=True,
            )
            log = (
                log_path.read_text(encoding="utf-8").splitlines()
                if log_path.exists()
                else []
            )
            return result, log

    def test_entrypoint_exists_and_is_executable(self):
        self.assertTrue(ENTRYPOINT.is_file())
        self.assertTrue(os.access(ENTRYPOINT, os.X_OK))

    def test_default_flow_migrates_creates_cache_then_execs_gunicorn(self):
        result, log = self._run_entrypoint()
        self.assertEqual(
            result.returncode,
            0,
            f"entrypoint failed: {result.stderr}",
        )
        self.assertEqual(
            log,
            [
                "python manage.py migrate --noinput",
                "python manage.py createcachetable",
                "gunicorn config.wsgi:application --bind 0.0.0.0:8000",
            ],
        )

    def test_explicit_command_runs_after_default_bootstrap(self):
        result, log = self._run_entrypoint(
            args=("python", "manage.py", "seed_hplc_data")
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            log,
            [
                "python manage.py migrate --noinput",
                "python manage.py createcachetable",
                "python manage.py seed_hplc_data",
            ],
        )

    def test_custom_port_is_honored(self):
        result, log = self._run_entrypoint(extra_env={"PORT": "8080"})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            log[-1],
            "gunicorn config.wsgi:application --bind 0.0.0.0:8080",
        )

    def test_migrate_failure_stops_before_gunicorn(self):
        result, log = self._run_entrypoint(fail_command="migrate")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(log, ["python manage.py migrate --noinput"])

    def test_createcachetable_failure_stops_before_gunicorn(self):
        result, log = self._run_entrypoint(fail_command="createcachetable")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(
            log,
            [
                "python manage.py migrate --noinput",
                "python manage.py createcachetable",
            ],
        )
