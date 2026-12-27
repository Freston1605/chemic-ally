"""Equilibrium input parsing, equation reconstruction, and species extraction.

Single source of truth for equilibrium reaction/concentration input handling
used by the form, engine, and view. Framework-free (no Django imports) so the
input contract can be tested directly.
"""

from __future__ import annotations

import json
import math
import re
from typing import Any, Iterable

# Shared chemical-formula charset gate (SEC-05): the form/equations layer and
# the engine import the same compiled regex from calculations/security.py so
# the layers cannot drift apart. Rejects semicolons and any Python syntax that
# could inject code into chempy's eval-based parser. The predicate + its fixed
# message are shared too, so reconstructed equations are gated with the
# engine's own rules.
from .security import (
    SAFE_FORMULA_RE,
    UNSAFE_EQUATION_MESSAGE,
    is_safe_equation,
)
from .units import Q_

REACTION_SEPARATOR_RE = re.compile(r'\s+\+\s+')
REACTIONS_PARSE_ERROR = "Reactions data could not be read."
CONCENTRATIONS_PARSE_ERROR = "Concentrations data could not be read."


class EquilibriumInputError(ValueError):
    """Domain validation error carrying fixed, user-safe message copy."""


def parse_reactions_json(raw: str | None) -> list[dict[str, Any]]:
    """Parse and validate a reactions JSON string.

    Returns validated reaction dictionaries with ``k_value`` normalized to a
    stripped string. Raises :class:`EquilibriumInputError` with the exact
    user-facing copy on any invalid input.
    """
    if not raw or not raw.strip():
        raise EquilibriumInputError("At least one reaction is required.")
    try:
        reactions = json.loads(raw)
    except json.JSONDecodeError:
        # Generic fixed copy (D-06 / CWE-209): never echo the parser's
        # attacker-controlled parse-position text.
        raise EquilibriumInputError(REACTIONS_PARSE_ERROR)
    if not isinstance(reactions, list) or len(reactions) == 0:
        raise EquilibriumInputError("Reactions must be a non-empty array.")

    normalized_reactions: list[dict[str, Any]] = []
    for i, rxn in enumerate(reactions, 1):
        if not isinstance(rxn, dict):
            raise EquilibriumInputError(f"Reaction {i}: Expected an object.")
        for key in ("reactants", "products", "k_mode", "k_value"):
            if key not in rxn:
                raise EquilibriumInputError(
                    f"Reaction {i}: Missing '{key}' field."
                )
        # Reject non-string types before any str() coercion: JSON numbers
        # would otherwise be coerced into validity here only to fail (or
        # mislabel) at the engine boundary (WR-03 behavioral equivalence).
        if not isinstance(rxn["reactants"], str):
            raise EquilibriumInputError(
                f"Reaction {i}: Reactants must be a string."
            )
        if not isinstance(rxn["products"], str):
            raise EquilibriumInputError(
                f"Reaction {i}: Products must be a string."
            )
        if rxn["k_mode"] not in ("pKa", "Ka"):
            raise EquilibriumInputError(
                f"Reaction {i}: k_mode must be 'pKa' or 'Ka'."
            )
        if not rxn["reactants"] or not rxn["reactants"].strip():
            raise EquilibriumInputError(
                f"Reaction {i}: Reactants cannot be empty."
            )
        if not rxn["products"] or not rxn["products"].strip():
            raise EquilibriumInputError(
                f"Reaction {i}: Products cannot be empty."
            )
        if not rxn["k_value"] or not str(rxn["k_value"]).strip():
            raise EquilibriumInputError(
                f"Reaction {i}: K value cannot be empty."
            )
        # Normalize once: float() tolerates surrounding whitespace but the
        # reconstructed "10**-{k_value}" expression must match
        # SAFE_K_VALUE_RE, which does not; stripping here makes form and
        # engine accept the same value (WR-03).
        k_value = str(rxn["k_value"]).strip()
        # Reject anything that is not a finite number. The K value is
        # interpolated into a string that chempy evals, so it must never
        # carry Python code (e.g. `__import__('os').system(...)`).
        try:
            k_float = float(k_value)
        except (TypeError, ValueError):
            raise EquilibriumInputError(
                f"Reaction {i}: K value must be a number."
            )
        if not math.isfinite(k_float):
            raise EquilibriumInputError(
                f"Reaction {i}: K value must be a finite number."
            )
        # Restrict reactants/products to a chemical-formula charset so a
        # stray ";" can never inject extra segments into chempy's parser.
        if not SAFE_FORMULA_RE.match(rxn["reactants"]):
            raise EquilibriumInputError(
                f"Reaction {i}: Reactants contain invalid characters."
            )
        if not SAFE_FORMULA_RE.match(rxn["products"]):
            raise EquilibriumInputError(
                f"Reaction {i}: Products contain invalid characters."
            )
        normalized = dict(rxn)
        normalized["k_value"] = k_value
        normalized_reactions.append(normalized)
    return normalized_reactions


def build_equations(reactions: Iterable[dict[str, Any]]) -> list[str]:
    """Reconstruct and safety-gate every equation for a reaction list.

    Raises :class:`EquilibriumInputError` with the engine's fixed unsafe
    equation copy if any reconstructed equation fails ``is_safe_equation``.
    """
    equations = [reconstruct_equation(rxn) for rxn in reactions]
    for eq_str in equations:
        if not is_safe_equation(eq_str):
            raise EquilibriumInputError(UNSAFE_EQUATION_MESSAGE)
    return equations


def parse_concentrations_json(raw: str | None) -> dict[str, float]:
    """Parse a concentrations JSON string into a dict of mol/L floats.

    Each entry may be ``{"value": number, "unit": "..."}`` (converted to
    mol/L via Pint) or a legacy plain number/numeric string (treated as
    mol/L). Raises :class:`EquilibriumInputError` with fixed copy on malformed
    input.
    """
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except (json.JSONDecodeError, TypeError, ValueError):
        # Generic fixed copy (D-06 / CWE-209): never echo the parser's
        # attacker-controlled parse-position text.
        raise EquilibriumInputError(CONCENTRATIONS_PARSE_ERROR)
    if not isinstance(parsed, dict):
        raise EquilibriumInputError("Must be a JSON object.")
    try:
        result: dict[str, float] = {}
        for substance, entry in parsed.items():
            if (
                isinstance(entry, dict)
                and "value" in entry
                and "unit" in entry
            ):
                q = Q_(float(entry["value"]), entry["unit"])
                result[substance] = float(q.to("mol/L").magnitude)
            elif isinstance(entry, (int, float)):
                # Backward compatibility: plain number treated as mol/L
                result[substance] = float(entry)
            elif isinstance(entry, str):
                try:
                    result[substance] = float(entry)
                except (ValueError, TypeError):
                    pass
        return result
    except (json.JSONDecodeError, ValueError, TypeError, AttributeError):
        # Generic fixed copy (D-06 / CWE-209): never echo the parser's
        # attacker-controlled parse-position text.
        #
        # AttributeError is here because pint 0.24.4 raises
        # UndefinedUnitError — MRO UndefinedUnitError -> AttributeError
        # -> PintError -> Exception — when the Q_ conversion above
        # meets an attacker-controlled unit string the registry does not
        # know. Without it that conversion failure escapes clean() as an
        # HTTP 500 on the public endpoint (CR-01).
        raise EquilibriumInputError(CONCENTRATIONS_PARSE_ERROR)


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
