"""
A stratified heat storage whose downstream reports a return below the freezing point (an unsettled network solve)
takes it at the freezing point and goes on.
"""
import numpy as np
import pytest

from pandaprosumer.constants import WATER_FREEZING_POINT_C
from pandaprosumer.mapping.fluid_mix import FluidMixMapping
from tests.models._shs_helpers import stub_tank

T_FEED_C = 85.0
T_RETURN_SUBZERO_C = -7.324020929836819
MDOT_DEMAND_KG_PER_S = 5.92


def _tank(t_return_c):
    """A 2 000 kWh tank full of 85 degC water."""
    return stub_tank((T_FEED_C, t_return_c, [MDOT_DEMAND_KG_PER_S]), 85., tank_height_m=6.302,
                     tank_internal_radius_m=1.576, time="2020-01-01 06:00:00")


def test_a_subzero_return_does_not_stop_the_step():
    prosumer, shs = _tank(T_RETURN_SUBZERO_C)
    shs.input_mass_flow_with_temp[FluidMixMapping.TEMPERATURE_KEY] = np.nan
    shs.input_mass_flow_with_temp[FluidMixMapping.MASS_FLOW_KEY] = np.nan

    shs.control_step(prosumer)

    results = dict(zip(shs.result_columns, shs.step_results[0]))
    assert results["t_delivered_in_c"] == pytest.approx(WATER_FREEZING_POINT_C), "the return is taken at 0 degC"
    assert results["q_delivered_kw"] > 0, "a full tank still discharges into the cooled network"
    assert all(np.isfinite(value) for value in results.values())
    assert min(shs._layer_temps_c) >= WATER_FREEZING_POINT_C, "no layer is filled with sub-zero water"


def test_the_request_upstream_bounds_the_return_too():
    prosumer, shs = _tank(T_RETURN_SUBZERO_C)
    _, t_return_c, _ = shs.t_m_to_receive(prosumer)
    assert t_return_c >= WATER_FREEZING_POINT_C


def test_a_return_above_freezing_is_untouched():
    prosumer, shs = _tank(40.0)
    shs.control_step(prosumer)
    results = dict(zip(shs.result_columns, shs.step_results[0]))
    assert results["t_delivered_in_c"] == pytest.approx(40.0)
    assert shs.t_m_to_receive(prosumer)[1] >= 40.0 - 1e-9
