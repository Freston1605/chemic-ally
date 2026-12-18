"""Legacy wording compatibility for stored operation metadata.

This module stays pure and separate from the parameter contract core so the
historical stored-metadata message mapping cannot spread through contract
rules. The contract remains the single public interface and still owns
stored-metadata validation.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .numeric_values import is_finite_number

FLOW_RATE_FIELD = 'flow_rate_ml_min'
FLOW_RATE_POSITIVE_LIMIT = 0
FLOW_RATE_LEGACY_MESSAGE = 'Flow rate must be strictly positive'

LEGACY_OPERATION_MESSAGE_TEMPLATES: dict[str, str] = {
    'temperature_c': 'Temperature must be {min}-{max} C',
    'injection_volume_ul': 'Injection volume must be {min}-{max} uL',
}
_BOUND_ISSUE_CODES = ('min_value', 'max_value')


def legacy_operation_message(
    field: str,
    code: str,
    value: Any,
    *,
    operation_bounds: Mapping[str, tuple[float, float]],
) -> str | None:
    """Return the historical stored-metadata message when a rule applies.

    Bound-based messages are derived from the contract's own bounds passed in
    by the caller so the historical wording cannot drift from the contract.
    """
    template = LEGACY_OPERATION_MESSAGE_TEMPLATES.get(field)
    if template is not None and code in _BOUND_ISSUE_CODES:
        minimum, maximum = operation_bounds[field]
        return template.format(min=minimum, max=maximum)
    if (
        field == FLOW_RATE_FIELD
        and code == 'min_value'
        and is_finite_number(value)
        and value <= FLOW_RATE_POSITIVE_LIMIT
    ):
        return FLOW_RATE_LEGACY_MESSAGE
    return None
