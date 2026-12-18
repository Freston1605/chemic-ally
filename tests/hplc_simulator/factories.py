"""Reusable test-data factories for the HPLC simulator API tests.

Keeps level, analyte, and browser-shaped request payloads identical across
fixtures and TestCase setUp methods without touching the database at import
time.
"""

from __future__ import annotations

from typing import Any

from hplc_simulator.models import Analyte, Level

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


def simulate_payload(level_id: int) -> dict[str, Any]:
    """Exact ``SimulationRequestSerializer`` shape the browser client sends."""
    return {
        'level_id': level_id,
        'mobile_phase': {
            'start_b': 5,
            'end_b': 95,
            'ramp_time': 20,
            'ph': 3.0,
            'buffer_concentration_mm': 25,
            'is_gradient': True,
        },
        'column': {
            'chemistry': 'C18',
            'length_mm': 150,
            'id_mm': 4.6,
            'particle_size_um': 5.0,
        },
        'operation': {
            'flow_rate_ml_min': 1.0,
            'temperature_c': 30,
            'injection_volume_ul': 10,
            'dwell_time_min': 1.0,
        },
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
