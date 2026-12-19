"""Direct tests for contract issue error-shape adapters.

The error-shape adapters translate canonical contract issues into DRF and
model presentation shapes. They live on the pure parameter contract module
alongside the rules and validation that produce those issues.
"""

from django.test import SimpleTestCase

from hplc_simulator import parameter_contract as contract
from hplc_simulator.parameter_contract import ValidationIssue
from tests.hplc_simulator.contract_expectations import (
    assert_contract_source_is_framework_free,
)


class TestContractErrorMapping(SimpleTestCase):
    """Canonical issue paths map to nested field-error dictionaries."""

    def test_errors_from_issues_nests_and_accumulates_messages(self):
        issues = [
            ValidationIssue(
                ('column', 'length_mm'),
                'too short',
                contract.IssueCode.MIN_VALUE,
            ),
            ValidationIssue(
                ('column', 'length_mm'),
                'too long',
                contract.IssueCode.MAX_VALUE,
            ),
            ValidationIssue(
                ('column', 'chemistry'),
                'bad chemistry',
                contract.IssueCode.UNKNOWN_CHEMISTRY,
            ),
            ValidationIssue(
                ('mobile_phase', 'ph'),
                'unsafe pH',
                contract.IssueCode.SILICA_PH_EXCEEDED,
            ),
        ]
        assert contract.errors_from_issues(issues) == {
            'column': {
                'length_mm': ['too short', 'too long'],
                'chemistry': ['bad chemistry'],
            },
            'mobile_phase': {'ph': ['unsafe pH']},
        }

    def test_errors_from_issues_empty_and_top_level_paths(self):
        assert contract.errors_from_issues([]) == {}
        issue = ValidationIssue(
            ('field',), 'bad', contract.IssueCode.INVALID_METADATA
        )
        assert contract.errors_from_issues([issue]) == {
            'field': ['bad'],
        }

    def test_errors_from_issues_single_leaf_message_keeps_scalar_shape(self):
        issues = [
            ValidationIssue(
                ('mobile_phase', 'ph'),
                'pH 8.0 exceeds safe range for C18 silica columns (max ~7.5)',
                contract.IssueCode.SILICA_PH_EXCEEDED,
            ),
        ]
        assert contract.errors_from_issues(
            issues, single_leaf_message=True
        ) == {
            'mobile_phase': {
                'ph': (
                    'pH 8.0 exceeds safe range for C18 silica columns '
                    '(max ~7.5)'
                ),
            },
        }

    def test_collapsed_errors_from_issues_joins_by_top_level_field(self):
        issues = [
            ValidationIssue(
                ('column', 'length_mm'),
                'too short',
                contract.IssueCode.MIN_VALUE,
            ),
            ValidationIssue(
                ('column', 'id_mm'),
                'too narrow',
                contract.IssueCode.MIN_VALUE,
            ),
            ValidationIssue(
                ('column', 'length_mm'),
                'too long',
                contract.IssueCode.MAX_VALUE,
            ),
            ValidationIssue(
                ('mobile_phase', 'ph'),
                'unsafe pH',
                contract.IssueCode.SILICA_PH_EXCEEDED,
            ),
        ]
        assert contract.collapsed_errors_from_issues(issues) == {
            'column': 'too short too narrow too long',
            'mobile_phase': 'unsafe pH',
        }

    def test_collapsed_errors_from_issues_empty_and_top_level(self):
        assert contract.collapsed_errors_from_issues([]) == {}
        issue = ValidationIssue(
            ('field',), 'bad', contract.IssueCode.INVALID_METADATA
        )
        assert contract.collapsed_errors_from_issues([issue]) == {
            'field': 'bad',
        }

    def test_module_has_no_django_or_drf_imports(self):
        assert_contract_source_is_framework_free(self)
