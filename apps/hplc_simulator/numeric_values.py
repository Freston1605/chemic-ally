"""Shared pure finite-number predicates for the HPLC simulator.

Kept separate from the Simulation parameter contract core and legacy wording
compatibility so both can share one implementation without coupling them.
"""

from __future__ import annotations

import math
from typing import Any


def is_finite_number(value: Any) -> bool:
    """Return True only for non-boolean finite int/float values."""
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )
