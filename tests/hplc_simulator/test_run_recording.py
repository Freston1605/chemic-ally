"""Direct contract tests for the deep Run recording module.

These tests exercise ``record_run`` at its public interface using the real
test database and the real Result token codec. They never import private
helpers or mock ORM/module internals.
"""

from typing import Any, cast

from django.db import OperationalError, connection, transaction
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from rest_framework.test import APIClient

from hplc_simulator.models import Level, LevelProgress, UserScore
from hplc_simulator.run_recording import (
    InvalidInput,
    LevelNotFound,
    Recorded,
    Rejected,
    record_run,
)
from hplc_simulator.simulation.scoring import evaluate_run
from hplc_simulator.tokens import (
    hash_result_token,
    sign_result_token,
)


def _create_level(
    name='API Level',
    slug='api-level',
    max_pressure_bar=400.0,
    base_points=10000.0,
    is_active=True,
):
    return Level.objects.create(
        name=name,
        slug=slug,
        description='Level used by Run recording tests',
        difficulty='beginner',
        available_columns=['C18'],
        max_pressure_bar=max_pressure_bar,
        base_points=base_points,
        is_active=is_active,
    )


def _payload(level, **overrides):
    payload = {
        'level_id': level.id,
        'total_run_time': 24.5,
        'max_pressure_bar': 120.0,
        'min_resolution': 1.8,
        'critical_pair': ['Caffeine', 'Acetaminophen'],
        'overpressure': False,
    }
    payload.update(overrides)
    return payload


def _token(level, **overrides):
    return sign_result_token(_payload(level, **overrides))


def _body(level, token, **overrides):
    body = {
        'level_id': level.id,
        'result_token': token,
        'score': 8500.0,
        'total_run_time': 24.5,
        'min_resolution': 1.8,
        'max_pressure_bar': 120.0,
        'is_successful': True,
        'overpressure': False,
        'mobile_phase': {
            'start_b': 5,
            'end_b': 95,
            'ramp_time': 20,
            'ph': 3.0,
            'is_gradient': True,
        },
        'column_config': {
            'chemistry': 'C18',
            'length_mm': 150,
            'id_mm': 4.6,
            'particle_size_um': 5.0,
        },
        'operation_config': {
            'flow_rate_ml_min': 1.0,
            'temperature_c': 30,
            'injection_volume_ul': 10,
        },
    }
    body.update(overrides)
    return body


def _record(
    level,
    session_key='session-test',
    *,
    payload_overrides=None,
    body_overrides=None,
    body=None
):
    """Call ``record_run`` with a valid Run body plus optional overrides.

    Args:
        level: Level used to mint the token and default body.
        session_key: Non-empty session key string or deferred provider.
        payload_overrides: Overrides applied to both the signed payload and
            the submitted body.
        body_overrides: Overrides applied only to the submitted body.
        body: Explicit submitted body; skips token/body construction.

    Returns:
        The ``RunRecordingOutcome`` returned by ``record_run``.
    """
    if body is None:
        signed_overrides = payload_overrides or {}
        token = _token(level, **signed_overrides)
        body = _body(
            level,
            token,
            **{**signed_overrides, **(body_overrides or {})},
        )
    return record_run(body, session_key)


def _server_score(level, **metrics):
    values = {
        'total_run_time': 24.5,
        'min_resolution': 1.8,
        'max_pressure_bar': 120.0,
    }
    values.update(metrics)
    return evaluate_run(
        total_run_time=values['total_run_time'],
        min_resolution=values['min_resolution'],
        max_pressure_bar=values['max_pressure_bar'],
        pressure_limit=level.max_pressure_bar,
        base_points=level.base_points,
    )


class RunRecordingTestCase(TestCase):
    """Shared fixtures and database assertions for recording tests."""

    @classmethod
    def setUpTestData(cls):
        cls.api_level = _create_level()
        cls.other_level = _create_level(
            name='Other API Level',
            slug='other-api-level',
        )
        cls.inactive_level = _create_level(
            name='Inactive API Level',
            slug='inactive-api-level',
            is_active=False,
        )

    def assert_nothing_written(self):
        """Assert that no score or progress rows were persisted."""
        self.assertEqual(UserScore.objects.count(), 0)
        self.assertEqual(LevelProgress.objects.count(), 0)

    def _recording_provider(self, session_key='session-provider'):
        """Build a deferred session-key provider and its invocation log."""
        calls = []

        def provide_session_key() -> str:
            calls.append('called')
            return session_key

        return provide_session_key, calls


