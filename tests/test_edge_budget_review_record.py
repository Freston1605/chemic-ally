"""Section-scoped guards for the edge budget-review outcome record.

The edge request ceiling, its observation window, and the two-stack deployment
were retired by the provider-neutral container migration (#126). The budget
review therefore has no observation record to consume: the outcome must say so
honestly (null with a reason, never zero traffic), keep the shipped in-app
throttle budgets unchanged, and document the retired two-stack operation as a
record rather than an active procedure.

These guards read ``OPS_PLAYBOOK.md`` and the record in ``docs/`` as plain
text. Every positive match and every mutation is scoped to the dedicated
runbook section, and mutation-negative tests prove the guards bite.
"""

import re

from django.test import SimpleTestCase

from tests.portable_guard_shared import OPS_PLAYBOOK, REPO_ROOT

RECORD = REPO_ROOT / "docs" / "edge-budget-review.md"

#: The runbook section that records the outcome and the retirement.
RUNBOOK_HEADING = "Edge budget-review outcome (retired)"

#: The sections the record must sit between.
LIVE_PROBE_HEADING = "Live Production Probe (Manual)"
TROUBLESHOOTING_HEADING = "Troubleshooting Checklist"


def _flat(text):
    """Collapse whitespace so phrases can straddle runbook line wraps."""
    return re.sub(r"\s+", " ", text).strip()


def _section_span(flat, heading):
    """Return the (start, end) offsets of a ``###`` section in flat text."""
    match = re.search(r"### " + re.escape(heading), flat)
    if match is None:
        return None
    rest = flat[match.end():]
    following = re.search(r" ### ", rest)
    end = match.end() + (following.start() if following else len(rest))
    return match.start(), end


def _section(flat, heading):
    """Return the flat text of a ``###`` section ("" when absent)."""
    span = _section_span(flat, heading)
    if span is None:
        return ""
    return flat[span[0]:span[1]]


def _replace_in_section(flat, heading, old, new):
    """Replace ``old`` only inside the named section; fail loudly if absent."""
    span = _section_span(flat, heading)
    if span is None:
        raise AssertionError(
            f"the runbook no longer contains the section {heading!r}"
        )
    start, end = span
    body = flat[start:end]
    if old not in body:
        raise AssertionError(
            f"the section {heading!r} no longer contains {old!r}"
        )
    return flat[:start] + body.replace(old, new) + flat[end:]


def _runbook_budget_review_errors(text):
    """Return violations of the retired edge budget-review runbook section."""
    flat = _flat(text)
    section = _section(flat, RUNBOOK_HEADING)
    if not section:
        return [f"OPS_PLAYBOOK.md must keep the section {RUNBOOK_HEADING!r}"]
    errors = []
    if len(section) < 400:
        errors.append(
            "the edge budget-review outcome section must be a real record, "
            "not a stub"
        )
    required = (
        "docs/edge-budget-review.md",
        "no observation record",
        "null",
        "not zero traffic",
        "structural",
        "keep",
        "60/min",
        "30/min",
        "THROTTLE_RATE_SIMULATE",
        "THROTTLE_RATE_SCORES",
        "retired",
        "two stacks",
        "chemically-edge",
        "us-east-1",
        "us-east-2",
        "EdgeWebACLArn",
        "DistributionArn",
        "WebACLArn",
        "WebACLId",
        "deploy order",
        "distribution identity",
        "Count mode",
        "Block",
        "single parameter",
        "CI run",
        "WAFv2",
        "CloudFormation",
        "origin header check",
        "header first, enforcement second",
        "CI run URL",
        "live probe",
        "3b82855",
    )
    for phrase in required:
        if phrase not in section:
            errors.append(
                "the edge budget-review outcome section must state "
                f"{phrase!r}"
            )
    return errors


def _runbook_section_placement_errors(text):
    """Return violations of the section's position in the runbook."""
    flat = _flat(text)
    live_probe = flat.find("### " + LIVE_PROBE_HEADING)
    outcome = flat.find("### " + RUNBOOK_HEADING)
    troubleshooting = flat.find("### " + TROUBLESHOOTING_HEADING)
    if live_probe < 0 or outcome < 0 or troubleshooting < 0:
        return [
            "OPS_PLAYBOOK.md must keep the live probe, edge budget-review "
            "outcome, and troubleshooting sections"
        ]
    if not live_probe < outcome < troubleshooting:
        return [
            "the edge budget-review outcome section must sit between the "
            "live production probe and the troubleshooting checklist"
        ]
    return []


def _record_errors(text):
    """Return violations of the budget-review outcome record document."""
    flat = _flat(text)
    errors = []
    required = (
        "# Edge budget-review record",
        "Verdict: `keep` (structural only)",
        "Observed traffic: `null`",
        "no observation record",
        "not zero traffic",
        "60/min",
        "30/min",
        "THROTTLE_RATE_SIMULATE",
        "THROTTLE_RATE_SCORES",
        "retired",
        "chemically-edge",
        "us-east-1",
        "us-east-2",
        "WebACLId",
        "Count",
        "Block",
        "header first, enforcement second",
        "CI run URL",
        "live probe",
        "3b82855",
    )
    for phrase in required:
        if phrase not in flat:
            errors.append(
                "the edge budget-review record must state "
                f"{phrase!r}"
            )
    return errors


