"""
Scoring engine for HPLC simulation challenges.

Owns the scoring formula, target threshold, and score breakdown for simulated
chromatographic runs.
"""

from dataclasses import dataclass
from typing import Optional, Tuple

MIN_RESOLUTION_TARGET = 1.5


@dataclass
class ScoreBreakdown:
    """Detailed breakdown of how a score was calculated."""

    base_score: float
    pressure_penalty: float
    resolution_bonus: float
    final_score: float
    is_successful: bool
    overpressure: bool
    min_resolution: float
    critical_pair: Optional[Tuple[str, str]]
    message: str


def calculate_score(
    total_run_time: float,
    min_resolution: float,
    max_pressure_bar: float,
    pressure_limit: float = 400.0,
    base_points: float = 10000.0,
    min_resolution_target: float = MIN_RESOLUTION_TARGET,
) -> Tuple[float, bool]:
    """
    Calculate score for a chromatographic run.

    Score = (BasePoints / t_total) - PressurePenalty + RsBonus

    Production semantics are preserved: overpressure is reflected by pressure
    penalty/risk but does not by itself zero or fail the score; success is based
    on the resolution target.
    """
    if total_run_time <= 0:
        return 0.0, False

    base_score = base_points / total_run_time

    pressure_ratio = max_pressure_bar / pressure_limit if pressure_limit > 0 else 1.0
    pressure_penalty = 0.0

    if pressure_ratio > 0.8:
        pressure_penalty = (pressure_ratio - 0.8) * base_points * 0.5

    rs_bonus = 0.0
    is_successful = min_resolution >= min_resolution_target

    if is_successful:
        rs_bonus = (min_resolution - min_resolution_target) * base_points * 0.1

    score = base_score - pressure_penalty + rs_bonus

    return max(0.0, score), is_successful


def evaluate_run(
    total_run_time: float,
    min_resolution: float,
    max_pressure_bar: float,
    pressure_limit: float = 400.0,
    base_points: float = 10000.0,
    min_resolution_target: float = MIN_RESOLUTION_TARGET,
    critical_pair: Optional[Tuple[str, str]] = None,
) -> ScoreBreakdown:
    """Evaluate a run and return a detailed score breakdown.

    Uses ``calculate_score`` as the single scoring implementation.
    """
    overpressure = max_pressure_bar > pressure_limit

    if total_run_time <= 0:
        return ScoreBreakdown(
            base_score=0.0,
            pressure_penalty=0.0,
            resolution_bonus=0.0,
            final_score=0.0,
            is_successful=False,
            overpressure=overpressure,
            min_resolution=min_resolution,
            critical_pair=critical_pair,
            message="Invalid run time",
        )

    base_score = base_points / total_run_time

    pressure_ratio = max_pressure_bar / pressure_limit if pressure_limit > 0 else 1.0
    pressure_penalty = 0.0
    if pressure_ratio > 0.8:
        pressure_penalty = (pressure_ratio - 0.8) * base_points * 0.5

    final_score, is_successful = calculate_score(
        total_run_time=total_run_time,
        min_resolution=min_resolution,
        max_pressure_bar=max_pressure_bar,
        pressure_limit=pressure_limit,
        base_points=base_points,
        min_resolution_target=min_resolution_target,
    )

    resolution_bonus = 0.0
    if is_successful:
        resolution_bonus = (min_resolution - min_resolution_target) * base_points * 0.1

    message = _generate_message(
        is_successful, min_resolution, min_resolution_target, pressure_ratio
    )
    if overpressure:
        message = (
            f"System overpressure! Pressure: {max_pressure_bar:.0f} bar "
            f"(limit: {pressure_limit:.0f} bar)"
        )

    return ScoreBreakdown(
        base_score=base_score,
        pressure_penalty=pressure_penalty,
        resolution_bonus=resolution_bonus,
        final_score=final_score,
        is_successful=is_successful,
        overpressure=overpressure,
        min_resolution=min_resolution,
        critical_pair=critical_pair,
        message=message,
    )


def _generate_message(
    is_successful: bool,
    min_resolution: float,
    target: float,
    pressure_ratio: float,
) -> str:
    """Generate a user-friendly message based on run results."""
    if is_successful:
        if min_resolution >= 2.0:
            return (
                f"Excellent separation! Rs = {min_resolution:.2f} "
                f"(well above baseline)"
            )
        return f"Baseline resolution achieved! Rs = {min_resolution:.2f}"

    if pressure_ratio > 0.9:
        return f"Warning: Operating near pressure limit ({pressure_ratio*100:.0f}%)"

    return f"Insufficient resolution. Rs = {min_resolution:.2f} (need >= {target})"
