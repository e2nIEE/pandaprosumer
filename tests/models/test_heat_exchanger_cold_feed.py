"""
A heat exchanger whose primary feed is colder than its secondary requires: the outlet keeps a 5 K hot-end
approach, the guessed secondary return stops at the freezing point, and a starved exchanger keeps its valve open.
The demand is stubbed here; tests/integrations/test_hx_cold_feed_heat_demand.py uses a real one.
"""
import numpy as np
import pytest

from pandaprosumer import create_empty_prosumer_container, create_period, create_controlled_heat_exchanger

CP_W = 4186.0

SUBSTATION_HX = {
    't_1_in_nom_c': 85.,
    't_1_out_nom_c': 50.,
    't_2_in_nom_c': 40.,
    't_2_out_nom_c': 70.,
    'mdot_2_nom_kg_per_s': 4.,
    'delta_t_hot_default_c': 5.,
    'min_delta_t_1_c': 5.,
    'max_q_kw': 2000.,
}
#: A 70/40 secondary at 50 kW
MDOT_2_KG_PER_S = 50e3 / (CP_W * 30.)
#: The primary flow a starved exchanger draws, valve open: those 50 kW over the nominal 85/50 degC primary
STARVED_MDOT_1_KG_PER_S = 50e3 / (CP_W * 35.)


def _period(prosumer):
    return create_period(prosumer, 3600, "2020-01-01 00:00:00", "2020-01-01 00:59:59", "utc", "p")


def _run_hx(t_1_in_c, t_2_out_c=70., t_2_in_c=40., mdot_2_kg_per_s=MDOT_2_KG_PER_S):
    prosumer = create_empty_prosumer_container()
    idx = create_controlled_heat_exchanger(prosumer, order=0, period=_period(prosumer), **SUBSTATION_HX)
    hx = prosumer.controller.iloc[idx].object
    hx.inputs = np.array([[t_1_in_c]])
    hx.t_m_to_deliver = lambda x: (t_2_out_c, t_2_in_c, [mdot_2_kg_per_s])
    hx.time_step(prosumer, "2020-01-01 00:00:00")
    hx.control_step(prosumer)
    q_kw, mdot_1, t_1_in, t_1_out, mdot_2, t_2_in, t_2_out = hx.step_results[0]
    return dict(q_kw=q_kw, mdot_1=mdot_1, t_1_in=t_1_in, t_1_out=t_1_out,
                mdot_2=mdot_2, t_2_in=t_2_in, t_2_out=t_2_out)


class TestColdPrimaryFeed:

    @pytest.mark.parametrize("t_1_in_c", [0.5, 4., 5., 6., 11.02, 30., 44., 45., 46., 60., 85.])
    def test_every_feed_gives_a_physical_answer(self, t_1_in_c):
        r = _run_hx(t_1_in_c)
        assert all(np.isfinite(v) for v in r.values())
        assert min(r['t_1_out'], r['t_2_in'], r['t_2_out']) >= 0
        assert r['t_1_out'] <= r['t_1_in']
        assert r['t_2_out'] >= r['t_2_in']
        assert r['q_kw'] == pytest.approx(r['mdot_2'] * CP_W * (r['t_2_out'] - r['t_2_in']) / 1e3,
                                          rel=1e-2, abs=1e-6)

    def test_the_guessed_return_stops_at_the_freezing_point(self):
        """11.02 degC: the outlet slides to 6.02 degC, the guessed return stops at 0 instead of -23.98 degC."""
        r = _run_hx(11.02)
        assert r['t_2_out'] == pytest.approx(6.02)
        assert r['t_2_in'] == pytest.approx(0.)

    @pytest.mark.parametrize("t_1_in_c", [0.5, 4., 5., 45.])
    def test_a_feed_that_cannot_heat_exchanges_nothing_valve_open(self, t_1_in_c):
        """The outlet lands on the 40 degC return (45 degC) or at the freezing point: no exchange, the secondary
        passes at its return and the primary passes through at the flow the demand would need."""
        r = _run_hx(t_1_in_c)
        assert r['mdot_1'] == pytest.approx(STARVED_MDOT_1_KG_PER_S, rel=2e-2)
        assert r['q_kw'] == 0
        assert r['t_1_out'] == pytest.approx(t_1_in_c)
        assert r['t_2_in'] == pytest.approx(40.)
        assert r['t_2_out'] == pytest.approx(40.)
        assert r['mdot_2'] == pytest.approx(MDOT_2_KG_PER_S)

    def test_no_demand_draws_no_flow(self):
        r = _run_hx(45., mdot_2_kg_per_s=0.)
        assert r['mdot_1'] == 0
        assert r['q_kw'] == 0

    @pytest.mark.parametrize("t_1_in_c", [46., 52., 60.])
    def test_a_lukewarm_feed_lowers_the_outlet_and_keeps_the_return(self, t_1_in_c):
        r = _run_hx(t_1_in_c)
        assert r['t_2_in'] == pytest.approx(40.)
        assert r['t_2_out'] == pytest.approx(t_1_in_c - 5.)
        assert r['q_kw'] > 0

    def test_a_hot_feed_is_untouched(self):
        r = _run_hx(85.)
        assert r['t_2_in'] == pytest.approx(40.)
        assert r['t_2_out'] == pytest.approx(70.)
        assert r['q_kw'] == pytest.approx(50., rel=1e-2)


class TestFeedJustAboveTheOutlet:
    """A feed less than 5 K above the requested outlet lowers it, so the primary flow is continuous there."""

    MDOT_2_325_KW = 325e3 / (CP_W * 30.)

    @pytest.mark.parametrize("t_1_in_c", [70.2, 72., 74.9])
    def test_the_outlet_keeps_a_5_k_approach(self, t_1_in_c):
        r = _run_hx(t_1_in_c, mdot_2_kg_per_s=self.MDOT_2_325_KW)
        assert r['t_2_out'] == pytest.approx(t_1_in_c - 5.)
        assert r['t_1_out'] < t_1_in_c - 20., "the primary is cooled, not merely passed through"

    def test_the_primary_flow_is_continuous_around_the_outlet(self):
        flows = [_run_hx(t, mdot_2_kg_per_s=self.MDOT_2_325_KW)['mdot_1'] for t in (69.99, 70.01, 74.99, 75.01)]
        assert flows[1] == pytest.approx(flows[0], rel=1e-2)
        assert flows[3] == pytest.approx(flows[2], rel=1e-2)
        assert max(flows) < 3.5, "about 1.5 x the nominal primary flow of 325 kW over 85/50 degC, no pinch blow-up"

    def test_a_rerun_of_the_same_time_step_records_the_new_demand(self):
        """A second run whose first step has the time stamp of the previous run's last one sizes the starved
        valve on its own demand, not on the demand the exchanger was first asked in the previous run."""
        prosumer = create_empty_prosumer_container()
        idx = create_controlled_heat_exchanger(prosumer, order=0, period=_period(prosumer), **SUBSTATION_HX)
        hx = prosumer.controller.iloc[idx].object
        for mdot_2_kg_per_s in (MDOT_2_KG_PER_S, 2 * MDOT_2_KG_PER_S):
            hx.inputs = np.array([[4.]])
            hx.t_m_to_deliver = lambda x, m=mdot_2_kg_per_s: (70., 40., [m])
            hx.time_step(prosumer, "2020-01-01 00:00:00")
            hx.control_step(prosumer)
            hx.finalize_control(prosumer)
        assert hx.step_results[0][1] == pytest.approx(2 * STARVED_MDOT_1_KG_PER_S, rel=2e-2)
