"""A stratified heat storage that starts full and is drained asks to be charged again."""
import numpy as np
import pytest

from tests.models._shs_helpers import N_LAYERS, stub_tank

T_FEED_C = 85.0
T_RETURN_C = 45.0
DRAINED_C = np.linspace(37.0, 44.0, N_LAYERS)


def _tank(init_c, layers_c):
    return stub_tank((T_FEED_C, T_RETURN_C, [3.0]), init_c, layers_c)


@pytest.mark.parametrize("init_c", [T_FEED_C, 50.0, 10.0])
def test_a_drained_tank_is_not_full_whatever_its_start(init_c):
    prosumer, shs = _tank(init_c, DRAINED_C)
    assert not shs._is_tank_full(prosumer, T_FEED_C, 3.0)
    # the whole tank (pi 1.25^2 5 m3 of water at ~40.5 degC) brought up to 85 degC
    volume_m3 = np.pi * 1.25 ** 2 * 5.0
    expected_kwh = 992.0 * volume_m3 * 4179.0 * (T_FEED_C - DRAINED_C.mean()) / 3.6e6
    assert shs._get_remaining_capacity_kwh(50.0, T_FEED_C) == pytest.approx(expected_kwh, rel=1e-2)


def test_a_drained_tank_that_started_full_asks_for_a_charge():
    prosumer, shs = _tank(T_FEED_C, DRAINED_C)
    _, _, mdot_kg_per_s = shs.t_m_to_receive(prosumer)
    assert mdot_kg_per_s > 3.0 + 1.0, "the request carries the demand plus a charge"


def test_a_tank_at_the_charge_temperature_is_full():
    prosumer, shs = _tank(50.0, [T_FEED_C] * N_LAYERS)
    assert shs._is_tank_full(prosumer, T_FEED_C, 3.0)
    _, _, mdot_kg_per_s = shs.t_m_to_receive(prosumer)
    assert mdot_kg_per_s <= 3.0 + 1e-6, "a full tank only passes the demand on"


def test_a_charge_below_the_useful_temperature_stores_nothing():
    prosumer, shs = _tank(T_FEED_C, DRAINED_C)
    assert shs._get_remaining_capacity_kwh(50.0, 45.0) == 0.0
