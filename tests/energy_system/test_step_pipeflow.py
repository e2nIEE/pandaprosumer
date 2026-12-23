"""
`StepPipeflow`: every solve of a time step restarts from the end of the previous step, and a solve whose inputs
did not change is skipped.
"""
import importlib.util
import sys
import types
from functools import partial

import pandapipes
import pandas as pd
import pytest

import pandaprosumer.energy_system.timeseries.step_pipeflow as step_pipeflow_module

from pandaprosumer import create_period
from pandaprosumer.energy_system import create_empty_energy_system, add_net_to_energy_system
from pandaprosumer.energy_system.timeseries import run_time_series_energy_system as run_module
from pandaprosumer.energy_system.timeseries.step_pipeflow import (
    HEAT_BALANCE_TABLE, HEAT_LOSS_COLUMN, StepPipeflow, _input_fingerprint, create_heat_balance_table,
    pipe_heat_loss_w)
from tests.energy_system.pipe_nets import line_net

_pipe_net = partial(line_net, length_km=2, transient=True)


def _solve(run, net, step):
    run(net, transient=True, dt=3600, simulation_time_step=step)


def test_every_solve_of_a_step_starts_from_the_end_of_the_previous_step():
    once, twice = _pipe_net(), _pipe_net()
    run_once, run_twice = StepPipeflow(), StepPipeflow()
    for net, run in ((once, run_once), (twice, run_twice)):
        _solve(run, net, 0)
        _solve(run, net, 1)
    # step 2: one net is solved with a provisional supply temperature first, then with the final one
    twice.circ_pump_pressure.t_flow_k = 340.0
    _solve(run_twice, twice, 2)
    twice.circ_pump_pressure.t_flow_k = 350.0
    _solve(run_twice, twice, 2)
    once.circ_pump_pressure.t_flow_k = 350.0
    _solve(run_once, once, 2)
    # the provisional solve left no trace: the step was integrated once, from the end of step 1
    for table in ("res_junction", "res_pipe", "res_circ_pump_pressure"):
        pd.testing.assert_frame_equal(once[table], twice[table], rtol=1e-9, atol=1e-9)


def test_a_solve_with_unchanged_inputs_is_skipped_within_a_step_only():
    net, run = _pipe_net(), StepPipeflow()
    _solve(run, net, 0)
    _solve(run, net, 1)
    solved = run.solves
    _solve(run, net, 1)  # nothing changed: the results are already there
    assert run.solves == solved
    net.circ_pump_pressure.t_flow_k = 358.15 - 1e-9  # float noise is not a change
    _solve(run, net, 1)
    assert run.solves == solved
    _solve(run, net, 2)  # same inputs, but time moved on
    assert run.solves == solved + 1


def test_the_heat_balance_table_reports_the_pipe_losses_of_the_latest_solve():
    net, run = _pipe_net(), StepPipeflow()
    create_heat_balance_table(net)
    _solve(run, net, 0)
    loss_w = net[HEAT_BALANCE_TABLE].at[0, HEAT_LOSS_COLUMN]
    assert loss_w == pipe_heat_loss_w(net)
    # 4 km of DN200 at 0.4 W/m2K, ~75 K above the ground: about 75 kW
    assert 50e3 < loss_w < 100e3


def _energy_system(net):
    energy_system = create_empty_energy_system(name="test_energy_system")
    create_period(energy_system, 3600, "2020-01-01 00:00:00", "2020-01-01 02:00:00", timezone="utc", name="period")
    add_net_to_energy_system(energy_system, net, net_name=net.name)
    return energy_system


def _captured_net_settings(monkeypatch, net, **kwargs):
    captured = {}
    monkeypatch.setattr(run_module, "run_loop", lambda energy_system, ts_variables, **_:
                        captured.update(ts_variables["nets"]))
    run_module.run_timeseries(_energy_system(net), 0, verbose=False, **kwargs)
    return captured[net.name]


@pytest.mark.parametrize("pre_solved, kwargs, step_run, initial_run", [
    (True, dict(transient=True, dt=3600), True, False),
    (False, {}, True, True),
    (True, dict(step_pipeflow=False), False, True),
], ids=["pre-solved-net", "never-solved-net", "plain-pipeflow-on-request"])
def test_run_timeseries_run_function_and_initial_run(monkeypatch, pre_solved, kwargs, step_run, initial_run):
    """A pandapipes net is solved by a StepPipeflow unless asked otherwise; a pre-solved net skips the initial run."""
    net = _pipe_net()
    if not pre_solved:
        net.pop("_pit")
        net.converged = False
    settings = _captured_net_settings(monkeypatch, net, **kwargs)
    run = settings["run"]
    assert isinstance(run, StepPipeflow) if step_run else run is pandapipes.pipeflow
    assert settings["initial_run"] is initial_run


