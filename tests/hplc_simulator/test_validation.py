import pytest
from django.core.exceptions import ValidationError
from django.test import SimpleTestCase
from hplc_simulator.models import Level, UserScore
from hplc_simulator.serializers import (
    ColumnConfigSerializer,
    MobilePhaseSerializer,
    OperationConfigSerializer,
    SimulationRequestSerializer,
)


@pytest.fixture
def sample_level(db):
    return Level.objects.create(
        name='Test Level',
        slug='test-level-django',
        description='Test',
        difficulty='beginner',
        available_columns=['C18'],
        max_pressure_bar=400.0,
        base_points=10000.0,
    )


class TestColumnConfigSerializer:
    """Test column chemistry validation."""

    def test_rejects_hilic(self):
        data = {
            'chemistry': 'HILIC',
            'length_mm': 150,
            'id_mm': 4.6,
            'particle_size_um': 5.0,
        }
        serializer = ColumnConfigSerializer(data=data)
        assert not serializer.is_valid()
        assert 'non_field_errors' in serializer.errors

    def test_rejects_normal_phase(self):
        data = {
            'chemistry': 'NP',
            'length_mm': 150,
            'id_mm': 4.6,
            'particle_size_um': 5.0,
        }
        serializer = ColumnConfigSerializer(data=data)
        assert not serializer.is_valid()
        assert 'non_field_errors' in serializer.errors

    def test_accepts_c18(self):
        data = {
            'chemistry': 'C18',
            'length_mm': 150,
            'id_mm': 4.6,
            'particle_size_um': 5.0,
        }
        serializer = ColumnConfigSerializer(data=data)
        assert serializer.is_valid(), serializer.errors

    def test_accepts_phenyl(self):
        data = {
            'chemistry': 'Phenyl',
            'length_mm': 150,
            'id_mm': 4.6,
            'particle_size_um': 5.0,
        }
        serializer = ColumnConfigSerializer(data=data)
        assert serializer.is_valid(), serializer.errors

    def test_accepts_arbitrary_in_bounds_dimensions(self):
        data = {
            'chemistry': 'C18',
            'length_mm': 137.5,
            'id_mm': 2.7,
            'particle_size_um': 3.4,
        }
        serializer = ColumnConfigSerializer(data=data)
        assert serializer.is_valid(), serializer.errors

    def test_rejects_out_of_bounds_dimension_with_bound_message(self):
        data = {
            'chemistry': 'C18',
            'length_mm': 49,
            'id_mm': 4.6,
            'particle_size_um': 5.0,
        }
        serializer = ColumnConfigSerializer(data=data)
        assert not serializer.is_valid()
        assert serializer.errors['length_mm'] == [
            'Ensure this value is greater than or equal to 50.',
        ]

    def test_rejects_unknown_chemistry(self):
        data = {
            'chemistry': 'Unobtainium',
            'length_mm': 150,
            'id_mm': 4.6,
            'particle_size_um': 5.0,
        }
        serializer = ColumnConfigSerializer(data=data)
        assert not serializer.is_valid()
        assert 'chemistry' in serializer.errors

    @pytest.mark.parametrize(
        'field', ['length_mm', 'id_mm', 'particle_size_um']
    )
    @pytest.mark.parametrize('value', ['NaN', 'Infinity', '-Infinity'])
    def test_rejects_non_finite_dimension_values(self, field, value):
        data = {
            'chemistry': 'C18',
            'length_mm': 150,
            'id_mm': 4.6,
            'particle_size_um': 5.0,
        }
        data[field] = value
        serializer = ColumnConfigSerializer(data=data)
        assert not serializer.is_valid()
        assert serializer.errors[field] == ['A valid number is required.']


