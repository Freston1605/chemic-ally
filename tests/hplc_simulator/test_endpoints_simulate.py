"""API endpoint coverage for the simulate route (R006, S03/T02).

Route under test:
- ``POST /hplc/api/simulate/`` (``api-simulate``)

All requests go through ``rest_framework.test.APIClient`` and
``django.urls.reverse`` -- no hardcoded URL strings -- so the tests track the
frozen URLconf instead of a copied path. Each Django ``TestCase`` builds its
level, analytes, and payload in ``setUp`` through the shared factories so the
request shape stays identical to what
``static/hplc_simulator/js/simulator.js`` sends.

The happy path exercises the real LSS engine end to end
(``SimulateView.post`` -> ``generate_chromatogram`` -> ``evaluate_run`` ->
``SimulationResponseSerializer``). Nothing here is mocked: the response shape
is asserted exactly as the browser client consumes it.
"""

import copy
from typing import Any

import pytest
from django.test import TestCase
from django.urls import reverse
from rest_framework.test import APIClient

from hplc_simulator.simulation.scoring import evaluate_run
from hplc_simulator.tokens import verify_result_token
from tests.hplc_simulator.factories import (
    create_level,
    create_simulate_level,
    simulate_payload,
)


RESPONSE_KEYS = [
    'chromatogram',
    'peaks',
    'metrics',
    'score',
    'success',
    'overpressure',
    'message',
    'result_token',
]


def _simulate_url():
    return reverse('hplc_simulator:api-simulate')


def _expected_score_result(metrics, level):
    return evaluate_run(
        total_run_time=metrics['total_run_time'],
        min_resolution=metrics['min_resolution'],
        max_pressure_bar=metrics['max_pressure_bar'],
        pressure_limit=level.max_pressure_bar,
        base_points=level.base_points,
    )


class TestSimulateEndpointHappyPath(TestCase):
    """The full real-engine response-build branch (views.py:116-161)."""

    def setUp(self):
        self.client = APIClient()
        self.api_level_with_analytes = create_simulate_level()
        self.valid_simulate_payload = simulate_payload(
            self.api_level_with_analytes.id
        )

    def test_valid_payload_returns_full_simulated_response(self):
        response = self.client.post(
            _simulate_url(), self.valid_simulate_payload, format='json'
        )

        assert response.status_code == 200
        assert response.status_code != 429

        body = response.json()

        # Response fields and key order stay additive for existing clients.
        assert list(body) == RESPONSE_KEYS

        # chromatogram: paired, equal-length numeric series from the engine.
        chromatogram = body['chromatogram']
        assert isinstance(chromatogram['time'], list)
        assert isinstance(chromatogram['signal'], list)
        assert len(chromatogram['time']) > 0
        assert len(chromatogram['signal']) == len(chromatogram['time'])

        # peaks: non-empty, real PeakInfo dicts (Ibuprofen elutes past the
        # 25 min gradient window, so 2 of the 3 analytes produce peaks).
        peaks = body['peaks']
        assert isinstance(peaks, list)
        assert len(peaks) > 0
        for peak in peaks:
            for field in (
                'analyte',
                'retention_time',
                'width',
                'height',
                'area',
            ):
                assert field in peak
            assert isinstance(peak['analyte'], str)
            assert isinstance(peak['retention_time'], (int, float))

        # metrics: the four required keys, critical_pair may be null.
        metrics = body['metrics']
        for field in (
            'total_run_time',
            'max_pressure_bar',
            'min_resolution',
            'critical_pair',
        ):
            assert field in metrics
        assert metrics['total_run_time'] > 0
        assert metrics['max_pressure_bar'] > 0
        assert (
            metrics['critical_pair'] is None
            or isinstance(metrics['critical_pair'], list)
        )

        # score/success/overpressure/message come from the single Scoring
        # interface for this run and level.
        expected = _expected_score_result(
            metrics, self.api_level_with_analytes
        )
        assert body['score'] == pytest.approx(expected.score)
        assert body['success'] is expected.is_successful
        assert body['overpressure'] is expected.overpressure
        assert body['message'] == expected.message
        assert isinstance(body['score'], (int, float))
        assert body['score'] >= 0
        assert isinstance(body['success'], bool)
        assert isinstance(body['overpressure'], bool)
        assert isinstance(body['message'], str)
        assert body['message']


