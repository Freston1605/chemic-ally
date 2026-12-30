import numpy as np
import pytest
from django.test import SimpleTestCase
from hplc_simulator.simulation import engine as engine_module
from hplc_simulator.simulation.engine import (
    AnalyteProperties,
    ColumnConfig,
    MobilePhaseConfig,
    OperationConfig,
    calculate_retention_factor_isocratic,
    calculate_effective_retention_gradient,
    calculate_peak_width,
    generate_chromatogram,
    calculate_resolution,
    PeakInfo,
    _calculate_peak_height,
)
from hplc_simulator.simulation.pressure import estimate_column_pressure


def _column_pressure(column, operation):
    estimate = estimate_column_pressure(column, operation)
    assert estimate.issues == ()
    assert estimate.pressure_bar is not None
    return estimate.pressure_bar


@pytest.fixture
def sample_analytes():
    return [
        AnalyteProperties(
            name='Caffeine',
            log_kw=0.5,
            s_parameter=3.5,
            pka=0.6,
            neutral_charge=False,
        ),
        AnalyteProperties(
            name='Acetaminophen',
            log_kw=1.2,
            s_parameter=4.0,
            pka=9.38,
            neutral_charge=False,
        ),
        AnalyteProperties(
            name='Ibuprofen',
            log_kw=3.5,
            s_parameter=4.5,
            pka=4.91,
            neutral_charge=False,
        ),
    ]


@pytest.fixture
def standard_column():
    return ColumnConfig(
        chemistry='C18',
        length_mm=150,
        id_mm=4.6,
        particle_size_um=5.0,
    )


@pytest.fixture
def standard_mobile():
    return MobilePhaseConfig(
        start_b=10,
        end_b=90,
        ramp_time=15,
        ph=3.0,
        buffer_concentration_mm=10,
        is_gradient=True,
    )


@pytest.fixture
def standard_operation():
    return OperationConfig(
        flow_rate_ml_min=1.0,
        temperature_c=30,
        injection_volume_ul=10,
    )


class TestRetentionFactorIsocratic:
    def test_basic_retention(self):
        k = calculate_retention_factor_isocratic(
            log_kw=2.0,
            s_parameter=4.0,
            phi=0.3,
        )
        assert k > 0
        expected = 10 ** (2.0 - 4.0 * 0.3)
        assert abs(k - expected) < 0.001

    def test_high_organic_reduces_retention(self):
        k_low = calculate_retention_factor_isocratic(
            log_kw=2.0, s_parameter=4.0, phi=0.1
        )
        k_high = calculate_retention_factor_isocratic(
            log_kw=2.0, s_parameter=4.0, phi=0.9
        )
        assert k_low > k_high

    def test_neutral_analyte_no_ph_effect(self):
        k = calculate_retention_factor_isocratic(
            log_kw=2.0,
            s_parameter=4.0,
            phi=0.5,
            pka=4.0,
            ph=3.0,
            neutral_charge=True,
        )
        expected = 10 ** (2.0 - 4.0 * 0.5)
        assert abs(k - expected) < 0.001

    def test_phi_bounds(self):
        k_negative = calculate_retention_factor_isocratic(
            log_kw=2.0, s_parameter=4.0, phi=-0.5
        )
        k_zero = calculate_retention_factor_isocratic(
            log_kw=2.0, s_parameter=4.0, phi=0.0
        )
        assert abs(k_negative - k_zero) < 0.001

        k_over = calculate_retention_factor_isocratic(
            log_kw=2.0, s_parameter=4.0, phi=1.5
        )
        k_one = calculate_retention_factor_isocratic(
            log_kw=2.0, s_parameter=4.0, phi=1.0
        )
        assert abs(k_over - k_one) < 0.001