class TestNonFiniteRequestParameters(SimpleTestCase):
    """Non-finite numeric strings are rejected by contract rules."""

    def test_mobile_phase_rejects_non_finite_values(self):
        for value in ['NaN', 'Infinity', '-Infinity']:
            with self.subTest(value=value):
                data = {
                    'start_b': value,
                    'end_b': 95,
                    'ramp_time': 20,
                    'ph': 3.0,
                    'buffer_concentration_mm': 10,
                }
                serializer = MobilePhaseSerializer(data=data)
                assert not serializer.is_valid()
                assert serializer.errors['start_b'] == [
                    'A valid number is required.',
                ]

    def test_operation_rejects_non_finite_values(self):
        for value in ['NaN', 'Infinity', '-Infinity']:
            with self.subTest(value=value):
                data = {
                    'flow_rate_ml_min': value,
                    'temperature_c': 30,
                    'injection_volume_ul': 10,
                }
                serializer = OperationConfigSerializer(data=data)
                assert not serializer.is_valid()
                assert serializer.errors['flow_rate_ml_min'] == [
                    'A valid number is required.',
                ]


class TestOperationConfigSerializer:
    """Test operation parameter validation."""

    def test_rejects_zero_flow_rate(self):
        data = {
            'flow_rate_ml_min': 0.0,
            'temperature_c': 30,
            'injection_volume_ul': 10,
        }
        serializer = OperationConfigSerializer(data=data)
        assert not serializer.is_valid()
        assert 'flow_rate_ml_min' in serializer.errors

    def test_rejects_negative_flow_rate(self):
        data = {
            'flow_rate_ml_min': -0.5,
            'temperature_c': 30,
            'injection_volume_ul': 10,
        }
        serializer = OperationConfigSerializer(data=data)
        assert not serializer.is_valid()

    def test_accepts_minimum_flow_rate(self):
        data = {
            'flow_rate_ml_min': 0.1,
            'temperature_c': 30,
            'injection_volume_ul': 10,
        }
        serializer = OperationConfigSerializer(data=data)
        assert serializer.is_valid(), serializer.errors


class TestSimulationRequestSerializer:
    """Test cross-field validation in simulation request."""

    def _valid_payload(self, **overrides):
        payload = {
            'level_id': 1,
            'mobile_phase': {
                'start_b': 5,
                'end_b': 95,
                'ramp_time': 20,
                'ph': 3.0,
                'buffer_concentration_mm': 10,
            },
            'column': {
                'chemistry': 'C18',
                'length_mm': 150,
                'id_mm': 4.6,
                'particle_size_um': 5.0,
            },
            'operation': {
                'flow_rate_ml_min': 1.0,
                'temperature_c': 30,
                'injection_volume_ul': 10,
            },
        }
        payload.update(overrides)
        return payload

    def test_high_ph_on_silica_column_rejected(self):
        data = self._valid_payload(
            mobile_phase={'start_b': 5, 'end_b': 95, 'ramp_time': 20,
                          'ph': 8.0, 'buffer_concentration_mm': 10},
        )
        serializer = SimulationRequestSerializer(data=data)
        assert not serializer.is_valid()
        assert 'mobile_phase' in serializer.errors

    def test_safe_ph_on_silica_accepted(self):
        data = self._valid_payload(
            mobile_phase={'start_b': 5, 'end_b': 95, 'ramp_time': 20,
                          'ph': 7.5, 'buffer_concentration_mm': 10},
        )
        serializer = SimulationRequestSerializer(data=data)
        assert serializer.is_valid(), serializer.errors

    def test_high_ph_on_hilic_not_blocked_by_ph_check(self):
        """HILIC is rejected for chemistry, not pH."""
        data = self._valid_payload(
            mobile_phase={'start_b': 5, 'end_b': 95, 'ramp_time': 20,
                          'ph': 8.0, 'buffer_concentration_mm': 10},
            column={'chemistry': 'HILIC', 'length_mm': 150,
                    'id_mm': 4.6, 'particle_size_um': 5.0},
        )
        serializer = SimulationRequestSerializer(data=data)
        assert not serializer.is_valid()
        assert 'column' in serializer.errors


