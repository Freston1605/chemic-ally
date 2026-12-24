"""Direct tests for the pure Simulation parameter contract (ticket #114).

The contract module must not depend on Django or DRF: it owns numeric bounds,
defaults, finite checks, chemistry rules, level availability, cross-field
rules, standard column sizes, stored-metadata validation, engine config
builders, and browser contract export data.
"""

import math
from typing import Any, get_type_hints

from django.test import SimpleTestCase

from hplc_simulator import parameter_contract as contract
from hplc_simulator.simulation.engine import (
    ColumnConfig,
    MobilePhaseConfig,
    OperationConfig,
)
from tests.hplc_simulator import factories
from tests.hplc_simulator.contract_expectations import (
    LEGACY_OPERATION_MESSAGE_CASES,
    expected_browser_contract,
)
from tests.hplc_simulator.contract_helpers import (
    assert_contract_source_is_framework_free,
)


class TestContractConstants(SimpleTestCase):
    """Bounds, defaults, chemistries, and standard sizes."""

    def test_column_dimension_bounds(self):
        assert contract.COLUMN_BOUNDS['length_mm'] == (50, 250)
        assert contract.COLUMN_BOUNDS['id_mm'] == (2.1, 4.6)
        assert contract.COLUMN_BOUNDS['particle_size_um'] == (1.8, 5.0)

    def test_bounds_are_tuple_compatible_named_values(self):
        bounds = contract.COLUMN_BOUNDS['length_mm']
        assert bounds == (50, 250)
        assert bounds.minimum == 50
        assert bounds.maximum == 250

    def test_standard_column_sizes_unchanged(self):
        assert list(contract.STANDARD_COLUMN_SIZES['length_mm']) == [
            50, 100, 150, 250,
        ]
        assert list(contract.STANDARD_COLUMN_SIZES['id_mm']) == [
            2.1, 3.0, 4.6,
        ]
        assert list(contract.STANDARD_COLUMN_SIZES['particle_size_um']) == [
            1.8, 3.0, 5.0,
        ]

    def test_mobile_phase_and_operation_bounds(self):
        assert contract.MOBILE_PHASE_BOUNDS == {
            'start_b': (0, 100),
            'end_b': (0, 100),
            'ramp_time': (0.5, 60),
            'ph': (2.0, 8.0),
            'buffer_concentration_mm': (1, 100),
        }
        assert contract.OPERATION_BOUNDS == {
            'flow_rate_ml_min': (0.1, 5.0),
            'temperature_c': (20, 80),
            'injection_volume_ul': (1, 100),
            'dwell_time_min': (0.1, 10.0),
        }

    def test_defaults(self):
        assert contract.MOBILE_PHASE_DEFAULTS == {
            'start_b': 5,
            'end_b': 95,
            'ramp_time': 20,
            'ph': 3.0,
            'buffer_concentration_mm': 10,
            'is_gradient': True,
        }
        assert contract.COLUMN_DEFAULTS == {
            'chemistry': 'C18',
            'length_mm': 150,
            'id_mm': 4.6,
            'particle_size_um': 5.0,
        }
        assert contract.OPERATION_DEFAULTS == {
            'flow_rate_ml_min': 1.0,
            'temperature_c': 30,
            'injection_volume_ul': 10,
            'dwell_time_min': 1.0,
        }

    def test_supported_chemistries(self):
        assert set(contract.COLUMN_CHEMISTRIES) == {
            'C18', 'C8', 'C4', 'Phenyl',
        }
        assert set(contract.SILICA_COLUMN_CHEMISTRIES) == {
            'C18', 'C8', 'C4',
        }

    def test_contract_module_has_no_django_or_drf_imports(self):
        assert_contract_source_is_framework_free(self)

    def test_contract_module_owns_error_adapters_and_legacy_helper(self):
        assert callable(contract.errors_from_issues)
        assert callable(contract.collapsed_errors_from_issues)
        assert callable(contract.legacy_operation_message)

    def test_validation_issue_code_annotation_is_issue_code(self):
        hints = get_type_hints(contract.ValidationIssue)
        assert hints['code'] is contract.IssueCode