class TestEffectiveRetentionGradient:
    def test_gradient_elution_returns_positive_time(
        self, sample_analytes, standard_column, standard_mobile, standard_operation
    ):
        t_r = calculate_effective_retention_gradient(
            sample_analytes[0], standard_column, standard_mobile, standard_operation
        )
        assert t_r > 0

    def test_more_retentive_analyte_elutes_later(
        self, sample_analytes, standard_column, standard_mobile, standard_operation
    ):
        t_r_early = calculate_effective_retention_gradient(
            sample_analytes[0], standard_column, standard_mobile, standard_operation
        )
        t_r_late = calculate_effective_retention_gradient(
            sample_analytes[2], standard_column, standard_mobile, standard_operation
        )
        assert t_r_late > t_r_early

    def test_isocratic_mode(self, standard_column, standard_operation):
        mobile = MobilePhaseConfig(
            start_b=30,
            end_b=30,
            ramp_time=20,
            ph=3.0,
            is_gradient=False,
        )
        analyte = AnalyteProperties(
            name='Test',
            log_kw=2.0,
            s_parameter=4.0,
            neutral_charge=True,
        )
        t_r = calculate_effective_retention_gradient(
            analyte, standard_column, mobile, standard_operation
        )
        assert t_r > 0


class TestColumnPressure:
    def test_pressure_increases_with_flow_rate(self, standard_column):
        op_low = OperationConfig(
            flow_rate_ml_min=0.5, temperature_c=30, injection_volume_ul=10,
        )
        op_high = OperationConfig(
            flow_rate_ml_min=2.0, temperature_c=30, injection_volume_ul=10,
        )

        p_low = _column_pressure(standard_column, op_low)
        p_high = _column_pressure(standard_column, op_high)

        assert p_high > p_low

    def test_pressure_increases_with_smaller_particles(self, standard_operation):
        col_large = ColumnConfig(
            chemistry='C18', length_mm=150, id_mm=4.6, particle_size_um=5.0,
        )
        col_small = ColumnConfig(
            chemistry='C18', length_mm=150, id_mm=4.6, particle_size_um=1.8,
        )

        p_large = _column_pressure(col_large, standard_operation)
        p_small = _column_pressure(col_small, standard_operation)

        assert p_small > p_large

    def test_pressure_increases_with_longer_column(self, standard_operation):
        col_short = ColumnConfig(
            chemistry='C18', length_mm=50, id_mm=4.6, particle_size_um=5.0,
        )
        col_long = ColumnConfig(
            chemistry='C18', length_mm=250, id_mm=4.6, particle_size_um=5.0,
        )

        p_short = _column_pressure(col_short, standard_operation)
        p_long = _column_pressure(col_long, standard_operation)

        assert p_long > p_short

    def test_pressure_decreases_with_temperature(self, standard_column):
        op_cold = OperationConfig(
            flow_rate_ml_min=1.0, temperature_c=20, injection_volume_ul=10,
        )
        op_hot = OperationConfig(
            flow_rate_ml_min=1.0, temperature_c=60, injection_volume_ul=10,
        )

        p_cold = _column_pressure(standard_column, op_cold)
        p_hot = _column_pressure(standard_column, op_hot)

        assert p_cold > p_hot

    def test_engine_uses_pressure_module_without_local_adapters(self):
        assert not hasattr(engine_module, 'calculate_column_pressure')
        assert not hasattr(engine_module, '_calculate_viscosity')


class TestPeakWidth:
    def test_peak_width_positive(self, standard_column, standard_operation):
        width = calculate_peak_width(
            retention_time=5.0,
            column=standard_column,
            operation=standard_operation,
        )
        assert width > 0

    def test_longer_retention_wider_peak(self, standard_column, standard_operation):
        w_early = calculate_peak_width(3.0, standard_column, standard_operation)
        w_late = calculate_peak_width(8.0, standard_column, standard_operation)
        assert w_late > w_early