class TestRecordedOutcome(RunRecordingTestCase):
    """Accepted Runs persist scores and progress with server-computed results."""

    def test_valid_signed_run_is_recorded_with_metadata_and_progress(self):
        """A valid signed Run is stored with metadata and progress."""

        token = _token(self.api_level)
        body = _body(self.api_level, token)

        outcome = record_run(body, 'session-recorded')
        self.assertIsInstance(outcome, Recorded)
        recorded = cast(Recorded, outcome)
        self.assertIsInstance(recorded.score_id, int)
        record = UserScore.objects.get(id=recorded.score_id)
        expected = _server_score(self.api_level)
        self.assertEqual(record.level_id, self.api_level.id)
        self.assertEqual(record.session_key, 'session-recorded')
        self.assertEqual(record.mobile_phase, body['mobile_phase'])
        self.assertEqual(record.column_config, body['column_config'])
        self.assertEqual(record.operation_config, body['operation_config'])
        self.assertAlmostEqual(record.total_run_time, 24.5)
        self.assertAlmostEqual(record.max_pressure_bar, 120.0)
        self.assertAlmostEqual(record.min_resolution, 1.8)
        self.assertEqual(
            record.critical_pair, ['Caffeine', 'Acetaminophen']
        )
        self.assertAlmostEqual(record.score, expected.score)
        self.assertIs(record.is_successful, expected.is_successful)
        self.assertIs(record.overpressure, expected.overpressure)
        self.assertEqual(
            record.result_token_hash, hash_result_token(token)
        )

        progress = LevelProgress.objects.get(
            level=self.api_level, session_key='session-recorded'
        )
        self.assertEqual(progress.attempts, 1)
        self.assertAlmostEqual(progress.best_score, expected.score)
        self.assertAlmostEqual(progress.best_resolution, 1.8)
        self.assertAlmostEqual(progress.best_run_time, 24.5)
        self.assertIs(progress.completed, expected.is_successful)

    def test_empty_session_key_is_a_programming_error(self):
        """An empty session key is rejected as a programming error."""

        body = _body(self.api_level, _token(self.api_level))
        with self.assertRaises(ValueError):
            record_run(body, '')

    def test_non_string_session_key_is_a_programming_error(self):
        """A direct non-string, non-callable session key is rejected."""

        body = _body(self.api_level, _token(self.api_level))
        for invalid_key in (None, 123, ['session-key']):
            with self.subTest(invalid_key=invalid_key):
                non_string_key: Any = invalid_key
                with self.assertRaises(ValueError):
                    record_run(body, non_string_key)
        self.assert_nothing_written()

    def test_legacy_client_fields_are_accepted_and_ignored(self):
        """Legacy client-supplied score and flags are ignored."""

        outcome = _record(
            self.api_level,
            'session-legacy',
            payload_overrides={
                'total_run_time': 30.0,
                'min_resolution': 1.2,
            },
            body_overrides={
                'score': 9_999_999.0,
                'is_successful': True,
                'overpressure': True,
            },
        )

        self.assertIsInstance(outcome, Recorded)
        record = UserScore.objects.get(id=outcome.score_id)
        expected = _server_score(
            self.api_level, total_run_time=30.0, min_resolution=1.2
        )
        self.assertIs(expected.is_successful, False)
        self.assertAlmostEqual(record.score, expected.score)
        self.assertNotAlmostEqual(record.score, 9_999_999.0)
        self.assertIs(record.is_successful, False)
        self.assertIs(record.overpressure, False)
        progress = LevelProgress.objects.get(
            level=self.api_level, session_key='session-legacy'
        )
        self.assertIs(progress.completed, False)

    def test_within_limit_overpressure_flag_is_recomputed_by_scoring(self):
        """The recorded overpressure flag comes from Scoring, not the token."""

        outcome = _record(
            self.api_level,
            'session-within-limit-overpressure',
            payload_overrides={'overpressure': True},
        )

        self.assertIsInstance(outcome, Recorded)
        record = UserScore.objects.get(id=outcome.score_id)
        expected = _server_score(self.api_level)
        self.assertIs(expected.overpressure, False)
        self.assertIs(record.overpressure, expected.overpressure)
        progress = LevelProgress.objects.get(
            level=self.api_level,
            session_key='session-within-limit-overpressure',
        )
        self.assertEqual(progress.attempts, 1)

    def test_null_critical_pair_is_recorded(self):
        """A null critical pair is accepted and persisted."""

        outcome = _record(
            self.api_level,
            'session-no-critical-pair',
            payload_overrides={'critical_pair': None},
        )

        self.assertIsInstance(outcome, Recorded)
        record = UserScore.objects.get(id=outcome.score_id)
        self.assertIsNone(record.critical_pair)

    def test_incomplete_critical_pairs_are_recorded(self):
        """Existing acceptance of short critical pairs is preserved."""

        for index, critical_pair in enumerate(([], ['Caffeine'])):
            with self.subTest(critical_pair=critical_pair):
                outcome = _record(
                    self.api_level,
                    f'session-incomplete-pair-{index}',
                    payload_overrides={'critical_pair': critical_pair},
                )
                self.assertIsInstance(outcome, Recorded)
                record = UserScore.objects.get(id=outcome.score_id)
                self.assertEqual(record.critical_pair, critical_pair)

    def test_boolean_signed_metric_is_recorded_as_number(self):
        """Existing numeric treatment of booleans is preserved."""

        outcome = _record(
            self.api_level,
            'session-boolean-metric',
            payload_overrides={'total_run_time': True},
        )
        self.assertIsInstance(outcome, Recorded)
        record = UserScore.objects.get(id=outcome.score_id)
        self.assertAlmostEqual(record.total_run_time, 1.0)


