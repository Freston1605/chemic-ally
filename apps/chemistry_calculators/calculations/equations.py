"""Equation parsing and reconstruction helpers.

Single source of truth for equilibrium equation text handling used by the form,
engine, and view.
"""

from __future__ import annotations

import re
from typing import Any, Iterable

from .security import is_safe_equation

REACTION_SEPARATOR_RE = re.compile(r'\s+\+\s+')


def reconstruct_equation(reaction: dict[str, Any]) -> str:
    """Build a Chempy equation string from a validated reaction dict."""
    if reaction["k_mode"] == "pKa":
        k_expr = f"10**-{reaction['k_value']}"
    else:
        k_expr = str(reaction["k_value"])
    return f"{reaction['reactants']} = {reaction['products']}; {k_expr}"


def equation_is_safe(equation: str) -> bool:
    return is_safe_equation(equation)


def extract_species_from_equation(equation: str) -> set[str]:
    """Extract species names from one equation string."""
    species: set[str] = set()
    reaction_part = equation.split(";", 1)[0].strip()
    if "=" not in reaction_part:
        return species
    left, right = reaction_part.split("=", 1)
    for side in (left, right):
        for token in REACTION_SEPARATOR_RE.split(side.strip()):
            token = token.strip()
            if token:
                species.add(token)
    return species


def extract_species_from_equations(equations: Iterable[str]) -> set[str]:
    """Extract unique species names from equation strings."""
    species: set[str] = set()
    for equation in equations:
        if not isinstance(equation, str):
            continue
        for line in equation.split("\n"):
            line = line.strip()
            if not line:
                continue
            species.update(extract_species_from_equation(line))
    return species
