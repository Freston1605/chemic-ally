"""Behavioral tests for the single Scoring interface (spec #95, ticket #97).

All assertions go through ``evaluate_run()``. Expected values are worked
examples from the Scoring policy documented in ``SCIENTIFIC_LOGIC.md`` --
never recomputed from internals -- so internal refactors do not break the
suite while policy changes do.
"""

import dataclasses

from django.test import SimpleTestCase

from hplc_simulator.simulation.scoring import ScoreResult, evaluate_run

DEFAULT_PRESSURE_LIMIT = 400.0
DEFAULT_BASE_POINTS = 10000.0


def _evaluate(
    total_run_time=10.0,
    min_resolution=1.5,
    max_pressure_bar=150.0,
    pressure_limit=DEFAULT_PRESSURE_LIMIT,
    base_points=DEFAULT_BASE_POINTS,
    min_resolution_target=1.5,
):
    """Call the real ``evaluate_run()`` seam with common test defaults."""
    return evaluate_run(
        total_run_time=total_run_time,
        min_resolution=min_resolution,
        max_pressure_bar=max_pressure_bar,
        pressure_limit=pressure_limit,
        base_points=base_points,
        min_resolution_target=min_resolution_target,
    )


class TestScoreResultInterface(SimpleTestCase):
    def test_result_exposes_only_public_outcome_fields(self):
        result = _evaluate(min_resolution=2.0)

        self.assertIsInstance(result, ScoreResult)
        self.assertEqual(
            [field.name for field in dataclasses.fields(ScoreResult)],
            ['score', 'is_successful', 'overpressure', 'message'],
        )

    def test_default_resolution_target_is_baseline(self):
        result = _evaluate(min_resolution=1.5)

        self.assertIs(result.is_successful, True)
        self.assertIs(result.overpressure, False)
        self.assertAlmostEqual(result.score, 1000.0)
        self.assertEqual(
            result.message, 'Baseline resolution achieved! Rs = 1.50'
        )


class TestScoringFormula(SimpleTestCase):
    def test_faster_run_scores_higher(self):
        slow = _evaluate(total_run_time=20.0, min_resolution=2.0)
        fast = _evaluate(total_run_time=10.0, min_resolution=2.0)

        self.assertGreater(fast.score, slow.score)

    def test_resolution_above_target_earns_bonus(self):
        result = _evaluate(min_resolution=2.0)

        # 10000 / 10 + (2.0 - 1.5) * 10000 * 0.1 = 1000 + 500
        self.assertAlmostEqual(result.score, 1500.0)
        self.assertIs(result.is_successful, True)

    def test_pressure_above_eighty_percent_incurs_penalty(self):
        below_threshold = _evaluate(max_pressure_bar=320.0)
        at_threshold = _evaluate(max_pressure_bar=321.0)

        # ratio 320/400 = 0.8 -> no penalty; 10000 / 10 = 1000
        self.assertAlmostEqual(below_threshold.score, 1000.0)
        # ratio 0.8025 -> (0.0025) * 10000 * 0.5 = 12.5 penalty
        self.assertAlmostEqual(at_threshold.score, 987.5)

    def test_pressure_penalty_worked_example(self):
        result = _evaluate(max_pressure_bar=360.0)

        # 1000 - (0.9 - 0.8) * 10000 * 0.5 = 1000 - 500
        self.assertAlmostEqual(result.score, 500.0)

    def test_score_is_clamped_to_zero(self):
        result = _evaluate(
            total_run_time=100.0,
            min_resolution=1.0,
            max_pressure_bar=399.9,
        )

        self.assertEqual(result.score, 0.0)
        self.assertIs(result.is_successful, False)
        self.assertIs(result.overpressure, False)

    def test_success_boundaries_around_resolution_target(self):
        below = _evaluate(min_resolution=1.49)
        at_target = _evaluate(min_resolution=1.5)
        above = _evaluate(min_resolution=1.6)

        self.assertIs(below.is_successful, False)
        self.assertAlmostEqual(below.score, 1000.0)
        self.assertIs(at_target.is_successful, True)
        self.assertAlmostEqual(at_target.score, 1000.0)
        self.assertIs(above.is_successful, True)
        # (1.6 - 1.5) * 10000 * 0.1 = 100 bonus
        self.assertAlmostEqual(above.score, 1100.0)

    def test_resolution_target_can_be_overridden(self):
        below_custom = _evaluate(
            min_resolution=1.8,
            min_resolution_target=2.0,
        )
        above_custom = _evaluate(
            min_resolution=2.5,
            min_resolution_target=2.0,
        )

        self.assertIs(below_custom.is_successful, False)
        self.assertAlmostEqual(below_custom.score, 1000.0)
        self.assertIn('2.0', below_custom.message)

        self.assertIs(above_custom.is_successful, True)
        # 1000 base + (2.5 - 2.0) * 10000 * 0.1 = 1500
        self.assertAlmostEqual(above_custom.score, 1500.0)


class TestScoringInvalidAndOverpressurePolicy(SimpleTestCase):
    def test_overpressure_scores_zero_and_reports_limits(self):
        result = _evaluate(
            min_resolution=2.5,
            max_pressure_bar=500.0,
        )

        self.assertEqual(result.score, 0.0)
        self.assertIs(result.is_successful, False)
        self.assertIs(result.overpressure, True)
        self.assertIn('overpressure', result.message.lower())
        self.assertIn('500', result.message)
        self.assertIn('400', result.message)

    def test_overpressure_takes_precedence_over_invalid_run_time(self):
        result = _evaluate(
            total_run_time=0.0,
            min_resolution=2.5,
            max_pressure_bar=500.0,
        )

        self.assertEqual(result.score, 0.0)
        self.assertIs(result.is_successful, False)
        self.assertIs(result.overpressure, True)
        self.assertIn('overpressure', result.message.lower())

    def test_non_positive_run_time_scores_zero(self):
        for total_run_time in (0.0, -5.0):
            with self.subTest(total_run_time=total_run_time):
                result = _evaluate(
                    total_run_time=total_run_time,
                    min_resolution=2.5,
                )

                self.assertEqual(result.score, 0.0)
                self.assertIs(result.is_successful, False)
                self.assertIs(result.overpressure, False)
                self.assertTrue(result.message)
                self.assertIn('invalid', result.message.lower())


class TestScoringMessages(SimpleTestCase):
    def test_excellent_separation_message(self):
        result = _evaluate(min_resolution=2.0)

        self.assertIs(result.is_successful, True)
        self.assertIn('excellent separation', result.message.lower())
        self.assertIn('2.00', result.message)

    def test_baseline_separation_message(self):
        result = _evaluate(min_resolution=1.8)

        self.assertIs(result.is_successful, True)
        self.assertIn('baseline resolution achieved', result.message.lower())
        self.assertIn('1.80', result.message)

    def test_near_limit_pressure_message_for_unsuccessful_run(self):
        result = _evaluate(
            min_resolution=1.0,
            max_pressure_bar=380.0,
        )

        self.assertIs(result.is_successful, False)
        self.assertIn('near pressure limit', result.message.lower())
        self.assertIn('95%', result.message)

    def test_insufficient_resolution_message_shows_target(self):
        result = _evaluate(
            min_resolution=1.0,
            max_pressure_bar=150.0,
        )

        self.assertIs(result.is_successful, False)
        self.assertIn('insufficient resolution', result.message.lower())
        self.assertIn('1.5', result.message)

    def test_every_outcome_has_a_non_empty_message(self):
        outcome_cases = (
            {
                'total_run_time': 10.0,
                'min_resolution': 2.5,
                'max_pressure_bar': 150.0,
            },
            {
                'total_run_time': 10.0,
                'min_resolution': 1.8,
                'max_pressure_bar': 150.0,
            },
            {
                'total_run_time': 10.0,
                'min_resolution': 1.0,
                'max_pressure_bar': 380.0,
            },
            {
                'total_run_time': 10.0,
                'min_resolution': 1.0,
                'max_pressure_bar': 150.0,
            },
            {
                'total_run_time': 10.0,
                'min_resolution': 2.0,
                'max_pressure_bar': 500.0,
            },
            {
                'total_run_time': 0.0,
                'min_resolution': 2.0,
                'max_pressure_bar': 150.0,
            },
        )
        for case in outcome_cases:
            with self.subTest(**case):
                result = _evaluate(**case)

                self.assertIsInstance(result.message, str)
                self.assertTrue(result.message.strip())
