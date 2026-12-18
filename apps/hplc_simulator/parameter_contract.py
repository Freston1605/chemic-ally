"""Pure Simulation parameter contract for the HPLC simulator.

This module is the single source of truth for parameter bounds, defaults,
allowed column chemistries, Standard column sizes, cross-field rules, engine
configuration construction, stored-metadata validation, and browser contract
export data. It intentionally has no framework dependencies so it can be
imported and tested on its own. Error-shape adapters for DRF and model
presentation live separately in ``contract_errors``.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from .legacy_operation_messages import legacy_operation_message
from .numeric_values import is_finite_number

COLUMN_CHEMISTRIES = ('C18', 'C8', 'C4', 'Phenyl')
SILICA_COLUMN_CHEMISTRIES = ('C18', 'C8', 'C4')
UNSUPPORTED_COLUMN_CHEMISTRIES = ('HILIC', 'NP')
SILICA_PH_MAX = 7.5
PARTICLE_SIZE_WARNING_BELOW_UM = 2.0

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
    'pressure_warning': (
        'Estimated pressure {pressure} bar exceeds {limit} bar limit'
    ),
}

_AVAILABLE_COLUMNS_UNSPECIFIED = object()

_RULE_OPERATORS: dict[str, Callable[[Any, Any], bool]] = {
    '<': lambda left, right: left < right,
    '>': lambda left, right: left > right,
    'in': lambda left, right: left in right,
    'not_in': lambda left, right: left not in right,
}

# Single rule descriptors shared by Python validators and the browser export.
# Keys starting with "_" are Python-only implementation details and are
# stripped by _browser_rules().
ORDERING_RULE: dict[str, Any] = {
    'kind': 'compare',
    'left_field': 'end_b',
    'operator': '<',
    'right_field': 'start_b',
    'error_field': 'end_b',
    'message_key': 'end_b_before_start_b',
}
CHEMISTRY_RULE: dict[str, Any] = {
    'kind': 'chemistry',
    'field': 'column_chemistry',
    'operator': 'not_in',
    'whitelist_key': 'chemistries',
    'availability_key': 'available_columns',
    'error_field': 'column_chemistry',
    'unsupported_message_key': 'unsupported_chemistry',
    'unavailable_message_key': 'unavailable_chemistry',
    'message_values': {'chemistry': 'column_chemistry'},
    '_issue_field': 'chemistry',
    '_unknown_code': 'unknown_chemistry',
}
SILICA_PH_RULE: dict[str, Any] = {
    'kind': 'threshold',
    'field': 'ph',
    'operator': '>',
    'threshold': SILICA_PH_MAX,
    'guard_field': 'column_chemistry',
    'guard_operator': 'in',
    'guard_values': SILICA_COLUMN_CHEMISTRIES,
    'error_field': 'ph',
    'message_key': 'silica_ph_exceeded',
    'message_values': {
        'ph': 'ph',
        'chemistry': 'column_chemistry',
    },
    '_guard_source_field': 'chemistry',
}
PRESSURE_WARNING_RULE: dict[str, Any] = {
    'kind': 'pressure_warning',
    'field': 'particle_size_um',
    'operator': '<',
    'threshold': PARTICLE_SIZE_WARNING_BELOW_UM,
    'limit_field': 'max_pressure_bar',
    'default_limit': 400,
    'error_field': 'pressure_warning',
    'message_key': 'pressure_warning',
    'message_values': {
        'pressure': 'pressure',
        'limit': 'limit',
    },
}


def _matches_rule_operator(
    operator_name: str,
    left: Any,
    right: Any,
) -> bool:
    return _RULE_OPERATORS[operator_name](left, right)


@dataclass(frozen=True)
class ValidationIssue:
    """One canonical validation failure addressed by field path."""

    path: tuple[str, ...]
    message: str
    code: str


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
        and _matches_rule_operator(rule['operator'], end_b, start_b)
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
    if not _matches_rule_operator(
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
    if _matches_rule_operator(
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
        or not _matches_rule_operator(
            rule['guard_operator'], chemistry, rule['guard_values']
        )
        or not _matches_rule_operator(rule['operator'], ph, rule['threshold'])
    ):
        return []
    return [ValidationIssue(
        mobile_prefix + (rule['error_field'],),
        f'pH {ph} exceeds safe range for {chemistry} '
        f"silica columns (max ~{rule['threshold']})",
        rule['message_key'],
    )]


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


def _browser_rule(rule: Mapping[str, Any]) -> dict[str, Any]:
    """Return an isolated browser copy of one rule descriptor."""
    exported: dict[str, Any] = {}
    for key, value in rule.items():
        if key.startswith('_'):
            continue
        if isinstance(value, tuple):
            exported[key] = list(value)
        elif isinstance(value, Mapping):
            exported[key] = dict(value)
        else:
            exported[key] = value
    return exported


def _browser_rules() -> dict[str, Any]:
    """Return declarative browser validation rules and message templates."""
    return {
        'messages': dict(BROWSER_MESSAGE_TEMPLATES),
        'ordering': _browser_rule(ORDERING_RULE),
        'chemistry': _browser_rule(CHEMISTRY_RULE),
        'silica_ph': _browser_rule(SILICA_PH_RULE),
        'pressure_warning': _browser_rule(PRESSURE_WARNING_RULE),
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
