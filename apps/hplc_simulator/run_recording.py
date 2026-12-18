"""Run recording use case for the HPLC simulator.

This module owns the complete Run recording sequence from an untrusted
submitted body value and a session key source through Result token
verification, level resolution, signed-metric checks, request validation,
server-side score recomputation, replay protection, Run persistence, and
level-progress aggregation.

Direct calls must supply a non-empty session key string. The HTTP view may
supply a zero-argument provider instead so the writing session is created at
the historical persistence point, after Result token verification and early
checks, keeping rejected submissions session-write-free. A provider may
return ``None`` when the signed-cookie session backend cannot mint a key
storable in the existing schema, preserving the legacy validation response.
"""

import logging
from dataclasses import dataclass
from typing import Any, Callable, Dict, Optional, Union

from django.core.exceptions import ValidationError
from django.db import IntegrityError

from .models import Level, LevelProgress, UserScore
from .serializers import ScoreSubmissionSerializer
from .simulation.scoring import ScoreResult, evaluate_run
from .tokens import hash_result_token, verify_result_token

logger = logging.getLogger(__name__)

SCORE_REJECTION_ERROR = 'Invalid or expired result token'

SessionKeyProvider = Callable[[], Optional[str]]
SessionKeySource = Union[str, SessionKeyProvider]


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
    # Historical prefix retained for operational log compatibility.
    logger.warning('Score submission rejected: %s', reason)
    return Rejected(reason)


def _submitted_level_rejection_reason(
    raw_body: Any, payload: Dict[str, Any]
) -> Optional[str]:
    """Return a rejection reason when the submitted level id is unusable.

    Args:
        raw_body: Untrusted submitted body value.
        payload: Verified Result token payload.

    Returns:
        An operator-only rejection reason for a missing, malformed, or
        mismatched submitted level identifier, otherwise ``None``.
    """
    raw_level_id = _body_value(raw_body, 'level_id')
    try:
        submitted_level_id = int(raw_level_id)
    except (TypeError, ValueError):
        return 'level_id missing or not an integer'
    if submitted_level_id != payload['level_id']:
        return 'level mismatch'
    return None


def _signed_metric_rejection_reason(
    payload: Dict[str, Any], level: Level
) -> Optional[str]:
    """Return a rejection reason for invalid signed metrics, or ``None``.

    Structure mirrors the pre-existing range-check contract and the model's
    own invariants (``UserScore.clean`` and non-negative ``CheckConstraint``s)
    so a signed-but-impossible result is refused with the uniform 400 instead
    of tripping a 500 or a DB constraint later.

    ``total_run_time`` must be strictly positive because Scoring divides by
    it. ``max_pressure_bar`` must not exceed the level's
    own limit: a signed overpressure flag cannot launder an over-limit Run
    into an accepted one.

    Args:
        payload: Verified Result token payload.
        level: Resolved active level for the Run.

    Returns:
        An operator-only rejection reason when the signed metrics are
        physically impossible or inconsistent, otherwise ``None``.
    """
    total_run_time = payload['total_run_time']
    max_pressure_bar = payload['max_pressure_bar']
    min_resolution = payload['min_resolution']
    critical_pair = payload['critical_pair']

    if not isinstance(total_run_time, (int, float)) or total_run_time <= 0:
        return 'total_run_time out of range'
    if not isinstance(min_resolution, (int, float)) or min_resolution < 0:
        return 'min_resolution out of range'
    if not isinstance(max_pressure_bar, (int, float)) or max_pressure_bar < 0:
        return 'max_pressure_bar out of range'
    if max_pressure_bar > level.max_pressure_bar:
        return 'max_pressure_bar exceeds level limit'
    if critical_pair is not None:
        if not isinstance(critical_pair, list) or len(critical_pair) > 2:
            return 'critical_pair is not a pair'
        if any(not isinstance(name, str) for name in critical_pair):
            return 'critical_pair members are not strings'
    return None


def _is_replayed_token(result_token_hash: str) -> bool:
    """Return whether a Result token hash is already recorded.

    Args:
        result_token_hash: Hex digest identifying the submitted Result token.

    Returns:
        ``True`` when a stored Run already owns that token hash.
    """
    return UserScore.objects.filter(
        result_token_hash=result_token_hash
    ).exists()


