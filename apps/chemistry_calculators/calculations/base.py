"""Calculation helpers for ChemicAlly."""

# Each calculation type implements a ``calculate`` method with unified handling
# of chempy objects.

from dataclasses import dataclass
from typing import Any, Dict, Iterable, Optional, Tuple, Union

from chempy import Substance, balance_stoichiometry
from .units import Q_


# --- Calculation Base ---
class CalculationBase:
    """
    Base class for chemical calculations. Defines input/output and
    documentation metadata.
    Subclasses must implement the `calculate` method.
    """

    description: str = "Base calculation class."
    input_spec: Dict[str, Any] = {}
    output_spec: Dict[str, Any] = {}

    def calculate(self, *args, **kwargs):
        raise NotImplementedError("Subclasses must implement this method.")


# --- Molecular Weight Calculator ---
class MolecularWeightCalculator(CalculationBase):
    description = (
        "Calculates the molecular weight of a chemical compound from its formula."
    )
    input_spec = {"formula": str}
    output_spec = {"molecular_weight": float}

    def calculate(
        self, substance_or_formula: Union[str, Substance]
    ) -> Optional[float]:
        """
        Calculates the molar mass of a chemical compound given its formula or Substance.
        Args:
            substance_or_formula: Formula string or ``chempy.Substance`` instance.
        Returns:
            float or None: The molar mass if valid, else None.
        """
        try:
            if isinstance(substance_or_formula, Substance):
                substance = substance_or_formula
            else:
                substance = Substance.from_formula(substance_or_formula)
            return substance.mass
        except Exception:
            return None


# --- Reaction Balancer ---
class ReactionBalanceError(Exception):
    """Raised when a reaction cannot be balanced by chempy.

    A typed failure signal (mirroring ``UnsafeEquationError`` in
    ``calculations.equilibria``) so callers can distinguish an expected
    balancing failure from an unexpected programming error. The original
    chempy exception is chained as ``__cause__`` for server-side logs, but
    the message is never forwarded to the user.
    """


class ReactionBalancer(CalculationBase):
    description = "Balances a chemical reaction given reactant and product formulas."
    input_spec = {"reactants": list, "products": list}
    output_spec = {"reactants_balanced": dict, "products_balanced": dict}

    def calculate(
        self, reactants: Iterable[str], products: Iterable[str]
    ) -> Tuple[Dict[str, int], Dict[str, int]]:
        """Balance a reaction, raising ``ReactionBalanceError`` on failure.

        Returns a ``(reactants_balanced, products_balanced)`` tuple. Unbalanced,
        impossible, or one-sided reactions raise ``ReactionBalanceError`` rather
        than returning ``None``, so callers cannot silently mis-unpack a
        ``NoneType``.
        """
        try:
            reactants_balanced, products_balanced = balance_stoichiometry(
                reactants=reactants, products=products
            )
            return reactants_balanced, products_balanced
        except Exception as exc:
            raise ReactionBalanceError(str(exc)) from exc

    @staticmethod
    def to_latex(
        reactants: Dict[str, int], products: Dict[str, int], reversible: bool = True
    ) -> str:
        reactants_str = " + ".join(
            [f"{v}{k}" if v != 1 else k for k, v in reactants.items()]
        )
        products_str = " + ".join(
            [f"{v}{k}" if v != 1 else k for k, v in products.items()]
        )
        reaction_arrow = "\\rightleftharpoons" if reversible else "\\rightarrow"
        latex_reaction = (
            f"$$ \\ce{{{reactants_str} {reaction_arrow} {products_str}}} $$"
        )
        return latex_reaction


# --- Dilution Calculator ---
CONCENTRATION_CHOICES = [
    ("mol/L", "mol/L"),
    ("mmol/L", "mmol/L"),
    ("μmol/L", "μmol/L"),
    ("nmol/L", "nmol/L"),
    ("pmol/L", "pmol/L"),
]

VOLUME_CHOICES = [
    ("L", "L"),
    ("mL", "mL"),
    ("μL", "μL"),
    ("nL", "nL"),
    ("pL", "pL"),
]

