"""Run simulation use case for the HPLC simulator.

This module owns the complete Run simulation sequence from a resolved active
Level and validated request data through analyte mapping, contract-built
engine configurations, chromatogram generation, Scoring, response payload
assembly, and Result token signing. The HTTP view validates the request and
maps failures; direct callers exercise the same rules without an HTTP request.
"""

from dataclasses import dataclass
from typing import Any, Mapping

from .. import parameter_contract as contract
from ..models import Analyte, Level
from ..tokens import sign_result_token
from .engine import AnalyteProperties, generate_chromatogram
from .scoring import evaluate_run


@dataclass(frozen=True)
class SimulationOutcome:
    """Response payload produced by one simulated Run."""

    response_data: dict[str, Any]


def _analyte_properties(analyte: Analyte) -> AnalyteProperties:
    """Copy one ORM Analyte into the engine's property record."""
    return AnalyteProperties(
        name=analyte.name,
        log_kw=analyte.log_kw,
        s_parameter=analyte.s_parameter,
        pka=analyte.pka,
        neutral_charge=analyte.neutral_charge,
        concentration_mm=analyte.concentration_mm,
        extinction_coefficient=analyte.extinction_coefficient,
    )


def simulate_run(level: Level, data: Mapping[str, Any]) -> SimulationOutcome:
    """Simulate one Run and assemble its signed response payload.

    Args:
        level: Resolved active level supplying analytes, scoring limits, and
            the signed level identity.
        data: Validated request data carrying ``mobile_phase``, ``column``,
            and ``operation`` mappings.

    Returns:
        A ``SimulationOutcome`` whose ``response_data`` holds the response
        payload in the declared client key order, including the Result token.

    Raises:
        Exception: Any unexpected engine failure propagates so the HTTP view
            can map it to the existing generic 500 response.
    """
    analytes = [
        _analyte_properties(analyte)
        for analyte in level.analytes.all()
    ]

    mobile_config = contract.build_mobile_phase_config(data['mobile_phase'])
    column_config = contract.build_column_config(data['column'])
    operation_config = contract.build_operation_config(data['operation'])

    result = generate_chromatogram(
        analytes=analytes,
        column=column_config,
        mobile=mobile_config,
        operation=operation_config,
    )

    score_result = evaluate_run(
        total_run_time=result.total_run_time,
        min_resolution=result.min_resolution,
        max_pressure_bar=result.max_pressure_bar,
        pressure_limit=level.max_pressure_bar,
        base_points=level.base_points,
    )

    critical_pair = None
    if result.critical_pair:
        critical_pair = list(result.critical_pair)

    response_data: dict[str, Any] = {
        'chromatogram': {
            'time': result.time.tolist(),
            'signal': result.signal.tolist(),
        },
        'peaks': [
            {
                'analyte': p.analyte,
                'retention_time': p.retention_time,
                'width': p.width,
                'height': p.height,
                'area': p.area,
            }
            for p in result.peaks
        ],
        'metrics': {
            'total_run_time': result.total_run_time,
            'max_pressure_bar': result.max_pressure_bar,
            'min_resolution': result.min_resolution,
            'critical_pair': critical_pair,
        },
        'score': score_result.score,
        'success': score_result.is_successful,
        'overpressure': score_result.overpressure,
        'message': score_result.message,
    }

    # R013/D021: hand the client a server-signed summary of the run the
    # server just computed. The token is built from the values this run
    # produced -- notably ``level.id`` (the resolved, active level) rather
    # than raw request input -- so the scores endpoint later verifies numbers
    # it can trust. The score is deliberately NOT signed: the server
    # recomputes it from these metrics, and signing it would create a second
    # source of truth.
    response_data['result_token'] = sign_result_token({
        'level_id': level.id,
        'total_run_time': result.total_run_time,
        'max_pressure_bar': result.max_pressure_bar,
        'min_resolution': result.min_resolution,
        'critical_pair': critical_pair,
        'overpressure': score_result.overpressure,
    })

    return SimulationOutcome(response_data=response_data)