def _save_run_score(
    score_record: UserScore, result_token_hash: str
) -> Optional[Union[Rejected, InvalidInput]]:
    """Validate and persist the recorded Run's score, resolving replay races.

    Args:
        score_record: Unsaved score built from verified Run data.
        result_token_hash: Hex digest identifying the submitted Result token.

    Returns:
        ``InvalidInput`` when model validation fails, ``Rejected`` when the
        unique token-hash constraint reveals a concurrent replay, otherwise
        ``None`` after a successful save.
    """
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
    return None


def _build_run_score(
    level: Level,
    session_key: Optional[str],
    data: Dict[str, Any],
    payload: Dict[str, Any],
    score: float,
    is_successful: bool,
    overpressure: bool,
    result_token_hash: str,
) -> UserScore:
    """Build the unsaved score for the recorded Run.

    Args:
        level: Resolved active level for the Run.
        session_key: Resolved writing session key, or ``None`` when a
            signed-cookie provider could not mint one.
        data: Validated request-shape metadata.
        payload: Verified Result token payload.
        score: Server-recomputed score for the Run.
        is_successful: Server-recomputed success flag for the Run.
        overpressure: Signed overpressure flag.
        result_token_hash: Hex digest identifying the submitted Result token.

    Returns:
        An unsaved ``UserScore`` ready for validation and persistence.
    """
    return UserScore(
        level=level,
        session_key=session_key,
        mobile_phase=data['mobile_phase'],
        column_config=data['column_config'],
        operation_config=data['operation_config'],
        total_run_time=payload['total_run_time'],
        max_pressure_bar=payload['max_pressure_bar'],
        min_resolution=payload['min_resolution'],
        critical_pair=payload['critical_pair'],
        score=score,
        is_successful=is_successful,
        overpressure=overpressure,
        result_token_hash=result_token_hash,
    )


def _evaluate_run(
    payload: Dict[str, Any], level: Level
) -> ScoreResult:
    """Compute the authoritative Scoring result for the Run.

    Args:
        payload: Verified Result token payload.
        level: Resolved active level for the Run.

    Returns:
        The ``ScoreResult`` computed by Scoring from the verified metrics.
    """
    return evaluate_run(
        total_run_time=payload['total_run_time'],
        min_resolution=payload['min_resolution'],
        max_pressure_bar=payload['max_pressure_bar'],
        pressure_limit=level.max_pressure_bar,
        base_points=level.base_points,
    )


def _record_progress(
    level: Level,
    session_key: str,
    payload: Dict[str, Any],
    score: float,
    is_successful: bool,
) -> None:
    """Create or update the session's progress for the recorded Run.

    Args:
        level: Resolved active level for the Run.
        session_key: Non-empty writing session key.
        payload: Verified Result token payload.
        score: Server-recomputed score for the Run.
        is_successful: Server-recomputed success flag for the Run.
    """
    progress, created = LevelProgress.objects.get_or_create(
        level=level,
        session_key=session_key,
        defaults={
            'best_score': score,
            'best_resolution': payload['min_resolution'],
            'best_run_time': payload['total_run_time'],
            'attempts': 1,
            'completed': is_successful,
        },
    )
    if created:
        return
    progress.attempts += 1
    if score > progress.best_score:
        progress.best_score = score
    if payload['min_resolution'] > progress.best_resolution:
        progress.best_resolution = payload['min_resolution']
    if is_successful:
        progress.completed = True
        if (
            payload['total_run_time'] < progress.best_run_time
            or progress.best_run_time == 0
        ):
            progress.best_run_time = payload['total_run_time']
    progress.save()


def _validate_direct_session_key(session_key: Any) -> str:
    """Validate a directly supplied session key.

    Args:
        session_key: Caller-supplied session key value.

    Returns:
        The unchanged non-empty session key string.

    Raises:
        ValueError: If the key is not a non-empty string.
    """
    if not isinstance(session_key, str) or not session_key:
        raise ValueError('session_key must be a non-empty string')
    return session_key


