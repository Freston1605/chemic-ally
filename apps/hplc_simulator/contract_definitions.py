"""Shared definitions and declarative rules for the parameter contract.

This pure module owns the Chemistry lists, numeric bounds, defaults, Standard
column sizes, message templates, validation issue shape, and rule descriptors
shared by validation and browser export. It has no framework dependencies.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal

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

_RULE_OPERATORS: dict[str, Callable[[Any, Any], bool]] = {
    '<': lambda left, right: left < right,
    '>': lambda left, right: left > right,
    'in': lambda left, right: left in right,
    'not_in': lambda left, right: left not in right,
}

@dataclass(frozen=True)
class OrderingRule:
    """Cross-field comparison rule for mobile-phase start/end ordering."""

    kind: Literal['compare']
    left_field: str
    operator: Literal['<']
    right_field: str
    error_field: str
    message_key: str


@dataclass(frozen=True)
class ChemistryRule:
    """Chemistry whitelist and Level-availability rule descriptor."""

    kind: Literal['chemistry']
    field: str
    operator: Literal['not_in']
    whitelist_key: str
    availability_key: str
    error_field: str
    unsupported_message_key: str
    unavailable_message_key: str
    message_values: dict[str, str]
    issue_field: str
    unknown_code: str


@dataclass(frozen=True)
class SilicaPhRule:
    """Silica-column pH threshold rule with a chemistry guard."""

    kind: Literal['threshold']
    field: str
    operator: Literal['>']
    threshold: float
    guard_field: str
    guard_operator: Literal['in']
    guard_values: tuple[str, ...]
    error_field: str
    message_key: str
    message_values: dict[str, str]
    guard_source_field: str


@dataclass(frozen=True)
class PressureWarningRule:
    """Particle-size threshold for the estimated pressure warning."""

    kind: Literal['pressure_warning']
    field: str
    operator: Literal['<']
    threshold: float
    limit_field: str
    default_limit: int
    error_field: str
    message_key: str
    message_values: dict[str, str]


# Single typed rule descriptors shared by Python validators and the browser
# export. Server-only fields (``issue_field``, ``unknown_code``,
# ``guard_source_field``) are omitted by the explicit browser serialization.
ORDERING_RULE = OrderingRule(
    kind='compare',
    left_field='end_b',
    operator='<',
    right_field='start_b',
    error_field='end_b',
    message_key='end_b_before_start_b',
)
CHEMISTRY_RULE = ChemistryRule(
    kind='chemistry',
    field='column_chemistry',
    operator='not_in',
    whitelist_key='chemistries',
    availability_key='available_columns',
    error_field='column_chemistry',
    unsupported_message_key='unsupported_chemistry',
    unavailable_message_key='unavailable_chemistry',
    message_values={'chemistry': 'column_chemistry'},
    issue_field='chemistry',
    unknown_code='unknown_chemistry',
)
SILICA_PH_RULE = SilicaPhRule(
    kind='threshold',
    field='ph',
    operator='>',
    threshold=SILICA_PH_MAX,
    guard_field='column_chemistry',
    guard_operator='in',
    guard_values=SILICA_COLUMN_CHEMISTRIES,
    error_field='ph',
    message_key='silica_ph_exceeded',
    message_values={
        'ph': 'ph',
        'chemistry': 'column_chemistry',
    },
    guard_source_field='chemistry',
)
PRESSURE_WARNING_RULE = PressureWarningRule(
    kind='pressure_warning',
    field='particle_size_um',
    operator='<',
    threshold=PARTICLE_SIZE_WARNING_BELOW_UM,
    limit_field='max_pressure_bar',
    default_limit=400,
    error_field='pressure_warning',
    message_key='pressure_warning',
    message_values={
        'pressure': 'pressure',
        'limit': 'limit',
    },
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