class TestContractMessageCatalog(SimpleTestCase):
    """Message catalog and rule records use typed, string-compatible keys."""

    def test_message_keys_are_typed_and_string_compatible(self):
        assert isinstance(contract.MessageKey.INVALID_NUMBER, str)
        assert contract.MessageKey.INVALID_NUMBER == 'invalid_number'
        assert all(
            isinstance(key, contract.MessageKey)
            for key in contract.MESSAGE_TEMPLATES
        )
        assert contract.format_message(
            contract.MessageKey.MIN_VALUE, min=50
        ) == 'Ensure this value is greater than or equal to 50.'

    def test_rule_records_use_typed_message_keys(self):
        assert contract.ORDERING_RULE.message_key is (
            contract.MessageKey.END_B_BEFORE_START_B
        )
        assert contract.CHEMISTRY_RULE.unsupported_message_key is (
            contract.MessageKey.UNSUPPORTED_CHEMISTRY
        )
        assert contract.CHEMISTRY_RULE.unavailable_message_key is (
            contract.MessageKey.UNAVAILABLE_CHEMISTRY
        )
        assert contract.SILICA_PH_RULE.message_key is (
            contract.MessageKey.SILICA_PH_EXCEEDED
        )
        assert set(contract.LEGACY_OPERATION_MESSAGE_KEYS.values()) == {
            contract.MessageKey.LEGACY_TEMPERATURE_RANGE,
            contract.MessageKey.LEGACY_INJECTION_VOLUME_RANGE,
        }

    def test_rule_message_key_annotations_are_message_key(self):
        for rule_class, field_name in (
            (contract.OrderingRule, 'message_key'),
            (contract.ChemistryRule, 'unsupported_message_key'),
            (contract.ChemistryRule, 'unavailable_message_key'),
            (contract.SilicaPhRule, 'message_key'),
        ):
            with self.subTest(
                rule_class=rule_class.__name__, field_name=field_name
            ):
                hints = get_type_hints(rule_class)
                assert hints[field_name] is contract.MessageKey

    def test_all_browser_message_templates_are_part_of_catalog(self):
        assert set(contract.BROWSER_MESSAGE_TEMPLATES) == {
            'invalid_number',
            'bound_range',
            'end_b_before_start_b',
            'unsupported_chemistry',
            'unavailable_chemistry',
            'silica_ph_exceeded',
            'silica_ph_warning',
        }


class TestContractAvailableColumnsSentinel(SimpleTestCase):
    """Omission uses one public named sentinel distinct from explicit None."""

    def test_public_sentinel_and_type_are_exported(self):
        sentinel = contract.AVAILABLE_COLUMNS_NOT_PROVIDED
        assert isinstance(sentinel, contract.AvailableColumnsNotProvided)
        assert repr(sentinel) == 'AVAILABLE_COLUMNS_NOT_PROVIDED'
        assert sentinel is not None
        assert 'AVAILABLE_COLUMNS_NOT_PROVIDED' in contract.__all__
        assert 'AvailableColumnsInput' in contract.__all__

    def test_omission_and_explicit_none_have_distinct_validation(self):
        assert contract.validate_column_chemistry('C18') == []
        issues = contract.validate_column_chemistry(
            'C18', available_columns=None
        )
        assert [issue.code for issue in issues] == [
            contract.IssueCode.UNAVAILABLE_CHEMISTRY,
        ]


class TestEngineDefaultsMatchContract(SimpleTestCase):
    """Engine configuration dataclass defaults derive from the contract."""

    def test_mobile_phase_config_defaults_match_contract(self):
        config = MobilePhaseConfig()
        for field, expected in contract.MOBILE_PHASE_DEFAULTS.items():
            with self.subTest(field=field):
                assert getattr(config, field) == expected

    def test_column_config_defaults_match_contract(self):
        config = ColumnConfig()
        for field, expected in contract.COLUMN_DEFAULTS.items():
            with self.subTest(field=field):
                assert getattr(config, field) == expected

    def test_operation_config_defaults_match_contract(self):
        config = OperationConfig()
        for field, expected in contract.OPERATION_DEFAULTS.items():
            with self.subTest(field=field):
                assert getattr(config, field) == expected


