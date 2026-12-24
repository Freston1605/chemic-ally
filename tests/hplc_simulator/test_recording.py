"""Seam tests for the score-submission recording module (candidate 1)."""

import copy

import pytest

from hplc_simulator.models import LevelProgress, UserScore
from hplc_simulator.recording import (
    Invalid,
    NotFound,
    Recorded,
    Rejected,
    record_verified_run,
)
from hplc_simulator.simulation.scoring import calculate_score


def _with_token(payload, token):
    prepared = copy.deepcopy(payload)
    prepared['result_token'] = token
    return prepared


@pytest.mark.django_db
class TestRecordVerifiedRun:
    def test_records_score_and_progress(
        self, api_level, valid_score_payload, fresh_result_token
    ):
        calls = []

        def get_session_key():
            calls.append('called')
            return 'session-1'

        result = record_verified_run(
            request_data=_with_token(valid_score_payload, fresh_result_token()),
            get_session_key=get_session_key,
        )

        assert isinstance(result, Recorded)
        assert calls == ['called']
        score = UserScore.objects.get(id=result.score_id)
        expected_score, expected_success = calculate_score(
            total_run_time=valid_score_payload['total_run_time'],
            min_resolution=valid_score_payload['min_resolution'],
            max_pressure_bar=valid_score_payload['max_pressure_bar'],
            pressure_limit=api_level.max_pressure_bar,
            base_points=api_level.base_points,
        )
        assert score.score == pytest.approx(expected_score)
        assert score.is_successful is expected_success
        progress = LevelProgress.objects.get(
            level=api_level, session_key='session-1'
        )
        assert progress.attempts == 1
        assert progress.best_score == pytest.approx(expected_score)

    def test_invalid_token_is_rejected_without_session_creation(
        self, valid_score_payload
    ):
        calls = []

        def get_session_key():
            calls.append('called')
            return 'session-1'

        result = record_verified_run(
            request_data=_with_token(valid_score_payload, 'not-a-real-token'),
            get_session_key=get_session_key,
        )

        assert isinstance(result, Rejected)
        assert calls == []
        assert UserScore.objects.count() == 0

    def test_unknown_level_returns_not_found(
        self, valid_score_payload, fresh_result_token
    ):
        payload = copy.deepcopy(valid_score_payload)
        payload['level_id'] = 999999
        result = record_verified_run(
            request_data=_with_token(
                payload, fresh_result_token(level_id=999999)
            ),
            get_session_key=lambda: 'session-1',
        )

        assert isinstance(result, NotFound)
        assert UserScore.objects.count() == 0

    def test_invalid_metadata_returns_invalid(
        self, valid_score_payload, fresh_result_token
    ):
        payload = copy.deepcopy(valid_score_payload)
        del payload['mobile_phase']

        calls = []

        def get_session_key():
            calls.append('called')
            return 'session-1'

        result = record_verified_run(
            request_data=_with_token(payload, fresh_result_token()),
            get_session_key=get_session_key,
        )

        assert isinstance(result, Invalid)
        assert 'errors' in result.__dict__
        assert calls == []
        assert UserScore.objects.count() == 0

    def test_replay_is_rejected(self, valid_score_payload, fresh_result_token):
        token = fresh_result_token()
        request_data = _with_token(valid_score_payload, token)

        first = record_verified_run(
            request_data=request_data, get_session_key=lambda: 'session-1'
        )
        second = record_verified_run(
            request_data=request_data, get_session_key=lambda: 'session-1'
        )

        assert isinstance(first, Recorded)
        assert isinstance(second, Rejected)
        assert UserScore.objects.count() == 1
