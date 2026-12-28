"""Direct contract tests for the deep Run simulation module.

These tests exercise ``simulate_run`` at its public interface using a real
resolved Level, real request-shape data, the real engine, Scoring, and the
real Result token codec. They never construct an HTTP request, hand-build a
response envelope, or mock internal collaborators.
"""

import pytest
from django.test import TestCase

from hplc_simulator.simulation.run import SimulationOutcome, simulate_run
from hplc_simulator.simulation.scoring import evaluate_run
from hplc_simulator.tokens import SIGNED_FIELDS, verify_result_token
from tests.hplc_simulator.factories import create_simulate_level, simulate_payload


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


class SimulateRunTestCase(TestCase):
    """Shared level and validated request-shape data for direct tests."""

    def setUp(self):
        self.level = create_simulate_level()

    def _simulate(self, **operation_overrides):
        data = simulate_payload(self.level.id)
        data['operation'].update(operation_overrides)
        return simulate_run(self.level, data)

    def _expected_score_result(self, metrics):
        return evaluate_run(
            total_run_time=metrics['total_run_time'],
            min_resolution=metrics['min_resolution'],
            max_pressure_bar=metrics['max_pressure_bar'],
            pressure_limit=self.level.max_pressure_bar,
            base_points=self.level.base_points,
        )


class TestSimulateRunHappyPath(SimulateRunTestCase):
    """A valid Run returns the complete payload from one module call."""

    def test_valid_run_returns_full_response_payload(self):
        # A non-default base-point value proves Scoring receives the level's
        # limits rather than module defaults.
        self.level.base_points = 20000.0
        self.level.save(update_fields=['base_points'])

        outcome = self._simulate()

        assert isinstance(outcome, SimulationOutcome)
        body = outcome.response_data
        assert list(body) == RESPONSE_KEYS

        chromatogram = body['chromatogram']
        assert isinstance(chromatogram['time'], list)
        assert isinstance(chromatogram['signal'], list)
        assert len(chromatogram['time']) > 0
        assert len(chromatogram['signal']) == len(chromatogram['time'])

        peaks = body['peaks']
        assert len(peaks) > 0
        for peak in peaks:
            assert list(peak) == [
                'analyte',
                'retention_time',
                'width',
                'height',
                'area',
            ]
            assert isinstance(peak['analyte'], str)
            assert isinstance(peak['retention_time'], (int, float))

        metrics = body['metrics']
        assert list(metrics) == [
            'total_run_time',
            'max_pressure_bar',
            'min_resolution',
            'critical_pair',
        ]
        assert metrics['total_run_time'] > 0
        assert metrics['max_pressure_bar'] > 0
        assert (
            metrics['critical_pair'] is None
            or isinstance(metrics['critical_pair'], list)
        )

        expected = self._expected_score_result(metrics)
        assert body['score'] == pytest.approx(expected.score)
        assert body['success'] is expected.is_successful
        assert body['overpressure'] is expected.overpressure
        assert body['message'] == expected.message
        assert isinstance(body['score'], (int, float))
        assert body['score'] >= 0
        assert isinstance(body['message'], str)
        assert body['message']


class TestSimulateRunOverpressure(SimulateRunTestCase):
    """Overpressure Runs score zero and stay flagged through Scoring."""

    def test_over_limit_pressure_is_scored_as_overpressure(self):
        # 5 mL/min on the shared 150 x 4.6 mm, 5 um column produces ~600 bar,
        # above the level's 400 bar limit.
        outcome = self._simulate(flow_rate_ml_min=5.0)
        body = outcome.response_data
        metrics = body['metrics']

        assert metrics['max_pressure_bar'] > self.level.max_pressure_bar
        assert body['overpressure'] is True
        assert body['score'] == 0.0
        assert body['success'] is False
        assert 'overpressure' in body['message'].lower()
        assert list(body) == RESPONSE_KEYS

        verified = verify_result_token(body['result_token'])
        assert verified is not None
        assert verified['overpressure'] is True
        assert verified['max_pressure_bar'] == pytest.approx(
            metrics['max_pressure_bar']
        )


class TestSimulateRunResultToken(SimulateRunTestCase):
    """The Result token signs run metrics and the resolved level id."""

    def test_result_token_verifies_to_signed_run_metrics(self):
        outcome = self._simulate()
        body = outcome.response_data
        metrics = body['metrics']

        verified = verify_result_token(body['result_token'])

        assert verified is not None
        assert list(verified) == list(SIGNED_FIELDS)
        assert verified == {
            'level_id': self.level.id,
            'total_run_time': metrics['total_run_time'],
            'max_pressure_bar': metrics['max_pressure_bar'],
            'min_resolution': metrics['min_resolution'],
            'critical_pair': metrics['critical_pair'],
            'overpressure': body['overpressure'],
        }
        assert 'score' not in verified
