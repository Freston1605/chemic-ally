"""Shared expected browser-contract data for contract and page tests.

Every call returns a fresh literal so tests can assert full equality against
the exported contract without duplicating the expected structure across test
modules, and can mutate one copy without affecting another.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from hplc_simulator import parameter_contract as contract


def assert_contract_source_is_framework_free(test_case: Any) -> None:
    """Assert the pure contract module names no Django or DRF dependency."""
    source = Path(contract.__file__).read_text(encoding='utf-8')
    test_case.assertNotIn('django', source)
    test_case.assertNotIn('rest_framework', source)


def expected_browser_contract() -> dict[str, Any]:
    return {
        'chemistries': ['C18', 'C8', 'C4', 'Phenyl'],
        'bounds': {
            'mobile_phase': {
                'start_b': {'min': 0, 'max': 100},
                'end_b': {'min': 0, 'max': 100},
                'ramp_time': {'min': 0.5, 'max': 60},
                'ph': {'min': 2.0, 'max': 8.0},
                'buffer_concentration_mm': {'min': 1, 'max': 100},
            },
            'column': {
                'length_mm': {'min': 50, 'max': 250},
                'id_mm': {'min': 2.1, 'max': 4.6},
                'particle_size_um': {'min': 1.8, 'max': 5.0},
            },
            'operation': {
                'flow_rate_ml_min': {'min': 0.1, 'max': 5.0},
                'temperature_c': {'min': 20, 'max': 80},
                'injection_volume_ul': {'min': 1, 'max': 100},
                'dwell_time_min': {'min': 0.1, 'max': 10.0},
            },
        },
        'defaults': {
            'mobile_phase': {
                'start_b': 5,
                'end_b': 95,
                'ramp_time': 20,
                'ph': 3.0,
                'buffer_concentration_mm': 10,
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
        },
        'field_names': {
            'mobile_phase': {
                'start_b': 'start_b',
                'end_b': 'end_b',
                'ramp_time': 'ramp_time',
                'ph': 'ph',
                'buffer_concentration_mm': 'buffer_concentration_mm',
                'is_gradient': 'is_gradient',
            },
            'column': {
                'chemistry': 'column_chemistry',
                'length_mm': 'column_length_mm',
                'id_mm': 'column_id_mm',
                'particle_size_um': 'particle_size_um',
            },
            'operation': {
                'flow_rate_ml_min': 'flow_rate_ml_min',
                'temperature_c': 'temperature_c',
                'injection_volume_ul': 'injection_volume_ul',
                'dwell_time_min': 'dwell_time_min',
            },
        },
        'standard_column_sizes': {
            'length_mm': [50, 100, 150, 250],
            'id_mm': [2.1, 3.0, 4.6],
            'particle_size_um': [1.8, 3.0, 5.0],
        },
        'rules': {
            'messages': {
                'invalid_number': 'A valid number is required.',
                'bound_range': '{label} must be {min}-{max}',
                'end_b_before_start_b': 'End B% must be >= Start B%',
                'unsupported_chemistry': (
                    'Unsupported column chemistry {chemistry}'
                ),
                'unavailable_chemistry': (
                    'Column chemistry {chemistry} is not available for this '
                    'level'
                ),
                'silica_ph_exceeded': (
                    'pH {ph} may damage {chemistry} silica columns'
                ),
                'silica_ph_warning': (
                    'pH over {threshold} may degrade silica columns. '
                    'Consider a hybrid or polymer column.'
                ),
            },
            'ordering': {
                'start_field': 'start_b',
                'end_field': 'end_b',
                'operator': 'gte',
                'message_key': 'end_b_before_start_b',
            },
            'chemistry': {
                'field': 'column_chemistry',
                'operator': 'in',
                'unsupported_message_key': 'unsupported_chemistry',
                'unavailable_message_key': 'unavailable_chemistry',
            },
            'silica_ph': {
                'chemistry_field': 'column_chemistry',
                'ph_field': 'ph',
                'chemistry_operator': 'in',
                'chemistries': ['C18', 'C8', 'C4'],
                'ph_operator': 'gt',
                'ph_max': 7.5,
                'message_key': 'silica_ph_exceeded',
            },
        },
    }


LEGACY_OPERATION_MESSAGE_CASES: tuple[
    tuple[dict[str, Any], str, str], ...
] = (
    (
        {'flow_rate_ml_min': 0.0},
        'flow_rate_ml_min',
        'Flow rate must be strictly positive',
    ),
    (
        {'flow_rate_ml_min': -0.5},
        'flow_rate_ml_min',
        'Flow rate must be strictly positive',
    ),
    (
        {'temperature_c': 10},
        'temperature_c',
        'Temperature must be 20-80 C',
    ),
    (
        {'temperature_c': 100},
        'temperature_c',
        'Temperature must be 20-80 C',
    ),
    (
        {'injection_volume_ul': 0.5},
        'injection_volume_ul',
        'Injection volume must be 1-100 uL',
    ),
    (
        {'injection_volume_ul': 101},
        'injection_volume_ul',
        'Injection volume must be 1-100 uL',
    ),
)