DILUTION_PROPERTY_LABELS = {
    "c1": "Initial Concentration",
    "v1": "Initial Volume",
    "c2": "Final Concentration",
    "v2": "Final Volume",
}

_DILUTION_PROPERTY_ORDER = ("c1", "v1", "c2", "v2")


@dataclass(frozen=True)
class DilutionInput:
    """Typed input for a single dilution calculation."""

    c1: Optional[float]
    c1_unit: str
    v1: Optional[float]
    v1_unit: str
    c2: Optional[float]
    c2_unit: str
    v2: Optional[float]
    v2_unit: str
    molecular_weight: Optional[float] = None
    solute_formula: Optional[str] = None


@dataclass(frozen=True)
class DilutionResult:
    """Typed dilution outcome, already shaped for display."""

    missing_property: str
    missing_value: Any
    property_label: str
    unit: str
    mass_g: Optional[float] = None


class DilutionCalculator(CalculationBase):
    description = (
        "Performs dilution calculations (C1V1 = C2V2). "
        "Given three values, computes the fourth. Unit-safe with Pint."
    )
    input_spec = {"dilution": DilutionInput}
    output_spec = {"result": DilutionResult}

    def calculate(self, dilution: DilutionInput) -> DilutionResult:
        """
        Calculate the missing value in a dilution. Mass is computed if
        possible, all handled safely with Pint. All inputs must provide both
        value and unit string (e.g., ``10`` and ``"mmol/L"``). The returned
        quantity is converted to the requested display unit, falling back to
        a compact Pint unit when that conversion is not possible.
        """
        values = {
            "c1": (dilution.c1, dilution.c1_unit),
            "v1": (dilution.v1, dilution.v1_unit),
            "c2": (dilution.c2, dilution.c2_unit),
            "v2": (dilution.v2, dilution.v2_unit),
        }
        provided = {
            k: Q_(v, u) for k, (v, u) in values.items() if v is not None
        }
        missing_key = [k for k in _DILUTION_PROPERTY_ORDER if values[k][0] is None]
        if len(missing_key) != 1:
            raise ValueError("Exactly one value among c1, v1, c2, v2 must be missing")
        miss = missing_key[0]

        # Calculate the missing value using Pint (units handled automatically)
        if miss == "c1":
            c1q = (provided["c2"] * provided["v2"]) / provided["v1"]
            missing = c1q
        elif miss == "v1":
            v1q = (provided["c2"] * provided["v2"]) / provided["c1"]
            missing = v1q
        elif miss == "c2":
            c2q = (provided["c1"] * provided["v1"]) / provided["v2"]
            missing = c2q
        elif miss == "v2":
            v2q = (provided["c1"] * provided["v1"]) / provided["c2"]
            missing = v2q

        missing_value = missing.to_compact()
        desired_unit = values[miss][1]
        display_unit = desired_unit
        try:
            missing_value = missing_value.to(desired_unit)
        except Exception:
            missing_value = missing_value.to_compact()
            display_unit = str(missing_value.units)

        # Mass calculation if possible
        # Derive molecular weight from formula if not provided
        mass_g: Optional[float] = None
        mw = dilution.molecular_weight
        if not mw and dilution.solute_formula:
            try:
                mw = Substance.from_formula(dilution.solute_formula).mass
            except Exception:
                mw = None
        if mw and all(x in provided for x in ["c2", "v2"]):
            # Convert c2 to mol/L, v2 to L
            c2_mol_L = provided["c2"].to("mol/l")
            v2_L = provided["v2"].to("l")
            moles = c2_mol_L.magnitude * v2_L.magnitude
            mass_g = moles * mw  # g

        return DilutionResult(
            missing_property=miss,
            missing_value=missing_value,
            property_label=DILUTION_PROPERTY_LABELS[miss],
            unit=display_unit,
            mass_g=mass_g,
        )


# --- (Optional) Registry for Dynamic Discovery ---
CALCULATION_REGISTRY = {
    "molecular_weight": MolecularWeightCalculator,
    "reaction_balancer": ReactionBalancer,
    "dilution": DilutionCalculator,
    "equilibria": "EquilibriaCalculator",  # imported lazily to avoid circular import
    # Add more calculators here
}