def test_the_input_fingerprint_sees_a_real_change_and_ignores_float_noise():
    net = _pipe_net()
    before = _input_fingerprint(net)
    assert before is not None
    net.heat_consumer.qext_w = 300e3 + 1e-9
    assert _input_fingerprint(net) == before
    net.heat_consumer.qext_w = 301e3
    assert _input_fingerprint(net) != before
    net.heat_consumer.qext_w = 300e3
    net.heat_consumer.in_service = False  # booleans count too
    assert _input_fingerprint(net) != before


def test_an_unhashable_input_never_skips_a_solve():
    net = _pipe_net()
    net.junction["name"] = [[0]] * len(net.junction)
    assert _input_fingerprint(net) is None


def _fine_net(dt_s):
    net = _pipe_net()
    pandapipes.set_user_pf_options(net, dt=dt_s)
    return net


def test_a_net_with_a_shorter_dt_is_solved_in_sub_steps():
    """dt = 900 s in hourly steps: one step is four 900 s solves, the same as solving them one by one."""
    stepped, manual = _fine_net(900), _fine_net(900)
    run = StepPipeflow(step_s=3600)
    run(stepped, transient=True, dt=3600, simulation_time_step=0)
    run(stepped, transient=True, dt=3600, simulation_time_step=1)
    for k in range(8):
        pandapipes.pipeflow(manual, transient=True, dt=900, simulation_time_step=k + 1)
    for table in ("res_junction", "res_pipe"):
        pd.testing.assert_frame_equal(stepped[table], manual[table], rtol=1e-9, atol=1e-9)


def test_repeated_solves_of_a_sub_stepped_step_do_not_drift():
    once, twice = _fine_net(900), _fine_net(900)
    run_once, run_twice = StepPipeflow(step_s=3600), StepPipeflow(step_s=3600)
    for net, run in ((once, run_once), (twice, run_twice)):
        run(net, transient=True, dt=3600, simulation_time_step=0)
    twice.circ_pump_pressure.t_flow_k = 340.0
    run_twice(twice, transient=True, dt=3600, simulation_time_step=1)
    twice.circ_pump_pressure.t_flow_k = 350.0
    run_twice(twice, transient=True, dt=3600, simulation_time_step=1)
    once.circ_pump_pressure.t_flow_k = 350.0
    run_once(once, transient=True, dt=3600, simulation_time_step=1)
    pd.testing.assert_frame_equal(once.res_junction, twice.res_junction, rtol=1e-9, atol=1e-9)


def test_sub_steps_split_the_step_evenly_and_average_the_losses():
    run = StepPipeflow(step_s=3600)
    assert run._substeps(_fine_net(900), {}) == (4, 900.0)
    assert run._substeps(_fine_net(1000), {}) == (4, 900.0)  # never longer than the net's dt
    assert run._substeps(_fine_net(3600), {}) == (1, 3600.0)
    assert run._substeps(_fine_net(7200), {}) == (1, 3600.0)  # a longer dt still advances one step
    assert StepPipeflow()._substeps(_fine_net(900), {}) == (1, None)
    net = _fine_net(900)
    create_heat_balance_table(net)
    run(net, transient=True, dt=3600, simulation_time_step=0)
    assert 50e3 < net[HEAT_BALANCE_TABLE].at[0, HEAT_LOSS_COLUMN] < 100e3


_BRANCH_COLUMNS = {"LENGTH": 1, "TEXT": 2, "TOUTINIT": 3, "D": 4}


def _idx_branch_module(layout):
    """A stand-in for `pandapipes.idx_branch` with the column layout of one pandapipes release range."""
    module = types.ModuleType("pandapipes.idx_branch")
    if layout == "module constants":  # pandapipes 0.14, 0.15
        vars(module).update(_BRANCH_COLUMNS, ALPHA=5)
    else:  # pandapipes 0.16 - 0.18 still call the coefficient ALPHA, 0.19 renamed it U
        coefficient = {"IdxBranch with ALPHA": {"ALPHA": 5}, "IdxBranch with U": {"U": 6}}[layout]
        module.IdxBranch = type("IdxBranch", (), {**_BRANCH_COLUMNS, **coefficient})
    return module


@pytest.mark.parametrize("layout, heat_transfer_column", [
    ("module constants", 5), ("IdxBranch with ALPHA", 5), ("IdxBranch with U", 6)])
def test_the_module_reads_the_pipe_columns_of_every_supported_pandapipes(monkeypatch, layout, heat_transfer_column):
    fake = _idx_branch_module(layout)
    monkeypatch.setitem(sys.modules, "pandapipes.idx_branch", fake)
    monkeypatch.setattr(pandapipes, "idx_branch", fake)
    spec = importlib.util.spec_from_file_location("step_pipeflow_probe", step_pipeflow_module.__file__)
    probe = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(probe)  # a separate module object: the imported StepPipeflow stays untouched
    assert probe.U == heat_transfer_column
    assert (probe.LENGTH, probe.TEXT, probe.TOUTINIT, probe.D) == (1, 2, 3, 4)
