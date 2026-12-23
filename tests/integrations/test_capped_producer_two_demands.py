"""A producer at its maximum serving two heat demands: the first is served, the second gets the rest, and the
producer's return is the mix of their returns for the flows it delivers."""
import numpy as np
import pytest

from pandaprosumer.mapping import GenericMapping
from pandaprosumer import (create_empty_prosumer_container,
                           create_controlled_gas_boiler,
                           create_controlled_electric_boiler,
                           create_controlled_heat_pump,
                           create_controlled_heat_exchanger)
from tests.integrations.two_demands import one_step, add_two_demands, run_and_rows, assert_two_demand_interface

T_FEED_C = 80.
T_RETURN_1_C = 40.

# result columns: (thermal power, mass flow, return, feed)
COLUMNS = {
    "gas_boiler": ("q_kw", "mdot_kg_per_s", "t_in_c", "t_out_c"),
    "electric_boiler": ("q_kw", "mdot_kg_per_s", "t_in_c", "t_out_c"),
    "heat_pump": ("q_cond_kw", "mdot_cond_kg_per_s", "t_cond_in_c", "t_cond_out_c"),
    "heat_exchanger": ("q_exchanged_kw", "mdot_2_kg_per_s", "t_2_in_c", "t_2_out_c"),
}
# heat the producer delivers at most with a 40 °C return (the heat pump's depends on its COP)
MAX_Q_KW = {"gas_boiler": 100., "electric_boiler": 100., "heat_pump": 128.4, "heat_exchanger": 100.}


def _build(producer, t_return_2_c, q_1_kw, q_2_kw):
    prosumer = create_empty_prosumer_container()
    period, cp = one_step(prosumer, 3600, q_1_kw=q_1_kw, q_2_kw=q_2_kw,
                          t_source_c=25. if producer == "heat_pump" else 95.)
    if producer == "gas_boiler":
        pr = create_controlled_gas_boiler(prosumer, period=period, level=1, order=0, max_q_kw=100,
                                          efficiency_percent=100, heating_value_kj_per_kg=20e3)
    elif producer == "electric_boiler":
        pr = create_controlled_electric_boiler(prosumer, period=period, level=1, order=0, max_p_kw=100)
    elif producer == "heat_pump":
        pr = create_controlled_heat_pump(prosumer, period=period, level=1, order=0, mode='carnot',
                                         carnot_efficiency=0.5, pinch_c=0, delta_t_evap_c=5, max_p_comp_kw=40)
        GenericMapping(container=prosumer, initiator_id=cp, initiator_column="t_source_c",
                       responder_id=pr, responder_column="t_evap_in_c", order=2)
    else:
        pr = create_controlled_heat_exchanger(prosumer, period=period, level=1, order=0, max_q_kw=100,
                                              t_1_in_nom_c=95, t_1_out_nom_c=45, t_2_in_nom_c=40,
                                              t_2_out_nom_c=80, mdot_2_nom_kg_per_s=0.6)
        GenericMapping(container=prosumer, initiator_id=cp, initiator_column="t_source_c",
                       responder_id=pr, responder_column="t_feed_in_c", order=2)
    add_two_demands(prosumer, period, cp, pr, 1, T_FEED_C, (T_RETURN_1_C, t_return_2_c))
    return run_and_rows(prosumer, period, 3)


@pytest.mark.parametrize("producer", list(COLUMNS))
@pytest.mark.parametrize("t_return_2_c", [72., 75., 78.])
@pytest.mark.parametrize("share_1", [.95, .99])
def test_capped_producer_serves_two_demands(producer, t_return_2_c, share_1):
    q_col, mdot_col, t_in_col, t_out_col = COLUMNS[producer]
    q_1_kw = share_1 * MAX_Q_KW[producer]
    q_2_kw = .2 * MAX_Q_KW[producer]
    pr, hd_1, hd_2 = _build(producer, t_return_2_c, q_1_kw, q_2_kw)

    # the producer falls short: the first demand is served, the second gets the rest
    assert hd_1.q_uncovered_kw == pytest.approx(0., abs=.05)
    assert hd_2.q_uncovered_kw > 1.
    assert hd_2.mdot_kg_per_s > 0.

    assert_two_demand_interface(hd_1, hd_2, pr[mdot_col], pr[t_in_col], pr[q_col], 2e-3, t_feed_c=pr[t_out_col])
    if producer != "heat_pump":
        assert pr[q_col] == pytest.approx(MAX_Q_KW[producer], rel=1e-6)
    assert np.isfinite(pr.values.astype(float)).all()
