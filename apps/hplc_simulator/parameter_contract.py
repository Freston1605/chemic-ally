"""Pure Simulation parameter contract for the HPLC simulator.

Spec #113 mandates that this single pure, framework-neutral module own the
entire parameter contract instead of splitting it into sibling modules. The
module therefore deliberately carries every contract responsibility, organized
into labeled sections below:

- Bounds, defaults, and shared message catalog.
- Declarative cross-field rules and their canonical pieces.
- Canonical validation issues and request/stored-metadata validators.
- Engine configuration builders (lazy imports keep this module framework-free).
- Presentation adapters (DRF/model error shapes, legacy wording) and browser
  contract export; these translate contract data but never own rule logic.

It has no framework dependencies so it can be imported and tested on its own.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, fields
from typing import Any

# --- Bounds, defaults, and shared message catalog ---------------------------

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

# One catalog owns every server and browser message wording. Surfaces only
# export the variants they use.
MESSAGE_TEMPLATES: dict[str, dict[str, str]] = {
    'invalid_number': {
        'server': 'A valid number is required.',
        'browser': 'A valid number is required.',
    },
    'min_value': {
        'server': 'Ensure this value is greater than or equal to {min}.',
    },
    'max_value': {
        'server': 'Ensure this value is less than or equal to {max}.',
    },
    'bound_range': {
        'browser': '{label} must be {min}-{max}',
    },
    'end_b_before_start_b': {
        'server': 'end_b must be greater than or equal to start_b',
        'browser': 'End B% must be >= Start B%',
    },
    'unsupported_chemistry': {
        'server': (
            '{chemistry} retention model is not implemented. '
            'Only reversed-phase (C18, C8, C4, Phenyl) is supported.'
        ),
        'browser': 'Unsupported column chemistry {chemistry}',
    },
    'unknown_chemistry': {
        'server': (
            'Unsupported column chemistry {chemistry!r}. '
            'Choose from C18, C8, C4, Phenyl.'
        ),
    },
    'unavailable_chemistry': {
        'server': (
            'Column chemistry {chemistry} is not available for this level'
        ),
        'browser': (
            'Column chemistry {chemistry} is not available for this level'
        ),
    },
    'silica_ph_exceeded': {
        'server': (
            'pH {ph} exceeds safe range for {chemistry} '
            'silica columns (max ~{threshold})'
        ),
        'browser': 'pH {ph} may damage {chemistry} silica columns',
    },
    'silica_ph_warning': {
        'browser': (
            'pH over {threshold} may degrade silica columns. '
            'Consider a hybrid or polymer column.'
        ),
    },
    'legacy_flow_rate_positive': {
        'server': 'Flow rate must be strictly positive',
    },
    'legacy_temperature_range': {
        'server': 'Temperature must be {min}-{max} C',
    },
    'legacy_injection_volume_range': {
        'server': 'Injection volume must be {min}-{max} uL',
    },
    'invalid_metadata_object': {
        'server': 'Must be a JSON object',
    },
    'invalid_engine_config': {
        'server': 'Invalid {label} configuration: {details}',
    },
}

BROWSER_MESSAGE_TEMPLATES: dict[str, str] = {
    key: variants['browser']
    for key, variants in MESSAGE_TEMPLATES.items()
    if 'browser' in variants
}
INVALID_NUMBER_MESSAGE = MESSAGE_TEMPLATES['invalid_number']['server']


def format_message(key: str, **values: Any) -> str:
    """Format a server-side message from the shared catalog."""
    return MESSAGE_TEMPLATES[key]['server'].format(**values)


def is_finite_number(value: Any) -> bool:
    """Return True only for non-boolean finite int/float values."""
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


# --- Declarative cross-field rules ------------------------------------------


@dataclass(frozen=True)
class OrderingRule:
    """Mobile-phase rule: end B must be at least start B."""

    start_field: str = 'start_b'
    end_field: str = 'end_b'
    message_key: str = 'end_b_before_start_b'

    def to_browser_json(self) -> dict[str, str]:
        return {
            'start_field': self.start_field,
            'end_field': self.end_field,
            'message_key': self.message_key,
        }


@dataclass(frozen=True)
class ChemistryRule:
    """Supported chemistry whitelist and Level availability rule."""

    browser_field: str = 'column_chemistry'
    unsupported_message_key: str = 'unsupported_chemistry'
    unavailable_message_key: str = 'unavailable_chemistry'

    def to_browser_json(self) -> dict[str, str]:
        return {
            'field': self.browser_field,
            'unsupported_message_key': self.unsupported_message_key,
            'unavailable_message_key': self.unavailable_message_key,
        }


@dataclass(frozen=True)
class SilicaPhRule:
    """Silica columns reject mobile-phase pH above the safety limit."""

    chemistry_field: str = 'column_chemistry'
    ph_field: str = 'ph'
    chemistries: tuple[str, ...] = SILICA_COLUMN_CHEMISTRIES
    ph_max: float = SILICA_PH_MAX
    message_key: str = 'silica_ph_exceeded'

    def to_browser_json(self) -> dict[str, Any]:
        return {
            'chemistry_field': self.chemistry_field,
            'ph_field': self.ph_field,
            'chemistries': list(self.chemistries),
            'ph_max': self.ph_max,
            'message_key': self.message_key,
        }


ORDERING_RULE = OrderingRule()
CHEMISTRY_RULE = ChemistryRule()
SILICA_PH_RULE = SilicaPhRule()


# --- Canonical issues and validators ----------------------------------------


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
        return ValidationIssue(
            path,
            format_message('invalid_number'),
            'invalid_number',
        )
    if value < minimum:
        return ValidationIssue(
            path,
            format_message('min_value', min=minimum),
            'min_value',
        )
    if value > maximum:
        return ValidationIssue(
            path,
            format_message('max_value', max=maximum),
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
    start_b = data.get(rule.start_field)
    end_b = data.get(rule.end_field)
    if (
        is_finite_number(start_b)
        and is_finite_number(end_b)
        and end_b < start_b
    ):
        issues.append(ValidationIssue(
            prefix + (rule.end_field,),
            format_message(rule.message_key),
            rule.message_key,
        ))
    return issues


_AVAILABLE_COLUMNS_NOT_PROVIDED = object()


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
    if chemistry in normalize_available_columns(available_columns):
        return []
    return [ValidationIssue(
        prefix + ('chemistry',),
        format_message(
            rule.unavailable_message_key,
            chemistry=chemistry,
        ),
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
    path = prefix + ('chemistry',)
    if chemistry in UNSUPPORTED_COLUMN_CHEMISTRIES:
        return [ValidationIssue(
            path,
            format_message(
                rule.unsupported_message_key,
                chemistry=chemistry,
            ),
            rule.unsupported_message_key,
        )]
    if chemistry not in COLUMN_CHEMISTRIES:
        return [ValidationIssue(
            path,
            format_message('unknown_chemistry', chemistry=chemistry),
            'unknown_chemistry',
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
    chemistry = column.get('chemistry')
    ph = mobile_phase.get(rule.ph_field)
    if (
        chemistry not in rule.chemistries
        or not is_finite_number(ph)
        or ph <= rule.ph_max
    ):
        return []
    return [ValidationIssue(
        mobile_prefix + (rule.ph_field,),
        format_message(
            rule.message_key,
            ph=ph,
            chemistry=chemistry,
            threshold=rule.ph_max,
        ),
        rule.message_key,
    )]


FLOW_RATE_FIELD = 'flow_rate_ml_min'
FLOW_RATE_POSITIVE_LIMIT = 0
LEGACY_OPERATION_MESSAGE_KEYS: dict[str, str] = {
    'temperature_c': 'legacy_temperature_range',
    'injection_volume_ul': 'legacy_injection_volume_range',
}
_BOUND_ISSUE_CODES = ('min_value', 'max_value')


def legacy_operation_message(
    field: str,
    code: str,
    value: Any,
) -> str | None:
    """Return the historical stored-metadata message when a rule applies.

    Bound-based messages derive their wording from ``OPERATION_BOUNDS`` so
    the historical wording cannot drift from the contract.
    """
    message_key = LEGACY_OPERATION_MESSAGE_KEYS.get(field)
    if message_key is not None and code in _BOUND_ISSUE_CODES:
        minimum, maximum = OPERATION_BOUNDS[field]
        return format_message(message_key, min=minimum, max=maximum)
    if (
        field == FLOW_RATE_FIELD
        and code == 'min_value'
        and is_finite_number(value)
        and value <= FLOW_RATE_POSITIVE_LIMIT
    ):
        return format_message('legacy_flow_rate_positive')
    return None


# --- Stored metadata validation ---------------------------------------------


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
            (field,),
            format_message('invalid_metadata_object'),
            'invalid_metadata',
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


# --- Presentation adapters (DRF/model error shapes) -------------------------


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


# --- Engine configuration builders ------------------------------------------


@dataclass(frozen=True)
class _EngineConfigSpec:
    """Inputs needed to merge, validate, and construct one engine config."""

    defaults: Mapping[str, Any]
    validator: Callable[[Mapping[str, Any]], list[ValidationIssue]]
    label: str
    engine_class_name: str


_ENGINE_CONFIG_SPECS: dict[str, _EngineConfigSpec] = {
    'mobile_phase': _EngineConfigSpec(
        defaults=MOBILE_PHASE_DEFAULTS,
        validator=validate_mobile_phase,
        label='mobile phase',
        engine_class_name='MobilePhaseConfig',
    ),
    'column': _EngineConfigSpec(
        defaults=COLUMN_DEFAULTS,
        validator=validate_column,
        label='column',
        engine_class_name='ColumnConfig',
    ),
    'operation': _EngineConfigSpec(
        defaults=OPERATION_DEFAULTS,
        validator=validate_operation,
        label='operation',
        engine_class_name='OperationConfig',
    ),
}


def _build_engine_config(data: Mapping[str, Any], spec_name: str) -> Any:
    """Merge defaults, validate, and construct an engine config dataclass."""
    from .simulation import engine

    spec = _ENGINE_CONFIG_SPECS[spec_name]
    values = {**spec.defaults, **data}
    issues = spec.validator(values)
    if issues:
        details = ' '.join(issue.message for issue in issues)
        raise ValueError(format_message(
            'invalid_engine_config',
            label=spec.label,
            details=details,
        ))
    config_class = getattr(engine, spec.engine_class_name)
    return config_class(**{
        config_field.name: values[config_field.name]
        for config_field in fields(config_class)
    })


def build_mobile_phase_config(data: Mapping[str, Any]):
    """Build an engine MobilePhaseConfig using contract defaults."""
    return _build_engine_config(data, 'mobile_phase')


def build_column_config(data: Mapping[str, Any]):
    """Build an engine ColumnConfig using contract defaults."""
    return _build_engine_config(data, 'column')


def build_operation_config(data: Mapping[str, Any]):
    """Build an engine OperationConfig using contract defaults."""
    return _build_engine_config(data, 'operation')


# --- Browser contract export ------------------------------------------------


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
        'rules': {
            'messages': dict(BROWSER_MESSAGE_TEMPLATES),
            'ordering': ORDERING_RULE.to_browser_json(),
            'chemistry': CHEMISTRY_RULE.to_browser_json(),
            'silica_ph': SILICA_PH_RULE.to_browser_json(),
        },
    }


__all__ = [
    'BROWSER_MESSAGE_TEMPLATES',
    'CHEMISTRY_RULE',
    'COLUMN_BOUNDS',
    'COLUMN_CHEMISTRIES',
    'COLUMN_DEFAULTS',
    'ChemistryRule',
    'INVALID_NUMBER_MESSAGE',
    'MESSAGE_TEMPLATES',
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
    'STANDARD_COLUMN_SIZES',
    'SilicaPhRule',
    'UNSUPPORTED_COLUMN_CHEMISTRIES',
    'ValidationIssue',
    'build_column_config',
    'build_mobile_phase_config',
    'build_operation_config',
    'collapsed_errors_from_issues',
    'errors_from_issues',
    'format_message',
    'get_browser_contract',
    'is_finite_number',
    'legacy_operation_message',
    'normalize_available_columns',
    'validate_column',
    'validate_column_availability',
    'validate_column_chemistry',
    'validate_mobile_phase',
    'validate_operation',
    'validate_silica_ph',
    'validate_stored_metadata',
]