class TestContractNumericChecks(SimpleTestCase):
    """Finite-number checks and bounds on present fields."""

    def test_public_finite_number_check_rejects_booleans_and_non_finite(self):
        for value in (0, 1.5, -2):
            with self.subTest(value=value):
                assert contract.is_finite_number(value) is True
        for value in (True, False, '1', None, math.nan, math.inf, -math.inf):
            with self.subTest(value=value):
                assert contract.is_finite_number(value) is False

    def test_rejects_non_finite_and_non_numeric(self):
        for value in [float('nan'), float('inf'), float('-inf'), '150',
                      None, True]:
            with self.subTest(value=value):
                issues = contract.validate_column(
                    {'chemistry': 'C18', 'length_mm': value}
                )
                assert any(
                    issue.path == ('column', 'length_mm')
                    for issue in issues
                )

    def test_rejects_out_of_bounds_column_dimension(self):
        for length in [49.9, 250.1]:
            with self.subTest(length=length):
                issues = contract.validate_column(
                    {'chemistry': 'C18', 'length_mm': length}
                )
                assert [issue.path for issue in issues] == [
                    ('column', 'length_mm'),
                ]

    def test_issue_codes_are_string_compatible_domain_values(self):
        issues = contract.validate_column(
            {'chemistry': 'C18', 'length_mm': 20}
        )
        assert issues[0].code == 'min_value'
        assert issues[0].code == contract.IssueCode.MIN_VALUE
        assert isinstance(issues[0].code, contract.IssueCode)

    def test_accepts_arbitrary_in_bounds_column_dimensions(self):
        issues = contract.validate_column(
            factories.column_config_payload(
                length_mm=137.5,
                id_mm=2.7,
                particle_size_um=3.4,
            )
        )
        assert issues == []

    def test_rejects_non_finite_numeric_strings(self):
        for value in ['NaN', 'Infinity', '-Infinity']:
            with self.subTest(value=value):
                issues = contract.validate_column(
                    factories.column_config_payload(length_mm=value)
                )
                assert [issue.path for issue in issues] == [
                    ('column', 'length_mm'),
                ]
                assert issues[0].message == contract.INVALID_NUMBER_MESSAGE

    def test_column_bounds_inclusive(self):
        issues = contract.validate_column(
            factories.column_config_payload(
                chemistry='Phenyl',
                length_mm=50,
                id_mm=4.6,
                particle_size_um=1.8,
            )
        )
        assert issues == []
        issues = contract.validate_column(
            factories.column_config_payload(
                chemistry='Phenyl',
                length_mm=250,
                id_mm=2.1,
                particle_size_um=5.0,
            )
        )
        assert issues == []


