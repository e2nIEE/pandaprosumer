"""Saving an energy system or a prosumer with `to_json` and loading it back with `from_json`."""

import numpy as np
import pandapipes
import pandas as pd
import pytest

import pandaprosumer
from pandaprosumer.create import create_period
from pandaprosumer.energy_system import add_net_to_energy_system, add_pandaprosumer_to_energy_system
from pandaprosumer.energy_system.timeseries.run_time_series_energy_system import run_timeseries
from pandaprosumer.io import from_json, from_json_string, to_json
from pandaprosumer.mapping import GenericMapping, ScaleConversion
from pandaprosumer.run_time_series import run_timeseries as run_prosumer_timeseries

from .test_partial_energy_system import (
    RESOL_S,
    START,
    _energy_system_with_period,
    _period_end,
    _self_contained_prosumer,
)
from .test_network_coupling import _create_pipes_network as _pipes_network


def _energy_system():
    """A prosumer and a district heating net (not coupled), the net set up for a transient run."""
    prosumer = _self_contained_prosumer()
    net = _pipes_network()
    pandapipes.set_user_pf_options(net, transient=True, dt=RESOL_S)
    energy_system = _energy_system_with_period("saved")
    add_pandaprosumer_to_energy_system(energy_system, prosumer, pandaprosumer_name=prosumer.name)
    add_net_to_energy_system(energy_system, net, net_name=net.name)
    return energy_system


def _results(prosumer):
    return [source.df for source in prosumer.time_series.data_source]


def test_a_loaded_energy_system_gives_the_results_of_the_saved_one(tmp_path):
    energy_system = _energy_system()
    path = tmp_path / "energy_system.json"
    to_json(energy_system, str(path))
    loaded = from_json(str(path))

    run_timeseries(energy_system, verbose=False)
    run_timeseries(loaded, verbose=False)

    assert list(loaded.prosumer) == list(energy_system.prosumer)
    assert list(loaded.nets) == list(energy_system.nets)
    for name, prosumer in energy_system.prosumer.items():
        for saved, restored in zip(_results(prosumer), _results(loaded.prosumer[name]), strict=True):
            assert saved.index.equals(restored.index)
            np.testing.assert_allclose(restored.to_numpy(float), saved.to_numpy(float), rtol=1e-9, equal_nan=True)
    for name, net in energy_system.nets.items():
        np.testing.assert_allclose(loaded.nets[name].res_pipe.to_numpy(float), net.res_pipe.to_numpy(float),
                                   rtol=1e-9)


def test_a_loaded_prosumer_gives_the_results_of_the_saved_one():
    prosumer = _self_contained_prosumer()
    loaded = from_json_string(to_json(prosumer))
    period_end = _period_end()

    run_prosumer_timeseries(prosumer, 0, verbose=False)
    run_prosumer_timeseries(loaded, 0, verbose=False)

    assert period_end == _period_end()
    for saved, restored in zip(_results(prosumer), _results(loaded), strict=True):
        np.testing.assert_allclose(restored.to_numpy(float), saved.to_numpy(float), rtol=1e-9, equal_nan=True)


def test_loading_links_the_objects_to_the_loaded_containers():
    energy_system = _energy_system()
    prosumer = next(iter(energy_system.prosumer.values()))
    net_name, net = next(iter(energy_system.nets.items()))
    mapping = prosumer.mapping.object.iloc[0]
    mapping.network = net  # as a mapping to a net keeps it
    mapping.system = energy_system

    loaded = from_json_string(to_json(energy_system))

    loaded_prosumer = loaded.prosumer[prosumer.name]
    loaded_mapping = loaded_prosumer.mapping.object.iloc[0]
    assert loaded_mapping.responder_net is loaded_prosumer
    assert loaded_mapping.network is loaded.nets[net_name]
    assert loaded_mapping.system is loaded
    controller = loaded_prosumer.controller.object.iloc[1]
    assert type(controller.obj) is type(prosumer.controller.object.iloc[1].obj)
    assert controller.obj == prosumer.controller.object.iloc[1].obj
    assert isinstance(controller.time_index, pd.DatetimeIndex)
    assert controller.time_index.equals(prosumer.controller.object.iloc[1].time_index)
    data = loaded_prosumer.controller.object.iloc[0].df_data.df
    assert data.index.equals(pd.date_range(START, _period_end(), freq=f"{RESOL_S}s", tz="utc"))