class TestRejectedOutcomes(RunRecordingTestCase):
    """Uniform non-disclosing rejections for invalid tokens and metrics."""

    def test_garbage_token_is_rejected(self):
        """A non-token string is uniformly rejected."""

        body = _body(self.api_level, 'not-a-real-token')
        outcome = record_run(body, 'session-garbage-token')
        self.assertIsInstance(outcome, Rejected)
        self.assert_nothing_written()

    def test_missing_token_is_rejected(self):
        """A missing Result token is uniformly rejected."""

        body = _body(self.api_level, '')
        del body['result_token']
        outcome = record_run(body, 'session-missing-token')
        self.assertIsInstance(outcome, Rejected)
        self.assert_nothing_written()

    def test_non_mapping_body_is_rejected(self):
        """A non-mapping body is uniformly rejected without database access."""

        outcome = record_run(['not', 'a', 'mapping'], 'session-list-body')
        self.assertIsInstance(outcome, Rejected)
        self.assert_nothing_written()

    def test_tampered_token_is_rejected(self):
        """A tampered Result token is uniformly rejected."""

        token = _token(self.api_level)
        index = len(token) - 6
        replacement = 'A' if token[index] != 'A' else 'B'
        tampered = token[:index] + replacement + token[index + 1:]
        outcome = record_run(
            _body(self.api_level, tampered), 'session-tampered'
        )
        self.assertIsInstance(outcome, Rejected)
        self.assert_nothing_written()

    def test_expired_token_is_rejected(self):
        """An expired Result token is uniformly rejected."""

        with override_settings(SCORE_TOKEN_MAX_AGE_SECONDS=-1):
            outcome = _record(
                self.api_level, 'session-expired'
            )
        self.assertIsInstance(outcome, Rejected)
        self.assert_nothing_written()

    def test_malformed_level_id_is_rejected(self):
        """Missing or non-integer level ids are uniformly rejected."""

        for raw_level_id in (None, '', 'abc', []):
            with self.subTest(raw_level_id=raw_level_id):
                outcome = _record(
                    self.api_level,
                    'session-bad-level',
                    body_overrides={'level_id': raw_level_id},
                )
                self.assertIsInstance(outcome, Rejected)
                self.assert_nothing_written()

    def test_level_id_disagreement_is_rejected(self):
        """A submitted level mismatch is uniformly rejected."""

        outcome = _record(
            self.api_level,
            'session-level-mismatch',
            body_overrides={'level_id': self.other_level.id},
        )
        self.assertIsInstance(outcome, Rejected)
        self.assert_nothing_written()

    def test_signed_out_of_range_metrics_are_rejected(self):
        """Physically impossible signed metrics are rejected."""

        cases = (
            {'total_run_time': 0.0},
            {'total_run_time': -5.0},
            {'min_resolution': -0.5},
            {'max_pressure_bar': -1.0},
            {'max_pressure_bar': 900.0},
            {'max_pressure_bar': 900.0, 'overpressure': True},
            {'critical_pair': ['a', 'b', 'c']},
            {'critical_pair': 'not-a-list'},
            {'critical_pair': [1, 2]},
        )
        for overrides in cases:
            with self.subTest(overrides=overrides):
                outcome = _record(
                    self.api_level,
                    'session-out-of-range',
                    payload_overrides=overrides,
                )
                self.assertIsInstance(outcome, Rejected)
                self.assert_nothing_written()

    def test_signed_over_limit_pressure_without_flag_is_rejected(self):
        """Over-limit pressure is rejected without a flag."""

        outcome = _record(
            self.api_level,
            'session-overpressure',
            payload_overrides={
                'max_pressure_bar': 500.0,
                'overpressure': False,
            },
        )
        self.assertIsInstance(outcome, Rejected)
        self.assert_nothing_written()

    def test_signed_over_limit_pressure_with_flag_is_rejected(self):
        """A flag cannot launder over-limit pressure."""

        outcome = _record(
            self.api_level,
            'session-overpressure-flagged',
            payload_overrides={
                'max_pressure_bar': 500.0,
                'overpressure': True,
            },
        )
        self.assertIsInstance(outcome, Rejected)
        self.assert_nothing_written()


