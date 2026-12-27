"""Direct and API tests for the contract-shaped pressure estimate seam."""

import math

from django.test import SimpleTestCase
from django.urls import reverse
from rest_framework.test import APIClient

from hplc_simulator import parameter_contract as contract
from hplc_simulator.simulation.engine import ColumnConfig, OperationConfig
from hplc_simulator.simulation.pressure import estimate_column_pressure


def _valid_inputs():
    column = {
        'length_mm': 150,
        'id_mm': 4.6,
        'particle_size_um': 5.0,
    }
    operation = {
        'flow_rate_ml_min': 1.0,
        'temperature_c': 30,
    }
    return column, operation


def _valid_payload():
    column, operation = _valid_inputs()
    return {'column': column, 'operation': operation}


class TestPressureEstimateContract(SimpleTestCase):
    """Pressure estimation validates the shared parameter contract directly."""

    def test_valid_reference_inputs_return_120_bar(self):
        column, operation = _valid_inputs()

        estimate = estimate_column_pressure(column, operation)

        assert estimate.is_valid
        assert estimate.issues == ()
        assert estimate.pressure_bar is not None
        self.assertAlmostEqual(estimate.pressure_bar, 120.0)

    def test_accepts_validated_engine_config_objects(self):
        estimate = estimate_column_pressure(
            ColumnConfig(),
            OperationConfig(),
        )

        assert estimate.is_valid
        assert estimate.pressure_bar is not None
        self.assertAlmostEqual(estimate.pressure_bar, 120.0)

    def test_out_of_bounds_values_are_rejected_with_issue_paths(self):
        column, operation = _valid_inputs()
        column.update(length_mm=49.9, id_mm=5.0, particle_size_um=1.0)
        operation.update(flow_rate_ml_min=0.0, temperature_c=81)

        estimate = estimate_column_pressure(column, operation)

        assert estimate.pressure_bar is None
        assert not estimate.is_valid
        assert [
            (issue.path, issue.code) for issue in estimate.issues
        ] == [
            (('column', 'length_mm'), contract.IssueCode.MIN_VALUE),
            (('column', 'id_mm'), contract.IssueCode.MAX_VALUE),
            (
                ('column', 'particle_size_um'),
                contract.IssueCode.MIN_VALUE,
            ),
            (
                ('operation', 'flow_rate_ml_min'),
                contract.IssueCode.MIN_VALUE,
            ),
            (('operation', 'temperature_c'), contract.IssueCode.MAX_VALUE),
        ]

    def test_zero_and_negative_physical_values_are_rejected_not_raised(self):
        column, operation = _valid_inputs()
        column.update(length_mm=-1, id_mm=0, particle_size_um=0)
        operation.update(flow_rate_ml_min=-1, temperature_c=-10)

        estimate = estimate_column_pressure(column, operation)

        assert estimate.pressure_bar is None
        assert len(estimate.issues) == 5
        assert all(
            issue.code is contract.IssueCode.MIN_VALUE
            for issue in estimate.issues
        )

    def test_non_finite_values_are_rejected(self):
        for value in (math.nan, math.inf, -math.inf):
            with self.subTest(value=value):
                column, operation = _valid_inputs()
                column['length_mm'] = value
                operation['temperature_c'] = value

                estimate = estimate_column_pressure(column, operation)

                assert estimate.pressure_bar is None
                assert [issue.path for issue in estimate.issues] == [
                    ('column', 'length_mm'),
                    ('operation', 'temperature_c'),
                ]
                assert all(
                    issue.code is contract.IssueCode.INVALID_NUMBER
                    for issue in estimate.issues
                )

    def test_boolean_values_are_rejected_for_every_pressure_field(self):
        cases = (
            ('column', 'length_mm', True),
            ('column', 'id_mm', False),
            ('column', 'particle_size_um', True),
            ('operation', 'flow_rate_ml_min', True),
            ('operation', 'temperature_c', False),
        )
        for group, field, value in cases:
            with self.subTest(group=group, field=field, value=value):
                column, operation = _valid_inputs()
                target = column if group == 'column' else operation
                target[field] = value

                estimate = estimate_column_pressure(column, operation)

                assert estimate.pressure_bar is None
                assert len(estimate.issues) == 1
                assert estimate.issues[0].path == (group, field)
                assert estimate.issues[0].code is (
                    contract.IssueCode.INVALID_NUMBER
                )
                assert estimate.issues[0].message == (
                    contract.INVALID_NUMBER_MESSAGE
                )

    def test_missing_fields_are_reported_per_path(self):
        estimate = estimate_column_pressure(
            {'length_mm': 150},
            {'temperature_c': 30},
        )

        assert estimate.pressure_bar is None
        assert [issue.path for issue in estimate.issues] == [
            ('column', 'id_mm'),
            ('column', 'particle_size_um'),
            ('operation', 'flow_rate_ml_min'),
        ]
        assert all(
            issue.code is contract.IssueCode.INVALID_NUMBER
            for issue in estimate.issues
        )

    def test_missing_or_malformed_groups_report_every_required_field(self):
        expected_paths = [
            ('column', 'length_mm'),
            ('column', 'id_mm'),
            ('column', 'particle_size_um'),
            ('operation', 'flow_rate_ml_min'),
            ('operation', 'temperature_c'),
        ]
        for column, operation in (
            (None, None),
            ('bad-column', ['bad-operation']),
        ):
            with self.subTest(column=column, operation=operation):
                estimate = estimate_column_pressure(column, operation)

                assert estimate.pressure_bar is None
                assert [issue.path for issue in estimate.issues] == (
                    expected_paths
                )

    def test_contract_helper_uses_existing_column_and_operation_bounds(self):
        column, operation = _valid_inputs()
        assert contract.validate_pressure_inputs(column, operation) == []

        column['length_mm'] = 251
        operation['temperature_c'] = 19
        issues = contract.validate_pressure_inputs(column, operation)
        assert [(issue.path, issue.code) for issue in issues] == [
            (('column', 'length_mm'), contract.IssueCode.MAX_VALUE),
            (('operation', 'temperature_c'), contract.IssueCode.MIN_VALUE),
        ]


