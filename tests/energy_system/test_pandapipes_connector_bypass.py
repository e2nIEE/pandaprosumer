"""
The pandapipes connector fed more flow than its responders draw bypasses the surplus at the feed temperature and
returns the mix to the network. That mix was a mass-weighted temperature average: the network, booking its whole flow
from the feed down to the mixed return with the heat capacity at their mean, did not book the heat the responders
took. The mix is now an enthalpy balance from the feed.
"""
import numpy as np
import pytest

from pandaprosumer import create_empty_prosumer_container, create_period
from pandaprosumer.constants import CELSIUS_TO_K
from pandaprosumer.energy_system.control.controller.coupling.pandapipes_connector import (
    PandapipesConnectorController,
)
from pandaprosumer.energy_system.control.controller.data_model.pandapipes_connector import (
    PandapipesConnectorControllerData,
)
from pandaprosumer.mapping.fluid_mix import FluidMixMapping


def _heat_kw(fluid, mdot_kg_per_s, t_hot_c, t_cold_c):
    cp_kj_per_kgk = fluid.get_heat_capacity(CELSIUS_TO_K + (t_hot_c + t_cold_c) / 2) / 1000
    return mdot_kg_per_s * cp_kj_per_kgk * (t_hot_c - t_cold_c)


@pytest.mark.parametrize("mdot_received_kg_per_s", [3., 10., 100.])
def test_network_books_the_heat_the_responders_take(mdot_received_kg_per_s):
    prosumer = create_empty_prosumer_container()
    create_period(prosumer, 1, name="foo", start="2020-01-01 00:00:00", end="2020-01-01 11:59:59", timezone="utc")
    connector = PandapipesConnectorController(prosumer, PandapipesConnectorControllerData(period_index=0), order=0,
                                              level=0)
    connector.input_mass_flow_with_temp = {FluidMixMapping.TEMPERATURE_KEY: 80.,
                                           FluidMixMapping.MASS_FLOW_KEY: mdot_received_kg_per_s}
    connector.t_m_to_deliver = lambda x: (80., 40., [2.])  # the responders return at 40 degC
    connector.time_step(prosumer, "2020-01-01 00:00:00")
    connector.control_step(prosumer)

    mdot_delivered_kg_per_s, mdot_bypass_kg_per_s, t_received_in_c, t_return_out_c, _ = connector.step_results[0]
    assert mdot_delivered_kg_per_s == 2.
    assert mdot_bypass_kg_per_s == pytest.approx(mdot_received_kg_per_s - 2.)
    responders_kw = _heat_kw(prosumer.fluid, 2., 80., 40.)
    network_kw = _heat_kw(prosumer.fluid, mdot_received_kg_per_s, t_received_in_c, t_return_out_c)
    assert network_kw == pytest.approx(responders_kw, rel=1e-9)