class TestSimulateEndpointOverpressure(TestCase):
    """Overpressure outcome comes from Scoring, not the engine."""

    def setUp(self):
        self.client = APIClient()
        self.api_level_with_analytes = create_simulate_level()
        self.valid_simulate_payload = simulate_payload(
            self.api_level_with_analytes.id
        )

    def test_over_limit_pressure_is_scored_as_overpressure(self):
        payload = copy.deepcopy(self.valid_simulate_payload)
        # 5 mL/min on the shared 150 x 4.6 mm, 5 um column produces ~600 bar,
        # above the level's 400 bar limit.
        payload['operation']['flow_rate_ml_min'] = 5.0

        response = self.client.post(_simulate_url(), payload, format='json')

        assert response.status_code == 200
        body = response.json()
        metrics = body['metrics']
        limit = self.api_level_with_analytes.max_pressure_bar
        assert metrics['max_pressure_bar'] > limit

        expected = _expected_score_result(
            metrics, self.api_level_with_analytes
        )
        assert expected.overpressure is True
        assert expected.score == 0.0
        assert expected.is_successful is False
        assert body['overpressure'] is expected.overpressure
        assert body['score'] == expected.score
        assert body['success'] is expected.is_successful
        assert body['message'] == expected.message
        assert 'overpressure' in body['message'].lower()

        signed = verify_result_token(body['result_token'])
        assert signed is not None
        assert signed['overpressure'] is body['overpressure']
        assert signed['max_pressure_bar'] == pytest.approx(
            metrics['max_pressure_bar']
        )

        assert list(body) == RESPONSE_KEYS


class TestSimulateEndpointValidationErrors(TestCase):
    """Serializer and level-lookup failure paths return explicit codes."""

    def setUp(self):
        self.client = APIClient()
        self.api_level_with_analytes = create_simulate_level()
        self.valid_simulate_payload = simulate_payload(
            self.api_level_with_analytes.id
        )

    def test_missing_column_key_returns_400_with_errors(self):
        payload = copy.deepcopy(self.valid_simulate_payload)
        del payload['column']

        response = self.client.post(_simulate_url(), payload, format='json')

        assert response.status_code == 400
        assert response.status_code != 429
        assert response.status_code != 500
        assert 'errors' in response.json()

    def test_unsupported_chemistry_returns_400_with_errors(self):
        payload = copy.deepcopy(self.valid_simulate_payload)
        payload['column']['chemistry'] = 'HILIC'

        response = self.client.post(_simulate_url(), payload, format='json')

        assert response.status_code == 400
        assert response.status_code != 429
        assert response.status_code != 500
        errors = response.json()['errors']
        # ColumnConfigSerializer rejects HILIC at the validate() level.
        assert 'column' in errors


class TestSimulateEndpointLevelIdValidation(TestCase):
    """Level id field validation returns explicit 400 field errors."""

    def setUp(self):
        self.client = APIClient()
        self.valid_simulate_payload = simulate_payload(1)

    def test_missing_level_id_returns_400_with_errors(self):
        payload = copy.deepcopy(self.valid_simulate_payload)
        del payload['level_id']

        response = self.client.post(
            _simulate_url(), payload, format='json'
        )

        assert response.status_code == 400
        assert response.status_code != 429
        assert response.status_code != 500
        assert response.json()['errors'] == {
            'level_id': ['This field is required.'],
        }

    def test_invalid_level_id_returns_400_with_errors(self):
        for level_id, message in (
            ('not-an-integer', 'A valid integer is required.'),
            (0, 'Ensure this value is greater than or equal to 1.'),
        ):
            with self.subTest(level_id=level_id):
                payload = copy.deepcopy(self.valid_simulate_payload)
                payload['level_id'] = level_id

                response = self.client.post(
                    _simulate_url(), payload, format='json'
                )

                assert response.status_code == 400
                assert response.json()['errors'] == {
                    'level_id': [message],
                }


class TestSimulateEndpointLevelLookup(TestCase):
    """The ``is_active=True`` filter and unknown ids both surface as 404."""

    def setUp(self):
        self.client = APIClient()
        self.api_level_with_analytes = create_simulate_level()
        self.valid_simulate_payload = simulate_payload(
            self.api_level_with_analytes.id
        )
        self.api_inactive_level = create_level(
            name='API Inactive Level',
            slug='api-inactive-level',
            description='Inactive level used by API endpoint tests',
            is_active=False,
        )

    def test_unknown_level_id_returns_404(self):
        payload = copy.deepcopy(self.valid_simulate_payload)
        payload['level_id'] = 999999

        response = self.client.post(_simulate_url(), payload, format='json')

        assert response.status_code == 404
        assert response.status_code != 429

    def test_inactive_level_returns_404(self):
        payload = copy.deepcopy(self.valid_simulate_payload)
        payload['level_id'] = self.api_inactive_level.id

        response = self.client.post(_simulate_url(), payload, format='json')

        assert response.status_code == 404
        assert response.status_code != 429

    def test_unknown_level_still_404_before_invalid_payload_fields(self):
        payload = copy.deepcopy(self.valid_simulate_payload)
        payload['level_id'] = 999999
        payload['column']['length_mm'] = 49

        response = self.client.post(_simulate_url(), payload, format='json')

        assert response.status_code == 404
        assert response.status_code != 429