class TestPressureEstimateEndpoint(SimpleTestCase):
    """POST /hplc/api/pressure-estimate/ uses the contract-shaped payload."""

    def setUp(self):
        self.client = APIClient()
        self.url = reverse('hplc_simulator:api-pressure-estimate')

    def test_valid_contract_shaped_request_returns_pressure(self):
        response = self.client.post(
            self.url, _valid_payload(), format='json'
        )

        assert response.status_code == 200
        assert response.json() == {'pressure_bar': 120.0}

    def test_out_of_bounds_request_returns_structured_errors(self):
        payload = _valid_payload()
        payload['column']['length_mm'] = 40
        payload['operation']['flow_rate_ml_min'] = 10
        payload['operation']['temperature_c'] = 10

        response = self.client.post(self.url, payload, format='json')

        assert response.status_code == 400
        body = response.json()
        assert set(body) == {'errors'}
        errors = body['errors']
        assert set(errors) == {'column', 'operation'}
        assert errors['column']['length_mm'] == [
            'Ensure this value is greater than or equal to 50.',
        ]
        assert errors['operation']['flow_rate_ml_min'] == [
            'Ensure this value is less than or equal to 5.0.',
        ]
        assert errors['operation']['temperature_c'] == [
            'Ensure this value is greater than or equal to 20.',
        ]

    def test_boolean_request_values_are_rejected_not_coerced(self):
        payload = _valid_payload()
        payload['column']['particle_size_um'] = True
        payload['operation']['temperature_c'] = False

        response = self.client.post(self.url, payload, format='json')

        assert response.status_code == 400
        errors = response.json()['errors']
        assert errors['column']['particle_size_um'] == [
            contract.INVALID_NUMBER_MESSAGE,
        ]
        assert errors['operation']['temperature_c'] == [
            contract.INVALID_NUMBER_MESSAGE,
        ]

    def test_missing_fields_return_field_errors(self):
        payload = {
            'column': {'length_mm': 150},
            'operation': {},
        }

        response = self.client.post(self.url, payload, format='json')

        assert response.status_code == 400
        errors = response.json()['errors']
        assert set(errors['column']) == {'id_mm', 'particle_size_um'}
        assert set(errors['operation']) == {
            'flow_rate_ml_min',
            'temperature_c',
        }
        assert errors['column']['id_mm'] == [
            contract.INVALID_NUMBER_MESSAGE,
        ]

    def test_non_object_request_body_returns_structured_errors(self):
        response = self.client.post(self.url, [], format='json')

        assert response.status_code == 400
        errors = response.json()['errors']
        assert set(errors) == {'column', 'operation'}
        assert set(errors['column']) == {
            'length_mm',
            'id_mm',
            'particle_size_um',
        }
        assert set(errors['operation']) == {
            'flow_rate_ml_min',
            'temperature_c',
        }