class TestUserScoreClean:
    """Test UserScore.clean() cross-field validation."""

    def test_overpressure_flag_required_when_exceeded(self, db, sample_level):
        """If pressure exceeds level limit, overpressure flag must be set."""
        score = UserScore(
            level=sample_level,
            session_key='test-clean-1',
            mobile_phase={'start_b': 5, 'end_b': 95},
            column_config={'chemistry': 'C18'},
            operation_config={'flow_rate_ml_min': 1.0},
            total_run_time=25.0,
            max_pressure_bar=500.0,
            min_resolution=1.5,
            score=300.0,
            is_successful=True,
            overpressure=False,
        )
        with pytest.raises(ValidationError) as exc_info:
            score.full_clean()
        assert 'overpressure' in exc_info.value.message_dict

    def test_overpressure_accepted_when_flagged(self, db, sample_level):
        """Overpressure is valid when flag is set."""
        score = UserScore(
            level=sample_level,
            session_key='test-clean-2',
            mobile_phase={'start_b': 5, 'end_b': 95},
            column_config={'chemistry': 'C18'},
            operation_config={'flow_rate_ml_min': 1.0},
            total_run_time=25.0,
            max_pressure_bar=500.0,
            min_resolution=0.0,
            score=0.0,
            is_successful=False,
            overpressure=True,
        )
        score.full_clean()

    def test_hilic_column_config_rejected(self, db, sample_level):
        score = UserScore(
            level=sample_level,
            session_key='test-clean-3',
            mobile_phase={'start_b': 5, 'end_b': 95},
            column_config={'chemistry': 'HILIC'},
            operation_config={'flow_rate_ml_min': 1.0},
            total_run_time=25.0,
            max_pressure_bar=120.0,
            min_resolution=1.5,
            score=300.0,
            is_successful=True,
            overpressure=False,
        )
        with pytest.raises(ValidationError) as exc_info:
            score.full_clean()
        assert 'column_config' in exc_info.value.message_dict

    def test_zero_flow_rate_rejected(self, db, sample_level):
        score = UserScore(
            level=sample_level,
            session_key='test-clean-4',
            mobile_phase={'start_b': 5, 'end_b': 95},
            column_config={'chemistry': 'C18'},
            operation_config={'flow_rate_ml_min': 0.0},
            total_run_time=25.0,
            max_pressure_bar=120.0,
            min_resolution=1.5,
            score=300.0,
            is_successful=True,
            overpressure=False,
        )
        with pytest.raises(ValidationError) as exc_info:
            score.full_clean()
        assert 'operation_config' in exc_info.value.message_dict

    def test_valid_score_passes_clean(self, db, sample_level):
        score = UserScore(
            level=sample_level,
            session_key='test-clean-5',
            mobile_phase={'start_b': 5, 'end_b': 95},
            column_config={'chemistry': 'C18'},
            operation_config={'flow_rate_ml_min': 1.0, 'temperature_c': 30,
                              'injection_volume_ul': 10},
            total_run_time=25.0,
            max_pressure_bar=120.0,
            min_resolution=1.5,
            score=300.0,
            is_successful=True,
            overpressure=False,
        )
        score.full_clean()

    def _make_score(self, level, **overrides):
        data = {
            'level': level,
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

    def test_out_of_bounds_column_dimension_rejected(self, db, sample_level):
        score = self._make_score(
            sample_level,
            column_config={'chemistry': 'C18', 'length_mm': 20},
        )
        with pytest.raises(ValidationError) as exc_info:
            score.full_clean()
        assert 'column_config' in exc_info.value.message_dict

    def test_partial_legacy_metadata_is_valid(self, db, sample_level):
        score = self._make_score(
            sample_level,
            mobile_phase={'start_b': 5, 'end_b': 95},
            column_config={'chemistry': 'C18'},
            operation_config={'flow_rate_ml_min': 1.0},
        )
        score.full_clean()

    def test_arbitrary_in_bounds_column_dimensions_are_valid(
        self, db, sample_level
    ):
        score = self._make_score(
            sample_level,
            column_config={
                'chemistry': 'C18',
                'length_mm': 137.5,
                'id_mm': 2.7,
                'particle_size_um': 3.4,
            },
        )
        score.full_clean()

    def test_unavailable_level_chemistry_rejected(self, db, sample_level):
        score = self._make_score(
            sample_level,
            column_config={'chemistry': 'C8'},
        )
        with pytest.raises(ValidationError) as exc_info:
            score.full_clean()
        assert 'column_config' in exc_info.value.message_dict

    def test_unknown_column_chemistry_rejected(self, db, sample_level):
        score = self._make_score(
            sample_level,
            column_config={'chemistry': 'Unobtainium'},
        )
        with pytest.raises(ValidationError) as exc_info:
            score.full_clean()
        assert 'column_config' in exc_info.value.message_dict

    def test_mobile_phase_bounds_and_ordering_rejected(
        self, db, sample_level
    ):
        score = self._make_score(
            sample_level,
            mobile_phase={'start_b': 60, 'end_b': 50},
        )
        with pytest.raises(ValidationError) as exc_info:
            score.full_clean()
        assert 'mobile_phase' in exc_info.value.message_dict

    def test_silica_ph_rule_applies_to_stored_metadata(
        self, db, sample_level
    ):
        score = self._make_score(
            sample_level,
            mobile_phase={'ph': 8.0},
            column_config={'chemistry': 'C18'},
        )
        with pytest.raises(ValidationError) as exc_info:
            score.full_clean()
        assert 'mobile_phase' in exc_info.value.message_dict

    def test_operation_bounds_rejected(self, db, sample_level):
        score = self._make_score(
            sample_level,
            operation_config={'temperature_c': 100},
        )
        with pytest.raises(ValidationError) as exc_info:
            score.full_clean()
        assert 'operation_config' in exc_info.value.message_dict

    @pytest.mark.parametrize(
        'malformed', ['C18', {'C18': True}, 123, None]
    )
    def test_malformed_level_available_columns_rejects_chemistry(
        self, db, sample_level, malformed
    ):
        score = self._make_score(sample_level)
        score.level.available_columns = malformed
        with pytest.raises(ValidationError) as exc_info:
            score.full_clean()
        assert 'column_config' in exc_info.value.message_dict

    @pytest.mark.parametrize(
        ('operation_config', 'message'),
        [
            ({'flow_rate_ml_min': 0.0},
             'Flow rate must be strictly positive'),
            ({'flow_rate_ml_min': -0.5},
             'Flow rate must be strictly positive'),
            ({'temperature_c': 10}, 'Temperature must be 20-80 C'),
            ({'temperature_c': 100}, 'Temperature must be 20-80 C'),
            ({'injection_volume_ul': 0.5},
             'Injection volume must be 1-100 uL'),
            ({'injection_volume_ul': 101},
             'Injection volume must be 1-100 uL'),
        ],
    )
    def test_legacy_operation_messages_preserved(
        self, db, sample_level, operation_config, message
    ):
        score = self._make_score(
            sample_level, operation_config=operation_config
        )
        with pytest.raises(ValidationError) as exc_info:
            score.full_clean()
        assert exc_info.value.message_dict['operation_config'] == [message]

    def test_non_object_metadata_rejected(self, db, sample_level):
        score = self._make_score(
            sample_level,
            operation_config=['not', 'an', 'object'],
        )
        with pytest.raises(ValidationError) as exc_info:
            score.full_clean()
        assert 'operation_config' in exc_info.value.message_dict

    @pytest.mark.parametrize(
        ('field', 'value'),
        [
            ('mobile_phase', {'start_b': 'NaN'}),
            ('column_config', {'chemistry': 'C18', 'length_mm': 'Infinity'}),
            ('operation_config', {'flow_rate_ml_min': 'NaN'}),
        ],
    )
    def test_non_finite_or_non_numeric_stored_metadata_rejected(
        self, db, sample_level, field, value
    ):
        score = self._make_score(sample_level, **{field: value})
        with pytest.raises(ValidationError) as exc_info:
            score.full_clean()
        assert field in exc_info.value.message_dict