class TestSimulateEndpointParameterContract(TestCase):
    """Ticket #114: bounded arbitrary dimensions and contract-owned rules."""

    def setUp(self):
        self.client = APIClient()
        self.api_level_with_analytes = create_simulate_level()
        self.valid_simulate_payload: Any = simulate_payload(
            self.api_level_with_analytes.id
        )

    def test_arbitrary_in_bounds_dimensions_return_simulation(self):
        payload = copy.deepcopy(self.valid_simulate_payload)
        payload['column'].update({
            'length_mm': 137.5,
            'id_mm': 4.0,
            'particle_size_um': 3.4,
        })

        response = self.client.post(_simulate_url(), payload, format='json')

        assert response.status_code == 200
        body = response.json()
        assert body['metrics']['total_run_time'] > 0
        assert body['metrics']['max_pressure_bar'] > 0
        assert isinstance(body['result_token'], str) and body['result_token']

    def test_out_of_bounds_dimension_rejected_with_structured_error(self):
        cases = [
            ('length_mm', 49,
             'Ensure this value is greater than or equal to 50.'),
            ('length_mm', 251,
             'Ensure this value is less than or equal to 250.'),
            ('id_mm', 2.0,
             'Ensure this value is greater than or equal to 2.1.'),
            ('id_mm', 4.7,
             'Ensure this value is less than or equal to 4.6.'),
            ('particle_size_um', 1.7,
             'Ensure this value is greater than or equal to 1.8.'),
            ('particle_size_um', 5.1,
             'Ensure this value is less than or equal to 5.0.'),
        ]
        for field, value, message in cases:
            with self.subTest(field=field, value=value):
                payload = copy.deepcopy(self.valid_simulate_payload)
                payload['column'][field] = value

                response = self.client.post(
                    _simulate_url(), payload, format='json'
                )

                assert response.status_code == 400
                errors = response.json()['errors']
                assert errors['column'][field] == [message]

    def test_non_numeric_or_non_finite_dimension_rejected(self):
        for value in ['not-a-number', '1e400']:
            with self.subTest(value=value):
                payload = copy.deepcopy(self.valid_simulate_payload)
                payload['column']['length_mm'] = value

                response = self.client.post(
                    _simulate_url(), payload, format='json'
                )

                assert response.status_code == 400
                assert 'length_mm' in response.json()['errors']['column']

    def test_non_finite_numeric_strings_rejected(self):
        cases = [
            ('mobile_phase', 'start_b', 'NaN'),
            ('mobile_phase', 'ph', 'Infinity'),
            ('column', 'length_mm', 'NaN'),
            ('column', 'id_mm', 'Infinity'),
            ('column', 'particle_size_um', '-Infinity'),
            ('operation', 'flow_rate_ml_min', 'NaN'),
            ('operation', 'temperature_c', 'Infinity'),
            ('operation', 'injection_volume_ul', 'NaN'),
            ('operation', 'dwell_time_min', 'Infinity'),
        ]
        for group, field, value in cases:
            with self.subTest(group=group, field=field, value=value):
                payload = copy.deepcopy(self.valid_simulate_payload)
                payload[group][field] = value

                response = self.client.post(
                    _simulate_url(), payload, format='json'
                )

                assert response.status_code == 400
                errors = response.json()['errors']
                assert errors[group][field] == ['A valid number is required.']

    def test_boolean_request_parameters_rejected(self):
        cases = [
            ('mobile_phase', 'start_b'),
            ('mobile_phase', 'end_b'),
            ('mobile_phase', 'ramp_time'),
            ('mobile_phase', 'ph'),
            ('mobile_phase', 'buffer_concentration_mm'),
            ('column', 'length_mm'),
            ('column', 'id_mm'),
            ('column', 'particle_size_um'),
            ('operation', 'flow_rate_ml_min'),
            ('operation', 'temperature_c'),
            ('operation', 'injection_volume_ul'),
            ('operation', 'dwell_time_min'),
        ]
        for group, field in cases:
            for value in (True, False):
                with self.subTest(group=group, field=field, value=value):
                    payload = copy.deepcopy(self.valid_simulate_payload)
                    payload[group][field] = value

                    response = self.client.post(
                        _simulate_url(), payload, format='json'
                    )

                    assert response.status_code == 400
                    errors = response.json()['errors']
                    assert errors[group][field] == [
                        'A valid number is required.',
                    ]

    def test_json_nonfinite_constant_rejected(self):
        import json

        payload = copy.deepcopy(self.valid_simulate_payload)
        payload['column']['length_mm'] = float('nan')

        response = self.client.post(
            _simulate_url(),
            data=json.dumps(payload),
            content_type='application/json',
        )

        assert response.status_code == 400

    def test_unavailable_level_chemistry_rejected(self):
        payload = copy.deepcopy(self.valid_simulate_payload)
        payload['column']['chemistry'] = 'C8'

        response = self.client.post(_simulate_url(), payload, format='json')

        assert response.status_code == 400
        errors = response.json()['errors']
        assert errors['column']['chemistry'] == [
            'Column chemistry C8 is not available for this level',
        ]

    def test_malformed_level_available_columns_rejects_chemistry(self):
        for malformed in ['C18', {'C18': True}, 123, []]:
            with self.subTest(malformed=malformed):
                self.api_level_with_analytes.available_columns = malformed
                self.api_level_with_analytes.save(
                    update_fields=['available_columns']
                )

                response = self.client.post(
                    _simulate_url(),
                    self.valid_simulate_payload,
                    format='json',
                )

                assert response.status_code == 400
                errors = response.json()['errors']
                assert errors['column']['chemistry'] == [
                    'Column chemistry C18 is not available for this level',
                ]

    def test_missing_level_available_columns_rejects_chemistry(self):
        from types import SimpleNamespace
        from unittest.mock import patch

        level = SimpleNamespace(available_columns=None)
        with patch(
            'hplc_simulator.views.get_object_or_404', return_value=level
        ):
            response = self.client.post(
                _simulate_url(),
                self.valid_simulate_payload,
                format='json',
            )

        assert response.status_code == 400
        errors = response.json()['errors']
        assert errors['column']['chemistry'] == [
            'Column chemistry C18 is not available for this level',
        ]

    def test_unsupported_chemistry_keeps_legacy_error_shape_and_message(self):
        for chemistry in ['HILIC', 'NP']:
            with self.subTest(chemistry=chemistry):
                payload = copy.deepcopy(self.valid_simulate_payload)
                payload['column']['chemistry'] = chemistry

                response = self.client.post(
                    _simulate_url(), payload, format='json'
                )

                assert response.status_code == 400
                errors = response.json()['errors']
                assert errors['column']['non_field_errors'] == [
                    (
                        f'{chemistry} retention model is not implemented. '
                        'Only reversed-phase '
                        '(C18, C8, C4, Phenyl) is supported.'
                    ),
                ]

    def test_unknown_chemistry_rejected(self):
        payload = copy.deepcopy(self.valid_simulate_payload)
        payload['column']['chemistry'] = 'Unobtainium'

        response = self.client.post(_simulate_url(), payload, format='json')

        assert response.status_code == 400
        errors = response.json()['errors']
        assert 'chemistry' in errors['column']

    def test_high_ph_on_silica_keeps_nested_error_shape_and_message(self):
        payload = copy.deepcopy(self.valid_simulate_payload)
        payload['mobile_phase']['ph'] = 8.0

        response = self.client.post(_simulate_url(), payload, format='json')

        assert response.status_code == 400
        errors = response.json()['errors']
        assert errors['mobile_phase']['ph'] == (
            'pH 8.0 exceeds safe range for C18 silica columns (max ~7.5)'
        )

    def test_high_ph_on_phenyl_accepted(self):
        self.api_level_with_analytes.available_columns = ['C18', 'Phenyl']
        self.api_level_with_analytes.save(
            update_fields=['available_columns']
        )
        payload = copy.deepcopy(self.valid_simulate_payload)
        payload['column']['chemistry'] = 'Phenyl'
        payload['mobile_phase']['ph'] = 8.0

        response = self.client.post(_simulate_url(), payload, format='json')

        assert response.status_code == 200

    def test_end_b_below_start_b_keeps_ordering_error_shape(self):
        payload = copy.deepcopy(self.valid_simulate_payload)
        payload['mobile_phase']['start_b'] = 60
        payload['mobile_phase']['end_b'] = 50

        response = self.client.post(_simulate_url(), payload, format='json')

        assert response.status_code == 400
        errors = response.json()['errors']
        assert errors['mobile_phase']['non_field_errors'] == [
            'end_b must be greater than or equal to start_b',
        ]
