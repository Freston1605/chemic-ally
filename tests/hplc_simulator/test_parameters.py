"""Seam tests for the simulation parameter contract (candidate 3)."""

from hplc_simulator.simulation.parameters import (
    build_column_config,
    build_mobile_phase_config,
    build_operation_config,
    validate_column_mobile_phase_compatibility,
    validate_mobile_phase,
)


def test_build_configs_from_validated_dicts():
    mobile = build_mobile_phase_config({
        'start_b': 5, 'end_b': 95, 'ramp_time': 20, 'ph': 3.0,
        'buffer_concentration_mm': 10, 'is_gradient': True,
    })
    column = build_column_config({
        'chemistry': 'C18', 'length_mm': 150, 'id_mm': 4.6, 'particle_size_um': 5.0,
    })
    operation = build_operation_config({
        'flow_rate_ml_min': 1.0, 'temperature_c': 30, 'injection_volume_ul': 10,
        'dwell_time_min': 1.0,
    })

    assert mobile.end_b == 95
    assert column.chemistry == 'C18'
    assert operation.flow_rate_ml_min == 1.0


def test_contract_rules():
    assert validate_mobile_phase({'start_b': 90, 'end_b': 10}) == {
        'end_b': 'end_b must be greater than or equal to start_b'
    }
    assert validate_column_mobile_phase_compatibility(chemistry='C18', ph=8.0) == {
        'ph': 'pH 8.0 exceeds safe range for C18 silica columns (max ~7.5)'
    }
