"""Shared expected browser-contract data for contract and page tests.

Every call returns a fresh literal so tests can assert full equality against
the exported contract without duplicating the expected structure across test
modules, and can mutate one copy without affecting another.
"""

from __future__ import annotations

from typing import Any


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
                'kind': 'condition',
                'conditions': [
                    {
                        'left_field': 'end_b',
                        'operator': '<',
                        'right_field': 'start_b',
                        'numeric': True,
                    },
                ],
                'error_field': 'end_b',
                'message_key': 'end_b_before_start_b',
            },
            'chemistry': {
                'kind': 'chemistry',
                'field': 'column_chemistry',
                'operator': 'not_in',
                'whitelist_key': 'chemistries',
                'availability_key': 'available_columns',
                'error_field': 'column_chemistry',
                'unsupported_message_key': 'unsupported_chemistry',
                'unavailable_message_key': 'unavailable_chemistry',
                'message_values': {'chemistry': 'column_chemistry'},
            },
            'silica_ph': {
                'kind': 'condition',
                'conditions': [
                    {
                        'left_field': 'column_chemistry',
                        'operator': 'in',
                        'right_value': ['C18', 'C8', 'C4'],
                        'numeric': False,
                    },
                    {
                        'left_field': 'ph',
                        'operator': '>',
                        'right_value': 7.5,
                        'numeric': True,
                    },
                ],
                'error_field': 'ph',
                'message_key': 'silica_ph_exceeded',
                'message_values': {
                    'ph': 'ph',
                    'chemistry': 'column_chemistry',
                },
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
