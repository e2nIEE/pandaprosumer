"""A heat exchanger short of primary flow keeps the secondary outlet asked and serves its two heat demands in
merit order with the secondary flow that primary can heat; boiler, exchanger and demands stay consistent."""
import numpy as np
import pytest

from pandaprosumer.mapping import FluidMixMapping
from pandaprosumer import (create_empty_prosumer_container, create_controlled_gas_boiler,
                           create_controlled_heat_exchanger)
from tests.integrations.two_demands import one_step, add_two_demands, run_and_rows, assert_two_demand_interface

T_FEED_C = 80.
T_RETURN_1_C = 40.
T_RETURN_2_C = 60.


def _build(max_q_kw, q_1_kw, q_2_kw):
    prosumer = create_empty_prosumer_container()
    period, cp = one_step(prosumer, 3600, q_1_kw=q_1_kw, q_2_kw=q_2_kw)
    gb = create_controlled_gas_boiler(prosumer, period=period, level=1, order=0, max_q_kw=max_q_kw,
                                      efficiency_percent=100, heating_value_kj_per_kg=20e3)
    hx = create_controlled_heat_exchanger(prosumer, period=period, level=1, order=1, max_q_kw=1000,
                                          t_1_in_nom_c=95, t_1_out_nom_c=45, t_2_in_nom_c=40, t_2_out_nom_c=80,
                                          mdot_2_nom_kg_per_s=0.6)
    FluidMixMapping(container=prosumer, initiator_id=gb, responder_id=hx, order=0)
    add_two_demands(prosumer, period, cp, hx, 2, T_FEED_C, (T_RETURN_1_C, T_RETURN_2_C))
    return run_and_rows(prosumer, period, 4)


def _assert_consistent_along_the_chain(gb, hx, hd_1, hd_2):
    """Both FluidMix interfaces: feed, mass flow, return mix and heat agree."""
    assert_two_demand_interface(hd_1, hd_2, hx.mdot_2_kg_per_s, hx.t_2_in_c, hx.q_exchanged_kw, 1e-3,
                                t_feed_c=hx.t_2_out_c)
    assert gb.mdot_kg_per_s == pytest.approx(hx.mdot_1_kg_per_s, rel=1e-6)
    assert gb.t_in_c == pytest.approx(hx.t_1_out_c, abs=.01)
    assert gb.q_kw == pytest.approx(hx.q_exchanged_kw, rel=1e-3)
    assert np.isfinite(hx.values.astype(float)).all()


def test_exchanger_barely_short_of_primary_is_barely_short_of_secondary():
    """A boiler barely short of the primary flow: the second demand is barely uncovered, continuous with a
    boiler large enough."""
    gb, hx, hd_1, hd_2 = _build(80., 40., 40.)
    gb_large, hx_large, hd_1_large, hd_2_large = _build(200., 40., 40.)
    assert gb.q_kw == pytest.approx(80., rel=1e-6)
    assert hx.t_2_out_c == pytest.approx(T_FEED_C, abs=1e-6)
    assert hx.mdot_2_kg_per_s < hx_large.mdot_2_kg_per_s
    assert hx.mdot_2_kg_per_s == pytest.approx(hx_large.mdot_2_kg_per_s, rel=1e-3)
    assert hx.t_1_out_c == pytest.approx(hx_large.t_1_out_c, abs=.01)
    assert hd_1.q_uncovered_kw == pytest.approx(0., abs=1e-6)
    assert 0. < hd_2.q_uncovered_kw < .05
    _assert_consistent_along_the_chain(gb, hx, hd_1, hd_2)
    _assert_consistent_along_the_chain(gb_large, hx_large, hd_1_large, hd_2_large)


@pytest.mark.parametrize("q_1_kw, q_2_kw", [(40., 40.), (20., 60.)])
def test_exchanger_far_short_of_primary_books_the_mixed_return(q_1_kw, q_2_kw):
    """A 50 kW boiler for 80 kW of demand: the first demand is served and boiler, exchanger and demands agree
    on flows, returns and heat."""
    gb, hx, hd_1, hd_2 = _build(50., q_1_kw, q_2_kw)
    assert gb.q_kw == pytest.approx(50., rel=1e-6)
    assert hx.t_2_out_c == pytest.approx(T_FEED_C, abs=1e-6)
    assert hd_1.q_uncovered_kw == pytest.approx(0., abs=1e-6)
    assert hd_2.q_uncovered_kw > 10.
    _assert_consistent_along_the_chain(gb, hx, hd_1, hd_2)
