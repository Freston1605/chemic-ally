"""Focused contract-test assertions that inspect the contract module itself."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from hplc_simulator import parameter_contract as contract


def assert_contract_source_is_framework_free(test_case: Any) -> None:
    """Assert the pure contract module names no Django or DRF dependency."""
    source = Path(contract.__file__).read_text(encoding='utf-8')
    test_case.assertNotIn('django', source)
    test_case.assertNotIn('rest_framework', source)
