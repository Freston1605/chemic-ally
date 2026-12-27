"""Column pressure estimation.

Single source of truth for HPLC backpressure/viscosity calculations and the
contract-shaped pressure estimate interface.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from ..parameter_contract import (
    PRESSURE_COLUMN_FIELDS,
    PRESSURE_OPERATION_FIELDS,
    ValidationIssue,
    validate_pressure_inputs,
)


def calculate_viscosity(temperature_c: float) -> float:
    """Calculate mobile phase viscosity at given temperature (Pa*s)."""
    temp_k = temperature_c + 273.15
    reference_viscosity = 0.001
    return reference_viscosity * math.exp(1800 * (1.0 / temp_k - 1.0 / 298.15))


def calculate_column_pressure(
    *,
    length_mm: float,
    id_mm: float,
    particle_size_um: float,
    flow_rate_ml_min: float,
    temperature_c: float,
) -> float:
    """
    Calculate system backpressure using an empirical HPLC pressure model.

    Reference: 150 x 4.6 mm, 5 um column at 1 mL/min, 30C ~ 120 bar.
    """
    viscosity = calculate_viscosity(temperature_c)
    reference_viscosity = calculate_viscosity(30.0)

    length_factor = length_mm / 150.0
    flow_factor = flow_rate_ml_min / 1.0
    particle_factor = (5.0 / particle_size_um) ** 2
    id_factor = (4.6 / id_mm) ** 2
    viscosity_factor = viscosity / reference_viscosity

    reference_pressure = 120.0
    pressure = (
        reference_pressure
        * length_factor
        * flow_factor
        * particle_factor
        * id_factor
        * viscosity_factor
    )
    return max(0.0, pressure)


@dataclass(frozen=True)
class PressureEstimate:
    """Outcome of a contract-validated pressure estimate."""

    pressure_bar: float | None = None
    issues: tuple[ValidationIssue, ...] = ()

    @property
    def is_valid(self) -> bool:
        """Return whether the inputs satisfied the parameter contract."""
        return not self.issues


def _pressure_group_mapping(
    source: Any,
    field_names: tuple[str, ...],
) -> Mapping[str, Any]:
    """Normalize a request mapping or validated engine config to a mapping."""
    if isinstance(source, Mapping):
        return source
    return {
        name: getattr(source, name)
        for name in field_names
        if hasattr(source, name)
    }


def estimate_column_pressure(
    column: Any,
    operation: Any,
) -> PressureEstimate:
    """Validate contract-shaped inputs and calculate column backpressure.

    Accepts either the column/operation mappings used by the simulate
    request or validated engine config objects. Invalid or missing fields are
    returned as canonical contract issues instead of reaching the formula.
    """
    column_data = _pressure_group_mapping(column, PRESSURE_COLUMN_FIELDS)
    operation_data = _pressure_group_mapping(
        operation,
        PRESSURE_OPERATION_FIELDS,
    )
    issues = validate_pressure_inputs(column_data, operation_data)
    if issues:
        return PressureEstimate(issues=tuple(issues))
    return PressureEstimate(
        pressure_bar=calculate_column_pressure(
            length_mm=column_data['length_mm'],
            id_mm=column_data['id_mm'],
            particle_size_um=column_data['particle_size_um'],
            flow_rate_ml_min=operation_data['flow_rate_ml_min'],
            temperature_c=operation_data['temperature_c'],
        )
    )