class TestGenerateChromatogram:
    def test_returns_valid_result(
        self, sample_analytes, standard_column,
        standard_mobile, standard_operation,
    ):
        result = generate_chromatogram(
            sample_analytes, standard_column, standard_mobile, standard_operation
        )

        assert len(result.time) > 0
        assert len(result.signal) > 0
        assert len(result.time) == len(result.signal)
        assert result.total_run_time > 0
        assert result.max_pressure_bar >= 0

    def test_high_pressure_is_reported_as_raw_metrics_only(
        self, sample_analytes, standard_column, standard_mobile,
    ):
        op = OperationConfig(
            flow_rate_ml_min=10.0,
            temperature_c=30,
            injection_volume_ul=10,
        )
        result = generate_chromatogram(
            sample_analytes, standard_column, standard_mobile, op
        )
        assert result.max_pressure_bar > 400
        assert result.total_run_time > 0
        assert len(result.time) > 1
        assert not hasattr(result, 'overpressure')

    def test_peaks_generated(
        self, sample_analytes, standard_column, standard_mobile, standard_operation
    ):
        result = generate_chromatogram(
            sample_analytes, standard_column, standard_mobile, standard_operation
        )
        assert len(result.peaks) > 0

    def test_peak_retention_times_ordered(
        self, sample_analytes, standard_column, standard_mobile, standard_operation
    ):
        result = generate_chromatogram(
            sample_analytes, standard_column, standard_mobile, standard_operation
        )
        retention_times = [p.retention_time for p in result.peaks]
        assert retention_times == sorted(retention_times)


class TestChromatogramRandomness(SimpleTestCase):
    """Chromatogram noise is controllable through an injected RNG."""

    def _inputs(self):
        analytes = [
            AnalyteProperties(
                name='Caffeine',
                log_kw=0.5,
                s_parameter=3.5,
                pka=0.6,
                neutral_charge=False,
            ),
            AnalyteProperties(
                name='Acetaminophen',
                log_kw=1.2,
                s_parameter=4.0,
                pka=9.38,
                neutral_charge=False,
            ),
            AnalyteProperties(
                name='Ibuprofen',
                log_kw=3.5,
                s_parameter=4.5,
                pka=4.91,
                neutral_charge=False,
            ),
        ]
        column = ColumnConfig(
            chemistry='C18',
            length_mm=150,
            id_mm=4.6,
            particle_size_um=5.0,
        )
        mobile = MobilePhaseConfig(
            start_b=10,
            end_b=90,
            ramp_time=15,
            ph=3.0,
            buffer_concentration_mm=10,
            is_gradient=True,
        )
        operation = OperationConfig(
            flow_rate_ml_min=1.0,
            temperature_c=30,
            injection_volume_ul=10,
        )
        return analytes, column, mobile, operation

    def test_same_seed_produces_identical_signals(self):
        analytes, column, mobile, operation = self._inputs()

        first = generate_chromatogram(
            analytes, column, mobile, operation,
            rng=np.random.default_rng(2024),
        )
        second = generate_chromatogram(
            analytes, column, mobile, operation,
            rng=np.random.default_rng(2024),
        )

        np.testing.assert_array_equal(first.signal, second.signal)
        np.testing.assert_array_equal(first.time, second.time)

    def test_different_seeds_produce_different_noise(self):
        analytes, column, mobile, operation = self._inputs()

        first = generate_chromatogram(
            analytes, column, mobile, operation,
            rng=np.random.default_rng(1),
        )
        second = generate_chromatogram(
            analytes, column, mobile, operation,
            rng=np.random.default_rng(2),
        )

        np.testing.assert_array_equal(first.time, second.time)
        assert not np.array_equal(first.signal, second.signal)

    def test_noiseless_envelope_preserves_physical_invariants(self):
        analytes, column, mobile, operation = self._inputs()

        result = generate_chromatogram(
            analytes, column, mobile, operation,
            noise_level=0.0,
            rng=np.random.default_rng(7),
        )

        assert np.all(result.signal >= 0)
        assert np.any(result.signal > 0)
        assert result.peaks
        retention_times = [peak.retention_time for peak in result.peaks]
        assert retention_times == sorted(retention_times)
        assert result.max_pressure_bar > 0


