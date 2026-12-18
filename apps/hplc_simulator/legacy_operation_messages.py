"""Legacy wording compatibility for stored operation metadata.

This module stays pure and separate from the parameter contract core so the
historical stored-metadata message mapping cannot spread through contract
rules. The contract remains the single public interface and still owns
stored-metadata validation.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from .numeric_values import is_finite_number


@dataclass(frozen=True)
class LegacyOperationMessageRule:
    """One historical stored-metadata message for a field/code pair."""

    field: str
    code: str
    message: str
    applies: Callable[[Any], bool] | None = None

    def matches(self, field: str, code: str, value: Any) -> bool:
        if self.field != field or self.code != code:
            return False
        return self.applies is None or self.applies(value)


def _is_non_positive_number(value: Any) -> bool:
    return is_finite_number(value) and value <= 0


LEGACY_OPERATION_MESSAGE_RULES: tuple[LegacyOperationMessageRule, ...] = (
    LegacyOperationMessageRule(
        field='flow_rate_ml_min',
        code='min_value',
        message='Flow rate must be strictly positive',
        applies=_is_non_positive_number,
    ),
    LegacyOperationMessageRule(
        field='temperature_c',
        code='min_value',
        message='Temperature must be 20-80 C',
    ),
    LegacyOperationMessageRule(
        field='temperature_c',
        code='max_value',
        message='Temperature must be 20-80 C',
    ),
    LegacyOperationMessageRule(
        field='injection_volume_ul',
        code='min_value',
        message='Injection volume must be 1-100 uL',
    ),
    LegacyOperationMessageRule(
        field='injection_volume_ul',
        code='max_value',
        message='Injection volume must be 1-100 uL',
    ),
)


def legacy_operation_message(
    field: str,
    code: str,
    value: Any,
) -> str | None:
    """Return the historical stored-metadata message when a rule applies."""
    for rule in LEGACY_OPERATION_MESSAGE_RULES:
        if rule.matches(field, code, value):
            return rule.message
    return None
