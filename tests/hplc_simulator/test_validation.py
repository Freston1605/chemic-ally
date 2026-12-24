from django.core.exceptions import ValidationError
from django.test import SimpleTestCase, TestCase

from hplc_simulator import parameter_contract as contract
from hplc_simulator.models import UserScore
from hplc_simulator.serializers import (
    ColumnConfigSerializer,
    MobilePhaseSerializer,
    OperationConfigSerializer,
    SimulationRequestSerializer,
    SimulationValidationContext,
    serializer_errors,
)
from tests.hplc_simulator import factories
from tests.hplc_simulator.contract_expectations import (
    LEGACY_OPERATION_MESSAGE_CASES,
)


class TestColumnConfigSerializer(SimpleTestCase):
    """Test column chemistry validation."""

    def test_rejects_hilic(self):
        data = factories.column_config_payload(chemistry='HILIC')
        serializer = ColumnConfigSerializer(data=data)
        assert not serializer.is_valid()
        assert 'non_field_errors' in serializer.errors

    def test_rejects_normal_phase(self):
        data = factories.column_config_payload(chemistry='NP')
        serializer = ColumnConfigSerializer(data=data)
        assert not serializer.is_valid()
        assert 'non_field_errors' in serializer.errors

    def test_accepts_c18(self):
        data = factories.column_config_payload()
        serializer = ColumnConfigSerializer(data=data)
        assert serializer.is_valid(), serializer.errors

    def test_accepts_phenyl(self):
        data = factories.column_config_payload(chemistry='Phenyl')
        serializer = ColumnConfigSerializer(data=data)
        assert serializer.is_valid(), serializer.errors

    def test_accepts_arbitrary_in_bounds_dimensions(self):
        data = factories.column_config_payload(
            length_mm=137.5, id_mm=2.7, particle_size_um=3.4,
        )
        serializer = ColumnConfigSerializer(data=data)
        assert serializer.is_valid(), serializer.errors

    def test_rejects_out_of_bounds_dimension_with_bound_message(self):
        data = factories.column_config_payload(length_mm=49)
        serializer = ColumnConfigSerializer(data=data)
        assert not serializer.is_valid()
        assert serializer.errors['length_mm'] == [
            'Ensure this value is greater than or equal to 50.',
        ]

    def test_rejects_unknown_chemistry(self):
        data = factories.column_config_payload(chemistry='Unobtainium')
        serializer = ColumnConfigSerializer(data=data)
        assert not serializer.is_valid()
        assert 'chemistry' in serializer.errors

    def test_rejects_non_finite_dimension_values(self):
        for field in ('length_mm', 'id_mm', 'particle_size_um'):
            for value in ('NaN', 'Infinity', '-Infinity'):
                with self.subTest(field=field, value=value):
                    data = factories.column_config_payload(**{field: value})
                    serializer = ColumnConfigSerializer(data=data)
                    assert not serializer.is_valid()
                    assert serializer.errors[field] == [
                        'A valid number is required.',
                    ]

    def test_context_available_columns_checks_chemistry_availability(self):
        data = factories.column_config_payload(chemistry='C8')
        serializer = ColumnConfigSerializer(
            data=data,
            context={'available_columns': ['C18']},
        )
        assert not serializer.is_valid()
        assert serializer.errors == {
            'chemistry': [
                'Column chemistry C8 is not available for this level',
            ],
        }

    def test_validation_context_omission_uses_contract_sentinel(self):
        omitted = SimulationValidationContext()
        assert omitted.available_columns is (
            contract.AVAILABLE_COLUMNS_NOT_PROVIDED
        )
        assert omitted.validation_kwargs() == {}

        explicit_none = SimulationValidationContext(available_columns=None)
        assert explicit_none.validation_kwargs() == {
            'available_columns': None,
        }


class TestNonFiniteRequestParameters(SimpleTestCase):
    """Non-finite numeric strings are rejected by contract rules."""

    def test_mobile_phase_rejects_non_finite_values(self):
        for value in ['NaN', 'Infinity', '-Infinity']:
            with self.subTest(value=value):
                data = factories.mobile_phase_payload(start_b=value)
                serializer = MobilePhaseSerializer(data=data)
                assert not serializer.is_valid()
                assert serializer.errors['start_b'] == [
                    'A valid number is required.',
                ]

    def test_operation_rejects_non_finite_values(self):
        for value in ['NaN', 'Infinity', '-Infinity']:
            with self.subTest(value=value):
                data = factories.operation_config_payload(
                    flow_rate_ml_min=value,
                )
                serializer = OperationConfigSerializer(data=data)
                assert not serializer.is_valid()
                assert serializer.errors['flow_rate_ml_min'] == [
                    'A valid number is required.',
                ]


