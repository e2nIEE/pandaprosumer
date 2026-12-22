"""
A heat exchanger asked for a duty far below its nominal one must not create heat at its boundary.

4 MW exchanger (80/40 primary, 17/57 secondary). Far below nominal duty the LMTD shape parameter
``a`` exceeds ``HeatExchangerControl.OUT_OF_RANGE_THRESHOLD`` and the primary outlet pinches on the
secondary inlet; a secondary warming below the 1e-3 K guard leaves the exchanger idle on both sides.
"""
import numpy as np
import pytest

from pandaprosumer import create_empty_prosumer_container, create_period, create_controlled_heat_exchanger
from pandaprosumer.constants import HeatExchangerControl
from pandaprosumer.library.heat_exchanger_utils import compute_temp

CP_W = 4186.0

HX_4MW = {
    't_1_in_nom_c': 80,
    't_1_out_nom_c': 40,
    't_2_in_nom_c': 17,
    't_2_out_nom_c': 57,
    'mdot_2_nom_kg_per_s': 87 * 1000 / 3600,
    'delta_t_hot_default_c': 23,
    'min_delta_t_1_c': 10,
    'max_q_kw': 4000,
}


def _run_hx(t_2_out_c, mdot_2_kg_per_s=7.9, t_2_in_c=17., t_1_in_c=80., mdot_2_nom_kg_per_s=None):
    prosumer = create_empty_prosumer_container()
    period = create_period(prosumer, 1, name="p", start="2020-01-01 00:00:00",
                           end="2020-01-01 00:59:59", timezone="utc")
    params = dict(HX_4MW)
    if mdot_2_nom_kg_per_s is not None:
        params['mdot_2_nom_kg_per_s'] = mdot_2_nom_kg_per_s
    idx = create_controlled_heat_exchanger(prosumer, order=0, period=period, **params)
    hx = prosumer.controller.iloc[idx].object
    hx.inputs = np.array([[t_1_in_c]])
    hx.t_m_to_deliver = lambda x: (t_2_out_c, t_2_in_c, [mdot_2_kg_per_s])
    hx.time_step(prosumer, "2020-01-01 00:00:00")
    hx.control_step(prosumer)
    q_kw, mdot_1, t_1_in, t_1_out, mdot_2, t_2_in, t_2_out = hx.step_results[0]
    return dict(q_kw=q_kw, mdot_1=mdot_1, t_1_in=t_1_in, t_1_out=t_1_out,
                mdot_2=mdot_2, t_2_in=t_2_in, t_2_out=t_2_out)


def _secondary_q_kw(r):
    return r['mdot_2'] * CP_W * (r['t_2_out'] - r['t_2_in']) / 1e3


class TestOversizedHeatExchanger:

    def test_compute_temp_beyond_threshold_pinches_instead_of_zeroing(self):
        """a > OUT_OF_RANGE_THRESHOLD: primary outlet pinches on the secondary inlet, flow stays finite."""
        q_w = 7.9 * CP_W * (24 - 17)
        q_nom_w = HX_4MW['mdot_2_nom_kg_per_s'] * CP_W * 40
        t_1_out, mdot_1 = compute_temp(q_w / q_nom_w, q_w, 80., 17., 24., 80 - 57, 40 - 17, CP_W,
                                       heat_consumer=False)
        a = (80 - 24) / ((q_w / q_nom_w) * 23.)
        assert a > HeatExchangerControl.OUT_OF_RANGE_THRESHOLD  # the regime under test
        assert mdot_1 > 0
        assert t_1_out == pytest.approx(17., abs=0.5)
        assert mdot_1 * CP_W * (80 - t_1_out) == pytest.approx(q_w, rel=1e-6)

    def test_low_duty_primary_side_carries_the_secondary_duty(self):
        """7.9 kg/s from 17 to 24 °C: the primary books the secondary power and pinches on its inlet."""
        r = _run_hx(t_2_out_c=24.)
        assert r['mdot_2'] == pytest.approx(7.9, rel=1e-3)
        assert r['t_2_out'] == pytest.approx(24.)
        assert r['q_kw'] == pytest.approx(_secondary_q_kw(r), rel=1e-2)
        assert r['mdot_1'] > 0
        assert r['t_1_out'] == pytest.approx(r['t_2_in'], abs=0.5)

    def test_low_duty_is_continuous_across_the_threshold(self):
        """25 °C (a ~ 36.6, above the threshold) and 25.5 °C (a ~ 34, below) give the same answer."""
        below = _run_hx(t_2_out_c=25.5)
        above = _run_hx(t_2_out_c=25.0)
        assert above['mdot_1'] == pytest.approx(below['mdot_1'], rel=0.15)
        assert above['t_1_out'] == pytest.approx(below['t_1_out'], abs=0.5)

    @pytest.mark.parametrize("t_2_out_c", [18., 20., 24., 25., 30., 45., 57.])
    def test_primary_stall_never_leaves_a_live_secondary(self, t_2_out_c):
        """Whatever the regime, both sides book the same heat (none when the primary stalls)."""
        r = _run_hx(t_2_out_c=t_2_out_c)
        if r['mdot_1'] < 1e-6:
            assert r['q_kw'] == pytest.approx(0.)
            assert r['mdot_2'] * (r['t_2_out'] - r['t_2_in']) == pytest.approx(0., abs=1e-6)
        else:
            assert r['q_kw'] == pytest.approx(_secondary_q_kw(r), rel=1e-2)


class TestSubThresholdSecondaryRequest:
    """A secondary warming below the 1e-3 K guard: the primary is idle, so the secondary leaves at its inlet."""

    MDOT_2_NOM_KG_PER_S = 252 * 1000 / 3600

    def test_below_the_guard_both_sides_book_nothing(self):
        """18.78 kg/s warmed by 0.0006 K: no heat on either side, the mass flow still passes through."""
        r = _run_hx(t_2_out_c=17.0006, mdot_2_kg_per_s=18.78, mdot_2_nom_kg_per_s=self.MDOT_2_NOM_KG_PER_S)
        assert r['mdot_1'] == 0
        assert r['q_kw'] == 0
        assert r['t_2_out'] == pytest.approx(r['t_2_in'], abs=1e-12)
        assert _secondary_q_kw(r) == pytest.approx(0.0, abs=1e-9)
        assert r['mdot_2'] == pytest.approx(18.78)

    def test_just_above_the_guard_both_sides_agree(self):
        """0.002 K: the exchanger works and the primary booking follows the secondary duty."""
        r = _run_hx(t_2_out_c=17.002, mdot_2_kg_per_s=18.78, mdot_2_nom_kg_per_s=self.MDOT_2_NOM_KG_PER_S)
        assert r['q_kw'] > 0
        assert r['q_kw'] == pytest.approx(_secondary_q_kw(r), rel=1e-2)

    def test_a_zero_secondary_flow_request_is_idle_on_both_sides(self):
        r = _run_hx(t_2_out_c=25., mdot_2_kg_per_s=0., mdot_2_nom_kg_per_s=self.MDOT_2_NOM_KG_PER_S)
        assert r['q_kw'] == 0
        assert _secondary_q_kw(r) == pytest.approx(0.0, abs=1e-9)
