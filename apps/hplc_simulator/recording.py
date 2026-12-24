"""Score-submission recording use case for the HPLC simulator.

This module owns the verified-run recording sequence behind one seam. The HTTP
view parses the request and maps the returned outcome to an HTTP response; this
module owns token verification, level resolution, range/consistency checks,
request-metadata validation, authoritative score recomputation, replay guarding,
score persistence, and progress aggregation.

The ordering is security/contract-sensitive (D022): token verification happens
before any database access, and the view preserves the existing HTTP contract by
mapping outcomes.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from django.core.exceptions import ValidationError
from django.db import IntegrityError

from .models import Level, LevelProgress, UserScore
from .serializers import ScoreSubmissionSerializer
from .simulation.scoring import calculate_score
from .tokens import hash_result_token, verify_result_token


@dataclass(frozen=True)
class Recorded:
    score_id: int


@dataclass(frozen=True)
class Rejected:
    reason: str


@dataclass(frozen=True)
class NotFound:
    pass


@dataclass(frozen=True)
class Invalid:
    errors: dict


RecordingResult = Recorded | Rejected | NotFound | Invalid


def _range_check_signed_metrics(payload, level):
    """Return a rejection reason for out-of-range signed metrics, or None.

    These numbers arrived inside an authentic signature, so this is not a
    forgery check: it is the check that the SERVER, not the client, decides
    what a legitimate run of this level can look like. Structure mirrors the
    model's own invariants (``UserScore.clean`` and the non-negative
    ``CheckConstraint``s) so a signed-but-impossible result is refused with
    the uniform 400 instead of tripping a 500 or a DB constraint later.

    ``total_run_time`` must be strictly positive because it is the divisor in
    :func:`calculate_score` and the model's ``clean()`` rejects zero.
    ``max_pressure_bar`` must not exceed the level's own limit: a run above
    the column limit is not a legitimate result of this level, and a signed
    ``overpressure`` flag must not be able to launder it into an accepted one.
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


def record_verified_run(
    *, request_data: Any, get_session_key: Callable[[], str]
) -> RecordingResult:
    """Record a verified simulation run.

    ``request_data`` is the untrusted request payload (may be non-mapping).
    ``get_session_key`` is called only after the request is accepted for
    recording (same timing as the previous view flow) and must return a session
    key string.
    """
    # (a) Verify the signature first. ``request_data`` is untrusted and may
    # not even be a mapping, so the access itself is guarded.
    result_token = None
    if isinstance(request_data, dict):
        result_token = request_data.get('result_token')
    payload = verify_result_token(result_token)
    if payload is None:
        return Rejected('invalid or expired token')

    # (b) ``level_id`` stays required but UNTRUSTED: it is the level the
    # client believes it rendered. The signed value is authoritative.
    raw_level_id: Any = None
    if isinstance(request_data, dict):
        raw_level_id = request_data.get('level_id')
    try:
        submitted_level_id = int(raw_level_id)
    except (TypeError, ValueError):
        return Rejected('level_id missing or not an integer')
    if submitted_level_id != payload['level_id']:
        return Rejected('level mismatch')

    # (c) 404 for an unknown/inactive level: not a forgery signal.
    level = Level.objects.filter(id=payload['level_id'], is_active=True).first()
    if level is None:
        return NotFound()

    # (d) Range-check the signed metrics before any write.
    reason = _range_check_signed_metrics(payload, level)
    if reason is not None:
        return Rejected(reason)

    # (e) Defensive redundancy: step (d) already makes this unreachable,
    # but it keeps the model's ``clean()`` invariant unviolatable if the
    # range check is ever loosened.
    overpressure = bool(payload['overpressure'])
    if payload['max_pressure_bar'] > level.max_pressure_bar and not overpressure:
        return Rejected('overpressure flag missing')

    serializer = ScoreSubmissionSerializer(data=request_data)
    if not serializer.is_valid():
        return Invalid(errors=serializer.errors)

    data = serializer.validated_data

    # (f) THE authoritative values: recomputed by the server from the signed
    # metrics. Client-supplied score/is_successful are accepted-but-ignored.
    score, is_successful = calculate_score(
        total_run_time=payload['total_run_time'],
        min_resolution=payload['min_resolution'],
        max_pressure_bar=payload['max_pressure_bar'],
        pressure_limit=level.max_pressure_bar,
        base_points=level.base_points,
    )

    session_key = get_session_key()

    # (h) Replay guard. The pre-check is the fast path; the unique column
    # is the real guarantee, and the IntegrityError branch below closes the
    # check-then-insert race.
    result_token_hash = hash_result_token(result_token)
    if UserScore.objects.filter(result_token_hash=result_token_hash).exists():
        return Rejected('replayed token')

    # (g) The config objects stay descriptive request metadata.
    score_record = UserScore(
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
    try:
        score_record.full_clean()
    except ValidationError as e:
        return Invalid(errors=e.message_dict)
    try:
        score_record.save()
    except IntegrityError:
        # A genuine constraint bug must stay visible (D010): only a row
        # that now holds this hash is a replay; anything else re-raises.
        if UserScore.objects.filter(
            result_token_hash=result_token_hash
        ).exists():
            return Rejected('replayed token')
        raise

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

    if not created:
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

    return Recorded(score_id=score_record.id)
