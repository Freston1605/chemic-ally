"""Reusable test-data factories for the HPLC simulator API tests.

Keeps level, analyte, and browser-shaped request payloads identical across
fixtures and TestCase setUp methods without touching the database at import
time.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

import django.core.signing

from hplc_simulator.models import Analyte, Level
from hplc_simulator.tokens import sign_result_token

ANALYTE_DEFINITIONS: tuple[dict[str, Any], ...] = (
    {
        'name': 'Caffeine',
        'formula': 'C8H10N4O2',
        'pka': 0.6,
        'log_p': -0.07,
        'log_kw': -1.0,
        's_parameter': 2.5,
        'molecular_weight': 194.19,
        'neutral_charge': False,
    },
    {
        'name': 'Acetaminophen',
        'formula': 'C8H9NO2',
        'pka': 9.38,
        'log_p': 0.46,
        'log_kw': -0.3,
        's_parameter': 2.8,
        'molecular_weight': 151.16,
        'neutral_charge': False,
    },
    {
        'name': 'Ibuprofen',
        'formula': 'C13H18O2',
        'pka': 4.91,
        'log_p': 3.97,
        'log_kw': 0.4,
        's_parameter': 3.0,
        'molecular_weight': 206.29,
        'neutral_charge': False,
    },
)


def create_level(
    *,
    name: str = 'API Level',
    slug: str = 'api-level',
    description: str = 'Level used by API endpoint tests',
    difficulty: str = 'beginner',
    available_columns: Any = ('C18',),
    max_pressure_bar: float = 400.0,
    base_points: float = 10000.0,
    is_active: bool = True,
) -> Level:
    return Level.objects.create(
        name=name,
        slug=slug,
        description=description,
        difficulty=difficulty,
        available_columns=list(available_columns),
        max_pressure_bar=max_pressure_bar,
        base_points=base_points,
        is_active=is_active,
    )


def create_analytes() -> list[Analyte]:
    return [
        Analyte.objects.create(**definition)
        for definition in ANALYTE_DEFINITIONS
    ]


def create_simulate_level() -> Level:
    level = create_level(
        name='API Simulate Level',
        slug='api-level-simulate',
        description='Active level with analytes for simulate tests',
        difficulty='intermediate',
    )
    level.analytes.set(create_analytes())
    return level


def column_config_payload(**overrides: Any) -> dict[str, Any]:
    """Complete standard column payload; override fields per test case."""
    payload = {
        'chemistry': 'C18',
        'length_mm': 150,
        'id_mm': 4.6,
        'particle_size_um': 5.0,
    }
    payload.update(overrides)
    return payload


def mobile_phase_payload(**overrides: Any) -> dict[str, Any]:
    """Complete request mobile-phase payload; optional fields via overrides."""
    payload = {
        'start_b': 5,
        'end_b': 95,
        'ramp_time': 20,
        'ph': 3.0,
        'buffer_concentration_mm': 10,
    }
    payload.update(overrides)
    return payload


def operation_config_payload(**overrides: Any) -> dict[str, Any]:
    """Complete required operation payload; optional fields via overrides."""
    payload = {
        'flow_rate_ml_min': 1.0,
        'temperature_c': 30,
        'injection_volume_ul': 10,
    }
    payload.update(overrides)
    return payload


def simulate_payload(level_id: int) -> dict[str, Any]:
    """Exact ``SimulationRequestSerializer`` shape the browser client sends."""
    return {
        'level_id': level_id,
        'mobile_phase': mobile_phase_payload(
            buffer_concentration_mm=25,
            is_gradient=True,
        ),
        'column': column_config_payload(),
        'operation': operation_config_payload(dwell_time_min=1.0),
    }


def score_payload(level_id: int) -> dict[str, Any]:
    """Real score payload from simulator.js ``submitScore`` (< level limit)."""
    return {
        'level_id': level_id,
        'score': 8500.0,
        'total_run_time': 24.5,
        'min_resolution': 1.8,
        'max_pressure_bar': 120.0,
        'is_successful': True,
        'overpressure': False,
        # D022: ``score``/``is_successful``/``overpressure`` above are kept so
        # the payload still matches what simulator.js sends verbatim (they are
        # accepted-and-ignored). ``result_token`` is the only trusted field and
        # is attached per-test by ``_with_token``; the placeholder comment
        # keeps the dict shape honest.
        # Stored score metadata predates buffer concentration and dwell time;
        # derive from the request helpers and drop fields the legacy stored
        # shape never recorded.
        'mobile_phase': _without_fields(
            mobile_phase_payload(is_gradient=True),
            'buffer_concentration_mm',
        ),
        'column_config': column_config_payload(),
        'operation_config': _without_fields(
            operation_config_payload(),
            'dwell_time_min',
        ),
    }


def _without_fields(
    payload: dict[str, Any],
    *excluded: str,
) -> dict[str, Any]:
    return {
        key: value
        for key, value in payload.items()
        if key not in excluded
    }


def result_token_factory(level_id: int) -> Callable[..., str]:
    """Return a factory minting valid result tokens for ``level_id``.

    S05-T03 made ``POST /hplc/api/scores/`` accept only server-signed
    numbers, so any score test now needs a token. Minting one here -- through
    the same ``sign_result_token`` the simulate endpoint uses, never a
    hand-rolled HMAC -- is what lets the pre-existing score tests be UPDATED
    in place instead of deleted, keeping their status/score_id/progress
    assertions as the regression evidence that the write path still works.

    A factory (rather than a single token) is required by the tests that
    submit more than once: a repeated identical token is now a replay 400, so
    each submission needs its own token.

    **Each call returns a token with a DISTINCT identity.**
    ``TimestampSigner`` stamps to whole seconds, so two calls inside one second
    would otherwise serialize with the same timestamp and signature and the
    replay guard (S05-T03/T04) would refuse the second legitimate submission as
    a replay. Rewriting the token text is not an option: the timestamp is
    inside the signed region, so a hand-shifted token stops verifying. The
    factory therefore advances the signer's own clock by the call counter, so
    each token is genuinely signed at a distinct second and still verifies
    against the real verifier.
    """
    counter = {'n': 0}

    def _make(**overrides: Any) -> str:
        payload = {
            'level_id': level_id,
            'total_run_time': 24.5,
            'max_pressure_bar': 120.0,
            'min_resolution': 1.8,
            'critical_pair': ['Caffeine', 'Acetaminophen'],
            'overpressure': False,
        }
        payload.update(overrides)
        counter['n'] += 1
        # Advance the clock that ``TimestampSigner.timestamp()`` reads. Django
        # resolves ``time.time()`` from its own module global, so patching the
        # signer instance would have no effect; the module attribute is the
        # source of truth. The offset is small enough that every token still
        # verifies inside ``SCORE_TOKEN_MAX_AGE_SECONDS``.
        offset = counter['n']
        real_time = time.time
        django.core.signing.time.time = (  # ty: ignore[missing-attribute]
            lambda: real_time() + offset
        )
        try:
            return sign_result_token(payload)
        finally:
            django.core.signing.time.time = real_time  # ty: ignore[missing-attribute]

    return _make