class TestLevelNotFoundOutcomes(RunRecordingTestCase):
    """Unknown or inactive levels produce the not-found outcome."""

    def test_unknown_level_returns_level_not_found(self):
        """An unknown level produces the not-found outcome."""

        unknown_id = 999999
        outcome = _record(
            self.api_level,
            'session-unknown-level',
            payload_overrides={'level_id': unknown_id},
        )
        self.assertIsInstance(outcome, LevelNotFound)
        self.assert_nothing_written()

    def test_inactive_level_returns_level_not_found(self):
        """An inactive level produces the not-found outcome."""

        outcome = _record(
            self.inactive_level, 'session-inactive-level'
        )
        self.assertIsInstance(outcome, LevelNotFound)
        self.assert_nothing_written()


class TestInvalidInputOutcomes(RunRecordingTestCase):
    """Request-shape and model validation failures produce invalid input."""

    def test_missing_required_field_returns_invalid_input(self):
        """A missing request field returns validation errors."""

        token = _token(self.api_level)
        body = _body(self.api_level, token)
        del body['mobile_phase']
        outcome = record_run(body, 'session-missing-field')
        self.assertIsInstance(outcome, InvalidInput)
        invalid = cast(InvalidInput, outcome)
        self.assertIn('mobile_phase', invalid.errors)
        self.assert_nothing_written()

    def test_model_clean_failure_returns_invalid_input(self):
        """A model clean failure returns validation errors."""

        outcome = _record(
            self.api_level,
            'session-model-invalid',
            body_overrides={
                'operation_config': {
                    'flow_rate_ml_min': 0.0,
                    'temperature_c': 30,
                    'injection_volume_ul': 10,
                },
            },
        )
        self.assertIsInstance(outcome, InvalidInput)
        self.assertIn('operation_config', outcome.errors)
        self.assert_nothing_written()


