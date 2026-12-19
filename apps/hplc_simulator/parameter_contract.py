"""Pure Simulation parameter contract for the HPLC simulator.

This single framework-neutral module owns bounds, defaults, allowed column
chemistries, standard column sizes, declarative cross-field rules, canonical
validation issues, stored-metadata validation, engine configuration
construction, browser contract export, and presentation error adapters. It has
no framework dependencies so it can be imported and tested on its own.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field as dataclass_field, fields
from typing import Any

COLUMN_CHEMISTRIES = ('C18', 'C8', 'C4', 'Phenyl')
SILICA_COLUMN_CHEMISTRIES = ('C18', 'C8', 'C4')
UNSUPPORTED_COLUMN_CHEMISTRIES = ('HILIC', 'NP')
SILICA_PH_MAX = 7.5

MOBILE_PHASE_BOUNDS: dict[str, tuple[float, float]] = {
    'start_b': (0, 100),
    'end_b': (0, 100),
    'ramp_time': (0.5, 60),
    'ph': (2.0, 8.0),
    'buffer_concentration_mm': (1, 100),
}
COLUMN_BOUNDS: dict[str, tuple[float, float]] = {
    'length_mm': (50, 250),
    'id_mm': (2.1, 4.6),
    'particle_size_um': (1.8, 5.0),
}
OPERATION_BOUNDS: dict[str, tuple[float, float]] = {
    'flow_rate_ml_min': (0.1, 5.0),
    'temperature_c': (20, 80),
    'injection_volume_ul': (1, 100),
    'dwell_time_min': (0.1, 10.0),
}
PARAMETER_BOUNDS = {
    'mobile_phase': MOBILE_PHASE_BOUNDS,
    'column': COLUMN_BOUNDS,
    'operation': OPERATION_BOUNDS,
}

MOBILE_PHASE_DEFAULTS: dict[str, Any] = {
    'start_b': 5,
    'end_b': 95,
    'ramp_time': 20,
    'ph': 3.0,
    'buffer_concentration_mm': 10,
    'is_gradient': True,
}
COLUMN_DEFAULTS: dict[str, Any] = {
    'chemistry': 'C18',
    'length_mm': 150,
    'id_mm': 4.6,
    'particle_size_um': 5.0,
}
OPERATION_DEFAULTS: dict[str, Any] = {
    'flow_rate_ml_min': 1.0,
    'temperature_c': 30,
    'injection_volume_ul': 10,
    'dwell_time_min': 1.0,
}

STANDARD_COLUMN_SIZES = {
    'length_mm': (50, 100, 150, 250),
    'id_mm': (2.1, 3.0, 4.6),
    'particle_size_um': (1.8, 3.0, 5.0),
}

INVALID_NUMBER_MESSAGE = 'A valid number is required.'

BROWSER_MESSAGE_TEMPLATES: dict[str, str] = {
    'invalid_number': INVALID_NUMBER_MESSAGE,
    'bound_range': '{label} must be {min}-{max}',
    'end_b_before_start_b': 'End B% must be >= Start B%',
    'unsupported_chemistry': 'Unsupported column chemistry {chemistry}',
    'unavailable_chemistry': (
        'Column chemistry {chemistry} is not available for this level'
    ),
    'silica_ph_exceeded': 'pH {ph} may damage {chemistry} silica columns',
}

_RULE_OPERATORS: dict[str, Callable[[Any, Any], bool]] = {
    '<': lambda left, right: left < right,
    '>': lambda left, right: left > right,
    'in': lambda left, right: left in right,
    'not_in': lambda left, right: left not in right,
}


@dataclass(frozen=True)
class RuleDescriptor:
    """Shared identity, operator, and result path for a declarative rule."""

    kind: str
    operator: str
    error_field: str


@dataclass(frozen=True)
class OrderingRule(RuleDescriptor):
    """Cross-field comparison rule for mobile-phase start/end ordering."""

    left_field: str
    right_field: str
    message_key: str


@dataclass(frozen=True)
class FieldRule(RuleDescriptor):
    """Rule evaluated against one parameter field."""

    field: str


@dataclass(frozen=True)
class MessageValuesRule(FieldRule):
    """Field rule with message-template substitution values."""

    message_values: dict[str, str]


@dataclass(frozen=True)
class ChemistryRule(MessageValuesRule):
    """Chemistry whitelist and Level-availability rule descriptor."""

    whitelist_key: str
    availability_key: str
    unsupported_message_key: str
    unavailable_message_key: str
    issue_field: str = dataclass_field(metadata={'server_only': True})
    unknown_code: str = dataclass_field(metadata={'server_only': True})


@dataclass(frozen=True)
class SilicaPhRule(MessageValuesRule):
    """Silica-column pH threshold rule with a chemistry guard."""

    threshold: float
    browser_guard_field: str = dataclass_field(
        metadata={'browser_key': 'guard_field'}
    )
    guard_operator: str
    guard_values: tuple[str, ...]
    message_key: str
    server_guard_field: str = dataclass_field(
        metadata={'server_only': True}
    )


# Single typed rule descriptors shared by Python validators and the generic
# browser export. Server-only fields are skipped during browser serialization;
# browser-specific field names are mapped through field metadata.
ORDERING_RULE = OrderingRule(
    kind='compare',
    operator='<',
    error_field='end_b',
    left_field='end_b',
    right_field='start_b',
    message_key='end_b_before_start_b',
)
CHEMISTRY_RULE = ChemistryRule(
    kind='chemistry',
    operator='not_in',
    error_field='column_chemistry',
    field='column_chemistry',
    message_values={'chemistry': 'column_chemistry'},
    whitelist_key='chemistries',
    availability_key='available_columns',
    unsupported_message_key='unsupported_chemistry',
    unavailable_message_key='unavailable_chemistry',
    issue_field='chemistry',
    unknown_code='unknown_chemistry',
)
SILICA_PH_RULE = SilicaPhRule(
    kind='threshold',
    operator='>',
    error_field='ph',
    field='ph',
    message_values={
        'ph': 'ph',
        'chemistry': 'column_chemistry',
    },
    threshold=SILICA_PH_MAX,
    browser_guard_field='column_chemistry',
    guard_operator='in',
    guard_values=SILICA_COLUMN_CHEMISTRIES,
    message_key='silica_ph_exceeded',
    server_guard_field='chemistry',
)


@dataclass(frozen=True)
class ValidationIssue:
    """One canonical validation failure addressed by field path."""

    path: tuple[str, ...]
    message: str
    code: str


def matches_rule_operator(
    operator_name: str,
    left: Any,
    right: Any,
) -> bool:
    """Apply a declarative contract rule operator."""
    return _RULE_OPERATORS[operator_name](left, right)


def is_finite_number(value: Any) -> bool:
    """Return True only for non-boolean finite int/float values."""
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


_AVAILABLE_COLUMNS_NOT_PROVIDED = object()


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
    start_b = data.get(rule.right_field)
    end_b = data.get(rule.left_field)
    if (
        is_finite_number(start_b)
        and is_finite_number(end_b)
        and matches_rule_operator(rule.operator, end_b, start_b)
    ):
        issues.append(ValidationIssue(
            prefix + (rule.error_field,),
            f"{rule.left_field} must be greater than or equal to "
            f"{rule.right_field}",
            rule.message_key,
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
        rule.operator,
        chemistry,
        normalize_available_columns(available_columns),
    ):
        return []
    return [ValidationIssue(
        prefix + (rule.issue_field,),
        f'Column chemistry {chemistry} is not available for this level',
        rule.unavailable_message_key,
    )]


def validate_column_chemistry(
    chemistry: Any,
    *,
    available_columns: Any = _AVAILABLE_COLUMNS_NOT_PROVIDED,
    prefix: tuple[str, ...] = ('column',),
) -> list[ValidationIssue]:
    """Validate the chemistry whitelist and optional Level availability.

    Omitting ``available_columns`` skips the Level-availability check. Passing
    any value, including ``None`` for an absent or malformed Level list, runs
    availability validation.
    """
    rule = CHEMISTRY_RULE
    path = prefix + (rule.issue_field,)
    if chemistry in UNSUPPORTED_COLUMN_CHEMISTRIES:
        return [ValidationIssue(
            path,
            f'{chemistry} retention model is not implemented. '
            'Only reversed-phase (C18, C8, C4, Phenyl) is supported.',
            rule.unsupported_message_key,
        )]
    if matches_rule_operator(
        rule.operator, chemistry, COLUMN_CHEMISTRIES
    ):
        return [ValidationIssue(
            path,
            f"Unsupported column chemistry {chemistry!r}. "
            'Choose from C18, C8, C4, Phenyl.',
            rule.unknown_code,
        )]
    if available_columns is not _AVAILABLE_COLUMNS_NOT_PROVIDED:
        return validate_column_availability(
            chemistry,
            available_columns=available_columns,
            prefix=prefix,
        )
    return []


def validate_column(
    data: Mapping[str, Any],
    *,
    available_columns: Any = _AVAILABLE_COLUMNS_NOT_PROVIDED,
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
    ph = mobile_phase.get(rule.field)
    chemistry = column.get(rule.server_guard_field)
    if (
        not is_finite_number(ph)
        or not matches_rule_operator(
            rule.guard_operator, chemistry, rule.guard_values
        )
        or not matches_rule_operator(rule.operator, ph, rule.threshold)
    ):
        return []
    return [ValidationIssue(
        mobile_prefix + (rule.error_field,),
        f'pH {ph} exceeds safe range for {chemistry} '
        f"silica columns (max ~{rule.threshold})",
        rule.message_key,
    )]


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
    available_columns: Any = _AVAILABLE_COLUMNS_NOT_PROVIDED,
) -> list[ValidationIssue]:
    """Validate present fields of stored run metadata.

    Omitted groups and omitted fields are left alone so historical partial
    payloads remain valid. Present values are checked against the same bounds,
    chemistry, availability, cross-field, and pH rules as the request path.
    """
    issues: list[ValidationIssue] = []
    mobile = _stored_group_mapping(mobile_phase, 'mobile_phase', issues)
    if mobile is not None:
        issues.extend(validate_mobile_phase(mobile, prefix=('mobile_phase',)))
    column = _stored_group_mapping(column_config, 'column_config', issues)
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


def errors_from_issues(
    issues: Sequence[ValidationIssue],
    *,
    single_leaf_message: bool = False,
) -> dict[str, Any]:
    """Translate canonical contract issue paths into nested error dicts.

    Leaves map to lists of all messages by default. With
    ``single_leaf_message=True`` each leaf maps to its first message string so
    legacy scalar error shapes stay exact.
    """
    errors: dict[str, Any] = {}
    for issue in issues:
        cursor: dict[str, Any] = errors
        for part in issue.path[:-1]:
            nested = cursor.get(part)
            if not isinstance(nested, dict):
                nested = {}
                cursor[part] = nested
            cursor = nested
        leaf = issue.path[-1]
        if single_leaf_message:
            cursor.setdefault(leaf, issue.message)
            continue
        messages = cursor.setdefault(leaf, [])
        messages.append(issue.message)
    return errors


def collapsed_errors_from_issues(
    issues: Sequence[ValidationIssue],
) -> dict[str, str]:
    """Translate issues into top-level field keys with space-joined messages."""
    grouped: dict[str, list[str]] = {}
    for issue in issues:
        grouped.setdefault(issue.path[0], []).append(issue.message)
    return {
        field: ' '.join(messages)
        for field, messages in grouped.items()
    }


def _build_engine_config(
    data: Mapping[str, Any],
    *,
    defaults: Mapping[str, Any],
    validator: Callable[[Mapping[str, Any]], list[ValidationIssue]],
    label: str,
    config_class: type[Any],
) -> Any:
    """Merge defaults, validate, and construct an engine config dataclass."""
    values = {**defaults, **data}
    issues = validator(values)
    if issues:
        details = ' '.join(issue.message for issue in issues)
        raise ValueError(f'Invalid {label} configuration: {details}')
    return config_class(**{
        config_field.name: values[config_field.name]
        for config_field in fields(config_class)
    })


def build_mobile_phase_config(data: Mapping[str, Any]):
    """Build an engine MobilePhaseConfig using contract defaults."""
    from .simulation.engine import MobilePhaseConfig

    return _build_engine_config(
        data,
        defaults=MOBILE_PHASE_DEFAULTS,
        validator=validate_mobile_phase,
        label='mobile phase',
        config_class=MobilePhaseConfig,
    )


def build_column_config(data: Mapping[str, Any]):
    """Build an engine ColumnConfig using contract defaults."""
    from .simulation.engine import ColumnConfig

    return _build_engine_config(
        data,
        defaults=COLUMN_DEFAULTS,
        validator=validate_column,
        label='column',
        config_class=ColumnConfig,
    )


def build_operation_config(data: Mapping[str, Any]):
    """Build an engine OperationConfig using contract defaults."""
    from .simulation.engine import OperationConfig

    return _build_engine_config(
        data,
        defaults=OPERATION_DEFAULTS,
        validator=validate_operation,
        label='operation',
        config_class=OperationConfig,
    )


def _browser_json_value(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {
            key: _browser_json_value(item) for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [_browser_json_value(item) for item in value]
    return value


def _browser_rule_payload(rule: Any) -> dict[str, Any]:
    """Serialize a typed rule descriptor generically for the browser."""
    payload: dict[str, Any] = {}
    for rule_field in fields(rule):
        if rule_field.metadata.get('server_only'):
            continue
        if rule_field.name.startswith('_'):
            continue
        value = getattr(rule, rule_field.name)
        if value is None:
            continue
        key = rule_field.metadata.get('browser_key', rule_field.name)
        payload[key] = _browser_json_value(value)
    return payload


def _browser_rules() -> dict[str, Any]:
    """Return browser JSON shapes for rules and message templates."""
    return {
        'messages': dict(BROWSER_MESSAGE_TEMPLATES),
        'ordering': _browser_rule_payload(ORDERING_RULE),
        'chemistry': _browser_rule_payload(CHEMISTRY_RULE),
        'silica_ph': _browser_rule_payload(SILICA_PH_RULE),
    }


def get_browser_contract() -> dict[str, Any]:
    """Return JSON-serializable parameter metadata for the browser."""
    return {
        'chemistries': list(COLUMN_CHEMISTRIES),
        'bounds': {
            group: {
                name: {'min': minimum, 'max': maximum}
                for name, (minimum, maximum) in bounds.items()
            }
            for group, bounds in PARAMETER_BOUNDS.items()
        },
        'defaults': {
            'mobile_phase': dict(MOBILE_PHASE_DEFAULTS),
            'column': dict(COLUMN_DEFAULTS),
            'operation': dict(OPERATION_DEFAULTS),
        },
        'standard_column_sizes': {
            name: list(sizes)
            for name, sizes in STANDARD_COLUMN_SIZES.items()
        },
        'rules': _browser_rules(),
    }


__all__ = [
    'BROWSER_MESSAGE_TEMPLATES',
    'CHEMISTRY_RULE',
    'COLUMN_BOUNDS',
    'COLUMN_CHEMISTRIES',
    'COLUMN_DEFAULTS',
    'ChemistryRule',
    'INVALID_NUMBER_MESSAGE',
    'MOBILE_PHASE_BOUNDS',
    'MOBILE_PHASE_DEFAULTS',
    'OPERATION_BOUNDS',
    'OPERATION_DEFAULTS',
    'ORDERING_RULE',
    'OrderingRule',
    'PARAMETER_BOUNDS',
    'SILICA_COLUMN_CHEMISTRIES',
    'SILICA_PH_MAX',
    'SILICA_PH_RULE',
    'SilicaPhRule',
    'STANDARD_COLUMN_SIZES',
    'UNSUPPORTED_COLUMN_CHEMISTRIES',
    'ValidationIssue',
    'build_column_config',
    'build_mobile_phase_config',
    'build_operation_config',
    'collapsed_errors_from_issues',
    'errors_from_issues',
    'get_browser_contract',
    'is_finite_number',
    'legacy_operation_message',
    'matches_rule_operator',
    'normalize_available_columns',
    'validate_column',
    'validate_column_availability',
    'validate_column_chemistry',
    'validate_mobile_phase',
    'validate_operation',
    'validate_silica_ph',
    'validate_stored_metadata',
]
