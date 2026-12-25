"""Column pressure estimation.

Single source of truth for HPLC backpressure/viscosity calculations.
"""

import math


def calculate_viscosity(temperature_c: float) -> float:
    """Calculate mobile phase viscosity at given temperature (Pa*s)."""
    temp_k = temperature_c + 273.15
    reference_viscosity = 0.001
    return reference_viscosity * math.exp(1800 * (1.0 / temp_k - 1.0 / 298.15))


def calculate_column_pressure(
    *,
    length_mm: float,
    id_mm: float,
    particle_size_um: float,
    flow_rate_ml_min: float,
    temperature_c: float,
) -> float:
    """
    Calculate system backpressure using an empirical HPLC pressure model.

    Reference: 150 x 4.6 mm, 5 um column at 1 mL/min, 30C ~ 120 bar.
    """
    viscosity = calculate_viscosity(temperature_c)
    reference_viscosity = calculate_viscosity(30.0)

    length_factor = length_mm / 150.0
    flow_factor = flow_rate_ml_min / 1.0
    particle_factor = (5.0 / particle_size_um) ** 2
    id_factor = (4.6 / id_mm) ** 2
    viscosity_factor = viscosity / reference_viscosity

    reference_pressure = 120.0
    pressure = (
        reference_pressure
        * length_factor
        * flow_factor
        * particle_factor
        * id_factor
        * viscosity_factor
    )
    return max(0.0, pressure)
