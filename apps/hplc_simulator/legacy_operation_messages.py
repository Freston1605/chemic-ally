"""Legacy wording compatibility for stored operation metadata.

This module stays pure and separate from the parameter contract core so the
historical stored-metadata message mapping cannot spread through contract
rules. The contract remains the single public interface and still owns
stored-metadata validation.
"""

from __future__ import annotations

from typing import Any

from .numeric_values import is_finite_number

FLOW_RATE_FIELD = 'flow_rate_ml_min'
FLOW_RATE_POSITIVE_LIMIT = 0
FLOW_RATE_LEGACY_MESSAGE = 'Flow rate must be strictly positive'

LEGACY_OPERATION_MESSAGES: dict[tuple[str, str], str] = {
    ('temperature_c', 'min_value'): 'Temperature must be 20-80 C',
    ('temperature_c', 'max_value'): 'Temperature must be 20-80 C',
    ('injection_volume_ul', 'min_value'): (
        'Injection volume must be 1-100 uL'
    ),
    ('injection_volume_ul', 'max_value'): (
        'Injection volume must be 1-100 uL'
    ),
}


def legacy_operation_message(
    field: str,
    code: str,
    value: Any,
) -> str | None:
    """Return the historical stored-metadata message when a rule applies."""
    message = LEGACY_OPERATION_MESSAGES.get((field, code))
    if message is not None:
        return message
    if (
        field == FLOW_RATE_FIELD
        and code == 'min_value'
        and is_finite_number(value)
        and value <= FLOW_RATE_POSITIVE_LIMIT
    ):
        return FLOW_RATE_LEGACY_MESSAGE
    return None