class TestContractChemistry(SimpleTestCase):
    """Supported chemistry whitelist and Level availability."""

    def test_rejects_unsupported_reversed_phase_modes_with_legacy_message(self):
        for chemistry in ['HILIC', 'NP']:
            with self.subTest(chemistry=chemistry):
                issues = contract.validate_column_chemistry(chemistry)
                assert len(issues) == 1
                assert issues[0].path == ('column', 'chemistry')
                assert issues[0].code == 'unsupported_chemistry'
                assert issues[0].message == (
                    f'{chemistry} retention model is not implemented. '
                    'Only reversed-phase (C18, C8, C4, Phenyl) is supported.'
                )

    def test_accepts_supported_chemistries(self):
        for chemistry in ['C18', 'C8', 'C4', 'Phenyl']:
            with self.subTest(chemistry=chemistry):
                assert contract.validate_column_chemistry(chemistry) == []

    def test_rejects_unknown_chemistry(self):
        for chemistry in ['XYZ', '', None]:
            with self.subTest(chemistry=chemistry):
                issues = contract.validate_column_chemistry(chemistry)
                assert len(issues) == 1
                assert issues[0].code == 'unknown_chemistry'
                assert issues[0].path == ('column', 'chemistry')

    def test_level_availability_rule(self):
        issues = contract.validate_column_chemistry(
            'C8', available_columns=['C18', 'Phenyl']
        )
        assert len(issues) == 1
        assert issues[0].code == 'unavailable_chemistry'
        assert issues[0].path == ('column', 'chemistry')

    def test_level_availability_allows_listed_chemistry(self):
        assert contract.validate_column_chemistry(
            'C18', available_columns=['C18']
        ) == []

    def test_level_availability_helper_reports_only_availability(self):
        issues = contract.validate_column_availability(
            'C8', available_columns=['C18', 'Phenyl']
        )
        assert len(issues) == 1
        assert issues[0].path == ('column', 'chemistry')
        assert issues[0].code == 'unavailable_chemistry'
        assert issues[0].message == (
            'Column chemistry C8 is not available for this level'
        )
        assert contract.validate_column_availability(
            'C18', available_columns=['C18']
        ) == []
        assert contract.validate_column_availability(
            'HILIC', available_columns=['HILIC']
        ) == []

    def test_availability_helper_rejects_missing_or_malformed_columns(self):
        malformed_columns: list[Any] = [
            None, 'C18', {'C18': True}, 123, [],
        ]
        for available_columns in malformed_columns:
            with self.subTest(available_columns=available_columns):
                issues = contract.validate_column_availability(
                    'C18', available_columns=available_columns
                )
                assert len(issues) == 1
                assert issues[0].path == ('column', 'chemistry')
                assert issues[0].code == 'unavailable_chemistry'
                assert issues[0].message == (
                    'Column chemistry C18 is not available for this level'
                )

    def test_malformed_or_empty_available_columns_rejects_chemistry(self):
        malformed_columns: Any = ['C18', {'C18': True}, 123, []]
        for available_columns in malformed_columns:
            with self.subTest(available_columns=available_columns):
                issues = contract.validate_column_chemistry(
                    'C18', available_columns=available_columns
                )
                assert len(issues) == 1
                assert issues[0].path == ('column', 'chemistry')
                assert issues[0].code == 'unavailable_chemistry'

    def test_coerce_available_columns(self):
        assert contract.coerce_available_columns(
            ['C18', 'C8']
        ) == ('C18', 'C8')
        assert contract.coerce_available_columns(('C18',)) == ('C18',)
        assert contract.coerce_available_columns({'C18'}) == ('C18',)
        mapping_value: Any = {'C18': True}
        mixed_values: Any = [1, 'C18', None]
        assert contract.coerce_available_columns('C18') == ()
        assert contract.coerce_available_columns(mapping_value) == ()
        assert contract.coerce_available_columns(None) == ()
        assert contract.coerce_available_columns(mixed_values) == (
            'C18',
        )


