"""Tests for the commit-msg guard that blocks Claude attribution trailers."""

import subprocess
import sys
import tempfile
from pathlib import Path

from django.test import SimpleTestCase

from tests.portable_guard_shared import REPO_ROOT

SCRIPT = REPO_ROOT / "scripts" / "check_commit_message.py"


class CommitMessageGuardTests(SimpleTestCase):
    """The commit-msg hook rejects AI authorship attribution lines."""

    def _run(self, message: str) -> subprocess.CompletedProcess[str]:
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", suffix=".txt", delete=False
        ) as handle:
            handle.write(message)
            path = Path(handle.name)
        try:
            return subprocess.run(
                [sys.executable, str(SCRIPT), str(path)],
                capture_output=True,
                text=True,
                check=False,
            )
        finally:
            path.unlink(missing_ok=True)

    def test_rejects_claude_coauthor_trailer(self):
        result = self._run(
            "Refactor score submission into recording module (#128)\n\n"
            "Keep HTTP mapping in the view.\n\n"
            "Co-authored-by: Claude Opus 4.6 <noreply@anthropic.com>\n"
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Co-authored-by: Claude", result.stderr)

    def test_rejects_generated_with_claude_code_signature(self):
        result = self._run(
            "Fix tests\n\n"
            "🤖 Generated with [Claude Code](https://claude.com/claude-code)\n"
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Claude", result.stderr)

    def test_rejects_anthropic_noreply_address(self):
        result = self._run(
            "Fix tests\n\n"
            "Co-Authored-By: Helper <noreply@anthropic.com>\n"
        )
        self.assertNotEqual(result.returncode, 0)

    def test_allows_normal_commit_messages(self):
        result = self._run(
            "Document removal of Claude artifacts from the repo\n\n"
            "Explains the cleanup without attributing authorship.\n"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
