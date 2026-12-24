"""Canonical simulation-parameter contract.

Owns bounds, choices, cross-field rules, and config construction for the HPLC
simulator. Serializers, model validation, and views adapt to this module.
"""

from __future__ import annotations

from typing import Any

from .engine import ColumnConfig, MobilePhaseConfig, OperationConfig

# Bounds / choices
START_B_MIN = 0.0
START_B_MAX = 100.0
END_B_MIN = 0.0
END_B_MAX = 100.0
RAMP_TIME_MIN = 0.5
RAMP_TIME_MAX = 60.0
PH_MIN = 2.0
PH_MAX = 8.0
BUFFER_CONCENTRATION_MIN_MM = 1.0
BUFFER_CONCENTRATION_MAX_MM = 100.0

FLOW_RATE_MIN = 0.1
FLOW_RATE_MAX = 5.0
TEMPERATURE_MIN_C = 20.0
TEMPERATURE_MAX_C = 80.0
INJECTION_VOLUME_MIN_UL = 1.0
INJECTION_VOLUME_MAX_UL = 100.0
DWELL_TIME_MIN = 0.1
DWELL_TIME_MAX = 10.0

COLUMN_LENGTHS_MM = (50.0, 100.0, 150.0, 250.0)
COLUMN_IDS_MM = (2.1, 3.0, 4.6)
PARTICLE_SIZES_UM = (1.8, 3.0, 5.0)

REVERSED_PHASE_CHEMISTRIES = ('C18', 'C8', 'C4', 'Phenyl')
UNSUPPORTED_CHEMISTRIES = ('HILIC', 'NP')
SUPPORTED_CHEMISTRIES = REVERSED_PHASE_CHEMISTRIES
SILICA_PH_MAX = 7.5
SILICA_CHEMISTRIES = ('C18', 'C8', 'C4')


class ParameterValidationError(ValueError):
    """Invalid simulation parameters."""


def _in_choices(value: float, choices: tuple[float, ...]) -> bool:
    return any(float(value) == choice for choice in choices)


def validate_mobile_phase(data: dict[str, Any]) -> dict[str, str]:
    errors: dict[str, str] = {}
    start_b = data.get('start_b')
    end_b = data.get('end_b')
    if start_b is not None and end_b is not None and end_b < start_b:
        errors['end_b'] = 'end_b must be greater than or equal to start_b'
    return errors


def validate_column_config(data: dict[str, Any]) -> dict[str, str]:
    errors: dict[str, str] = {}
    chemistry = data.get('chemistry')
    if chemistry in UNSUPPORTED_CHEMISTRIES:
        errors['chemistry'] = (
            f"{chemistry} retention model is not implemented. "
            "Only reversed-phase (C18, C8, C4, Phenyl) is supported."
        )

    length = data.get('length_mm')
    if length is not None and not _in_choices(length, COLUMN_LENGTHS_MM):
        errors['length_mm'] = (
            f"Invalid column length. Choose from {list(map(int, COLUMN_LENGTHS_MM))}"
        )

    column_id = data.get('id_mm')
    if column_id is not None and not _in_choices(column_id, COLUMN_IDS_MM):
        errors['id_mm'] = f"Invalid column ID. Choose from {list(COLUMN_IDS_MM)}"

    particle = data.get('particle_size_um')
    if particle is not None and not _in_choices(particle, PARTICLE_SIZES_UM):
        errors['particle_size_um'] = (
            f"Invalid particle size. Choose from {list(PARTICLE_SIZES_UM)}"
        )
    return errors


def validate_operation_config(data: dict[str, Any]) -> dict[str, str]:
    errors: dict[str, str] = {}
    flow = data.get('flow_rate_ml_min')
    if flow is not None and flow <= 0:
        errors['flow_rate_ml_min'] = 'Flow rate must be strictly positive'
    temp = data.get('temperature_c')
    if temp is not None and (temp < TEMPERATURE_MIN_C or temp > TEMPERATURE_MAX_C):
        errors['temperature_c'] = (
            f'Temperature must be {int(TEMPERATURE_MIN_C)}-{int(TEMPERATURE_MAX_C)} C'
        )
    inj = data.get('injection_volume_ul')
    if inj is not None and (
        inj < INJECTION_VOLUME_MIN_UL or inj > INJECTION_VOLUME_MAX_UL
    ):
        errors['injection_volume_ul'] = (
            'Injection volume must be '
            f'{int(INJECTION_VOLUME_MIN_UL)}-{int(INJECTION_VOLUME_MAX_UL)} uL'
        )
    dwell = data.get('dwell_time_min')
    if dwell is not None and (dwell < DWELL_TIME_MIN or dwell > DWELL_TIME_MAX):
        errors['dwell_time_min'] = (
            f'Dwell time must be {DWELL_TIME_MIN}-{DWELL_TIME_MAX} min'
        )
    return errors


def validate_column_mobile_phase_compatibility(
    *, chemistry: str, ph: float
) -> dict[str, str]:
    if chemistry in SILICA_CHEMISTRIES and ph > SILICA_PH_MAX:
        return {
            'ph': (
                f"pH {ph} exceeds safe range for {chemistry} "
                f"silica columns (max ~{SILICA_PH_MAX})"
            )
        }
    return {}


def build_mobile_phase_config(data: dict[str, Any]) -> MobilePhaseConfig:
    return MobilePhaseConfig(
        start_b=data['start_b'],
        end_b=data['end_b'],
        ramp_time=data['ramp_time'],
        ph=data['ph'],
        buffer_concentration_mm=data['buffer_concentration_mm'],
        is_gradient=data.get('is_gradient', True),
    )


def build_column_config(data: dict[str, Any]) -> ColumnConfig:
    return ColumnConfig(
        chemistry=data['chemistry'],
        length_mm=data['length_mm'],
        id_mm=data['id_mm'],
        particle_size_um=data['particle_size_um'],
    )


def build_operation_config(data: dict[str, Any]) -> OperationConfig:
    return OperationConfig(
        flow_rate_ml_min=data['flow_rate_ml_min'],
        temperature_c=data['temperature_c'],
        injection_volume_ul=data['injection_volume_ul'],
        dwell_time_min=data.get('dwell_time_min', 1.0),
    )
