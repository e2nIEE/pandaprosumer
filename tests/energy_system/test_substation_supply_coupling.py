"""
The substation reads the network's supply temperature and nothing else: its mass flow comes from its own
demand chain (pandaprosumer.energy_system.control.controller.coupling.substation_supply_coupling).
"""
import numpy as np
import pytest
from pandapower.control import control_diagnostic
from pandapower.control.util.auxiliary import get_controller_index

from pandaprosumer.create_controlled import (create_controlled_network_coupling,
                                             create_controlled_plant_pump_coupling,
                                             create_controlled_substation_supply_coupling)
from pandaprosumer.energy_system.control.controller.coupling.substation_supply_coupling import (
    SubstationSupplyCouplingControl)
from pandaprosumer.mapping import FluidMixMapping
from tests.energy_system.pipe_nets import line_net


def test_the_coupling_hands_over_the_supply_temperature_without_a_mass_flow():
    net = line_net()
    index = create_controlled_substation_supply_coupling(net, 0, level=1, order=-1, name="supply_read")
    controller = net.controller.at[index, "object"]
    assert isinstance(controller, SubstationSupplyCouplingControl)
    assert (net.controller.at[index, "level"], net.controller.at[index, "order"]) == (1, -1)

    controller.control_step(net)

    [output] = controller.result_mass_flow_with_temp
    assert output[FluidMixMapping.TEMPERATURE_KEY] == pytest.approx(net.res_heat_consumer.t_from_k.iat[0] - 273.15)
    assert np.isnan(output[FluidMixMapping.MASS_FLOW_KEY])
    assert controller.applied


def test_one_output_per_fed_element_all_without_a_mass_flow():
    net = line_net()
    index = create_controlled_substation_supply_coupling(net, 0, n_outputs=2, level=1, order=-1)
    controller = net.controller.at[index, "object"]
    controller.control_step(net)
    outputs = controller.result_mass_flow_with_temp
    assert len(outputs) == 2
    assert outputs[0][FluidMixMapping.TEMPERATURE_KEY] == outputs[1][FluidMixMapping.TEMPERATURE_KEY]
    assert all(np.isnan(o[FluidMixMapping.MASS_FLOW_KEY]) for o in outputs)


def test_the_plain_coupling_still_hands_over_the_flow():
    """The plain network coupling still hands over the temperature and the solved mass flow."""
    net = line_net()
    index = create_controlled_network_coupling(net, 0, element_name="heat_consumer",
                                               result_columns=["t_from_k", "t_to_k", "mdot_from_kg_per_s"],
                                               temp_fluid_map_output_idx=0, mdot_fluid_map_output_idx=2)
    controller = net.controller.at[index, "object"]
    controller.control_step(net)
    [output] = controller.result_mass_flow_with_temp
    assert output[FluidMixMapping.MASS_FLOW_KEY] == pytest.approx(10.0)


def test_the_controller_diagnostic_tells_the_coupling_kinds_apart():
    """
    pandapower's diagnostic groups controllers by isinstance and matching parameters: every coupling must be
    alone in its group, else the diagnostic raises.
    """
    net = line_net(n_consumers=3)
    for consumer in net.heat_consumer.index:
        create_controlled_substation_supply_coupling(net, consumer)
        create_controlled_network_coupling(net, consumer, element_name="heat_consumer",
                                           input_columns=["qext_w", "controlled_mdot_kg_per_s"])
    create_controlled_plant_pump_coupling(net, 0)

    for index, controller in net.controller.object.items():
        group = get_controller_index(net, ctrl_type=type(controller),
                                     parameters={**controller.matching_params, "in_service": True})
        assert list(group) == [index]
    control_diagnostic(net)
