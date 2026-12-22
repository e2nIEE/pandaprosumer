"""
Minimum running and stop times (min_on_time_s, min_off_time_s) of the gas boiler, electric boiler and heat pump
"""
from typing import Callable, NamedTuple

import numpy as np
import pytest

from pandaprosumer import (create_empty_prosumer_container, create_period, create_controlled_electric_boiler,
                           create_controlled_gas_boiler, create_controlled_heat_pump)


class _Spec(NamedTuple):
    create: Callable
    params: dict  # element parameters, with a minimum power of 20 kW
    min_power: str  # name of the minimum power parameter
    power_col: int  # step-result column of the power held at the minimum power
    t_in_col: int  # step-result columns of the return and feed temperatures
    t_out_col: int
    off_cols: tuple  # step-result columns that are null while the unit is held off
    t_return_c: float  # the demand heats the fluid from t_return_c to 80 °C
    mdot_on_kg_per_s: float
    p_on_kw: float  # power at mdot_on_kg_per_s
    energy_balance: Callable  # step results -> (actual, expected)
    inputs: np.ndarray = None  # controller inputs set at each control step


# Heat for .2 kg/s heated from 20 to 80 °C
Q_ON_KW = .2 * 4.186 * 60

SPECS = {
    "electric_boiler": _Spec(
        create_controlled_electric_boiler, {'max_p_kw': 500, 'min_p_kw': 20, 'overflow_strategy': 'cap'},
        'min_p_kw', 0, 2, 3, (0, 1, 4), 20, .2, Q_ON_KW,
        # The electrical power is the heat (100 % efficiency)
        lambda r: (r[:, 4], r[:, 0])),
    "gas_boiler": _Spec(
        create_controlled_gas_boiler,
        {'max_q_kw': 500, 'min_q_kw': 20, 'heating_value_kj_per_kg': 20e3, 'overflow_strategy': 'cap'},
        'min_q_kw', 0, 2, 3, (0, 1, 4), 20, .2, Q_ON_KW,
        # The fuel mass flow is the heat over the heating value
        lambda r: (r[:, 4] * 20e3, r[:, 0])),
    "heat_pump": _Spec(
        create_controlled_heat_pump,
        {'max_p_comp_kw': 500, 'min_p_comp_kw': 20, 'pinch_c': 0, 'mode': 'carnot', 'overflow_strategy': 'cap'},
        'min_p_comp_kw', 1, 5, 6, (0, 1, 4, 7), 30, .5,
        35.537,  # compressor power for .5 kg/s heated from 30 to 80 °C with air at 20 °C (COP 2.94)
        # q_cond = p_comp + q_evap
        lambda r: (r[:, 0], r[:, 1] + r[:, 2]),
        # Air at 20 °C, no compressor power setpoint
        np.array([[20, np.nan]])),
}
ALL = [pytest.param(spec, id=name) for name, spec in SPECS.items()]
# The on/off state only changes in finalize_step: re-running control_step within a time step (as a reapply does)
# must not count as a switch
ALL_AND_REAPPLY = [pytest.param(spec, 1, id=name) for name, spec in SPECS.items()] + [
    pytest.param(SPECS["heat_pump"], 2, id="heat_pump-reapply")]


def _controller(spec, **params):
    prosumer = create_empty_prosumer_container()
    period = create_period(prosumer, 3600, name="foo", start="2020-01-01 00:00:00", end="2020-01-01 23:59:59",
                           timezone="utc")
    index = spec.create(prosumer, period=period, **{**spec.params, **params})
    return prosumer, prosumer.controller.iloc[index].object


def _run_hourly_steps(spec, prosumer, controller, demand_on, n_control_steps=1):
    """Run hourly time steps, with or without demand, as run_timeseries does; return the step results."""
    results = []
    for i, on in enumerate(demand_on):
        time = f"2020-01-01 {i:02d}:00:00"
        mdot_kg_per_s = spec.mdot_on_kg_per_s if on else 0.
        # A null demand is sent as a heat demand does: no mass flow and no temperature difference
        t_feed_c = 80 if on else spec.t_return_c
        controller.t_m_to_deliver = lambda x, m=mdot_kg_per_s, t=t_feed_c: (t, spec.t_return_c, [m])
        controller.time_step(prosumer, time)
        for _ in range(n_control_steps):
            if spec.inputs is not None:
                controller.inputs = spec.inputs.copy()
            controller.control_step(prosumer)
        controller.finalize_step(prosumer, time)
        results.append(controller.step_results[0].copy())
    return np.array(results)


