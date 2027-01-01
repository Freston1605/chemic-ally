"""Tests for the class-based Django test style guard (#158).

``scripts/check_test_style.py`` AST-scans ``tests/**/*.py`` and rejects
module-level ``def test_*`` functions and ``pytest.mark.parametrize``
decorators outside an explicit legacy-file allowlist. The guard is also run
from ``scripts/pr_readiness_gate.sh`` so new pytest-style tests fail before
review.
"""

import subprocess
import sys
import tempfile
from pathlib import Path

from django.test import SimpleTestCase

from tests.portable_guard_shared import REPO_ROOT
from tests.settings_probe import load_module_from_path

SCRIPT = REPO_ROOT / "scripts" / "check_test_style.py"
test_style = load_module_from_path(SCRIPT, "check_test_style")

GOOD_TEST_SOURCE = """\
from django.test import SimpleTestCase


class GoodTests(SimpleTestCase):
    def test_behaviour(self):
        self.assertTrue(True)
"""

MODULE_FUNCTION_SOURCE = """\
def test_top_level_case():
    assert True
"""

PARAMETRIZE_SOURCE = """\
import pytest
from django.test import SimpleTestCase


class ParametrizedTests(SimpleTestCase):
    @pytest.mark.parametrize("value", [1, 2])
    def test_value(self, value):
        self.assertTrue(value)
"""

LEGACY_SOURCE = """\
import pytest


def test_legacy_case():
    assert True


class LegacyTests:
    @pytest.mark.parametrize("value", [1, 2])
    def test_value(self, value):
        assert value
"""


class TestStyleCheckerTests(SimpleTestCase):
    """The guard accepts Django test classes and rejects pytest-style tests."""

    def _violations_for(
        self, source, relative="tests/example/test_case.py"
    ):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(source, encoding="utf-8")
            return test_style.find_violations(root)

    def test_repository_test_suite_passes_the_style_check(self):
        self.assertEqual(test_style.find_violations(REPO_ROOT), [])

    def test_class_based_django_test_methods_are_accepted(self):
        self.assertEqual(self._violations_for(GOOD_TEST_SOURCE), [])

    def test_module_level_test_function_is_rejected(self):
        violations = self._violations_for(MODULE_FUNCTION_SOURCE)
        self.assertEqual(len(violations), 1)
        self.assertIn("tests/example/test_case.py:1", violations[0])
        self.assertIn("test_top_level_case", violations[0])
        self.assertIn("module-level test function", violations[0])

    def test_parametrize_decorator_is_rejected(self):
        violations = self._violations_for(PARAMETRIZE_SOURCE)
        self.assertEqual(len(violations), 1)
        self.assertIn("tests/example/test_case.py:6", violations[0])
        self.assertIn("pytest.mark.parametrize", violations[0])

    def test_allowlisted_legacy_file_is_frozen(self):
        violations = self._violations_for(
            LEGACY_SOURCE,
            relative="tests/hplc_simulator/test_signing.py",
        )
        self.assertEqual(violations, [])

    def test_cli_exits_zero_for_a_clean_tree(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "tests" / "example" / "test_good.py"
            path.parent.mkdir(parents=True)
            path.write_text(GOOD_TEST_SOURCE, encoding="utf-8")
            result = subprocess.run(
                [sys.executable, str(SCRIPT), str(root)],
                capture_output=True,
                text=True,
                check=False,
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")

    def test_cli_exits_nonzero_and_reports_violations(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "tests" / "example" / "test_bad.py"
            path.parent.mkdir(parents=True)
            path.write_text(MODULE_FUNCTION_SOURCE, encoding="utf-8")
            result = subprocess.run(
                [sys.executable, str(SCRIPT), str(root)],
                capture_output=True,
                text=True,
                check=False,
            )
        self.assertEqual(result.returncode, 1)
        self.assertIn("tests/example/test_bad.py:1", result.stderr)
        self.assertIn("test_top_level_case", result.stderr)
