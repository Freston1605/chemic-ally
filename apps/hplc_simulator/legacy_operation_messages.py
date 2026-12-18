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

_FLOW_RATE_MIN_VALUE = ('flow_rate_ml_min', 'min_value')

LEGACY_OPERATION_MESSAGES: Mapping[tuple[str, str], str] = {
    _FLOW_RATE_MIN_VALUE: 'Flow rate must be strictly positive',
    ('temperature_c', 'min_value'): 'Temperature must be 20-80 C',
    ('temperature_c', 'max_value'): 'Temperature must be 20-80 C',
    ('injection_volume_ul', 'min_value'): 'Injection volume must be 1-100 uL',
    ('injection_volume_ul', 'max_value'): 'Injection volume must be 1-100 uL',
}


def legacy_operation_message(
    field: str,
    code: str,
    value: Any,
) -> str | None:
    """Return the historical stored-metadata message when it applies."""
    key = (field, code)
    message = LEGACY_OPERATION_MESSAGES.get(key)
    if message is None:
        return None
    if key == _FLOW_RATE_MIN_VALUE and not (
        is_finite_number(value) and value <= 0
    ):
        return None
    return message
