"""The enthalpy balance of fluid streams (:mod:`pandaprosumer.library.fluid_mixing`)."""
import pandapipes
import pytest

from pandaprosumer.library.fluid_mixing import (enthalpy_change_j_per_kg, heated_temperature_c,
                                                mass_flow_for_heat_kg_per_s, mean_heat_capacity_kj_per_kgk,
                                                mix_temperature_c)


@pytest.fixture
def water():
    return pandapipes.create_empty_network(fluid="water").fluid


def test_mix_books_the_streams_heat_from_the_reference(water):
    """From the reference, the mix carries the sum of the streams' enthalpies."""
    mdots, temps, t_ref_c = [45., 5.], [76.85, 39.], 76.85
    t_mix_c = mix_temperature_c(water, mdots, temps, t_ref_c)
    h_streams_w = sum(m * enthalpy_change_j_per_kg(water, t_ref_c, t) for m, t in zip(mdots, temps))
    assert sum(mdots) * enthalpy_change_j_per_kg(water, t_ref_c, t_mix_c) == pytest.approx(h_streams_w, rel=1e-12)


def test_mix_lies_between_the_streams(water):
    t_mix_c = mix_temperature_c(water, [1., 2., 3.], [20., 60., 90.], t_ref_c=90.)
    assert 20. < t_mix_c < 90.


def test_mix_of_streams_at_one_temperature_keeps_it(water):
    assert mix_temperature_c(water, [1., 3.], [55., 55.], t_ref_c=80.) == pytest.approx(55., abs=1e-10)


def test_mix_with_no_flow_is_the_mean(water):
    assert mix_temperature_c(water, [0., 0.], [40., 60.], t_ref_c=60.) == 50.


def test_enthalpy_change_uses_the_mean_heat_capacity(water):
    cp_j_per_kgk = water.get_heat_capacity(273.15 + 60.)
    assert enthalpy_change_j_per_kg(water, 40., 80.) == pytest.approx(cp_j_per_kgk * 40., rel=1e-12)
    assert enthalpy_change_j_per_kg(water, 80., 40.) == -enthalpy_change_j_per_kg(water, 40., 80.)


def test_mass_flow_for_heat_inverts_heated_temperature(water):
    cp = mean_heat_capacity_kj_per_kgk(water)
    t_out_c = heated_temperature_c(cp, 20., 400., 1.5)
    assert mass_flow_for_heat_kg_per_s(cp, 20., t_out_c, 400.) == pytest.approx(1.5, rel=1e-12)