class TestResolution:
    def test_well_separated_peaks(self):
        peaks = [
            PeakInfo(analyte='A', retention_time=2.0, width=0.2, height=1000, area=200),
            PeakInfo(analyte='B', retention_time=5.0, width=0.2, height=1000, area=200),
        ]
        rs, pair = calculate_resolution(peaks)
        assert rs > 1.5

    def test_co_eluting_peaks(self):
        peaks = [
            PeakInfo(analyte='A', retention_time=3.0, width=0.3, height=1000, area=200),
            PeakInfo(analyte='B', retention_time=3.1, width=0.3, height=1000, area=200),
        ]
        rs, pair = calculate_resolution(peaks)
        assert rs < 1.5

    def test_single_peak(self):
        peaks = [
            PeakInfo(analyte='A', retention_time=3.0, width=0.3, height=1000, area=200),
        ]
        rs, pair = calculate_resolution(peaks)
        assert rs == 0.0
        assert pair is None

    def test_critical_pair_identified(self):
        peaks = [
            PeakInfo(analyte='A', retention_time=2.0, width=0.2, height=1000, area=200),
            PeakInfo(analyte='B', retention_time=2.5, width=0.2, height=1000, area=200),
            PeakInfo(analyte='C', retention_time=6.0, width=0.3, height=1000, area=200),
        ]
        rs, pair = calculate_resolution(peaks)
        assert pair == ('A', 'B')


class TestPeakHeight:
    def test_default_height_without_extinction(self):
        analyte = AnalyteProperties(
            name='Test', log_kw=1.0, s_parameter=3.0,
            concentration_mm=1.0, extinction_coefficient=None,
        )
        h = _calculate_peak_height(analyte, injection_volume_ul=10.0)
        assert h == 1000.0

    def test_height_scales_with_concentration(self):
        analyte_low = AnalyteProperties(
            name='Test', log_kw=1.0, s_parameter=3.0,
            concentration_mm=0.5, extinction_coefficient=None,
        )
        analyte_high = AnalyteProperties(
            name='Test', log_kw=1.0, s_parameter=3.0,
            concentration_mm=2.0, extinction_coefficient=None,
        )
        h_low = _calculate_peak_height(analyte_low, 10.0)
        h_high = _calculate_peak_height(analyte_high, 10.0)
        assert h_high > h_low

    def test_height_scales_with_extinction_coefficient(self):
        analyte_low_eps = AnalyteProperties(
            name='Test', log_kw=1.0, s_parameter=3.0,
            concentration_mm=1.0, extinction_coefficient=500,
        )
        analyte_high_eps = AnalyteProperties(
            name='Test', log_kw=1.0, s_parameter=3.0,
            concentration_mm=1.0, extinction_coefficient=10000,
        )
        h_low = _calculate_peak_height(analyte_low_eps, 10.0)
        h_high = _calculate_peak_height(analyte_high_eps, 10.0)
        assert h_high > h_low

    def test_height_clamped_to_minimum(self):
        analyte = AnalyteProperties(
            name='Test', log_kw=1.0, s_parameter=3.0,
            concentration_mm=0.01, extinction_coefficient=100,
        )
        h = _calculate_peak_height(analyte, 10.0)
        assert h >= 10.0

    def test_height_clamped_to_maximum(self):
        analyte = AnalyteProperties(
            name='Test', log_kw=1.0, s_parameter=3.0,
            concentration_mm=100.0, extinction_coefficient=50000,
        )
        h = _calculate_peak_height(analyte, 100.0)
        assert h <= 10000.0

    def test_chromatogram_peaks_have_different_heights(
        self, standard_column, standard_mobile, standard_operation,
    ):
        analytes = [
            AnalyteProperties(
                name='StrongUV', log_kw=-0.5, s_parameter=3.0,
                neutral_charge=True, concentration_mm=1.0,
                extinction_coefficient=10000,
            ),
            AnalyteProperties(
                name='WeakUV', log_kw=0.0, s_parameter=3.0,
                neutral_charge=True, concentration_mm=1.0,
                extinction_coefficient=200,
            ),
        ]
        result = generate_chromatogram(
            analytes, standard_column, standard_mobile, standard_operation,
        )
        assert len(result.peaks) >= 1
        if len(result.peaks) >= 2:
            heights = [p.height for p in result.peaks]
            assert max(heights) > min(heights) * 5
