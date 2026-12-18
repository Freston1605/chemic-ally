"""Behavioral tests for the single Scoring interface (spec #95, ticket #97).

All assertions go through ``evaluate_run()``. Expected values are worked
examples from the Scoring policy documented in ``SCIENTIFIC_LOGIC.md`` --
never recomputed from internals -- so internal refactors do not break the
suite while policy changes do.
"""

import dataclasses

import pytest

from hplc_simulator.simulation.scoring import ScoreResult, evaluate_run


class TestScoreResultInterface:
    def test_result_exposes_only_public_outcome_fields(self):
        result = evaluate_run(
            total_run_time=10.0,
            min_resolution=2.0,
            max_pressure_bar=150.0,
            pressure_limit=400.0,
            base_points=10000.0,
        )

        assert isinstance(result, ScoreResult)
        assert [field.name for field in dataclasses.fields(ScoreResult)] == [
            'score',
            'is_successful',
            'overpressure',
            'message',
        ]

    def test_default_resolution_target_is_baseline(self):
        result = evaluate_run(
            total_run_time=10.0,
            min_resolution=1.5,
            max_pressure_bar=150.0,
            pressure_limit=400.0,
            base_points=10000.0,
        )

        assert result.is_successful is True
        assert result.overpressure is False
        assert result.score == pytest.approx(1000.0)
        assert result.message == 'Baseline resolution achieved! Rs = 1.50'


class TestScoringFormula:
    def test_faster_run_scores_higher(self):
        slow = evaluate_run(
            total_run_time=20.0,
            min_resolution=2.0,
            max_pressure_bar=150.0,
            pressure_limit=400.0,
            base_points=10000.0,
        )
        fast = evaluate_run(
            total_run_time=10.0,
            min_resolution=2.0,
            max_pressure_bar=150.0,
            pressure_limit=400.0,
            base_points=10000.0,
        )

        assert fast.score > slow.score

    def test_resolution_above_target_earns_bonus(self):
        result = evaluate_run(
            total_run_time=10.0,
            min_resolution=2.0,
            max_pressure_bar=150.0,
            pressure_limit=400.0,
            base_points=10000.0,
        )

        # 10000 / 10 + (2.0 - 1.5) * 10000 * 0.1 = 1000 + 500
        assert result.score == pytest.approx(1500.0)
        assert result.is_successful is True

    def test_pressure_above_eighty_percent_incurs_penalty(self):
        below_threshold = evaluate_run(
            total_run_time=10.0,
            min_resolution=1.5,
            max_pressure_bar=320.0,
            pressure_limit=400.0,
            base_points=10000.0,
        )
        at_threshold = evaluate_run(
            total_run_time=10.0,
            min_resolution=1.5,
            max_pressure_bar=321.0,
            pressure_limit=400.0,
            base_points=10000.0,
        )

        # ratio 320/400 = 0.8 -> no penalty; 10000 / 10 = 1000
        assert below_threshold.score == pytest.approx(1000.0)
        # ratio 0.8025 -> (0.0025) * 10000 * 0.5 = 12.5 penalty
        assert at_threshold.score == pytest.approx(987.5)

    def test_pressure_penalty_worked_example(self):
        result = evaluate_run(
            total_run_time=10.0,
            min_resolution=1.5,
            max_pressure_bar=360.0,
            pressure_limit=400.0,
            base_points=10000.0,
        )

        # 1000 - (0.9 - 0.8) * 10000 * 0.5 = 1000 - 500
        assert result.score == pytest.approx(500.0)

    def test_score_is_clamped_to_zero(self):
        result = evaluate_run(
            total_run_time=100.0,
            min_resolution=1.0,
            max_pressure_bar=399.9,
            pressure_limit=400.0,
            base_points=10000.0,
        )

        assert result.score == 0.0
        assert result.is_successful is False
        assert result.overpressure is False

    def test_success_boundaries_around_resolution_target(self):
        below = evaluate_run(
            total_run_time=10.0,
            min_resolution=1.49,
            max_pressure_bar=150.0,
            pressure_limit=400.0,
            base_points=10000.0,
        )
        at_target = evaluate_run(
            total_run_time=10.0,
            min_resolution=1.5,
            max_pressure_bar=150.0,
            pressure_limit=400.0,
            base_points=10000.0,
        )
        above = evaluate_run(
            total_run_time=10.0,
            min_resolution=1.6,
            max_pressure_bar=150.0,
            pressure_limit=400.0,
            base_points=10000.0,
        )

        assert below.is_successful is False
        assert below.score == pytest.approx(1000.0)
        assert at_target.is_successful is True
        assert at_target.score == pytest.approx(1000.0)
        assert above.is_successful is True
        # (1.6 - 1.5) * 10000 * 0.1 = 100 bonus
        assert above.score == pytest.approx(1100.0)

    def test_resolution_target_can_be_overridden(self):
        below_custom = evaluate_run(
            total_run_time=10.0,
            min_resolution=1.8,
            max_pressure_bar=150.0,
            pressure_limit=400.0,
            base_points=10000.0,
            min_resolution_target=2.0,
        )
        above_custom = evaluate_run(
            total_run_time=10.0,
            min_resolution=2.5,
            max_pressure_bar=150.0,
            pressure_limit=400.0,
            base_points=10000.0,
            min_resolution_target=2.0,
        )

        assert below_custom.is_successful is False
        assert below_custom.score == pytest.approx(1000.0)
        assert '2.0' in below_custom.message

        assert above_custom.is_successful is True
        # 1000 base + (2.5 - 2.0) * 10000 * 0.1 = 1500
        assert above_custom.score == pytest.approx(1500.0)