class TestCheckPrecedence(RunRecordingTestCase):
    """Validation and persistence checks run in strict order."""

    def test_invalid_token_beats_missing_fields(self):
        """Token verification precedes request-shape validation."""

        outcome = record_run(
            {'level_id': 'not-an-int'}, 'session-precedence-token'
        )
        self.assertIsInstance(outcome, Rejected)
        self.assertNotIsInstance(outcome, InvalidInput)

    def test_level_mismatch_beats_missing_fields(self):
        """Level comparison precedes request-shape validation."""

        token = _token(self.api_level)
        outcome = record_run(
            {
                'level_id': self.other_level.id,
                'result_token': token,
            },
            'session-precedence-mismatch',
        )
        self.assertIsInstance(outcome, Rejected)
        self.assertNotIsInstance(outcome, InvalidInput)

    def test_range_rejection_beats_missing_fields(self):
        """Range checks precede request-shape validation."""

        token = _token(self.api_level, total_run_time=0.0)
        outcome = record_run(
            {'level_id': self.api_level.id, 'result_token': token},
            'session-precedence-range',
        )
        self.assertIsInstance(outcome, Rejected)
        self.assertNotIsInstance(outcome, InvalidInput)
        self.assert_nothing_written()

    def test_level_lookup_beats_range_check(self):
        """Level lookup precedes signed-metric range checks."""

        unknown_id = 999999
        token = _token(
            self.api_level, level_id=unknown_id, total_run_time=0.0
        )
        outcome = record_run(
            {'level_id': unknown_id, 'result_token': token},
            'session-precedence-level',
        )
        self.assertIsInstance(outcome, LevelNotFound)
        self.assert_nothing_written()


class TestReplayAndProgressAggregation(RunRecordingTestCase):
    """Replay protection and per-session progress aggregation."""

    def test_replaying_the_same_token_is_rejected(self):
        """Re-submitting the same Result token is rejected."""

        token = _token(self.api_level)
        body = _body(self.api_level, token)
        first = record_run(body, 'session-replay')
        self.assertIsInstance(first, Recorded)

        replay = record_run(body, 'session-replay')

        self.assertIsInstance(replay, Rejected)
        self.assertEqual(UserScore.objects.count(), 1)
        progress = LevelProgress.objects.get(
            level=self.api_level, session_key='session-replay'
        )
        self.assertEqual(progress.attempts, 1)

    def test_progress_aggregates_best_values_across_runs(self):
        """Progress increments attempts and keeps best values."""

        session_key = 'session-progress'
        outcomes = [
            _record(self.api_level, session_key),
        ]
        outcomes.append(
            _record(
                self.api_level,
                session_key,
                payload_overrides={
                    'total_run_time': 50.0,
                    'min_resolution': 1.6,
                },
            )
        )
        outcomes.append(
            _record(
                self.api_level,
                session_key,
                payload_overrides={
                    'total_run_time': 5.0,
                    'min_resolution': 1.0,
                },
            )
        )
        outcomes.append(
            _record(
                self.api_level,
                session_key,
                payload_overrides={
                    'total_run_time': 20.0,
                    'min_resolution': 2.0,
                },
            )
        )
        for outcome in outcomes:
            self.assertIsInstance(outcome, Recorded)

        progress = LevelProgress.objects.get(
            level=self.api_level, session_key=session_key
        )
        expected = _server_score(
            self.api_level, total_run_time=5.0, min_resolution=1.0
        )
        self.assertEqual(progress.attempts, 4)
        self.assertAlmostEqual(progress.best_score, expected.score)
        self.assertAlmostEqual(progress.best_resolution, 2.0)
        self.assertAlmostEqual(progress.best_run_time, 20.0)
        self.assertIs(progress.completed, True)

    def test_progress_is_scoped_to_session(self):
        """Progress rows stay scoped to their session."""

        first = _record(self.api_level, 'session-progress-a')
        second = _record(self.api_level, 'session-progress-b')
        self.assertIsInstance(first, Recorded)
        self.assertIsInstance(second, Recorded)

        self.assertEqual(
            LevelProgress.objects.filter(level=self.api_level).count(), 2
        )
        progress_a = LevelProgress.objects.get(
            level=self.api_level, session_key='session-progress-a'
        )
        progress_b = LevelProgress.objects.get(
            level=self.api_level, session_key='session-progress-b'
        )
        self.assertEqual(progress_a.attempts, 1)
        self.assertEqual(progress_b.attempts, 1)