class TestSerializerErrorMapping(SimpleTestCase):
    """Serializer errors divert configured issue codes to non-field errors."""

    def test_diverts_non_field_codes_and_maps_remaining_issues(self):
        issues = [
            contract.ValidationIssue(
                ('start_b',),
                'bad number',
                contract.IssueCode.INVALID_NUMBER,
            ),
            contract.ValidationIssue(
                ('end_b',),
                'ordering',
                contract.IssueCode.END_B_BEFORE_START_B,
            ),
            contract.ValidationIssue(
                ('end_b',),
                'also ordering',
                contract.IssueCode.END_B_BEFORE_START_B,
            ),
        ]
        assert serializer_errors(
            issues,
            non_field_codes={'end_b_before_start_b'},
        ) == {
            'start_b': ['bad number'],
            'non_field_errors': ['ordering', 'also ordering'],
        }

    def test_without_non_field_codes_maps_every_issue_by_field(self):
        issues = [
            contract.ValidationIssue(
                ('column', 'chemistry'),
                'unsupported',
                contract.IssueCode.UNKNOWN_CHEMISTRY,
            ),
            contract.ValidationIssue(
                ('column', 'length_mm'),
                'too short',
                contract.IssueCode.MIN_VALUE,
            ),
        ]
        assert serializer_errors(issues) == {
            'column': {
                'chemistry': ['unsupported'],
                'length_mm': ['too short'],
            },
        }
        assert serializer_errors([]) == {}


class TestBooleanRequestParameters(SimpleTestCase):
    """Booleans are non-numeric and rejected before numeric coercion."""

    def _assert_rejected(self, serializer_class, base_data, fields):
        for field in fields:
            for value in (True, False):
                with self.subTest(field=field, value=value):
                    data = {**base_data, field: value}
                    serializer = serializer_class(data=data)
                    assert not serializer.is_valid()
                    assert serializer.errors[field] == [
                        'A valid number is required.',
                    ]

    def test_mobile_phase_rejects_booleans_for_numeric_fields(self):
        self._assert_rejected(
            MobilePhaseSerializer,
            factories.mobile_phase_payload(),
            (
                'start_b',
                'end_b',
                'ramp_time',
                'ph',
                'buffer_concentration_mm',
            ),
        )

    def test_column_config_rejects_booleans_for_numeric_fields(self):
        self._assert_rejected(
            ColumnConfigSerializer,
            factories.column_config_payload(),
            ('length_mm', 'id_mm', 'particle_size_um'),
        )

    def test_operation_config_rejects_booleans_for_numeric_fields(self):
        self._assert_rejected(
            OperationConfigSerializer,
            factories.operation_config_payload(dwell_time_min=1.0),
            (
                'flow_rate_ml_min',
                'temperature_c',
                'injection_volume_ul',
                'dwell_time_min',
            ),
        )


class TestOperationConfigSerializer(SimpleTestCase):
    """Test operation parameter validation."""

    def test_rejects_zero_flow_rate(self):
        data = factories.operation_config_payload(flow_rate_ml_min=0.0)
        serializer = OperationConfigSerializer(data=data)
        assert not serializer.is_valid()
        assert 'flow_rate_ml_min' in serializer.errors

    def test_rejects_negative_flow_rate(self):
        data = factories.operation_config_payload(flow_rate_ml_min=-0.5)
        serializer = OperationConfigSerializer(data=data)
        assert not serializer.is_valid()

    def test_accepts_minimum_flow_rate(self):
        data = factories.operation_config_payload(flow_rate_ml_min=0.1)
        serializer = OperationConfigSerializer(data=data)
        assert serializer.is_valid(), serializer.errors


