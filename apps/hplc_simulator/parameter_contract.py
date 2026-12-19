"""Public import surface for the HPLC simulation parameter contract.

This facade keeps the existing ``parameter_contract`` import path while the
contract definitions, validation rules, stored-metadata checks, engine
configuration builders, and browser export live in cohesive pure modules. It
intentionally has no framework dependencies so it can be imported and tested
on its own. Error-shape adapters live separately in ``contract_errors``.
"""

from __future__ import annotations

from .contract_browser import get_browser_contract
from .contract_definitions import (
    COLUMN_BOUNDS,
    COLUMN_CHEMISTRIES,
    COLUMN_DEFAULTS,
    INVALID_NUMBER_MESSAGE,
    MOBILE_PHASE_BOUNDS,
    MOBILE_PHASE_DEFAULTS,
    OPERATION_BOUNDS,
    OPERATION_DEFAULTS,
    SILICA_COLUMN_CHEMISTRIES,
    STANDARD_COLUMN_SIZES,
    ValidationIssue,
)
from .contract_engine_config import (
    build_column_config,
    build_mobile_phase_config,
    build_operation_config,
)
from .contract_stored_metadata import validate_stored_metadata
from .contract_validation import (
    normalize_available_columns,
    validate_column,
    validate_column_availability,
    validate_column_chemistry,
    validate_mobile_phase,
    validate_operation,
    validate_silica_ph,
)
from .numeric_values import is_finite_number

__all__ = [
    'COLUMN_BOUNDS',
    'COLUMN_CHEMISTRIES',
    'COLUMN_DEFAULTS',
    'INVALID_NUMBER_MESSAGE',
    'MOBILE_PHASE_BOUNDS',
    'MOBILE_PHASE_DEFAULTS',
    'OPERATION_BOUNDS',
    'OPERATION_DEFAULTS',
    'SILICA_COLUMN_CHEMISTRIES',
    'STANDARD_COLUMN_SIZES',
    'ValidationIssue',
    'build_column_config',
    'build_mobile_phase_config',
    'build_operation_config',
    'get_browser_contract',
    'is_finite_number',
    'normalize_available_columns',
    'validate_column',
    'validate_column_availability',
    'validate_column_chemistry',
    'validate_mobile_phase',
    'validate_operation',
    'validate_silica_ph',
    'validate_stored_metadata',
]
