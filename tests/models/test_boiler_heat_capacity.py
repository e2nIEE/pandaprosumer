"""
The heat a boiler books is the heat its flow carries: ``q_kw = mdot * cp * (t_out - t_in)`` with the heat capacity
at the mean of the temperatures it delivers between.

The boilers took the heat capacity once, at the mean of the temperatures asked, and kept it after capping the outlet
at ``max_t_out_c``: the flow was sized, and the heat booked, with the heat capacity of a hotter water than the one
delivered, while the responders book that flow with the heat capacity of the water they get.
"""
import pytest

from pandaprosumer import create_empty_prosumer_container, create_period
from pandaprosumer import create_controlled_electric_boiler, create_controlled_gas_boiler
from pandaprosumer.constants import CELSIUS_TO_K


def _run(create, params, t_out_asked_c, t_in_c, mdot_asked_kg_per_s):
    prosumer = create_empty_prosumer_container()
    period = create_period(prosumer, 1, name="foo", start="2020-01-01 00:00:00", end="2020-01-01 11:59:59",
                           timezone="utc")
    idx = create(prosumer, period=period, **params)
    boiler = prosumer.controller.iloc[idx].object
    boiler.t_m_to_deliver = lambda x: (t_out_asked_c, t_in_c, [mdot_asked_kg_per_s])
    boiler.time_step(prosumer, "2020-01-01 00:00:00")
    boiler.control_step(prosumer)
    q_kw, mdot_kg_per_s, t_in_c, t_out_c = boiler.step_results[0][:4]
    return prosumer.fluid, q_kw, mdot_kg_per_s, t_in_c, t_out_c


def _carried_kw(fluid, mdot_kg_per_s, t_in_c, t_out_c):
    return mdot_kg_per_s * fluid.get_heat_capacity(CELSIUS_TO_K + (t_in_c + t_out_c) / 2) / 1000 * (t_out_c - t_in_c)


GAS = (create_controlled_gas_boiler, {"max_q_kw": 500, "efficiency_percent": 100, "heating_value_kj_per_kg": 20e3,
                                      "max_t_out_c": 60, "overflow_strategy": "cap"})
GAS_MIN = (create_controlled_gas_boiler, {**GAS[1], "min_q_kw": 400, "allow_stop": False})
ELECTRIC = (create_controlled_electric_boiler, {"max_p_kw": 500, "max_t_out_c": 60, "overflow_strategy": "cap"})
ELECTRIC_MIN = (create_controlled_electric_boiler, {**ELECTRIC[1], "min_p_kw": 400, "allow_stop": False})


@pytest.mark.parametrize("boiler", [GAS, GAS_MIN, ELECTRIC, ELECTRIC_MIN], ids=["gas", "gas_min", "el", "el_min"])
def test_boiler_capped_outlet_books_the_heat_its_flow_carries(boiler):
    # 95 degC asked from a 20 degC return, capped at 60 degC
    fluid, q_kw, mdot_kg_per_s, t_in_c, t_out_c = _run(*boiler, 95., 20., 1.5)
    assert t_out_c == pytest.approx(60.)
    assert q_kw > 0
    assert q_kw == pytest.approx(_carried_kw(fluid, mdot_kg_per_s, t_in_c, t_out_c), rel=1e-9)


@pytest.mark.parametrize("boiler", [GAS_MIN, ELECTRIC_MIN], ids=["gas_min", "el_min"])
def test_boiler_held_at_its_minimum_keeps_it_when_its_outlet_is_capped(boiler):
    """A boiler that may not stop delivers its minimum power even when the responders ask less than it carries
    at the capped outlet: it raises its flow (the gas boiler did; the electric one fell to 251 kW of 400)."""
    fluid, q_kw, mdot_kg_per_s, t_in_c, t_out_c = _run(*boiler, 95., 20., 1.5)
    assert t_out_c == pytest.approx(60.)
    assert q_kw == pytest.approx(400.)
    assert mdot_kg_per_s > 1.5