class TestContractCrossFieldRules(SimpleTestCase):
    """Ordering and silica pH safety rule."""

    def test_rejects_end_b_below_start_b(self):
        issues = contract.validate_mobile_phase(
            {'start_b': 60, 'end_b': 50}
        )
        assert len(issues) == 1
        assert issues[0].code == 'end_b_before_start_b'
        assert issues[0].message == (
            'end_b must be greater than or equal to start_b'
        )

    def test_allows_equal_start_and_end_b(self):
        assert contract.validate_mobile_phase(
            {'start_b': 50, 'end_b': 50}
        ) == []

    def test_silica_pH_rule(self):
        for chemistry in ['C18', 'C8', 'C4']:
            with self.subTest(chemistry=chemistry):
                issues = contract.validate_silica_ph(
                    {'ph': 8.0}, {'chemistry': chemistry}
                )
                assert len(issues) == 1
                assert issues[0].path == ('mobile_phase', 'ph')
                assert issues[0].message == (
                    f'pH 8.0 exceeds safe range for {chemistry} '
                    'silica columns (max ~7.5)'
                )

    def test_phenyl_not_subject_to_silica_pH_rule(self):
        assert contract.validate_silica_ph(
            {'ph': 8.0}, {'chemistry': 'Phenyl'}
        ) == []

    def test_silica_pH_at_limit_allowed(self):
        assert contract.validate_silica_ph(
            {'ph': 7.5}, {'chemistry': 'C18'}
        ) == []

    def test_full_validation_reports_nested_paths(self):
        issues = contract.validate_stored_metadata(
            mobile_phase=factories.mobile_phase_payload(ph=8.0),
            column_config=factories.column_config_payload(),
            operation_config=factories.operation_config_payload(
                dwell_time_min=1.0,
            ),
            available_columns=['C18'],
        )
        assert [issue.path for issue in issues] == [
            ('mobile_phase', 'ph'),
        ]


class TestContractStoredMetadata(SimpleTestCase):
    """Stored run metadata validation accepts partial legacy payloads."""

    def test_partial_legacy_payload_is_valid(self):
        issues = contract.validate_stored_metadata(
            mobile_phase={'start_b': 5, 'end_b': 95},
            column_config={'chemistry': 'C18'},
            operation_config={'flow_rate_ml_min': 1.0},
        )
        assert issues == []

    def test_full_valid_metadata_is_valid(self):
        issues = contract.validate_stored_metadata(
            mobile_phase=factories.mobile_phase_payload(
                buffer_concentration_mm=25,
                is_gradient=True,
            ),
            column_config=factories.column_config_payload(
                length_mm=137.5,
                id_mm=2.7,
                particle_size_um=3.4,
            ),
            operation_config=factories.operation_config_payload(
                dwell_time_min=1.0,
            ),
            available_columns=['C18'],
        )
        assert issues == []

    def test_out_of_bounds_present_field_rejected(self):
        issues = contract.validate_stored_metadata(
            column_config={'chemistry': 'C18', 'length_mm': 20},
        )
        assert [issue.path for issue in issues] == [
            ('column_config', 'length_mm'),
        ]

    def test_unavailable_chemistry_rejected(self):
        issues = contract.validate_stored_metadata(
            column_config={'chemistry': 'C8'},
            available_columns=['C18'],
        )
        assert [issue.path for issue in issues] == [
            ('column_config', 'chemistry'),
        ]

    def test_explicit_absent_available_columns_rejects_chemistry(self):
        issues = contract.validate_stored_metadata(
            column_config={'chemistry': 'C18'},
            available_columns=None,
        )
        assert [issue.path for issue in issues] == [
            ('column_config', 'chemistry'),
        ]
        assert issues[0].code == 'unavailable_chemistry'

    def test_unsupported_chemistry_rejected(self):
        issues = contract.validate_stored_metadata(
            column_config={'chemistry': 'HILIC'},
        )
        assert [issue.path for issue in issues] == [
            ('column_config', 'chemistry'),
        ]

    def test_legacy_operation_messages_preserved(self):
        for operation_config, field, message in (
            LEGACY_OPERATION_MESSAGE_CASES
        ):
            with self.subTest(
                operation_config=operation_config, field=field
            ):
                issues = contract.validate_stored_metadata(
                    operation_config=operation_config
                )
                assert len(issues) == 1
                assert issues[0].path == ('operation_config', field)
                assert issues[0].message == message

    def test_legacy_bound_messages_derive_from_contract_bounds(self):
        assert contract.legacy_operation_message(
            'temperature_c', contract.IssueCode.MIN_VALUE, 10
        ) == 'Temperature must be 20-80 C'
        assert contract.legacy_operation_message(
            'temperature_c', contract.IssueCode.MAX_VALUE, 90
        ) == 'Temperature must be 20-80 C'
        assert contract.legacy_operation_message(
            'injection_volume_ul', contract.IssueCode.MIN_VALUE, 0.5
        ) == 'Injection volume must be 1-100 uL'
        assert contract.legacy_operation_message(
            'injection_volume_ul', contract.IssueCode.MAX_VALUE, 101
        ) == 'Injection volume must be 1-100 uL'

    def test_new_operation_bound_checks_retained(self):
        cases = [
            ({'flow_rate_ml_min': 0.05}, 'flow_rate_ml_min',
             'Ensure this value is greater than or equal to 0.1.'),
            ({'flow_rate_ml_min': 10}, 'flow_rate_ml_min',
             'Ensure this value is less than or equal to 5.0.'),
            ({'dwell_time_min': 11}, 'dwell_time_min',
             'Ensure this value is less than or equal to 10.0.'),
        ]
        for operation_config, field, message in cases:
            with self.subTest(
                operation_config=operation_config, field=field
            ):
                issues = contract.validate_stored_metadata(
                    operation_config=operation_config
                )
                assert len(issues) == 1
                assert issues[0].path == ('operation_config', field)
                assert issues[0].message == message

    def test_cross_field_and_pH_rules_apply(self):
        issues = contract.validate_stored_metadata(
            mobile_phase={'start_b': 60, 'end_b': 50, 'ph': 8.0},
            column_config={'chemistry': 'C18'},
        )
        assert {issue.path for issue in issues} == {
            ('mobile_phase', 'end_b'),
            ('mobile_phase', 'ph'),
        }

    def test_non_finite_stored_value_rejected(self):
        issues = contract.validate_stored_metadata(
            operation_config={'flow_rate_ml_min': math.nan},
        )
        assert [issue.path for issue in issues] == [
            ('operation_config', 'flow_rate_ml_min'),
        ]

    def test_non_finite_stored_values_reject_invalid_number(self):
        for value in ['NaN', 'Infinity', '-Infinity', math.nan, math.inf]:
            with self.subTest(value=value):
                issues = contract.validate_stored_metadata(
                    operation_config={'flow_rate_ml_min': value},
                )
                assert [issue.path for issue in issues] == [
                    ('operation_config', 'flow_rate_ml_min'),
                ]
                assert issues[0].message == contract.INVALID_NUMBER_MESSAGE


