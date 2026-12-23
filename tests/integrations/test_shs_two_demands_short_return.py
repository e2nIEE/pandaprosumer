"""A stratified tank delivering more or less flow than its two heat demands ask for books the mix of their
returns for the flows it delivers, without its rerun loop cycling."""
import numpy as np
import pytest

from pandaprosumer.mapping import FluidMixMapping
from pandaprosumer.controller.models.stratified_heat_storage import StratifiedHeatStorageController
from pandaprosumer import (create_empty_prosumer_container, create_controlled_gas_boiler,
                           create_controlled_stratified_heat_storage)
from tests.integrations.two_demands import (one_step, add_two_demands, run_and_rows, mixed_return_c,
                                            assert_two_demand_interface)

T_FEED_C = 78.
T_RETURN_1_C = 40.
T_RETURN_2_C = 60.
#: passes of the tank's calculation in one control step beyond which the loop is taken as cycling
MAX_PASSES_PER_STEP = 50


@pytest.fixture
def bounded_shs_loop(monkeypatch):
    """Fail instead of hanging when the tank's rerun loop cycles."""
    calculate = StratifiedHeatStorageController._calculate_heat_storage
    control_step = StratifiedHeatStorageController.control_step
    passes = {"n": 0}

    def counted_calculate(self, *args, **kwargs):
        passes["n"] += 1
        if passes["n"] > MAX_PASSES_PER_STEP:
            raise AssertionError(f"SHS rerun loop still running after {MAX_PASSES_PER_STEP} passes")
        return calculate(self, *args, **kwargs)

    def counted_control_step(self, prosumer):
        passes["n"] = 0
        return control_step(self, prosumer)

    monkeypatch.setattr(StratifiedHeatStorageController, "_calculate_heat_storage", counted_calculate)
    monkeypatch.setattr(StratifiedHeatStorageController, "control_step", counted_control_step)


def _build(q_1_kw, q_2_kw, max_q_kw=1., min_q_kw=np.nan, init_layer_temps_c=None):
    prosumer = create_empty_prosumer_container()
    period, cp = one_step(prosumer, 900, q_1_kw=q_1_kw, q_2_kw=q_2_kw)
    gb = create_controlled_gas_boiler(prosumer, period=period, level=1, order=0, max_q_kw=max_q_kw, min_q_kw=min_q_kw,
                                      efficiency_percent=100, heating_value_kj_per_kg=20e3)
    n_layers = 20
    if init_layer_temps_c is None:
        init_layer_temps_c = list(np.linspace(40, 85, n_layers))
    shs = create_controlled_stratified_heat_storage(prosumer, tank_height_m=1.0, tank_internal_radius_m=0.4,
                                                    n_layers=n_layers, min_useful_temp_c=76.,
                                                    init_layer_temps_c=init_layer_temps_c,
                                                    t_charge_target_c=85., period=period, level=1, order=1)
    FluidMixMapping(container=prosumer, initiator_id=gb, responder_id=shs, order=0)
    add_two_demands(prosumer, period, cp, shs, 2, T_FEED_C, (T_RETURN_1_C, T_RETURN_2_C))
    return run_and_rows(prosumer, period, 4)


def _assert_tank_consistent_with_its_demands(shs, hd_1, hd_2):
    assert_two_demand_interface(hd_1, hd_2, shs.mdot_delivered_kg_per_s, shs.t_delivered_in_c, shs.q_delivered_kw,
                                2e-3)


def test_short_tank_books_the_mixed_return(bounded_shs_loop):
    """Delivered flow continuous in the return: the booked return is the mix to within 0.01 K."""
    _, shs, hd_1, hd_2 = _build(20., 5.)
    assert hd_2.q_uncovered_kw > .01  # the tank is (slightly) short: the second demand gets the rest
    _assert_tank_consistent_with_its_demands(shs, hd_1, hd_2)


@pytest.mark.parametrize("q_1_kw, q_2_kw", [(50., 50.), (20., 50.)])
def test_nearly_spent_tank_books_the_mixed_return(bounded_shs_loop, q_1_kw, q_2_kw):
    """The tank drains over the step (outlet colder than its top layer): the loop ends on the fixed point,
    not on a jump of its own making."""
    _, shs, hd_1, hd_2 = _build(q_1_kw, q_2_kw)
    assert hd_1.q_uncovered_kw > 1.  # the tank is far short: even the first demand is not served
    assert shs.t_delivered_out_c < shs.t_discharge_out_c + 1.  # drawn well below the 85 °C top
    assert T_RETURN_1_C <= shs.t_delivered_in_c <= T_RETURN_2_C
    _assert_tank_consistent_with_its_demands(shs, hd_1, hd_2)


def test_full_tank_dumping_a_surplus_books_the_mixed_return(bounded_shs_loop):
    """A full tank bypasses a boiler held at 50 kW for 25 kW of demand: the surplus goes to the second
    demand, and the tank's return (hence the boiler's) is the mix for the flows actually delivered."""
    gb, shs, hd_1, hd_2 = _build(20., 5., max_q_kw=100., min_q_kw=50., init_layer_temps_c=[85.] * 20)
    assert gb.q_kw == pytest.approx(50., rel=1e-6)
    assert shs.q_charge_kw == pytest.approx(0., abs=.01)
    assert hd_2.q_uncovered_kw < -10.  # over-served with the surplus
    assert shs.mdot_delivered_kg_per_s > 1.5 * (20. + 5.) / (4.19 * (T_FEED_C - T_RETURN_1_C))
    _assert_tank_consistent_with_its_demands(shs, hd_1, hd_2)
    assert gb.t_in_c == pytest.approx(mixed_return_c(hd_1, hd_2), abs=.01)
    assert gb.q_kw == pytest.approx(shs.q_received_kw, rel=1e-3)
