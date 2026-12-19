"""Pure Simulation parameter contract for the HPLC simulator.

Spec #113 mandates that this single pure, framework-neutral module own the
entire parameter contract instead of splitting it into sibling modules. The
module therefore deliberately carries every contract responsibility, organized
into labeled sections below:

- Bounds, defaults, and shared message catalog.
- Cross-field rules and their canonical pieces.
- Canonical validation issues and request/stored-metadata validators.
- Engine configuration builders (lazy imports keep this module framework-free).
- Presentation adapters (DRF/model error shapes, legacy wording) and browser
  contract export; these translate contract data but never own rule logic.
  They remain here because spec #113 mandates one contract module.

It has no framework dependencies so it can be imported and tested on its own.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, fields
from enum import StrEnum
from types import MappingProxyType
from typing import Any, NamedTuple

# --- Bounds, defaults, and shared message catalog ---------------------------

type FieldPath = tuple[str, ...]


class Bounds(NamedTuple):
    """Inclusive numeric bounds for one parameter."""

    minimum: float
    maximum: float


COLUMN_CHEMISTRIES = ('C18', 'C8', 'C4', 'Phenyl')
SILICA_COLUMN_CHEMISTRIES = ('C18', 'C8', 'C4')
UNSUPPORTED_COLUMN_CHEMISTRIES = ('HILIC', 'NP')
SILICA_PH_MAX = 7.5

MOBILE_PHASE_BOUNDS: dict[str, Bounds] = {
    'start_b': Bounds(0, 100),
    'end_b': Bounds(0, 100),
    'ramp_time': Bounds(0.5, 60),
    'ph': Bounds(2.0, 8.0),
    'buffer_concentration_mm': Bounds(1, 100),
}
COLUMN_BOUNDS: dict[str, Bounds] = {
    'length_mm': Bounds(50, 250),
    'id_mm': Bounds(2.1, 4.6),
    'particle_size_um': Bounds(1.8, 5.0),
}
OPERATION_BOUNDS: dict[str, Bounds] = {
    'flow_rate_ml_min': Bounds(0.1, 5.0),
    'temperature_c': Bounds(20, 80),
    'injection_volume_ul': Bounds(1, 100),
    'dwell_time_min': Bounds(0.1, 10.0),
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


# --- Canonical issue codes and cross-field rule metadata --------------------

class IssueCode(StrEnum):
    """String-compatible codes emitted on canonical validation issues."""

    INVALID_NUMBER = 'invalid_number'
    MIN_VALUE = 'min_value'
    MAX_VALUE = 'max_value'
    END_B_BEFORE_START_B = 'end_b_before_start_b'
    UNSUPPORTED_CHEMISTRY = 'unsupported_chemistry'
    UNKNOWN_CHEMISTRY = 'unknown_chemistry'
    UNAVAILABLE_CHEMISTRY = 'unavailable_chemistry'
    SILICA_PH_EXCEEDED = 'silica_ph_exceeded'
    INVALID_METADATA = 'invalid_metadata'


# Typed rule records keep every field name, message key, and issue code in one
# place server-side and export the browser's metadata from the same records.
# Browser rule evaluation in static/hplc_simulator/js/simulator.js mirrors the
# server validators below from this exported metadata; keep both sides in
# lockstep whenever rule fields, thresholds, or wording change.
@dataclass(frozen=True)
class OrderingRule:
    """Mobile-phase start-B/end-B ordering rule."""

    start_field: str
    end_field: str
    message_key: str
    issue_code: IssueCode

    def as_browser_rule(self) -> dict[str, str]:
        """Return the JSON-shaped browser metadata for this rule."""
        return {
            'start_field': self.start_field,
            'end_field': self.end_field,
            'message_key': self.message_key,
        }


@dataclass(frozen=True)
class ChemistryRule:
    """Column chemistry whitelist and level-availability rule."""

    field: str
    server_field: str
    unsupported_message_key: str
    unavailable_message_key: str
    unsupported_issue_code: IssueCode
    unavailable_issue_code: IssueCode

    def as_browser_rule(self) -> dict[str, str]:
        """Return the JSON-shaped browser metadata for this rule."""
        return {
            'field': self.field,
            'unsupported_message_key': self.unsupported_message_key,
            'unavailable_message_key': self.unavailable_message_key,
        }


@dataclass(frozen=True)
class SilicaPhRule:
    """Silica column pH safety limit rule."""

    chemistry_field: str
    server_chemistry_field: str
    ph_field: str
    chemistries: tuple[str, ...]
    ph_max: float
    message_key: str
    issue_code: IssueCode

    def as_browser_rule(self) -> dict[str, Any]:
        """Return the JSON-shaped browser metadata for this rule."""
        return {
            'chemistry_field': self.chemistry_field,
            'ph_field': self.ph_field,
            'chemistries': list(self.chemistries),
            'ph_max': self.ph_max,
            'message_key': self.message_key,
        }


ORDERING_RULE = OrderingRule(
    start_field='start_b',
    end_field='end_b',
    message_key='end_b_before_start_b',
    issue_code=IssueCode.END_B_BEFORE_START_B,
)
CHEMISTRY_RULE = ChemistryRule(
    field='column_chemistry',
    server_field='chemistry',
    unsupported_message_key='unsupported_chemistry',
    unavailable_message_key='unavailable_chemistry',
    unsupported_issue_code=IssueCode.UNSUPPORTED_CHEMISTRY,
    unavailable_issue_code=IssueCode.UNAVAILABLE_CHEMISTRY,
)
SILICA_PH_RULE = SilicaPhRule(
    chemistry_field='column_chemistry',
    server_chemistry_field='chemistry',
    ph_field='ph',
    chemistries=SILICA_COLUMN_CHEMISTRIES,
    ph_max=SILICA_PH_MAX,
    message_key='silica_ph_exceeded',
    issue_code=IssueCode.SILICA_PH_EXCEEDED,
)


# --- Canonical issues and validators ----------------------------------------


@dataclass(frozen=True)
class ValidationIssue:
    """One canonical validation failure addressed by field path."""

    path: FieldPath
    message: str
    code: IssueCode


def _bound_issue(
    path: FieldPath,
    value: Any,
    bounds: Bounds,
) -> ValidationIssue | None:
    if not is_finite_number(value):
        return ValidationIssue(
            path,
            format_message('invalid_number'),
            IssueCode.INVALID_NUMBER,
        )
    if value < bounds.minimum:
        return ValidationIssue(
            path,
            format_message('min_value', min=bounds.minimum),
            IssueCode.MIN_VALUE,
        )
    if value > bounds.maximum:
        return ValidationIssue(
            path,
            format_message('max_value', max=bounds.maximum),
            IssueCode.MAX_VALUE,
        )
    return None


def _validate_numeric_group(
    data: Mapping[str, Any],
    bounds: Mapping[str, Bounds],
    prefix: FieldPath,
) -> list[ValidationIssue]:
    issues: list[ValidationIssue] = []
    for name, field_bounds in bounds.items():
        if name not in data:
            continue
        issue = _bound_issue(prefix + (name,), data[name], field_bounds)
        if issue is not None:
            issues.append(issue)
    return issues


def validate_mobile_phase(
    data: Mapping[str, Any],
    *,
    prefix: FieldPath = ('mobile_phase',),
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
            rule.issue_code,
        ))
    return issues


class _AvailableColumnsNotProvided:
    """Sentinel type for an omitted ``available_columns`` argument.

    ``None`` is a meaningful explicit value (a Level whose available columns
    are absent or malformed), so omission uses this distinct named singleton.
    """

    __slots__ = ()

    def __repr__(self) -> str:
        return 'AVAILABLE_COLUMNS_NOT_PROVIDED'


_AVAILABLE_COLUMNS_NOT_PROVIDED = _AvailableColumnsNotProvided()
# Any JSON/model value, or the sentinel above when the argument is omitted.
type AvailableColumnsInput = object


def coerce_available_columns(
    available_columns: AvailableColumnsInput,
) -> tuple[str, ...]:
    """Coerce a chemistry-code collection into a tuple of string codes.

    Only list/tuple/set/frozenset inputs are accepted; other shapes and
    non-string members are ignored, leaving the tuple possibly empty. Codes
    are not validated against supported chemistries or deduplicated.
    """
    if not isinstance(available_columns, (list, tuple, set, frozenset)):
        return ()
    return tuple(
        value for value in available_columns if isinstance(value, str)
    )


def validate_column_availability(
    chemistry: Any,
    *,
    available_columns: Any = None,
    prefix: FieldPath = ('column',),
) -> list[ValidationIssue]:
    """Validate chemistry availability against a Level's available columns.

    Missing or malformed available columns coerce to an empty tuple, so no
    chemistry is considered available for that Level.
    """
    rule = CHEMISTRY_RULE
    if chemistry in coerce_available_columns(available_columns):
        return []
    return [ValidationIssue(
        prefix + (rule.server_field,),
        format_message(
            rule.unavailable_message_key,
            chemistry=chemistry,
        ),
        rule.unavailable_issue_code,
    )]


def validate_column_chemistry(
    chemistry: Any,
    *,
    available_columns: AvailableColumnsInput = _AVAILABLE_COLUMNS_NOT_PROVIDED,
    prefix: FieldPath = ('column',),
) -> list[ValidationIssue]:
    """Validate the chemistry whitelist and optional Level availability.

    Omitting ``available_columns`` skips the Level-availability check. Passing
    any value, including ``None`` for an absent or malformed Level list, runs
    availability validation.
    """
    rule = CHEMISTRY_RULE
    path = prefix + (rule.server_field,)
    if chemistry in UNSUPPORTED_COLUMN_CHEMISTRIES:
        return [ValidationIssue(
            path,
            format_message(
                rule.unsupported_message_key,
                chemistry=chemistry,
            ),
            rule.unsupported_issue_code,
        )]
    if chemistry not in COLUMN_CHEMISTRIES:
        return [ValidationIssue(
            path,
            format_message('unknown_chemistry', chemistry=chemistry),
            IssueCode.UNKNOWN_CHEMISTRY,
        )]
    if not isinstance(available_columns, _AvailableColumnsNotProvided):
        return validate_column_availability(
            chemistry,
            available_columns=available_columns,
            prefix=prefix,
        )
    return []


def validate_column(
    data: Mapping[str, Any],
    *,
    available_columns: AvailableColumnsInput = _AVAILABLE_COLUMNS_NOT_PROVIDED,
    prefix: FieldPath = ('column',),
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
    prefix: FieldPath = ('operation',),
) -> list[ValidationIssue]:
    """Validate present operation fields."""
    return _validate_numeric_group(data, OPERATION_BOUNDS, prefix)


def validate_silica_ph(
    mobile_phase: Mapping[str, Any],
    column: Mapping[str, Any],
    *,
    mobile_prefix: FieldPath = ('mobile_phase',),
) -> list[ValidationIssue]:
    """Apply the silica pH safety rule when both inputs are present."""
    rule = SILICA_PH_RULE
    chemistry = column.get(rule.server_chemistry_field)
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
        rule.issue_code,
    )]


FLOW_RATE_FIELD = 'flow_rate_ml_min'
FLOW_RATE_POSITIVE_LIMIT = 0
LEGACY_OPERATION_MESSAGE_KEYS: dict[str, str] = {
    'temperature_c': 'legacy_temperature_range',
    'injection_volume_ul': 'legacy_injection_volume_range',
}
_BOUND_ISSUE_CODES = (IssueCode.MIN_VALUE, IssueCode.MAX_VALUE)


def legacy_operation_message(
    field: str,
    code: IssueCode,
    value: Any,
) -> str | None:
    """Return the historical stored-metadata message when a rule applies.

    Bound-based messages derive their wording from ``OPERATION_BOUNDS`` so
    the historical wording cannot drift from the contract.
    """
    message_key = LEGACY_OPERATION_MESSAGE_KEYS.get(field)
    if message_key is not None and code in _BOUND_ISSUE_CODES:
        bounds = OPERATION_BOUNDS[field]
        return format_message(
            message_key, min=bounds.minimum, max=bounds.maximum
        )
    if (
        field == FLOW_RATE_FIELD
        and code == IssueCode.MIN_VALUE
        and is_finite_number(value)
        and value <= FLOW_RATE_POSITIVE_LIMIT
    ):
        return format_message('legacy_flow_rate_positive')
    return None


# --- Stored metadata validation ---------------------------------------------


def _validate_stored_operation(
    data: Mapping[str, Any],
    *,
    prefix: FieldPath,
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
            IssueCode.INVALID_METADATA,
        ))
        return None
    return value


def validate_stored_metadata(
    mobile_phase: Mapping[str, Any] | None = None,
    column_config: Mapping[str, Any] | None = None,
    operation_config: Mapping[str, Any] | None = None,
    *,
    available_columns: AvailableColumnsInput = _AVAILABLE_COLUMNS_NOT_PROVIDED,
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


def _build_engine_config(
    data: Mapping[str, Any],
    *,
    defaults: Mapping[str, Any],
    validator: Callable[[Mapping[str, Any]], list[ValidationIssue]],
    label: str,
    config_class: type[Any],
) -> Any:
    """Merge defaults, validate, and construct one engine config dataclass."""
    values = {**defaults, **data}
    issues = validator(values)
    if issues:
        details = ' '.join(issue.message for issue in issues)
        raise ValueError(format_message(
            'invalid_engine_config',
            label=label,
            details=details,
        ))
    return config_class(**{
        config_field.name: values[config_field.name]
        for config_field in fields(config_class)
    })


class _EngineConfigSpec(NamedTuple):
    """Table entry describing one contract-built engine config."""

    defaults: Mapping[str, Any]
    validator: Callable[[Mapping[str, Any]], list[ValidationIssue]]
    label: str
    config_class_name: str


_ENGINE_CONFIG_SPECS: dict[str, _EngineConfigSpec] = {
    'mobile_phase': _EngineConfigSpec(
        defaults=MOBILE_PHASE_DEFAULTS,
        validator=validate_mobile_phase,
        label='mobile phase',
        config_class_name='MobilePhaseConfig',
    ),
    'column': _EngineConfigSpec(
        defaults=COLUMN_DEFAULTS,
        validator=validate_column,
        label='column',
        config_class_name='ColumnConfig',
    ),
    'operation': _EngineConfigSpec(
        defaults=OPERATION_DEFAULTS,
        validator=validate_operation,
        label='operation',
        config_class_name='OperationConfig',
    ),
}


def _build_named_engine_config(kind: str, data: Mapping[str, Any]) -> Any:
    """Build an engine config lazily to avoid importing the engine on import."""
    from .simulation import engine

    spec = _ENGINE_CONFIG_SPECS[kind]
    return _build_engine_config(
        data,
        defaults=spec.defaults,
        validator=spec.validator,
        label=spec.label,
        config_class=getattr(engine, spec.config_class_name),
    )


def build_mobile_phase_config(data: Mapping[str, Any]):
    """Build an engine MobilePhaseConfig using contract defaults."""
    return _build_named_engine_config('mobile_phase', data)


def build_column_config(data: Mapping[str, Any]):
    """Build an engine ColumnConfig using contract defaults."""
    return _build_named_engine_config('column', data)


def build_operation_config(data: Mapping[str, Any]):
    """Build an engine OperationConfig using contract defaults."""
    return _build_named_engine_config('operation', data)


# --- Browser contract export ------------------------------------------------

_COLUMN_BROWSER_FIELD_NAMES = {
    'chemistry': 'column_chemistry',
    'length_mm': 'column_length_mm',
    'id_mm': 'column_id_mm',
}


def _browser_field_names(
    defaults: Mapping[str, Any],
    renames: Mapping[str, str] = MappingProxyType({}),
) -> dict[str, str]:
    return {
        key: renames.get(key, key)
        for key in defaults
    }


BROWSER_FIELD_NAMES: dict[str, dict[str, str]] = {
    'mobile_phase': _browser_field_names(MOBILE_PHASE_DEFAULTS),
    'column': _browser_field_names(
        COLUMN_DEFAULTS,
        _COLUMN_BROWSER_FIELD_NAMES,
    ),
    'operation': _browser_field_names(OPERATION_DEFAULTS),
}


def get_browser_contract() -> dict[str, Any]:
    """Return JSON-serializable parameter metadata for the browser."""
    return {
        'chemistries': list(COLUMN_CHEMISTRIES),
        'bounds': {
            group: {
                name: {'min': bounds.minimum, 'max': bounds.maximum}
                for name, bounds in bounds.items()
            }
            for group, bounds in PARAMETER_BOUNDS.items()
        },
        'defaults': {
            'mobile_phase': dict(MOBILE_PHASE_DEFAULTS),
            'column': dict(COLUMN_DEFAULTS),
            'operation': dict(OPERATION_DEFAULTS),
        },
        'field_names': {
            group: dict(names)
            for group, names in BROWSER_FIELD_NAMES.items()
        },
        'standard_column_sizes': {
            name: list(sizes)
            for name, sizes in STANDARD_COLUMN_SIZES.items()
        },
        'rules': {
            'messages': dict(BROWSER_MESSAGE_TEMPLATES),
            'ordering': ORDERING_RULE.as_browser_rule(),
            'chemistry': CHEMISTRY_RULE.as_browser_rule(),
            'silica_ph': SILICA_PH_RULE.as_browser_rule(),
        },
    }


__all__ = [
    'BROWSER_FIELD_NAMES',
    'BROWSER_MESSAGE_TEMPLATES',
    'Bounds',
    'CHEMISTRY_RULE',
    'COLUMN_BOUNDS',
    'COLUMN_CHEMISTRIES',
    'COLUMN_DEFAULTS',
    'ChemistryRule',
    'FieldPath',
    'INVALID_NUMBER_MESSAGE',
    'IssueCode',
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
    'coerce_available_columns',
    'collapsed_errors_from_issues',
    'errors_from_issues',
    'format_message',
    'get_browser_contract',
    'is_finite_number',
    'legacy_operation_message',
    'validate_column',
    'validate_column_availability',
    'validate_column_chemistry',
    'validate_mobile_phase',
    'validate_operation',
    'validate_silica_ph',
    'validate_stored_metadata',
]
