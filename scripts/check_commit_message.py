#!/usr/bin/env python3
"""Reject commit messages that attribute authorship to Claude/Anthropic.

Wired as a local ``commit-msg`` pre-commit hook. Agents sometimes add a
``Co-authored-by: Claude ... <noreply@anthropic.com>`` trailer or a
"Generated with Claude Code" line even when the project does not use Claude
Code. Those lines misrepresent who authored the change, so the hook rejects
them before the commit is created.

Usage: ``python3 scripts/check_commit_message.py <commit-message-file>``
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ATTRIBUTION_PATTERNS = (
    # Co-author / sign-off / authorship trailers naming Claude or Anthropic.
    re.compile(
        r"(?i)^\s*(?:co-authored-by|authored-by|signed-off-by|reviewed-by):"
        r".*\b(?:claude|anthropic)\b"
    ),
    # Anthropic's noreply address in any trailer or attribution line.
    re.compile(r"(?i)\bnoreply@anthropic\.com\b"),
    # "Generated with [Claude Code](...)" or similar generated-by signatures.
    re.compile(
        r"(?i)\b(?:generated|made|written|built|created)\s+(?:with|by)\s+"
        r"\[?claude\b"
    ),
    # Explicit Claude Code attribution line.
    re.compile(
        r"(?i)^\s*(?:🤖\s*)?(?:generated|made|written|built)\s+(?:with|by)\s+"
        r"claude\s+code\b"
    ),
)


def find_attribution_lines(message: str) -> list[str]:
    """Return the lines of ``message`` that attribute work to Claude."""
    return [
        line
        for line in message.splitlines()
        if any(pattern.search(line) for pattern in ATTRIBUTION_PATTERNS)
    ]


def check_message_file(path: Path) -> int:
    """Validate a commit message file, returning a process exit code."""
    try:
        message = path.read_text(encoding="utf-8")
    except OSError as exc:
        print(f"commit-msg guard: cannot read {path}: {exc}", file=sys.stderr)
        return 2

    offending = find_attribution_lines(message)
    if not offending:
        return 0

    print(
        "commit-msg guard: commit messages must not attribute authorship to "
        "Claude/Anthropic.",
        file=sys.stderr,
    )
    for line in offending:
        print(f"  offending line: {line}", file=sys.stderr)
    print(
        "Remove the attribution line and commit again "
        "(do not use --no-verify).",
        file=sys.stderr,
    )
    return 1


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(
            "usage: check_commit_message.py <commit-message-file>",
            file=sys.stderr,
        )
        return 2
    return check_message_file(Path(argv[1]))


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