class TestDeferredSessionKeyProvider(RunRecordingTestCase):
    """A deferred session-key provider runs only at the persistence stage."""

    def test_provider_is_invoked_for_accepted_run_and_persists_key(self):
        """An accepted Run invokes the provider and persists the returned key."""

        provider, calls = self._recording_provider('session-provider')

        outcome = _record(self.api_level, provider)

        self.assertIsInstance(outcome, Recorded)
        self.assertEqual(calls, ['called'])
        record = UserScore.objects.get(id=outcome.score_id)
        self.assertEqual(record.session_key, 'session-provider')
        progress = LevelProgress.objects.get(
            level=self.api_level, session_key='session-provider'
        )
        self.assertEqual(progress.attempts, 1)

    def test_provider_is_not_invoked_for_invalid_token(self):
        """Invalid Result tokens are rejected before the provider runs."""

        provider, calls = self._recording_provider()
        body = _body(self.api_level, 'not-a-real-token')

        outcome = record_run(body, provider)

        self.assertIsInstance(outcome, Rejected)
        self.assertEqual(calls, [])
        self.assert_nothing_written()

    def test_provider_is_not_invoked_for_expired_token(self):
        """Expired Result tokens are rejected before the provider runs."""

        provider, calls = self._recording_provider()
        token = _token(self.api_level)
        with override_settings(SCORE_TOKEN_MAX_AGE_SECONDS=-1):
            outcome = record_run(_body(self.api_level, token), provider)

        self.assertIsInstance(outcome, Rejected)
        self.assertEqual(calls, [])
        self.assert_nothing_written()

    def test_provider_is_not_invoked_for_missing_or_malformed_level_id(self):
        """Missing or malformed submitted level ids reject before the provider."""

        token = _token(self.api_level)
        valid_body = _body(self.api_level, token)
        missing_level_body = dict(valid_body)
        del missing_level_body['level_id']
        bodies = [missing_level_body]
        for raw_level_id in (None, '', 'abc'):
            bodies.append({**valid_body, 'level_id': raw_level_id})
        for body in bodies:
            with self.subTest(body=body):
                provider, calls = self._recording_provider()
                outcome = record_run(body, provider)
                self.assertIsInstance(outcome, Rejected)
                self.assertEqual(calls, [])
        self.assert_nothing_written()

    def test_provider_is_not_invoked_for_level_id_mismatch(self):
        """A submitted level mismatch rejects before the provider."""

        provider, calls = self._recording_provider()

        outcome = _record(
            self.api_level,
            provider,
            body_overrides={'level_id': self.other_level.id},
        )

        self.assertIsInstance(outcome, Rejected)
        self.assertEqual(calls, [])
        self.assert_nothing_written()

    def test_provider_is_not_invoked_for_unknown_level(self):
        """An unknown level returns not-found before the provider."""

        provider, calls = self._recording_provider()

        outcome = _record(
            self.api_level,
            provider,
            payload_overrides={'level_id': 999999},
        )

        self.assertIsInstance(outcome, LevelNotFound)
        self.assertEqual(calls, [])
        self.assert_nothing_written()

    def test_provider_is_not_invoked_for_inactive_level(self):
        """An inactive level returns not-found before the provider."""

        provider, calls = self._recording_provider()

        outcome = _record(self.inactive_level, provider)

        self.assertIsInstance(outcome, LevelNotFound)
        self.assertEqual(calls, [])
        self.assert_nothing_written()

    def test_provider_is_not_invoked_for_range_rejection(self):
        """Signed-metric range rejections happen before the provider."""

        cases = (
            {'total_run_time': 0.0},
            {'max_pressure_bar': 900.0},
        )
        for payload_overrides in cases:
            with self.subTest(payload_overrides=payload_overrides):
                provider, calls = self._recording_provider()
                outcome = _record(
                    self.api_level,
                    provider,
                    payload_overrides=payload_overrides,
                )
                self.assertIsInstance(outcome, Rejected)
                self.assertEqual(calls, [])
        self.assert_nothing_written()

    def test_provider_is_not_invoked_for_serializer_invalid_input(self):
        """Serializer validation failures happen before the provider."""

        provider, calls = self._recording_provider()
        token = _token(self.api_level)
        body = _body(self.api_level, token)
        del body['mobile_phase']

        outcome = record_run(body, provider)

        self.assertIsInstance(outcome, InvalidInput)
        invalid = cast(InvalidInput, outcome)
        self.assertIn('mobile_phase', invalid.errors)
        self.assertEqual(calls, [])
        self.assert_nothing_written()

    def test_provider_is_invoked_before_replay_rejection(self):
        """The provider runs before the replay check rejects a token."""

        provider, calls = self._recording_provider()
        token = _token(self.api_level)
        body = _body(self.api_level, token)
        first = record_run(body, 'session-replay-first')
        self.assertIsInstance(first, Recorded)

        replay = record_run(body, provider)

        self.assertIsInstance(replay, Rejected)
        self.assertEqual(calls, ['called'])
        self.assertEqual(UserScore.objects.count(), 1)

    def test_provider_is_invoked_before_model_validation_failure(self):
        """The provider runs before stored-score model validation rejects."""

        provider, calls = self._recording_provider()

        outcome = _record(
            self.api_level,
            provider,
            body_overrides={
                'operation_config': {
                    'flow_rate_ml_min': 0.0,
                    'temperature_c': 30,
                    'injection_volume_ul': 10,
                },
            },
        )

        self.assertIsInstance(outcome, InvalidInput)
        self.assertIn('operation_config', outcome.errors)
        self.assertEqual(calls, ['called'])
        self.assert_nothing_written()

    def test_provider_returning_none_yields_invalid_input(self):
        """A provider returning None reproduces legacy signed-cookie validation."""

        token = _token(self.api_level)
        body = _body(self.api_level, token)

        def provider() -> None:
            return None

        outcome = record_run(body, provider)

        self.assertIsInstance(outcome, InvalidInput)
        invalid = cast(InvalidInput, outcome)
        self.assertEqual(
            invalid.errors,
            {'session_key': ['This field cannot be null.']},
        )
        self.assert_nothing_written()

    def test_provider_returning_invalid_key_raises_value_error(self):
        """A provider returning an empty or non-string key is a programming error."""

        token = _token(self.api_level)
        body = _body(self.api_level, token)
        for returned_key in ('', 42):
            with self.subTest(returned_key=returned_key):
                def provider() -> Any:
                    return returned_key

                with self.assertRaises(ValueError):
                    record_run(body, provider)
                self.assert_nothing_written()


