from chemistry_calculators.calculations.equations import (
    extract_species_from_equations,
    reconstruct_equation,
)


def test_extract_species_handles_charge_signs():
    equations = ["H2O = H+ + OH-; 10**-14"]
    assert extract_species_from_equations(equations) == {"H2O", "H+", "OH-"}


def test_reconstruct_equation_pka():
    eq = reconstruct_equation({
        'reactants': 'H2O',
        'products': 'H+ + OH-',
        'k_mode': 'pKa',
        'k_value': '14',
    })
    assert eq == "H2O = H+ + OH-; 10**-14"