class EdgeBudgetReviewRecordTests(SimpleTestCase):
    """The budget-review outcome and retired operation are recorded honestly."""

    def test_runbook_records_the_budget_review_outcome_in_its_section(self):
        text = OPS_PLAYBOOK.read_text(encoding="utf-8")
        self.assertEqual(_runbook_budget_review_errors(text), [])
        self.assertEqual(_runbook_section_placement_errors(text), [])

    def test_budget_review_record_documents_the_outcome_and_retirement(self):
        self.assertTrue(
            RECORD.is_file(),
            "docs/edge-budget-review.md must record the budget-review outcome",
        )
        text = RECORD.read_text(encoding="utf-8")
        self.assertEqual(_record_errors(text), [])
        self.assertTrue(text.endswith("\n"))

    def test_runbook_points_at_the_record_file(self):
        text = OPS_PLAYBOOK.read_text(encoding="utf-8")
        self.assertIn("docs/edge-budget-review.md", text)
        self.assertTrue(RECORD.is_file())


class EdgeBudgetReviewRecordNegativeTests(SimpleTestCase):
    """Mutation negatives prove the runbook and record guards bite."""

    def test_runbook_section_mutations_are_detected(self):
        text = _flat(OPS_PLAYBOOK.read_text(encoding="utf-8"))
        self.assertEqual(_runbook_budget_review_errors(text), [])
        mutations = (
            ("zero-traffic-claim", "not zero traffic", "zero traffic"),
            ("missing-record-link", "docs/edge-budget-review.md", "docs/x.md"),
            (
                "missing-in-app-budget",
                "60/min",
                "unbounded",
            ),
            ("missing-retirement", "retired", "active"),
            ("missing-two-stacks", "two stacks", "one stack"),
            ("missing-edge-stack", "chemically-edge", "chemically-ui"),
            ("missing-edge-region", "us-east-1", "eu-west-1"),
            ("missing-app-region", "us-east-2", "eu-west-2"),
            ("missing-attachment", "WebACLId", "Association"),
            ("missing-count-mode", "Count mode", "Block mode"),
            ("missing-rollback", "single parameter", "manual rebuild"),
            (
                "missing-origin-rollout",
                "header first, enforcement second",
                "all at once",
            ),
            ("missing-evidence", "CI run URL", "no evidence"),
            ("missing-commit", "3b82855", "unknown"),
        )
        for label, old, new in mutations:
            with self.subTest(mutation=label):
                mutated = _replace_in_section(
                    text, RUNBOOK_HEADING, old, new
                )
                self.assertNotEqual(mutated, text)
                self.assertTrue(_runbook_budget_review_errors(mutated))

    def test_runbook_section_removal_is_detected(self):
        text = OPS_PLAYBOOK.read_text(encoding="utf-8")
        mutated = text.replace(
            "### " + RUNBOOK_HEADING, "### Renamed outcome section"
        )
        self.assertNotEqual(mutated, text)
        self.assertTrue(_runbook_budget_review_errors(mutated))

    def test_runbook_section_moved_out_of_place_is_detected(self):
        text = _flat(OPS_PLAYBOOK.read_text(encoding="utf-8"))
        span = _section_span(text, RUNBOOK_HEADING)
        self.assertIsNotNone(span)
        start, end = span
        chunk = text[start:end]
        moved = (text[:start] + text[end:]).rstrip() + " " + chunk
        self.assertEqual(_runbook_section_placement_errors(text), [])
        self.assertTrue(_runbook_section_placement_errors(moved))

    def test_runbook_mutations_outside_the_section_are_ignored(self):
        text = _flat(OPS_PLAYBOOK.read_text(encoding="utf-8"))
        mutated = text.replace("not zero traffic", "zero traffic", 1)
        # The phrase only appears inside the scoped record section, so
        # replacing the first occurrence is a section mutation.
        self.assertNotEqual(mutated, text)
        self.assertTrue(_runbook_budget_review_errors(mutated))
        outside = text.replace(
            "scripts/live_probe.py", "scripts/smoke.py", 1
        )
        self.assertNotEqual(outside, text)
        self.assertEqual(_runbook_budget_review_errors(outside), [])

    def test_record_mutations_are_detected(self):
        text = _flat(RECORD.read_text(encoding="utf-8"))
        self.assertEqual(_record_errors(text), [])
        mutations = (
            ("zero-traffic-claim", "not zero traffic", "zero traffic"),
            (
                "missing-observation-gap",
                "no observation record",
                "observed traffic",
            ),
            ("missing-budget", "30/min", "unbounded"),
            ("missing-attachment", "WebACLId", "Association"),
            ("missing-retirement", "retired", "active"),
            ("missing-evidence", "CI run URL", "no evidence"),
        )
        for label, old, new in mutations:
            with self.subTest(mutation=label):
                mutated = text.replace(old, new)
                self.assertNotEqual(mutated, text)
                self.assertTrue(_record_errors(mutated))
