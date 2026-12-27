import json
import os
from unittest.mock import patch

from django.test import SimpleTestCase

from chemistry_calculators.calculations.equations import (
    EquilibriumInputError,
    build_equations,
    extract_species_from_equations,
    parse_concentrations_json,
    parse_reactions_json,
    reconstruct_equation,
)


def _reaction(**overrides):
    reaction = {
        "reactants": "H2O",
        "products": "H+ + OH-",
        "k_mode": "pKa",
        "k_value": "14.0",
    }
    reaction.update(overrides)
    return reaction


class EquationsTests(SimpleTestCase):
    def test_extract_species_handles_charge_signs(self):
        equations = ["H2O = H+ + OH-; 10**-14"]
        self.assertEqual(
            extract_species_from_equations(equations), {"H2O", "H+", "OH-"}
        )

    def test_reconstruct_equation_pka(self):
        eq = reconstruct_equation({
            'reactants': 'H2O',
            'products': 'H+ + OH-',
            'k_mode': 'pKa',
            'k_value': '14',
        })
        self.assertEqual(eq, "H2O = H+ + OH-; 10**-14")

    def test_parse_reactions_json_valid_pka_and_ka(self):
        raw = json.dumps([
            _reaction(
                reactants="HCO3-",
                products="H+ + CO3-2",
                k_mode="pKa",
                k_value=" 10.3 ",
            ),
            _reaction(
                reactants="CH3COOH",
                products="H+ + CH3COO-",
                k_mode="Ka",
                k_value="1.75e-5",
            ),
        ])

        parsed = parse_reactions_json(raw)

        self.assertEqual(
            [rxn["k_value"] for rxn in parsed], ["10.3", "1.75e-5"]
        )
        self.assertEqual(
            build_equations(parsed),
            [
                "HCO3- = H+ + CO3-2; 10**-10.3",
                "CH3COOH = H+ + CH3COO-; 1.75e-5",
            ],
        )

    def test_parse_reactions_json_invalid_input_raises_domain_error(self):
        cases = [
            ("", "At least one reaction is required."),
            ("   ", "At least one reaction is required."),
            ("{not json", "Reactions data could not be read."),
            ("{}", "Reactions must be a non-empty array."),
            ("[]", "Reactions must be a non-empty array."),
            ("[1]", "Reaction 1: Expected an object."),
            (
                json.dumps([
                    {
                        "reactants": "H2O",
                        "products": "H+ + OH-",
                        "k_value": "14",
                    },
                ]),
                "Reaction 1: Missing 'k_mode' field.",
            ),
            (
                json.dumps([_reaction(reactants=123)]),
                "Reaction 1: Reactants must be a string.",
            ),
            (
                json.dumps([_reaction(products=123)]),
                "Reaction 1: Products must be a string.",
            ),
            (
                json.dumps([_reaction(k_mode="Kb")]),
                "Reaction 1: k_mode must be 'pKa' or 'Ka'.",
            ),
            (
                json.dumps([_reaction(reactants="")]),
                "Reaction 1: Reactants cannot be empty.",
            ),
            (
                json.dumps([_reaction(products="   ")]),
                "Reaction 1: Products cannot be empty.",
            ),
            (
                json.dumps([_reaction(k_value="")]),
                "Reaction 1: K value cannot be empty.",
            ),
            (
                json.dumps([_reaction(k_value="notanumber")]),
                "Reaction 1: K value must be a number.",
            ),
            (
                json.dumps([_reaction(k_value="1+1")]),
                "Reaction 1: K value must be a number.",
            ),
            (
                json.dumps([_reaction(k_value="1/0")]),
                "Reaction 1: K value must be a number.",
            ),
            (
                json.dumps([_reaction(k_value="nan")]),
                "Reaction 1: K value must be a finite number.",
            ),
            (
                json.dumps([_reaction(k_value="inf")]),
                "Reaction 1: K value must be a finite number.",
            ),
            (
                json.dumps([_reaction(k_value="1e999")]),
                "Reaction 1: K value must be a finite number.",
            ),
            (
                json.dumps([_reaction(reactants="H2O; __import__('os')")]),
                "Reaction 1: Reactants contain invalid characters.",
            ),
            (
                json.dumps([_reaction(products="H+ + OH-; __import__('os')")]),
                "Reaction 1: Products contain invalid characters.",
            ),
        ]
        for raw, message in cases:
            with self.subTest(raw=raw, message=message):
                with self.assertRaisesMessage(EquilibriumInputError, message):
                    parse_reactions_json(raw)

    def test_parse_reactions_json_malformed_copy_never_leaks_parser_text(self):
        with self.assertRaises(EquilibriumInputError) as ctx:
            parse_reactions_json("{not json")
        self.assertNotIn("Expecting", str(ctx.exception))

    def test_parse_reactions_json_rce_payload_never_evaluated(self):
        marker = "/tmp/rce_equations_marker"
        if os.path.exists(marker):
            os.remove(marker)
        payload = "__import__('os').system('touch %s')" % marker

        with self.assertRaisesMessage(
            EquilibriumInputError, "Reaction 1: K value must be a number."
        ):
            parse_reactions_json(json.dumps([_reaction(k_value=payload)]))

        self.assertFalse(os.path.exists(marker))

    def test_build_equations_gates_with_shared_predicate(self):
        reactions = [_reaction(k_value="14.0")]
        with patch(
            "chemistry_calculators.calculations.equations.is_safe_equation",
            return_value=False,
        ):
            with self.assertRaisesMessage(
                EquilibriumInputError, "Unsafe or malformed reaction string"
            ):
                build_equations(reactions)

    def test_parse_concentrations_json_empty_returns_empty_dict(self):
        self.assertEqual(parse_concentrations_json(""), {})
        self.assertEqual(parse_concentrations_json(None), {})

    def test_parse_concentrations_json_converts_units_to_mol_per_l(self):
        raw = json.dumps({
            "HCO3-": {"value": 10, "unit": "mmol/L"},
            "H2O": {"value": 55.4, "unit": "mol/L"},
        })
        parsed = parse_concentrations_json(raw)
        self.assertAlmostEqual(parsed["HCO3-"], 0.01)
        self.assertAlmostEqual(parsed["H2O"], 55.4)

    def test_parse_concentrations_json_legacy_numbers_and_strings(self):
        raw = json.dumps({
            "A": 0.01,
            "B": "0.02",
            "C": "not-a-number",
            "D": {"missing": "unit"},
            "E": [1, 2],
        })
        self.assertEqual(parse_concentrations_json(raw), {"A": 0.01, "B": 0.02})

    def test_parse_concentrations_json_invalid_input_raises_domain_error(self):
        cases = [
            ("{bad", "Concentrations data could not be read."),
            ("[]", "Must be a JSON object."),
            ("5", "Must be a JSON object."),
            (
                json.dumps({"HCO3-": {"value": 0.01, "unit": "notAUnit"}}),
                "Concentrations data could not be read.",
            ),
            (
                json.dumps({"HCO3-": {"value": "oops", "unit": "mol/L"}}),
                "Concentrations data could not be read.",
            ),
        ]
        for raw, message in cases:
            with self.subTest(raw=raw, message=message):
                with self.assertRaisesMessage(EquilibriumInputError, message):
                    parse_concentrations_json(raw)

    def test_parse_concentrations_json_unknown_unit_never_echoed(self):
        raw = json.dumps({"HCO3-": {"value": 0.01, "unit": "notAUnit"}})
        with self.assertRaises(EquilibriumInputError) as ctx:
            parse_concentrations_json(raw)
        self.assertNotIn("notAUnit", str(ctx.exception))
        self.assertNotIn("Expecting", str(ctx.exception))
