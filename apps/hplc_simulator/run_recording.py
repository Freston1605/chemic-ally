"""Run recording use case for the HPLC simulator.

This module owns the complete Run recording sequence from an untrusted
submitted body value and a resolved session key through Result token
verification, level resolution, signed-metric checks, request validation,
server-side score recomputation, replay protection, persistence, and
level-progress aggregation.
"""

import logging
from dataclasses import dataclass
from typing import Any, Union

from django.core.exceptions import ValidationError
from django.db import IntegrityError

from .models import Level, LevelProgress, UserScore
from .serializers import ScoreSubmissionSerializer
from .simulation.engine import calculate_score
from .tokens import hash_result_token, verify_result_token

logger = logging.getLogger(__name__)

SCORE_REJECTION_ERROR = 'Invalid or expired result token'


@dataclass(frozen=True)
class Recorded:
    score_id: int


@dataclass(frozen=True)
class Rejected:
    reason: str


@dataclass(frozen=True)
class LevelNotFound:
    pass


@dataclass(frozen=True)
class InvalidInput:
    errors: Any


RunRecordingOutcome = Union[
    Recorded, Rejected, LevelNotFound, InvalidInput
]


@dataclass(frozen=True)
class _SignedMetrics:
    total_run_time: Any
    max_pressure_bar: Any
    min_resolution: Any
    critical_pair: Any
    overpressure: Any

    @classmethod
    def from_payload(cls, payload):
        return cls(
            total_run_time=payload['total_run_time'],
            max_pressure_bar=payload['max_pressure_bar'],
            min_resolution=payload['min_resolution'],
            critical_pair=payload['critical_pair'],
            overpressure=payload['overpressure'],
        )


def _reject(reason: str) -> Rejected:
    logger.warning('Run recording rejected: %s', reason)
    return Rejected(reason)


def _signed_metric_rejection_reason(metrics, level):
    total_run_time = metrics.total_run_time
    max_pressure_bar = metrics.max_pressure_bar
    min_resolution = metrics.min_resolution
    critical_pair = metrics.critical_pair

    if not isinstance(total_run_time, (int, float)) or total_run_time <= 0:
        return 'total_run_time out of range'
    if not isinstance(min_resolution, (int, float)) or min_resolution < 0:
        return 'min_resolution out of range'
    if not isinstance(max_pressure_bar, (int, float)) or max_pressure_bar < 0:
        return 'max_pressure_bar out of range'
    # Over-limit pressure is always rejected, even when a signed overpressure
    # flag is set: the flag cannot launder an impossible Run into an accepted
    # one.
    if max_pressure_bar > level.max_pressure_bar:
        return 'max_pressure_bar exceeds level limit'
    if critical_pair is not None:
        if not isinstance(critical_pair, list) or len(critical_pair) > 2:
            return 'critical_pair is not a pair'
        if any(not isinstance(name, str) for name in critical_pair):
            return 'critical_pair members are not strings'
    return None


def _is_replayed_token(result_token_hash):
    return UserScore.objects.filter(
        result_token_hash=result_token_hash
    ).exists()


def record_run(raw_body, session_key) -> RunRecordingOutcome:
    """Record one Run from an untrusted parsed submitted body value.

    ``raw_body`` is the submitted body value exactly as parsed (typically a
    mapping, but any JSON value is accepted) and is never trusted.
    ``session_key`` must be a non-empty resolved session key; an empty one
    raises :class:`ValueError`. Returns one of the closed outcome types:
    :class:`Recorded`, :class:`Rejected`, :class:`LevelNotFound`, or
    :class:`InvalidInput`.
    """
    if not session_key:
        raise ValueError('session_key must be non-empty')

    result_token = None
    if isinstance(raw_body, dict):
        result_token = raw_body.get('result_token')
    payload = verify_result_token(result_token)
    if payload is None:
        return _reject('invalid or expired token')

    raw_level_id = None
    if isinstance(raw_body, dict):
        raw_level_id = raw_body.get('level_id')
    try:
        submitted_level_id = int(raw_level_id)
    except (TypeError, ValueError):
        return _reject('level_id missing or not an integer')
    if submitted_level_id != payload['level_id']:
        return _reject('level mismatch')

    try:
        level = Level.objects.get(
            id=payload['level_id'], is_active=True
        )
    except Level.DoesNotExist:
        return LevelNotFound()

    metrics = _SignedMetrics.from_payload(payload)
    reason = _signed_metric_rejection_reason(metrics, level)
    if reason is not None:
        return _reject(reason)

    overpressure = bool(metrics.overpressure)
    serializer = ScoreSubmissionSerializer(data=raw_body)
    if not serializer.is_valid():
        return InvalidInput(serializer.errors)

    data = serializer.validated_data
    score, is_successful = calculate_score(
        total_run_time=metrics.total_run_time,
        min_resolution=metrics.min_resolution,
        max_pressure_bar=metrics.max_pressure_bar,
        pressure_limit=level.max_pressure_bar,
        base_points=level.base_points,
    )

    result_token_hash = hash_result_token(result_token)
    if _is_replayed_token(result_token_hash):
        return _reject('replayed token')

    score_record = UserScore(
        level=level,
        session_key=session_key,
        mobile_phase=data['mobile_phase'],
        column_config=data['column_config'],
        operation_config=data['operation_config'],
        total_run_time=metrics.total_run_time,
        max_pressure_bar=metrics.max_pressure_bar,
        min_resolution=metrics.min_resolution,
        critical_pair=metrics.critical_pair,
        score=score,
        is_successful=is_successful,
        overpressure=overpressure,
        result_token_hash=result_token_hash,
    )
    try:
        score_record.full_clean()
    except ValidationError as e:
        return InvalidInput(e.message_dict)
    try:
        score_record.save()
    except IntegrityError:
        if _is_replayed_token(result_token_hash):
            return _reject('replayed token')
        raise

    progress, created = LevelProgress.objects.get_or_create(
        level=level,
        session_key=session_key,
        defaults={
            'best_score': score,
            'best_resolution': metrics.min_resolution,
            'best_run_time': metrics.total_run_time,
            'attempts': 1,
            'completed': is_successful,
        },
    )
    if not created:
        progress.attempts += 1
        if score > progress.best_score:
            progress.best_score = score
        if metrics.min_resolution > progress.best_resolution:
            progress.best_resolution = metrics.min_resolution
        if is_successful:
            progress.completed = True
            if (
                metrics.total_run_time < progress.best_run_time
                or progress.best_run_time == 0
            ):
                progress.best_run_time = metrics.total_run_time
        progress.save()

    return Recorded(score_record.id)