class TestContractEngineBuilders(SimpleTestCase):
    """Builders construct the engine dataclasses from validated values."""

    def test_builds_mobile_phase_config(self):
        config = contract.build_mobile_phase_config(
            factories.mobile_phase_payload(
                start_b=10,
                end_b=80,
                ramp_time=15,
                ph=3.2,
                buffer_concentration_mm=20,
                is_gradient=False,
            )
        )
        assert config.start_b == 10
        assert config.end_b == 80
        assert config.ramp_time == 15
        assert config.ph == 3.2
        assert config.buffer_concentration_mm == 20
        assert config.is_gradient is False

    def test_mobile_phase_builder_uses_contract_defaults(self):
        config = contract.build_mobile_phase_config({})
        assert config.start_b == 5
        assert config.end_b == 95
        assert config.ramp_time == 20
        assert config.ph == 3.0
        assert config.buffer_concentration_mm == 10
        assert config.is_gradient is True

    def test_builds_column_config(self):
        config = contract.build_column_config(
            factories.column_config_payload(
                chemistry='C8',
                length_mm=137.5,
                id_mm=2.7,
                particle_size_um=3.4,
            )
        )
        assert config.chemistry == 'C8'
        assert config.length_mm == 137.5
        assert config.id_mm == 2.7
        assert config.particle_size_um == 3.4

    def test_column_builder_uses_contract_defaults(self):
        config = contract.build_column_config({})
        assert config.chemistry == 'C18'
        assert config.length_mm == 150
        assert config.id_mm == 4.6
        assert config.particle_size_um == 5.0

    def test_builds_operation_config(self):
        config = contract.build_operation_config(
            factories.operation_config_payload(
                flow_rate_ml_min=2.0,
                temperature_c=40,
                injection_volume_ul=20,
                dwell_time_min=2.5,
            )
        )
        assert config.flow_rate_ml_min == 2.0
        assert config.temperature_c == 40
        assert config.injection_volume_ul == 20
        assert config.dwell_time_min == 2.5

    def test_operation_builder_uses_contract_defaults(self):
        config = contract.build_operation_config({})
        assert config.flow_rate_ml_min == 1.0
        assert config.temperature_c == 30
        assert config.injection_volume_ul == 10
        assert config.dwell_time_min == 1.0

    def test_mobile_phase_builder_rejects_invalid_values(self):
        cases = [
            {'start_b': math.nan},
            {'end_b': 'Infinity'},
            {'ph': 99},
            {'start_b': 60, 'end_b': 50},
        ]
        for data in cases:
            with self.subTest(data=data):
                with self.assertRaises(ValueError):
                    contract.build_mobile_phase_config(data)

    def test_column_builder_rejects_invalid_values(self):
        cases = [
            {'length_mm': math.nan},
            {'id_mm': 'Infinity'},
            {'particle_size_um': 99},
            {'chemistry': 'HILIC'},
        ]
        for data in cases:
            with self.subTest(data=data):
                with self.assertRaises(ValueError):
                    contract.build_column_config(data)

    def test_operation_builder_rejects_invalid_values(self):
        cases = [
            {'flow_rate_ml_min': math.nan},
            {'temperature_c': 'Infinity'},
            {'injection_volume_ul': 0},
            {'dwell_time_min': 11},
        ]
        for data in cases:
            with self.subTest(data=data):
                with self.assertRaises(ValueError):
                    contract.build_operation_config(data)


