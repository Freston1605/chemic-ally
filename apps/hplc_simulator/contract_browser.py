"""Pure browser contract export for the HPLC simulator page.

Serializes bounds, defaults, Standard column sizes, and declarative rules for
the browser without an extra network request. This module has no framework
dependencies.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .contract_definitions import (
    BROWSER_MESSAGE_TEMPLATES,
    CHEMISTRY_RULE,
    COLUMN_CHEMISTRIES,
    COLUMN_DEFAULTS,
    MOBILE_PHASE_DEFAULTS,
    OPERATION_DEFAULTS,
    ORDERING_RULE,
    PARAMETER_BOUNDS,
    PRESSURE_WARNING_RULE,
    SILICA_PH_RULE,
    STANDARD_COLUMN_SIZES,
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
