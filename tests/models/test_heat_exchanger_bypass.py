"""
The heat exchanger fed more primary flow than it draws: the surplus bypasses the exchanger at the primary inlet
temperature and mixes with the drawn flow at the primary outlet.

The mix was a mass-weighted temperature average, and ``q_exchanged_kw`` was then booked from the mixed outlet with
the heat capacity at the mean of the inlet and the mixed outlet, while the drawn flow had been sized with the heat
capacity at the mean of the inlet and the exchanger outlet. For a small drawn flow leaving close to the secondary
inlet, the two heat capacities differ by 0.23 %: an exchanger capped at 500 kW booked 501.16 kW on its primary while
its secondary received 500 kW. The mix is now an enthalpy balance, so the primary books the heat the secondary
receives whatever the bypass.
"""
import numpy as np
import pytest

from pandaprosumer import create_empty_prosumer_container, create_period, create_controlled_heat_exchanger
from pandaprosumer.constants import CELSIUS_TO_K
from pandaprosumer.mapping.fluid_mix import FluidMixMapping


def _run_exchanger(mdot_1_provided_kg_per_s, **hx_params):
    prosumer = create_empty_prosumer_container()
    period = create_period(prosumer, 1, name="foo", start="2020-01-01 00:00:00", end="2020-01-01 11:59:59",
                           timezone="utc")
    idx = create_controlled_heat_exchanger(prosumer, order=0, period=period, **hx_params)
    hx = prosumer.controller.iloc[idx].object
    hx.inputs = np.array([[]])
    hx.input_mass_flow_with_temp[FluidMixMapping.TEMPERATURE_KEY] = 76.85
    hx.input_mass_flow_with_temp[FluidMixMapping.MASS_FLOW_KEY] = mdot_1_provided_kg_per_s
    hx.t_m_to_deliver = lambda x: (45., 39., [30.])
    hx.time_step(prosumer, "2020-01-01 00:00:00")
    hx.control_step(prosumer)
    return hx


def _secondary_heat_kw(hx):
    """The heat the secondary receives, with the heat capacity at its mean temperature."""
    _, _, _, _, mdot_2_kg_per_s, t_2_in_c, t_2_out_c = hx.step_results[0]
    cp_2_kj_per_kgk = hx.secondary_fluid.get_heat_capacity(CELSIUS_TO_K + (t_2_in_c + t_2_out_c) / 2) / 1000
    return mdot_2_kg_per_s * cp_2_kj_per_kgk * (t_2_out_c - t_2_in_c)


# capped at 500 kW: the drawn primary leaves close to the secondary inlet, far from the bypassed inlet
HX_PARAMS = {"t_1_in_nom_c": 80., "t_1_out_nom_c": 45., "t_2_in_nom_c": 39., "t_2_out_nom_c": 45.,
             "mdot_2_nom_kg_per_s": 30., "max_q_kw": 500.}


@pytest.mark.parametrize("mdot_1_provided_kg_per_s", [10., 50., 500.])
def test_primary_books_the_heat_the_secondary_receives_with_a_bypass(mdot_1_provided_kg_per_s):
    hx = _run_exchanger(mdot_1_provided_kg_per_s, **HX_PARAMS)
    q_exchanged_kw, mdot_1_kg_per_s, t_1_in_c, t_1_out_c = hx.step_results[0][:4]
    assert mdot_1_kg_per_s == mdot_1_provided_kg_per_s  # the bypass is part of the primary flow
    assert t_1_out_c < t_1_in_c
    assert _secondary_heat_kw(hx) == pytest.approx(500., rel=1e-9)
    assert q_exchanged_kw == pytest.approx(500., rel=1e-9)


def test_bypass_does_not_change_the_heat_exchanged():
    """The same exchange with no primary flow imposed (the exchanger draws what it needs), then fed far more than
    that: the bypass only mixes, the heat booked does not move."""
    unconstrained = _run_exchanger(np.nan, **HX_PARAMS)
    bypassed = _run_exchanger(1e3, **HX_PARAMS)
    assert bypassed.step_results[0][1] > 10 * unconstrained.step_results[0][1]
    assert bypassed.step_results[0][0] == pytest.approx(unconstrained.step_results[0][0], rel=1e-9)
