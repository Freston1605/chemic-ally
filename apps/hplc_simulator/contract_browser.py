"""Pure browser contract export for the HPLC simulator page.

Serializes bounds, defaults, Standard column sizes, and declarative rules for
the browser without an extra network request. This module has no framework
dependencies.
"""

from __future__ import annotations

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


def _browser_rules() -> dict[str, Any]:
    """Return explicit browser JSON shapes for rules and message templates."""
    ordering = ORDERING_RULE
    chemistry = CHEMISTRY_RULE
    silica_ph = SILICA_PH_RULE
    pressure_warning = PRESSURE_WARNING_RULE
    return {
        'messages': dict(BROWSER_MESSAGE_TEMPLATES),
        'ordering': {
            'kind': ordering.kind,
            'left_field': ordering.left_field,
            'operator': ordering.operator,
            'right_field': ordering.right_field,
            'error_field': ordering.error_field,
            'message_key': ordering.message_key,
        },
        'chemistry': {
            'kind': chemistry.kind,
            'field': chemistry.field,
            'operator': chemistry.operator,
            'whitelist_key': chemistry.whitelist_key,
            'availability_key': chemistry.availability_key,
            'error_field': chemistry.error_field,
            'unsupported_message_key': chemistry.unsupported_message_key,
            'unavailable_message_key': chemistry.unavailable_message_key,
            'message_values': dict(chemistry.message_values),
        },
        'silica_ph': {
            'kind': silica_ph.kind,
            'field': silica_ph.field,
            'operator': silica_ph.operator,
            'threshold': silica_ph.threshold,
            'guard_field': silica_ph.guard_field,
            'guard_operator': silica_ph.guard_operator,
            'guard_values': list(silica_ph.guard_values),
            'error_field': silica_ph.error_field,
            'message_key': silica_ph.message_key,
            'message_values': dict(silica_ph.message_values),
        },
        'pressure_warning': {
            'kind': pressure_warning.kind,
            'field': pressure_warning.field,
            'operator': pressure_warning.operator,
            'threshold': pressure_warning.threshold,
            'limit_field': pressure_warning.limit_field,
            'default_limit': pressure_warning.default_limit,
            'error_field': pressure_warning.error_field,
            'message_key': pressure_warning.message_key,
            'message_values': dict(pressure_warning.message_values),
        },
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