@pytest.mark.parametrize("spec, n_control_steps", ALL_AND_REAPPLY)
def test_min_on_time(spec, n_control_steps):
    """Once started, the unit is held at its minimum power when the demand stops, until it has run min_on_time_s."""
    prosumer, controller = _controller(spec, min_on_time_s=3 * 3600)
    results = _run_hourly_steps(spec, prosumer, controller, [0, 1, 0, 0, 0, 0], n_control_steps)

    # Started at 01:00: still locked on at 02:00 and 03:00, free to stop at 04:00
    assert results[:, spec.power_col] == pytest.approx([0, spec.p_on_kw, 20, 20, 0, 0], rel=.01)
    held = results[2:4]
    assert np.isfinite(held).all()
    # Without demand, the held unit keeps the temperature difference of the previous time step
    assert held[:, spec.t_out_col] - held[:, spec.t_in_col] == pytest.approx([80 - spec.t_return_c] * 2, rel=1e-3)
    actual, expected = spec.energy_balance(results)
    assert actual == pytest.approx(expected, rel=1e-6, abs=1e-6)


@pytest.mark.parametrize("spec, n_control_steps", ALL_AND_REAPPLY)
def test_min_off_time(spec, n_control_steps):
    """Once stopped, the unit does not restart with the demand until it has been stopped for min_off_time_s."""
    prosumer, controller = _controller(spec, min_off_time_s=3 * 3600)
    results = _run_hourly_steps(spec, prosumer, controller, [1, 0, 1, 1, 1, 1], n_control_steps)

    p_on = spec.p_on_kw
    # Stopped at 01:00: still locked off at 02:00 and 03:00, free to restart at 04:00
    assert results[:, spec.power_col] == pytest.approx([p_on, 0, 0, 0, p_on, p_on], rel=.01)
    # A locked-off unit exchanges no heat, delivers no mass flow and consumes nothing
    locked = results[2:4]
    assert locked[:, list(spec.off_cols)] == pytest.approx(np.zeros((2, len(spec.off_cols))))
    assert locked[:, spec.t_out_col] == pytest.approx(locked[:, spec.t_in_col])


def test_min_times_default():
    """Without min_on_time_s and min_off_time_s, the unit follows the demand immediately."""
    spec = SPECS["electric_boiler"]
    prosumer, controller = _controller(spec)
    results = _run_hourly_steps(spec, prosumer, controller, [1, 0, 1, 0])

    assert results[:, spec.power_col] == pytest.approx([Q_ON_KW, 0, Q_ON_KW, 0], rel=.01)


@pytest.mark.parametrize("demand_on, q_expected_kw", [
    # Off at the first time step: free to start at the next one
    ([0, 1, 0], [0, Q_ON_KW, 20]),
    # On at the first time step: free to stop at the next one
    ([1, 0, 1], [Q_ON_KW, 0, 0]),
])
def test_min_times_first_step(demand_on, q_expected_kw):
    """The state at the first time step is assumed to have lasted long enough: only a switch during the run locks."""
    spec = SPECS["electric_boiler"]
    prosumer, controller = _controller(spec, min_on_time_s=6 * 3600, min_off_time_s=6 * 3600)
    results = _run_hourly_steps(spec, prosumer, controller, demand_on)

    assert results[:, spec.power_col] == pytest.approx(q_expected_kw, rel=.01)


@pytest.mark.parametrize("min_power", [np.nan, 0])
@pytest.mark.parametrize("spec", ALL)
def test_min_on_time_requires_min_power(spec, min_power):
    """min_on_time_s needs a positive minimum power: it is the power that holds the unit on."""
    with pytest.raises(ValueError, match="min_on_time_s"):
        _controller(spec, **{spec.min_power: min_power, 'min_on_time_s': 3600})
