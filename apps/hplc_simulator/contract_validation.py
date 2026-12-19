"""Pure field, cross-field, chemistry, and silica pH validation rules.

Validators report canonical ``ValidationIssue`` values addressed by field path
so adapters can shape errors for the request, stored metadata, or browser.
This module has no framework dependencies.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .contract_definitions import (
    CHEMISTRY_RULE,
    COLUMN_BOUNDS,
    COLUMN_CHEMISTRIES,
    INVALID_NUMBER_MESSAGE,
    MOBILE_PHASE_BOUNDS,
    OPERATION_BOUNDS,
    ORDERING_RULE,
    SILICA_PH_RULE,
    UNSUPPORTED_COLUMN_CHEMISTRIES,
    ValidationIssue,
    matches_rule_operator,
)
from .numeric_values import is_finite_number

_AVAILABLE_COLUMNS_UNSPECIFIED = object()


def _bound_issue(
    path: tuple[str, ...],
    value: Any,
    bounds: tuple[float, float],
) -> ValidationIssue | None:
    minimum, maximum = bounds
    if not is_finite_number(value):
        return ValidationIssue(path, INVALID_NUMBER_MESSAGE, 'invalid_number')
    if value < minimum:
        return ValidationIssue(
            path,
            f'Ensure this value is greater than or equal to {minimum}.',
            'min_value',
        )
    if value > maximum:
        return ValidationIssue(
            path,
            f'Ensure this value is less than or equal to {maximum}.',
            'max_value',
        )
    return None


def _validate_numeric_group(
    data: Mapping[str, Any],
    bounds: Mapping[str, tuple[float, float]],
    prefix: tuple[str, ...],
) -> list[ValidationIssue]:
    issues: list[ValidationIssue] = []
    for name, (minimum, maximum) in bounds.items():
        if name not in data:
            continue
        issue = _bound_issue(prefix + (name,), data[name], (minimum, maximum))
        if issue is not None:
            issues.append(issue)
    return issues


def validate_mobile_phase(
    data: Mapping[str, Any],
    *,
    prefix: tuple[str, ...] = ('mobile_phase',),
) -> list[ValidationIssue]:
    """Validate present mobile-phase fields and cross-field ordering."""
    issues = _validate_numeric_group(data, MOBILE_PHASE_BOUNDS, prefix)
    rule = ORDERING_RULE
    start_b = data.get(rule['right_field'])
    end_b = data.get(rule['left_field'])
    if (
        is_finite_number(start_b)
        and is_finite_number(end_b)
        and matches_rule_operator(rule['operator'], end_b, start_b)
    ):
        issues.append(ValidationIssue(
            prefix + (rule['error_field'],),
            f"{rule['left_field']} must be greater than or equal to "
            f"{rule['right_field']}",
            rule['message_key'],
        ))
    return issues


def normalize_available_columns(available_columns: Any) -> tuple[str, ...]:
    """Return a clean tuple of chemistry codes; malformed input is empty."""
    if not isinstance(available_columns, (list, tuple, set, frozenset)):
        return ()
    return tuple(
        value for value in available_columns if isinstance(value, str)
    )


def validate_column_availability(
    chemistry: Any,
    *,
    available_columns: Any = None,
    prefix: tuple[str, ...] = ('column',),
) -> list[ValidationIssue]:
    """Validate chemistry availability against a Level's available columns.

    Missing or malformed available columns normalize to an empty set, so no
    chemistry is considered available for that Level.
    """
    rule = CHEMISTRY_RULE
    if not matches_rule_operator(
        rule['operator'],
        chemistry,
        normalize_available_columns(available_columns),
    ):
        return []
    return [ValidationIssue(
        prefix + (rule['_issue_field'],),
        f'Column chemistry {chemistry} is not available for this level',
        rule['unavailable_message_key'],
    )]


def validate_column_chemistry(
    chemistry: Any,
    *,
    available_columns: Any = _AVAILABLE_COLUMNS_UNSPECIFIED,
    prefix: tuple[str, ...] = ('column',),
) -> list[ValidationIssue]:
    """Validate the chemistry whitelist and optional Level availability.

    Omitting ``available_columns`` skips the Level-availability check. Passing
    any value, including ``None`` for an absent or malformed Level list, runs
    availability validation.
    """
    rule = CHEMISTRY_RULE
    path = prefix + (rule['_issue_field'],)
    if chemistry in UNSUPPORTED_COLUMN_CHEMISTRIES:
        return [ValidationIssue(
            path,
            f'{chemistry} retention model is not implemented. '
            'Only reversed-phase (C18, C8, C4, Phenyl) is supported.',
            rule['unsupported_message_key'],
        )]
    if matches_rule_operator(
        rule['operator'], chemistry, COLUMN_CHEMISTRIES
    ):
        return [ValidationIssue(
            path,
            f"Unsupported column chemistry {chemistry!r}. "
            'Choose from C18, C8, C4, Phenyl.',
            rule['_unknown_code'],
        )]
    if available_columns is not _AVAILABLE_COLUMNS_UNSPECIFIED:
        return validate_column_availability(
            chemistry,
            available_columns=available_columns,
            prefix=prefix,
        )
    return []


def validate_column(
    data: Mapping[str, Any],
    *,
    available_columns: Any = _AVAILABLE_COLUMNS_UNSPECIFIED,
    prefix: tuple[str, ...] = ('column',),
) -> list[ValidationIssue]:
    """Validate present column fields, chemistry, and dimensions."""
    issues = _validate_numeric_group(data, COLUMN_BOUNDS, prefix)
    if 'chemistry' in data:
        issues.extend(validate_column_chemistry(
            data['chemistry'],
            available_columns=available_columns,
            prefix=prefix,
        ))
    return issues


def validate_operation(
    data: Mapping[str, Any],
    *,
    prefix: tuple[str, ...] = ('operation',),
) -> list[ValidationIssue]:
    """Validate present operation fields."""
    return _validate_numeric_group(data, OPERATION_BOUNDS, prefix)


def validate_silica_ph(
    mobile_phase: Mapping[str, Any],
    column: Mapping[str, Any],
    *,
    mobile_prefix: tuple[str, ...] = ('mobile_phase',),
) -> list[ValidationIssue]:
    """Apply the silica pH safety rule when both inputs are present."""
    rule = SILICA_PH_RULE
    ph = mobile_phase.get(rule['field'])
    chemistry = column.get(rule['_guard_source_field'])
    if (
        not is_finite_number(ph)
        or not matches_rule_operator(
            rule['guard_operator'], chemistry, rule['guard_values']
        )
        or not matches_rule_operator(rule['operator'], ph, rule['threshold'])
    ):
        return []
    return [ValidationIssue(
        mobile_prefix + (rule['error_field'],),
        f'pH {ph} exceeds safe range for {chemistry} '
        f"silica columns (max ~{rule['threshold']})",
        rule['message_key'],
    )]
