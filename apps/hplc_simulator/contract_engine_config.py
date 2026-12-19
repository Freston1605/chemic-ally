"""Pure engine configuration builders for the parameter contract.

Builders merge contract defaults, validate values, and construct the engine
configuration dataclasses through lazy imports. This module has no framework
dependencies.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from .contract_definitions import (
    COLUMN_DEFAULTS,
    MOBILE_PHASE_DEFAULTS,
    OPERATION_DEFAULTS,
    ValidationIssue,
)
from .contract_validation import (
    validate_column,
    validate_mobile_phase,
    validate_operation,
)


def _validated_config_values(
    defaults: Mapping[str, Any],
    data: Mapping[str, Any],
    validator: Callable[[Mapping[str, Any]], list[ValidationIssue]],
    label: str,
) -> dict[str, Any]:
    """Merge defaults, validate the result, and return validated values."""
    values = {**defaults, **data}
    issues = validator(values)
    if issues:
        details = ' '.join(issue.message for issue in issues)
        raise ValueError(f'Invalid {label} configuration: {details}')
    return values


def build_mobile_phase_config(data: Mapping[str, Any]):
    """Build an engine MobilePhaseConfig using contract defaults."""
    from .simulation.engine import MobilePhaseConfig

    values = _validated_config_values(
        MOBILE_PHASE_DEFAULTS, data, validate_mobile_phase, 'mobile phase'
    )
    return MobilePhaseConfig(
        start_b=values['start_b'],
        end_b=values['end_b'],
        ramp_time=values['ramp_time'],
        ph=values['ph'],
        buffer_concentration_mm=values['buffer_concentration_mm'],
        is_gradient=values['is_gradient'],
    )


def build_column_config(data: Mapping[str, Any]):
    """Build an engine ColumnConfig using contract defaults."""
    from .simulation.engine import ColumnConfig

    values = _validated_config_values(
        COLUMN_DEFAULTS, data, validate_column, 'column'
    )
    return ColumnConfig(
        chemistry=values['chemistry'],
        length_mm=values['length_mm'],
        id_mm=values['id_mm'],
        particle_size_um=values['particle_size_um'],
    )


def build_operation_config(data: Mapping[str, Any]):
    """Build an engine OperationConfig using contract defaults."""
    from .simulation.engine import OperationConfig

    values = _validated_config_values(
        OPERATION_DEFAULTS, data, validate_operation, 'operation'
    )
    return OperationConfig(
        flow_rate_ml_min=values['flow_rate_ml_min'],
        temperature_c=values['temperature_c'],
        injection_volume_ul=values['injection_volume_ul'],
        dwell_time_min=values['dwell_time_min'],
    )