class TestSimulationRequestSerializer(SimpleTestCase):
    """Test cross-field validation in simulation request."""

    def _valid_payload(self, **overrides):
        payload = {
            'level_id': 1,
            'mobile_phase': factories.mobile_phase_payload(),
            'column': factories.column_config_payload(),
            'operation': factories.operation_config_payload(),
        }
        payload.update(overrides)
        return payload

    def test_high_ph_on_silica_column_rejected(self):
        data = self._valid_payload(
            mobile_phase=factories.mobile_phase_payload(ph=8.0),
        )
        serializer = SimulationRequestSerializer(data=data)
        assert not serializer.is_valid()
        assert serializer.errors == {
            'mobile_phase': {
                'ph': (
                    'pH 8.0 exceeds safe range for C18 silica columns '
                    '(max ~7.5)'
                ),
            },
        }

    def test_safe_ph_on_silica_accepted(self):
        data = self._valid_payload(
            mobile_phase=factories.mobile_phase_payload(ph=7.5),
        )
        serializer = SimulationRequestSerializer(data=data)
        assert serializer.is_valid(), serializer.errors

    def test_high_ph_on_hilic_not_blocked_by_ph_check(self):
        """HILIC is rejected for chemistry, not pH."""
        data = self._valid_payload(
            mobile_phase=factories.mobile_phase_payload(ph=8.0),
            column=factories.column_config_payload(chemistry='HILIC'),
        )
        serializer = SimulationRequestSerializer(data=data)
        assert not serializer.is_valid()
        assert 'column' in serializer.errors

    def test_available_columns_context_propagates_to_column_serializer(self):
        data = self._valid_payload(
            column=factories.column_config_payload(chemistry='C8'),
        )
        serializer = SimulationRequestSerializer(
            data=data,
            context={'available_columns': ['C18']},
        )
        assert not serializer.is_valid()
        assert serializer.errors == {
            'column': {
                'chemistry': [
                    'Column chemistry C8 is not available for this level',
                ],
            },
        }

    def test_available_columns_context_allows_listed_chemistry(self):
        data = self._valid_payload(
            column=factories.column_config_payload(chemistry='C8'),
        )
        serializer = SimulationRequestSerializer(
            data=data,
            context={'available_columns': ['C18', 'C8']},
        )
        assert serializer.is_valid(), serializer.errors

    def test_absent_available_columns_context_skips_availability(self):
        data = self._valid_payload(
            column=factories.column_config_payload(chemistry='C8'),
        )
        serializer = SimulationRequestSerializer(data=data)
        assert serializer.is_valid(), serializer.errors

    def test_malformed_available_columns_context_rejects_chemistry(self):
        for available_columns in (None, 'C18', {'C18': True}, 123, []):
            with self.subTest(available_columns=available_columns):
                data = self._valid_payload()
                serializer = SimulationRequestSerializer(
                    data=data,
                    context={'available_columns': available_columns},
                )
                assert not serializer.is_valid()
                assert serializer.errors == {
                    'column': {
                        'chemistry': [
                            'Column chemistry C18 is not available for '
                            'this level',
                        ],
                    },
                }


