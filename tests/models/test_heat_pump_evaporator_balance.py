"""
The heat the heat pump books on its evaporator is the heat its source gives up.

- Fed more flow than it draws, the evaporator bypasses the surplus at the source temperature. The mix was a
  mass-weighted temperature average: the source, booking its flow from its temperature down to that mix with the
  heat capacity at their mean, did not book the heat the evaporator took. The mix is now an enthalpy balance.
- Fed less flow than it needs, the evaporator heat was computed with the heat capacity of the condenser fluid:
  four times too much heat taken from an air source.
"""
import numpy as np
import pytest

from pandaprosumer import create_empty_prosumer_container, create_period, create_controlled_heat_pump
from pandaprosumer.constants import CELSIUS_TO_K
from pandaprosumer.mapping.fluid_mix import FluidMixMapping

COLUMNS = ["q_cond_kw", "p_comp_kw", "q_evap_kw", "cop", "mdot_cond_kg_per_s", "t_cond_in_c", "t_cond_out_c",
           "mdot_evap_kg_per_s", "t_evap_in_c", "t_evap_out_c"]


def _run_heat_pump(mdot_evap_provided_kg_per_s, t_evap_in_c, **params):
    prosumer = create_empty_prosumer_container()
    period = create_period(prosumer, 1, name="foo", start="2020-01-01 00:00:00", end="2020-01-01 11:59:59",
                           timezone="utc")
    idx = create_controlled_heat_pump(prosumer, order=0, period=period, mode="carnot", max_p_comp_kw=500,
                                      min_p_comp_kw=.01, max_t_cond_out_c=100, max_cop=10, pinch_c=0, **params)
    hp = prosumer.controller.iloc[idx].object
    hp.inputs = np.array([[np.nan]])  # the source temperature comes with its fluid only
    hp.input_mass_flow_with_temp[FluidMixMapping.TEMPERATURE_KEY] = t_evap_in_c
    hp.input_mass_flow_with_temp[FluidMixMapping.MASS_FLOW_KEY] = mdot_evap_provided_kg_per_s
    hp.t_m_to_deliver = lambda x: (80, 30, [2])
    hp.time_step(prosumer, "2020-01-01 00:00:00")
    hp.control_step(prosumer)
    return hp, dict(zip(COLUMNS, hp.step_results[0]))


def _source_heat_kw(fluid, res):
    """The heat the source gives up: its whole flow from its temperature to the evaporator outlet."""
    cp_kj_per_kgk = fluid.get_heat_capacity(CELSIUS_TO_K + (res["t_evap_in_c"] + res["t_evap_out_c"]) / 2) / 1000
    return res["mdot_evap_kg_per_s"] * cp_kj_per_kgk * (res["t_evap_in_c"] - res["t_evap_out_c"])


@pytest.mark.parametrize("surplus", [.5, 5., 50.])
def test_evaporator_bypass_books_the_heat_the_source_gives_up(surplus):
    # 4.39 kg/s is what the evaporator draws for this demand, from a 20 degC source down to 5 degC
    hp, res = _run_heat_pump(4.39167745 + surplus, 20.)
    assert res["mdot_evap_kg_per_s"] == pytest.approx(4.39167745 + surplus)
    assert res["t_evap_out_c"] < res["t_evap_in_c"]
    assert res["q_evap_kw"] == pytest.approx(_source_heat_kw(hp.evap_fluid, res), rel=1e-9)


def test_short_air_evaporator_books_heat_with_the_air_heat_capacity():
    """An air source fed half the flow the heat pump needs: the evaporator heat is the air's."""
    full, full_res = _run_heat_pump(np.nan, 20., evap_fluid="air")
    hp, res = _run_heat_pump(full_res["mdot_evap_kg_per_s"] / 2, 20., evap_fluid="air")
    assert hp.evap_fluid.name == "air"
    assert res["mdot_evap_kg_per_s"] == pytest.approx(full_res["mdot_evap_kg_per_s"] / 2)
    assert res["q_evap_kw"] == pytest.approx(_source_heat_kw(hp.evap_fluid, res), rel=1e-9)
    assert res["q_evap_kw"] == pytest.approx(full_res["q_evap_kw"] / 2, rel=1e-2)
