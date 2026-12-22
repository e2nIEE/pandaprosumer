"""Unit tests of the pandapipes connector controller."""
import pytest

from pandaprosumer import create_empty_prosumer_container, create_period
from pandaprosumer.energy_system.control.controller.coupling.pandapipes_connector import (
    PandapipesConnectorController,
)
from pandaprosumer.energy_system.control.controller.data_model.pandapipes_connector import (
    PandapipesConnectorControllerData,
)
from pandaprosumer.library.fluid_mixing import enthalpy_change_j_per_kg
from pandaprosumer.mapping.fluid_mix import FluidMixMapping


@pytest.mark.parametrize("mdot_received_kg_per_s", [3., 10., 100.])
def test_network_books_the_heat_the_responders_take(mdot_received_kg_per_s):
    """Fed more than its responders draw, the connector returns a bypass mix that books the heat they take."""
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
    responders_kw = 2. * enthalpy_change_j_per_kg(prosumer.fluid, 40., 80.) / 1e3
    network_kw = (mdot_received_kg_per_s
                  * enthalpy_change_j_per_kg(prosumer.fluid, t_return_out_c, t_received_in_c) / 1e3)
    assert network_kw == pytest.approx(responders_kw, rel=1e-9)