class TestContractBrowserExport(SimpleTestCase):
    """Browser contract carries bounds, defaults, standard sizes, rules."""

    def test_browser_contract_data(self):
        data = contract.get_browser_contract()
        assert data == expected_browser_contract()
        assert 'chemistries' not in data['rules']
        assert 'supported_chemistries' not in data['rules']

    def test_browser_contract_excludes_pressure_warning_rule(self):
        rules = contract.get_browser_contract()['rules']
        assert 'pressure_warning' not in rules
        assert 'pressure_warning' not in rules['messages']
        assert not hasattr(contract, 'PressureWarningRule')
        assert not hasattr(contract, 'PRESSURE_WARNING_RULE')

    def test_browser_rules_do_not_export_operator_dispatch(self):
        rules = contract.get_browser_contract()['rules']
        assert 'operator' not in rules['ordering']
        assert 'operator' not in rules['chemistry']
        assert 'chemistry_operator' not in rules['silica_ph']
        assert 'ph_operator' not in rules['silica_ph']

    def test_browser_field_names_cover_every_default_parameter(self):
        data = contract.get_browser_contract()
        assert set(data['field_names']) == set(data['defaults'])
        for group, defaults in data['defaults'].items():
            with self.subTest(group=group):
                assert set(data['field_names'][group]) == set(defaults)
                assert all(
                    isinstance(name, str) and name
                    for name in data['field_names'][group].values()
                )

    def test_browser_contract_is_json_serializable_and_isolated(self):
        import json

        first = contract.get_browser_contract()
        second = contract.get_browser_contract()
        assert json.loads(json.dumps(first)) == first
        first['chemistries'].append('NP')
        first['standard_column_sizes']['length_mm'].append(999)
        first['rules']['silica_ph']['chemistries'].append('Phenyl')
        first['field_names']['column']['length_mm'] = 'mutated'
        assert second['chemistries'] == ['C18', 'C8', 'C4', 'Phenyl']
        assert second['standard_column_sizes']['length_mm'] == [
            50, 100, 150, 250,
        ]
        assert (
            second['rules']['silica_ph']['chemistries']
            == ['C18', 'C8', 'C4']
        )
        assert second['field_names']['column']['length_mm'] == 'column_length_mm'



