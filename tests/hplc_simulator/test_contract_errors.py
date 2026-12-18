"""Direct tests for contract issue error-shape adapters.

The error-shape adapters translate canonical contract issues into DRF and
model presentation shapes. They stay in a separate pure module so the
parameter contract core owns only rules, validation, configuration building,
and browser contract data.
"""

from pathlib import Path

from django.test import SimpleTestCase

from hplc_simulator import contract_errors
from hplc_simulator.parameter_contract import ValidationIssue


class TestContractErrorMapping(SimpleTestCase):
    """Canonical issue paths map to nested field-error dictionaries."""

    def test_errors_from_issues_nests_and_accumulates_messages(self):
        issues = [
            ValidationIssue(
                ('column', 'length_mm'), 'too short', 'min_value'
            ),
            ValidationIssue(
                ('column', 'length_mm'), 'too long', 'max_value'
            ),
            ValidationIssue(
                ('column', 'chemistry'), 'bad chemistry', 'unknown_chemistry'
            ),
            ValidationIssue(
                ('mobile_phase', 'ph'), 'unsafe pH', 'silica_ph_exceeded'
            ),
        ]
        assert contract_errors.errors_from_issues(issues) == {
            'column': {
                'length_mm': ['too short', 'too long'],
                'chemistry': ['bad chemistry'],
            },
            'mobile_phase': {'ph': ['unsafe pH']},
        }

    def test_errors_from_issues_empty_and_top_level_paths(self):
        assert contract_errors.errors_from_issues([]) == {}
        issue = ValidationIssue(('field',), 'bad', 'unknown')
        assert contract_errors.errors_from_issues([issue]) == {
            'field': ['bad'],
        }

    def test_errors_from_issues_single_leaf_message_keeps_scalar_shape(self):
        issues = [
            ValidationIssue(
                ('mobile_phase', 'ph'),
                'pH 8.0 exceeds safe range for C18 silica columns (max ~7.5)',
                'silica_ph_exceeded',
            ),
        ]
        assert contract_errors.errors_from_issues(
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
                ('column', 'length_mm'), 'too short', 'min_value'
            ),
            ValidationIssue(
                ('column', 'id_mm'), 'too narrow', 'min_value'
            ),
            ValidationIssue(
                ('column', 'length_mm'), 'too long', 'max_value'
            ),
            ValidationIssue(
                ('mobile_phase', 'ph'), 'unsafe pH', 'silica_ph_exceeded'
            ),
        ]
        assert contract_errors.collapsed_errors_from_issues(issues) == {
            'column': 'too short too narrow too long',
            'mobile_phase': 'unsafe pH',
        }

    def test_collapsed_errors_from_issues_empty_and_top_level(self):
        assert contract_errors.collapsed_errors_from_issues([]) == {}
        issue = ValidationIssue(('field',), 'bad', 'unknown')
        assert contract_errors.collapsed_errors_from_issues([issue]) == {
            'field': 'bad',
        }

    def test_module_has_no_django_or_drf_imports(self):
        source = Path(contract_errors.__file__).read_text(encoding='utf-8')
        assert 'django' not in source
        assert 'rest_framework' not in source