class TestUserScoreClean(TestCase):
    """Test UserScore.clean() cross-field validation."""

    def setUp(self):
        self.sample_level = factories.create_level(
            name='Test Level',
            slug='test-level-django',
            description='Test',
            difficulty='beginner',
            available_columns=('C18',),
            max_pressure_bar=400.0,
            base_points=10000.0,
        )

    def _make_score(self, **overrides):
        data = {
            'level': self.sample_level,
            'session_key': 'test-clean-metadata',
            'mobile_phase': {'start_b': 5, 'end_b': 95},
            'column_config': {'chemistry': 'C18'},
            'operation_config': {'flow_rate_ml_min': 1.0},
            'total_run_time': 25.0,
            'max_pressure_bar': 120.0,
            'min_resolution': 1.5,
            'score': 300.0,
            'is_successful': True,
            'overpressure': False,
        }
        data.update(overrides)
        return UserScore(**data)

    def test_overpressure_flag_required_when_exceeded(self):
        """If pressure exceeds level limit, overpressure flag must be set."""
        score = self._make_score(max_pressure_bar=500.0)
        with self.assertRaises(ValidationError) as exc_info:
            score.full_clean()
        assert 'overpressure' in exc_info.exception.message_dict

    def test_overpressure_accepted_when_flagged(self):
        """Overpressure is valid when flag is set."""
        score = self._make_score(
            max_pressure_bar=500.0,
            min_resolution=0.0,
            score=0.0,
            is_successful=False,
            overpressure=True,
        )
        score.full_clean()

    def test_hilic_column_config_rejected(self):
        score = self._make_score(
            column_config={'chemistry': 'HILIC'},
        )
        with self.assertRaises(ValidationError) as exc_info:
            score.full_clean()
        assert 'column_config' in exc_info.exception.message_dict

    def test_zero_flow_rate_rejected(self):
        score = self._make_score(
            operation_config={'flow_rate_ml_min': 0.0},
        )
        with self.assertRaises(ValidationError) as exc_info:
            score.full_clean()
        assert 'operation_config' in exc_info.exception.message_dict

    def test_valid_score_passes_clean(self):
        score = self._make_score(
            operation_config=factories.operation_config_payload(),
        )
        score.full_clean()

    def test_out_of_bounds_column_dimension_rejected(self):
        score = self._make_score(
            column_config={'chemistry': 'C18', 'length_mm': 20},
        )
        with self.assertRaises(ValidationError) as exc_info:
            score.full_clean()
        assert 'column_config' in exc_info.exception.message_dict

    def test_partial_legacy_metadata_is_valid(self):
        score = self._make_score(
            mobile_phase={'start_b': 5, 'end_b': 95},
            column_config={'chemistry': 'C18'},
            operation_config={'flow_rate_ml_min': 1.0},
        )
        score.full_clean()

    def test_arbitrary_in_bounds_column_dimensions_are_valid(self):
        score = self._make_score(
            column_config=factories.column_config_payload(
                length_mm=137.5, id_mm=2.7, particle_size_um=3.4,
            ),
        )
        score.full_clean()

    def test_unavailable_level_chemistry_rejected(self):
        score = self._make_score(
            column_config={'chemistry': 'C8'},
        )
        with self.assertRaises(ValidationError) as exc_info:
            score.full_clean()
        assert 'column_config' in exc_info.exception.message_dict

    def test_unknown_column_chemistry_rejected(self):
        score = self._make_score(
            column_config={'chemistry': 'Unobtainium'},
        )
        with self.assertRaises(ValidationError) as exc_info:
            score.full_clean()
        assert 'column_config' in exc_info.exception.message_dict

    def test_mobile_phase_bounds_and_ordering_rejected(self):
        score = self._make_score(
            mobile_phase={'start_b': 60, 'end_b': 50},
        )
        with self.assertRaises(ValidationError) as exc_info:
            score.full_clean()
        assert 'mobile_phase' in exc_info.exception.message_dict

    def test_silica_ph_rule_applies_to_stored_metadata(self):
        score = self._make_score(
            mobile_phase={'ph': 8.0},
            column_config={'chemistry': 'C18'},
        )
        with self.assertRaises(ValidationError) as exc_info:
            score.full_clean()
        assert 'mobile_phase' in exc_info.exception.message_dict

    def test_operation_bounds_rejected(self):
        score = self._make_score(
            operation_config={'temperature_c': 100},
        )
        with self.assertRaises(ValidationError) as exc_info:
            score.full_clean()
        assert 'operation_config' in exc_info.exception.message_dict

    def test_malformed_level_available_columns_rejects_chemistry(self):
        for malformed in ['C18', {'C18': True}, 123, None]:
            with self.subTest(malformed=malformed):
                score = self._make_score()
                score.level.available_columns = malformed
                with self.assertRaises(ValidationError) as exc_info:
                    score.full_clean()
                assert 'column_config' in exc_info.exception.message_dict

    def test_legacy_operation_messages_preserved(self):
        for operation_config, _field, message in (
            LEGACY_OPERATION_MESSAGE_CASES
        ):
            with self.subTest(
                operation_config=operation_config, message=message
            ):
                score = self._make_score(
                    operation_config=operation_config,
                )
                with self.assertRaises(ValidationError) as exc_info:
                    score.full_clean()
                assert exc_info.exception.message_dict[
                    'operation_config'
                ] == [message]

    def test_non_object_metadata_rejected(self):
        score = self._make_score(
            operation_config=['not', 'an', 'object'],
        )
        with self.assertRaises(ValidationError) as exc_info:
            score.full_clean()
        assert 'operation_config' in exc_info.exception.message_dict

    def test_non_finite_or_non_numeric_stored_metadata_rejected(self):
        cases = [
            ('mobile_phase', {'start_b': 'NaN'}),
            ('column_config', {'chemistry': 'C18', 'length_mm': 'Infinity'}),
            ('operation_config', {'flow_rate_ml_min': 'NaN'}),
        ]
        for field, value in cases:
            with self.subTest(field=field, value=value):
                score = self._make_score(**{field: value})
                with self.assertRaises(ValidationError) as exc_info:
                    score.full_clean()
                assert field in exc_info.exception.message_dict

    def test_boolean_stored_metadata_rejected(self):
        cases = [
            ('mobile_phase', {'start_b': True}),
            ('mobile_phase', {'ph': False}),
            ('column_config', {'chemistry': 'C18', 'length_mm': True}),
            ('column_config', {'chemistry': 'C18', 'id_mm': False}),
            ('operation_config', {'flow_rate_ml_min': True}),
            ('operation_config', {'injection_volume_ul': False}),
        ]
        for field, value in cases:
            with self.subTest(field=field, value=value):
                score = self._make_score(**{field: value})
                with self.assertRaises(ValidationError) as exc_info:
                    score.full_clean()
                assert exc_info.exception.message_dict[field] == [
                    'A valid number is required.',
                ]
