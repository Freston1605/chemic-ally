"""Pure validation for stored run metadata.

Stored metadata keeps partial legacy payloads valid while every present field
is checked against the shared parameter contract. Historical operation wording
is translated here. This module has no framework dependencies.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .contract_definitions import OPERATION_BOUNDS, ValidationIssue
from .contract_validation import (
    _AVAILABLE_COLUMNS_UNSPECIFIED,
    validate_column,
    validate_mobile_phase,
    validate_operation,
    validate_silica_ph,
)
from .legacy_operation_messages import legacy_operation_message


def _validate_stored_operation(
    data: Mapping[str, Any],
    *,
    prefix: tuple[str, ...],
) -> list[ValidationIssue]:
    translated_issues: list[ValidationIssue] = []
    for issue in validate_operation(data, prefix=prefix):
        field = issue.path[-1]
        legacy_message = legacy_operation_message(
            field,
            issue.code,
            data.get(field),
            operation_bounds=OPERATION_BOUNDS,
        )
        message = legacy_message if legacy_message is not None else issue.message
        translated_issues.append(ValidationIssue(issue.path, message, issue.code))
    return translated_issues


def _stored_group_mapping(
    value: Mapping[str, Any] | None,
    field: str,
    issues: list[ValidationIssue],
) -> Mapping[str, Any] | None:
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        issues.append(ValidationIssue(
            (field,), 'Must be a JSON object', 'invalid_metadata',
        ))
        return None
    return value


def validate_stored_metadata(
    mobile_phase: Mapping[str, Any] | None = None,
    column_config: Mapping[str, Any] | None = None,
    operation_config: Mapping[str, Any] | None = None,
    *,
    available_columns: Any = _AVAILABLE_COLUMNS_UNSPECIFIED,
) -> list[ValidationIssue]:
    """Validate present fields of stored run metadata.

    Omitted groups and omitted fields are left alone so historical partial
    payloads remain valid. Present values are checked against the same bounds,
    chemistry, availability, cross-field, and pH rules as the request path.
    """
    issues: list[ValidationIssue] = []
    mobile = _stored_group_mapping(
        mobile_phase, 'mobile_phase', issues
    )
    if mobile is not None:
        issues.extend(validate_mobile_phase(mobile, prefix=('mobile_phase',)))
    column = _stored_group_mapping(
        column_config, 'column_config', issues
    )
    if column is not None:
        issues.extend(validate_column(
            column,
            available_columns=available_columns,
            prefix=('column_config',),
        ))
    operation = _stored_group_mapping(
        operation_config, 'operation_config', issues
    )
    if operation is not None:
        issues.extend(_validate_stored_operation(
            operation, prefix=('operation_config',)
        ))

    issues.extend(validate_silica_ph(
        mobile if mobile is not None else {},
        column if column is not None else {},
        mobile_prefix=('mobile_phase',),
    ))
    return issues