class TestSignedCookieSessionRecording(RunRecordingTestCase):
    """Signed-cookie sessions preserve legacy Run recording behavior."""

    def test_first_time_signed_cookie_run_returns_legacy_validation_error(self):
        """A signed-cookie session without a key cannot store a Run."""

        token = _token(self.api_level)
        body = _body(self.api_level, token)
        client = APIClient()
        signed_cookie_engine = (
            'django.contrib.sessions.backends.signed_cookies'
        )

        with override_settings(SESSION_ENGINE=signed_cookie_engine):
            response = client.post(
                reverse('hplc_simulator:api-scores'),
                body,
                format='json',
            )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            response.json()['errors'],
            {'session_key': ['This field cannot be null.']},
        )
        self.assert_nothing_written()


class TestDatabaseFreeTokenRejection(SimpleTestCase):
    """Invalid tokens are refused before any database access."""

    def test_invalid_token_is_rejected_without_database_access(self):
        """Invalid tokens are rejected with no database access."""

        outcome = record_run(
            {'level_id': 1, 'result_token': 'garbage'},
            'session-no-db',
        )
        self.assertIsInstance(outcome, Rejected)

    def test_expired_token_is_rejected_without_database_access(self):
        """Expired tokens are rejected with no database access."""

        token = sign_result_token({
            'level_id': 1,
            'total_run_time': 24.5,
            'max_pressure_bar': 120.0,
            'min_resolution': 1.8,
            'critical_pair': None,
            'overpressure': False,
        })
        with override_settings(SCORE_TOKEN_MAX_AGE_SECONDS=-1):
            outcome = record_run(
                {'level_id': 1, 'result_token': token},
                'session-no-db-expired',
            )
        self.assertIsInstance(outcome, Rejected)

    def test_empty_session_key_raises_without_database_access(self):
        """An empty session key fails with no database access."""

        with self.assertRaises(ValueError):
            record_run({}, '')


class TestDatabaseErrorPropagation(RunRecordingTestCase):
    """Database connectivity errors propagate unchanged."""

    def test_database_error_propagates_unchanged(self):
        """A database outage propagates as OperationalError."""

        token = _token(self.api_level)
        body = _body(self.api_level, token)
        with connection.cursor() as cursor:
            cursor.execute('PRAGMA query_only = ON')
        try:
            with self.assertRaises(OperationalError):
                with transaction.atomic():
                    record_run(body, 'session-db-error')
        finally:
            with connection.cursor() as cursor:
                cursor.execute('PRAGMA query_only = OFF')
        self.assertEqual(UserScore.objects.count(), 0)
