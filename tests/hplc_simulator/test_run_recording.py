"""Direct contract tests for the deep Run recording module.

These tests exercise ``record_run`` at its public interface using the real
test database and the real Result token codec. They never import private
helpers or mock ORM/module internals.
"""

import pytest
from django.test import SimpleTestCase, override_settings

from hplc_simulator.models import LevelProgress, UserScore
from hplc_simulator.run_recording import (
    InvalidInput,
    LevelNotFound,
    Recorded,
    Rejected,
    record_run,
)
from hplc_simulator.simulation.engine import calculate_score
from hplc_simulator.tokens import (
    hash_result_token,
    sign_result_token,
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


def _server_score(level, **metrics):
    values = {
        'total_run_time': 24.5,
        'min_resolution': 1.8,
        'max_pressure_bar': 120.0,
    }
    values.update(metrics)
    return calculate_score(
        total_run_time=values['total_run_time'],
        min_resolution=values['min_resolution'],
        max_pressure_bar=values['max_pressure_bar'],
        pressure_limit=level.max_pressure_bar,
        base_points=level.base_points,
    )


class TestRecordedOutcome:
    def test_valid_signed_run_is_recorded_with_metadata_and_progress(
        self, api_level
    ):
        token = _token(api_level)
        body = _body(api_level, token)

        outcome = record_run(body, 'session-recorded')

        assert isinstance(outcome, Recorded)
        assert isinstance(outcome.score_id, int)
        record = UserScore.objects.get(id=outcome.score_id)
        expected_score, expected_success = _server_score(api_level)
        assert record.level_id == api_level.id
        assert record.session_key == 'session-recorded'
        assert record.mobile_phase == body['mobile_phase']
        assert record.column_config == body['column_config']
        assert record.operation_config == body['operation_config']
        assert record.total_run_time == pytest.approx(24.5)
        assert record.max_pressure_bar == pytest.approx(120.0)
        assert record.min_resolution == pytest.approx(1.8)
        assert record.critical_pair == ['Caffeine', 'Acetaminophen']
        assert record.score == pytest.approx(expected_score)
        assert record.is_successful is expected_success
        assert record.overpressure is False
        assert record.result_token_hash == hash_result_token(token)

        progress = LevelProgress.objects.get(
            level=api_level, session_key='session-recorded'
        )
        assert progress.attempts == 1
        assert progress.best_score == pytest.approx(expected_score)
        assert progress.best_resolution == pytest.approx(1.8)
        assert progress.best_run_time == pytest.approx(24.5)
        assert progress.completed is expected_success

    def test_empty_session_key_is_a_programming_error(self, api_level):
        token = _token(api_level)
        with pytest.raises(ValueError):
            record_run(_body(api_level, token), '')

    def test_legacy_client_fields_are_accepted_and_ignored(self, api_level):
        token = _token(api_level, total_run_time=30.0, min_resolution=1.2)
        body = _body(
            api_level,
            token,
            score=9_999_999.0,
            is_successful=True,
            overpressure=True,
        )

        outcome = record_run(body, 'session-legacy')

        assert isinstance(outcome, Recorded)
        record = UserScore.objects.get(id=outcome.score_id)
        expected_score, expected_success = _server_score(
            api_level, total_run_time=30.0, min_resolution=1.2
        )
        assert expected_success is False
        assert record.score == pytest.approx(expected_score)
        assert record.score != pytest.approx(9_999_999.0)
        assert record.is_successful is False
        assert record.overpressure is False
        progress = LevelProgress.objects.get(
            level=api_level, session_key='session-legacy'
        )
        assert progress.completed is False


def _assert_nothing_written():
    assert UserScore.objects.count() == 0
    assert LevelProgress.objects.count() == 0


class TestRejectedOutcomes:
    def test_garbage_token_is_rejected(self, api_level):
        body = _body(api_level, 'not-a-real-token')
        outcome = record_run(body, 'session-garbage-token')
        assert isinstance(outcome, Rejected)
        _assert_nothing_written()

    def test_missing_token_is_rejected(self, api_level):
        body = _body(api_level, '')
        del body['result_token']
        outcome = record_run(body, 'session-missing-token')
        assert isinstance(outcome, Rejected)
        _assert_nothing_written()

    def test_non_mapping_body_is_rejected(self, db):
        outcome = record_run(['not', 'a', 'mapping'], 'session-list-body')
        assert isinstance(outcome, Rejected)
        _assert_nothing_written()

    def test_tampered_token_is_rejected(self, api_level):
        token = _token(api_level)
        index = len(token) - 6
        replacement = 'A' if token[index] != 'A' else 'B'
        tampered = token[:index] + replacement + token[index + 1:]
        outcome = record_run(
            _body(api_level, tampered), 'session-tampered'
        )
        assert isinstance(outcome, Rejected)
        _assert_nothing_written()

    def test_expired_token_is_rejected(self, api_level):
        token = _token(api_level)
        with override_settings(SCORE_TOKEN_MAX_AGE_SECONDS=-1):
            outcome = record_run(
                _body(api_level, token), 'session-expired'
            )
        assert isinstance(outcome, Rejected)
        _assert_nothing_written()

    @pytest.mark.parametrize('raw_level_id', [None, '', 'abc', []])
    def test_malformed_level_id_is_rejected(self, api_level, raw_level_id):
        token = _token(api_level)
        body = _body(api_level, token, level_id=raw_level_id)
        outcome = record_run(body, 'session-bad-level')
        assert isinstance(outcome, Rejected)
        _assert_nothing_written()

    def test_level_id_disagreement_is_rejected(
        self, api_level, api_level_with_analytes
    ):
        token = _token(api_level)
        body = _body(api_level_with_analytes, token)
        outcome = record_run(body, 'session-level-mismatch')
        assert isinstance(outcome, Rejected)
        _assert_nothing_written()

    @pytest.mark.parametrize(
        'overrides',
        [
            {'total_run_time': 0.0},
            {'total_run_time': -5.0},
            {'min_resolution': -0.5},
            {'max_pressure_bar': -1.0},
            {'max_pressure_bar': 900.0},
            {'max_pressure_bar': 900.0, 'overpressure': True},
            {'critical_pair': ['a', 'b', 'c']},
            {'critical_pair': [1, 2]},
        ],
    )
    def test_signed_out_of_range_metrics_are_rejected(
        self, api_level, overrides
    ):
        token = _token(api_level, **overrides)
        body = _body(api_level, token, **overrides)
        outcome = record_run(body, 'session-out-of-range')
        assert isinstance(outcome, Rejected)
        _assert_nothing_written()

    def test_signed_over_limit_pressure_without_flag_is_rejected(
        self, api_level
    ):
        token = _token(
            api_level, max_pressure_bar=500.0, overpressure=False
        )
        body = _body(
            api_level, token, max_pressure_bar=500.0, overpressure=False
        )
        outcome = record_run(body, 'session-overpressure')
        assert isinstance(outcome, Rejected)
        _assert_nothing_written()


class TestLevelNotFoundOutcomes:
    def test_unknown_level_returns_level_not_found(self, api_level):
        unknown_id = 999999
        payload = _payload(api_level, level_id=unknown_id)
        token = sign_result_token(payload)
        body = _body(api_level, token, level_id=unknown_id)
        outcome = record_run(body, 'session-unknown-level')
        assert isinstance(outcome, LevelNotFound)
        _assert_nothing_written()

    def test_inactive_level_returns_level_not_found(
        self, api_level, api_inactive_level
    ):
        token = _token(api_inactive_level)
        body = _body(api_inactive_level, token)
        outcome = record_run(body, 'session-inactive-level')
        assert isinstance(outcome, LevelNotFound)
        _assert_nothing_written()


class TestInvalidInputOutcomes:
    def test_missing_required_field_returns_invalid_input(self, api_level):
        token = _token(api_level)
        body = _body(api_level, token)
        del body['mobile_phase']
        outcome = record_run(body, 'session-missing-field')
        assert isinstance(outcome, InvalidInput)
        assert 'mobile_phase' in outcome.errors
        _assert_nothing_written()

    def test_model_clean_failure_returns_invalid_input(self, api_level):
        token = _token(api_level)
        body = _body(
            api_level,
            token,
            operation_config={
                'flow_rate_ml_min': 0.0,
                'temperature_c': 30,
                'injection_volume_ul': 10,
            },
        )
        outcome = record_run(body, 'session-model-invalid')
        assert isinstance(outcome, InvalidInput)
        assert 'operation_config' in outcome.errors
        _assert_nothing_written()


class TestCheckPrecedence:
    def test_invalid_token_beats_missing_fields(self):
        outcome = record_run(
            {'level_id': 'not-an-int'}, 'session-precedence-token'
        )
        assert isinstance(outcome, Rejected)
        assert not isinstance(outcome, InvalidInput)

    def test_level_mismatch_beats_missing_fields(
        self, api_level, api_level_with_analytes
    ):
        token = _token(api_level)
        outcome = record_run(
            {
                'level_id': api_level_with_analytes.id,
                'result_token': token,
            },
            'session-precedence-mismatch',
        )
        assert isinstance(outcome, Rejected)
        assert not isinstance(outcome, InvalidInput)

    def test_range_rejection_beats_missing_fields(self, api_level):
        token = _token(api_level, total_run_time=0.0)
        outcome = record_run(
            {'level_id': api_level.id, 'result_token': token},
            'session-precedence-range',
        )
        assert isinstance(outcome, Rejected)
        assert not isinstance(outcome, InvalidInput)
        _assert_nothing_written()

    def test_level_lookup_beats_range_check(self, api_level):
        unknown_id = 999999
        token = _token(api_level, level_id=unknown_id, total_run_time=0.0)
        outcome = record_run(
            {'level_id': unknown_id, 'result_token': token},
            'session-precedence-level',
        )
        assert isinstance(outcome, LevelNotFound)
        _assert_nothing_written()


class TestReplayAndProgressAggregation:
    def test_replaying_the_same_token_is_rejected(self, api_level):
        token = _token(api_level)
        body = _body(api_level, token)
        first = record_run(body, 'session-replay')
        assert isinstance(first, Recorded)

        replay = record_run(body, 'session-replay')

        assert isinstance(replay, Rejected)
        assert UserScore.objects.count() == 1
        progress = LevelProgress.objects.get(
            level=api_level, session_key='session-replay'
        )
        assert progress.attempts == 1

    def test_progress_aggregates_best_values_across_runs(self, api_level):
        session_key = 'session-progress'
        outcomes = [
            record_run(
                _body(api_level, _token(api_level)),
                session_key,
            ),
        ]
        outcomes.append(
            record_run(
                _body(
                    api_level,
                    _token(
                        api_level,
                        total_run_time=50.0,
                        min_resolution=1.6,
                    ),
                ),
                session_key,
            )
        )
        outcomes.append(
            record_run(
                _body(
                    api_level,
                    _token(
                        api_level,
                        total_run_time=5.0,
                        min_resolution=1.0,
                    ),
                ),
                session_key,
            )
        )
        outcomes.append(
            record_run(
                _body(
                    api_level,
                    _token(
                        api_level,
                        total_run_time=20.0,
                        min_resolution=2.0,
                    ),
                ),
                session_key,
            )
        )
        assert all(isinstance(o, Recorded) for o in outcomes)

        progress = LevelProgress.objects.get(
            level=api_level, session_key=session_key
        )
        best_score, _ = _server_score(
            api_level, total_run_time=5.0, min_resolution=1.0
        )
        assert progress.attempts == 4
        assert progress.best_score == pytest.approx(best_score)
        assert progress.best_resolution == pytest.approx(2.0)
        assert progress.best_run_time == pytest.approx(20.0)
        assert progress.completed is True

    def test_progress_is_scoped_to_session(self, api_level):
        first = record_run(
            _body(api_level, _token(api_level)), 'session-progress-a'
        )
        second = record_run(
            _body(api_level, _token(api_level)), 'session-progress-b'
        )
        assert isinstance(first, Recorded)
        assert isinstance(second, Recorded)

        assert LevelProgress.objects.filter(level=api_level).count() == 2
        progress_a = LevelProgress.objects.get(
            level=api_level, session_key='session-progress-a'
        )
        progress_b = LevelProgress.objects.get(
            level=api_level, session_key='session-progress-b'
        )
        assert progress_a.attempts == 1
        assert progress_b.attempts == 1


class TestDatabaseFreeTokenRejection(SimpleTestCase):
    def test_invalid_token_is_rejected_without_database_access(self):
        outcome = record_run(
            {'level_id': 1, 'result_token': 'garbage'},
            'session-no-db',
        )
        assert isinstance(outcome, Rejected)

    def test_expired_token_is_rejected_without_database_access(self):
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
        assert isinstance(outcome, Rejected)

    def test_empty_session_key_raises_without_database_access(self):
        with pytest.raises(ValueError):
            record_run({}, '')


class TestDatabaseErrorPropagation:
    def test_database_error_propagates_unchanged(self, api_level):
        from django.db import OperationalError, connection, transaction

        token = _token(api_level)
        body = _body(api_level, token)
        with connection.cursor() as cursor:
            cursor.execute('PRAGMA query_only = ON')
        try:
            with pytest.raises(OperationalError):
                with transaction.atomic():
                    record_run(body, 'session-db-error')
        finally:
            with connection.cursor() as cursor:
                cursor.execute('PRAGMA query_only = OFF')
        assert UserScore.objects.count() == 0