def _resolve_session_key_provider(
    provider: SessionKeyProvider,
) -> Optional[str]:
    """Invoke a deferred session-key provider at the persistence stage.

    Args:
        provider: Zero-argument callable returning a non-empty key string, or
            ``None`` when the signed-cookie backend cannot mint one.

    Returns:
        The provided non-empty key string, or ``None`` for the legacy
        signed-cookie no-key case.

    Raises:
        ValueError: If the provider returns an empty string or any other
            non-string value besides ``None``.
    """
    resolved_key = provider()
    if resolved_key is None:
        return None
    if not isinstance(resolved_key, str) or not resolved_key:
        raise ValueError(
            'session_key provider must return a non-empty string or None'
        )
    return resolved_key


def _persist_recorded_run(
    level: Level,
    session_key: SessionKeySource,
    data: Dict[str, Any],
    payload: Dict[str, Any],
    result_token: Any,
    score: float,
    is_successful: bool,
    overpressure: bool,
) -> RunRecordingOutcome:
    """Persist a verified Run's score and progress, guarding replays.

    Args:
        level: Resolved active level for the Run.
        session_key: Validated direct key, or deferred provider invoked here.
        data: Validated request-shape metadata.
        payload: Verified Result token payload.
        result_token: Raw submitted Result token.
        score: Server-recomputed score for the Run.
        is_successful: Server-recomputed success flag for the Run.
        overpressure: Signed overpressure flag.

    Returns:
        ``Rejected`` for a replay, ``InvalidInput`` for model validation
        failure, or ``Recorded`` with the saved score identifier.
    """
    if isinstance(session_key, str):
        resolved_session_key: Optional[str] = session_key
    else:
        resolved_session_key = _resolve_session_key_provider(session_key)
    result_token_hash = hash_result_token(result_token)
    if _is_replayed_token(result_token_hash):
        return _reject('replayed token')

    score_record = _build_run_score(
        level=level,
        session_key=resolved_session_key,
        data=data,
        payload=payload,
        score=score,
        is_successful=is_successful,
        overpressure=overpressure,
        result_token_hash=result_token_hash,
    )
    save_failure = _save_run_score(score_record, result_token_hash)
    if save_failure is not None:
        return save_failure
    if resolved_session_key is None:
        raise AssertionError('saved Run must have a session key')

    _record_progress(
        level, resolved_session_key, payload, score, is_successful
    )
    return Recorded(score_record.id)


def record_run(
    raw_body: Any, session_key: SessionKeySource
) -> RunRecordingOutcome:
    """Record one Run from an untrusted parsed submitted body value.

    Args:
        raw_body: Submitted body value exactly as parsed and never trusted.
        session_key: Non-empty key string, or a zero-argument deferred
            provider invoked only at the persistence stage.

    Returns:
        One of ``Recorded``, ``Rejected``, ``LevelNotFound``, ``InvalidInput``.

    Raises:
        ValueError: If a direct key is not a non-empty string, or a provider
            returns a value other than a non-empty string or ``None``.
    """
    session_key_source: SessionKeySource
    if callable(session_key):
        session_key_source = session_key
    else:
        session_key_source = _validate_direct_session_key(session_key)

    result_token = _body_value(raw_body, 'result_token')
    payload = verify_result_token(result_token)
    if payload is None:
        return _reject('invalid or expired token')

    reason = _submitted_level_rejection_reason(raw_body, payload)
    if reason is not None:
        return _reject(reason)

    try:
        level = Level.objects.get(id=payload['level_id'], is_active=True)
    except Level.DoesNotExist:
        return LevelNotFound()

    reason = _signed_metric_rejection_reason(payload, level)
    if reason is not None:
        return _reject(reason)

    # Defensive redundancy: the range check above already refuses over-limit
    # pressure, but this keeps consistency explicit in the documented order.
    signed_overpressure = bool(payload['overpressure'])
    if (
        payload['max_pressure_bar'] > level.max_pressure_bar
        and not signed_overpressure
    ):
        return _reject('overpressure flag missing')

    serializer = ScoreSubmissionSerializer(data=raw_body)
    if not serializer.is_valid():
        return InvalidInput(serializer.errors)

    data: Dict[str, Any] = serializer.validated_data
    score_result = _evaluate_run(payload, level)
    return _persist_recorded_run(
        level=level,
        session_key=session_key_source,
        data=data,
        payload=payload,
        result_token=result_token,
        score=score_result.score,
        is_successful=score_result.is_successful,
        overpressure=score_result.overpressure,
    )
