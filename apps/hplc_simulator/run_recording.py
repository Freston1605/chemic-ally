"""Run recording use case for the HPLC simulator.

This module owns the complete Run recording sequence from an untrusted
submitted body value and a resolved session key through Result token
verification, level resolution, signed-metric checks, request validation,
server-side score recomputation, replay protection, persistence, and
level-progress aggregation.
"""

import logging
import math
from dataclasses import dataclass
from typing import Any, Dict, Optional, Union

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
    """Outcome for an accepted Run that was persisted."""

    score_id: int


@dataclass(frozen=True)
class Rejected:
    """Outcome for a Run refused with a non-disclosing rejection."""

    reason: str


@dataclass(frozen=True)
class LevelNotFound:
    """Outcome for a Run naming an unknown or inactive level."""


@dataclass(frozen=True)
class InvalidInput:
    """Outcome for a Run with invalid request-shape or model input."""

    errors: Dict[str, Any]


RunRecordingOutcome = Union[
    Recorded, Rejected, LevelNotFound, InvalidInput
]


@dataclass(frozen=True)
class _SignedMetrics:
    """Signed metric values carried by a verified Result token."""

    total_run_time: Any
    max_pressure_bar: Any
    min_resolution: Any
    critical_pair: Any
    overpressure: Any

    @classmethod
    def from_result_token_payload(
        cls, payload: Dict[str, Any]
    ) -> '_SignedMetrics':
        """Build signed metrics from a verified Result token payload.

        Args:
            payload: Verified Result token payload mapping.

        Returns:
            Signed metric values read from the payload.
        """
        return cls(
            total_run_time=payload['total_run_time'],
            max_pressure_bar=payload['max_pressure_bar'],
            min_resolution=payload['min_resolution'],
            critical_pair=payload['critical_pair'],
            overpressure=payload['overpressure'],
        )


def _body_value(raw_body: Any, field: str) -> Any:
    """Read a top-level field from a submitted body mapping.

    Args:
        raw_body: Submitted body value exactly as parsed.
        field: Top-level field name to read.

    Returns:
        The submitted value, or ``None`` when the body is not a mapping or the
        field is absent.
    """
    if isinstance(raw_body, dict):
        return raw_body.get(field)
    return None


def _reject(reason: str) -> Rejected:
    """Log an internal rejection reason and return a rejected outcome.

    Args:
        reason: Operator-only rejection reason, never sent to the client.

    Returns:
        A ``Rejected`` outcome carrying ``reason``.
    """
    logger.warning('Run recording rejected: %s', reason)
    return Rejected(reason)


def _is_finite_number(value: Any) -> bool:
    """Return whether an untrusted value is a finite real number.

    Args:
        value: Untrusted signed metric value.

    Returns:
        ``True`` for finite ``int`` or ``float`` values, excluding ``bool``.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    if isinstance(value, float):
        return math.isfinite(value)
    return True


def _signed_metric_rejection_reason(
    metrics: _SignedMetrics, level: Level
) -> Optional[str]:
    """Return a rejection reason for invalid signed metrics, or ``None``.

    Args:
        metrics: Signed metric values from the verified Result token.
        level: Resolved active level for the Run.

    Returns:
        An operator-only rejection reason when the signed metrics are
        physically impossible or inconsistent, otherwise ``None``.
    """
    total_run_time = metrics.total_run_time
    max_pressure_bar = metrics.max_pressure_bar
    min_resolution = metrics.min_resolution
    critical_pair = metrics.critical_pair

    if not _is_finite_number(total_run_time) or total_run_time <= 0:
        return 'total_run_time out of range'
    if not _is_finite_number(min_resolution) or min_resolution < 0:
        return 'min_resolution out of range'
    if not _is_finite_number(max_pressure_bar) or max_pressure_bar < 0:
        return 'max_pressure_bar out of range'
    # Over-limit pressure is always rejected, even when a signed overpressure
    # flag is set: the flag cannot launder an impossible Run into an accepted
    # one.
    if max_pressure_bar > level.max_pressure_bar:
        return 'max_pressure_bar exceeds level limit'
    if critical_pair is not None:
        if not isinstance(critical_pair, list) or len(critical_pair) != 2:
            return 'critical_pair is not a pair'
        if any(not isinstance(name, str) for name in critical_pair):
            return 'critical_pair members are not strings'
    return None


def _is_replayed_token(result_token_hash: str) -> bool:
    """Return whether a Result token hash is already recorded.

    Args:
        result_token_hash: Hex digest identifying the submitted Result token.

    Returns:
        ``True`` when a stored score already owns that token hash.
    """
    return UserScore.objects.filter(
        result_token_hash=result_token_hash
    ).exists()


def record_run(raw_body: Any, session_key: str) -> RunRecordingOutcome:
    """Record one Run from an untrusted parsed submitted body value.

    Args:
        raw_body: Submitted body value exactly as parsed (typically a mapping,
            but any JSON value is accepted) and never trusted.
        session_key: Non-empty resolved session key for the writing session.

    Returns:
        One of the closed outcome types: ``Recorded``, ``Rejected``,
        ``LevelNotFound``, or ``InvalidInput``.

    Raises:
        ValueError: If ``session_key`` is empty.
    """
    if not session_key:
        raise ValueError('session_key must be non-empty')

    result_token = _body_value(raw_body, 'result_token')
    payload = verify_result_token(result_token)
    if payload is None:
        return _reject('invalid or expired token')

    raw_level_id = _body_value(raw_body, 'level_id')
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

    metrics = _SignedMetrics.from_result_token_payload(payload)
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