def test_saving_leaves_the_energy_system_as_it_was():
    energy_system = _energy_system()
    prosumer = next(iter(energy_system.prosumer.values()))
    before = [(obj, dict(vars(obj))) for table in ("controller", "mapping") for obj in prosumer[table].object]

    to_json(energy_system)

    for obj, attributes in before:
        assert vars(obj).keys() == attributes.keys()
        assert all(vars(obj)[name] is value for name, value in attributes.items())


def test_a_lambda_conversion_cannot_be_saved_and_the_error_names_it():
    prosumer = _self_contained_prosumer()
    GenericMapping(container=prosumer, initiator_id=0, initiator_column="qdemand_kw", responder_id=2,
                   responder_column="q_demand_kw", order=2, conversion_function=lambda q: q * 1000)

    with pytest.raises(ValueError, match="GenericMapping.conversion_function is a lambda"):
        to_json(prosumer)
    # the failed save put everything back
    assert prosumer.mapping.object.iloc[0].responder_net is prosumer


def test_a_scale_conversion_is_saved():
    prosumer = _self_contained_prosumer()
    GenericMapping(container=prosumer, initiator_id=0, initiator_column="qdemand_kw", responder_id=2,
                   responder_column="q_demand_kw", order=2, conversion_function=ScaleConversion(factor=-1, divisor=1000))

    conversion = from_json_string(to_json(prosumer)).mapping.object.iloc[-1].conversion_function

    assert isinstance(conversion, ScaleConversion)
    assert conversion(np.array([500.0])) == pytest.approx(-0.5)
    assert from_json_string(to_json(prosumer)).mapping.object.iloc[0].conversion_function(3) == 3


def test_only_energy_systems_and_prosumers_are_saved():
    with pytest.raises(TypeError, match="pandapipes.to_json"):
        to_json(_pipes_network())


def test_the_functions_are_in_the_package_namespace():
    assert pandaprosumer.to_json is to_json
    assert pandaprosumer.from_json is from_json


def test_loading_solves_again_a_net_that_was_solved_when_saved():
    energy_system = _energy_system()
    net_name, net = next(iter(energy_system.nets.items()))
    unsolved = from_json_string(to_json(energy_system)).nets[net_name]
    pandapipes.pipeflow(net, transient=False)
    saved = to_json(energy_system)

    assert "_pit" not in unsolved
    assert "_pit" in from_json_string(saved).nets[net_name]
    assert "_pit" not in from_json_string(saved, solve_nets=False).nets[net_name]


class TestRunTimeseriesDefaults:
    def test_the_run_is_transient_when_a_net_is_set_up_for_it(self, monkeypatch):
        energy_system = _energy_system()
        seen = []
        real_pipeflow = pandapipes.pipeflow
        monkeypatch.setattr(pandapipes, "pipeflow",
                            lambda net, **kwargs: (seen.append(kwargs.get("transient")), real_pipeflow(net, **kwargs))[1])

        run_timeseries(energy_system, verbose=False)

        assert seen and all(seen)

    def test_a_net_without_transient_options_runs_in_steady_state(self, monkeypatch):
        energy_system = _energy_system_with_period("steady")
        add_net_to_energy_system(energy_system, _pipes_network(), net_name="net")
        seen = []
        real_pipeflow = pandapipes.pipeflow
        monkeypatch.setattr(pandapipes, "pipeflow",
                            lambda net, **kwargs: (seen.append(kwargs.get("transient")), real_pipeflow(net, **kwargs))[1])

        run_timeseries(energy_system, verbose=False)

        assert seen and not any(seen)

    def test_several_periods_need_a_period_index(self):
        energy_system = _energy_system()
        create_period(energy_system, RESOL_S, START, _period_end(), timezone="utc", name="second")

        with pytest.raises(ValueError, match="2 periods"):
            run_timeseries(energy_system, verbose=False)