class TestScoringInvalidAndOverpressurePolicy:
    def test_overpressure_scores_zero_and_reports_limits(self):
        result = evaluate_run(
            total_run_time=10.0,
            min_resolution=2.5,
            max_pressure_bar=500.0,
            pressure_limit=400.0,
            base_points=10000.0,
        )

        assert result.score == 0.0
        assert result.is_successful is False
        assert result.overpressure is True
        assert 'overpressure' in result.message.lower()
        assert '500' in result.message
        assert '400' in result.message

    def test_overpressure_takes_precedence_over_invalid_run_time(self):
        result = evaluate_run(
            total_run_time=0.0,
            min_resolution=2.5,
            max_pressure_bar=500.0,
            pressure_limit=400.0,
            base_points=10000.0,
        )

        assert result.score == 0.0
        assert result.is_successful is False
        assert result.overpressure is True
        assert 'overpressure' in result.message.lower()

    @pytest.mark.parametrize('total_run_time', [0.0, -5.0])
    def test_non_positive_run_time_scores_zero(self, total_run_time):
        result = evaluate_run(
            total_run_time=total_run_time,
            min_resolution=2.5,
            max_pressure_bar=150.0,
            pressure_limit=400.0,
            base_points=10000.0,
        )

        assert result.score == 0.0
        assert result.is_successful is False
        assert result.overpressure is False
        assert result.message
        assert 'invalid' in result.message.lower()


class TestScoringMessages:
    def test_excellent_separation_message(self):
        result = evaluate_run(
            total_run_time=10.0,
            min_resolution=2.0,
            max_pressure_bar=150.0,
            pressure_limit=400.0,
            base_points=10000.0,
        )

        assert result.is_successful is True
        assert 'excellent separation' in result.message.lower()
        assert '2.00' in result.message

    def test_baseline_separation_message(self):
        result = evaluate_run(
            total_run_time=10.0,
            min_resolution=1.8,
            max_pressure_bar=150.0,
            pressure_limit=400.0,
            base_points=10000.0,
        )

        assert result.is_successful is True
        assert 'baseline resolution achieved' in result.message.lower()
        assert '1.80' in result.message

    def test_near_limit_pressure_message_for_unsuccessful_run(self):
        result = evaluate_run(
            total_run_time=10.0,
            min_resolution=1.0,
            max_pressure_bar=380.0,
            pressure_limit=400.0,
            base_points=10000.0,
        )

        assert result.is_successful is False
        assert 'near pressure limit' in result.message.lower()
        assert '95%' in result.message

    def test_insufficient_resolution_message_shows_target(self):
        result = evaluate_run(
            total_run_time=10.0,
            min_resolution=1.0,
            max_pressure_bar=150.0,
            pressure_limit=400.0,
            base_points=10000.0,
        )

        assert result.is_successful is False
        assert 'insufficient resolution' in result.message.lower()
        assert '1.5' in result.message

    @pytest.mark.parametrize(
        'kwargs',
        [
            dict(
                total_run_time=10.0,
                min_resolution=2.5,
                max_pressure_bar=150.0,
            ),
            dict(
                total_run_time=10.0,
                min_resolution=1.8,
                max_pressure_bar=150.0,
            ),
            dict(
                total_run_time=10.0,
                min_resolution=1.0,
                max_pressure_bar=380.0,
            ),
            dict(
                total_run_time=10.0,
                min_resolution=1.0,
                max_pressure_bar=150.0,
            ),
            dict(
                total_run_time=10.0,
                min_resolution=2.0,
                max_pressure_bar=500.0,
            ),
            dict(
                total_run_time=0.0,
                min_resolution=2.0,
                max_pressure_bar=150.0,
            ),
        ],
    )
    def test_every_outcome_has_a_non_empty_message(self, kwargs):
        result = evaluate_run(
            pressure_limit=400.0,
            base_points=10000.0,
            **kwargs,
        )

        assert isinstance(result.message, str)
        assert result.message.strip()
