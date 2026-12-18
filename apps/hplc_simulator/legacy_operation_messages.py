"""Legacy wording compatibility for stored operation metadata.

This module stays pure and separate from the parameter contract core so the
historical stored-metadata message mapping cannot spread through contract
rules. The contract remains the single public interface and still owns
stored-metadata validation.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping
from typing import Any


def _is_non_positive(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
        and value <= 0
    )


LEGACY_OPERATION_MESSAGES: Mapping[
    tuple[str, str], tuple[str, Callable[[Any], bool] | None]
] = {
    ('flow_rate_ml_min', 'min_value'): (
        'Flow rate must be strictly positive',
        _is_non_positive,
    ),
    ('temperature_c', 'min_value'): ('Temperature must be 20-80 C', None),
    ('temperature_c', 'max_value'): ('Temperature must be 20-80 C', None),
    ('injection_volume_ul', 'min_value'): (
        'Injection volume must be 1-100 uL',
        None,
    ),
    ('injection_volume_ul', 'max_value'): (
        'Injection volume must be 1-100 uL',
        None,
    ),
}


def legacy_operation_message(
    field: str,
    code: str,
    value: Any,
) -> str | None:
    """Return the historical stored-metadata message when it applies."""
    legacy = LEGACY_OPERATION_MESSAGES.get((field, code))
    if legacy is None:
        return None
    message, applies = legacy
    if applies is not None and not applies(value):
        return None
    return message
