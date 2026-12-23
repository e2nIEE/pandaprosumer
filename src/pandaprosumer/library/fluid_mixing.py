"""
Enthalpy balances of fluid streams, in the convention pandaprosumer books heat with: the specific enthalpy change
of a fluid between two temperatures is its heat capacity at their mean times their difference.

Mixing streams by a mass-weighted average of their temperatures ignores that the heat capacity depends on the
temperature: the heat then booked from the mixed temperature is not the sum of the heats the streams carried.
"""
import numpy as np

from pandaprosumer.constants import CELSIUS_TO_K

#: Convergence tolerance [°C] and iteration cap of the fixed point on the heat capacity
_TOL_C = 1e-12
_MAX_ITER = 50


def enthalpy_change_j_per_kg(fluid, t_from_c, t_to_c):
    """
    Specific enthalpy change of ``fluid`` from ``t_from_c`` to ``t_to_c``, with the heat capacity at their mean.

    :param fluid: A pandapipes fluid (``get_heat_capacity`` of a temperature in K)
    :param t_from_c: The initial temperature in °C
    :param t_to_c: The final temperature in °C
    :return: The specific enthalpy change in J/kg, positive when the fluid is heated
    """
    return fluid.get_heat_capacity(CELSIUS_TO_K + (t_from_c + t_to_c) / 2) * (t_to_c - t_from_c)


def mix_temperature_c(fluid, mdots_kg_per_s, temperatures_c, t_ref_c):
    """
    Temperature of the mix of fluid streams, by an enthalpy balance referenced to ``t_ref_c``: the mix carries,
    relative to ``t_ref_c``, the sum of the enthalpies the streams carry relative to it.

    The enthalpy change at the mean heat capacity is not additive (from a to b then b to c is not from a to c),
    so the balance depends on the reference: take the temperature the heat of the mix is booked from (the inlet
    of the side it leaves), the heat booked from the mixed temperature is then exactly the sum of the streams'.

    :param fluid: A pandapipes fluid
    :param mdots_kg_per_s: The streams' mass flows in kg/s (non-negative)
    :param temperatures_c: The streams' temperatures in °C
    :param t_ref_c: The reference temperature of the balance in °C
    :return: The mixed temperature in °C (the mass-weighted mean if the total flow is zero)
    """
    mdots_kg_per_s = np.asarray(mdots_kg_per_s, dtype=float)
    temperatures_c = np.asarray(temperatures_c, dtype=float)
    mdot_total_kg_per_s = mdots_kg_per_s.sum()
    if mdot_total_kg_per_s <= 0:
        return float(temperatures_c.mean())
    h_w = sum(m * enthalpy_change_j_per_kg(fluid, t_ref_c, t) for m, t in zip(mdots_kg_per_s, temperatures_c))
    return heated_temperature_c(mean_heat_capacity_kj_per_kgk(fluid), t_ref_c, h_w / 1e3, mdot_total_kg_per_s)


def mean_heat_capacity_kj_per_kgk(fluid):
    """
    The heat capacity of ``fluid`` between two temperatures, at their mean: ``cp(t_from_c, t_to_c)`` in kJ/(kg K).
    """
    def cp_kj_per_kgk(t_from_c, t_to_c):
        return fluid.get_heat_capacity(CELSIUS_TO_K + (t_from_c + t_to_c) / 2) / 1000
    return cp_kj_per_kgk


def as_heat_capacity_function(cp_kj_per_kgk):
    """
    A heat capacity as a function ``cp(t_from_c, t_to_c)`` in kJ/(kg K): ``cp_kj_per_kgk`` itself if it is callable
    (e.g. :func:`mean_heat_capacity_kj_per_kgk`), else the constant it gives.
    """
    if callable(cp_kj_per_kgk):
        return cp_kj_per_kgk
    return lambda t_from_c, t_to_c: cp_kj_per_kgk


def heated_temperature_c(cp_kj_per_kgk, t_in_c, q_kw, mdot_kg_per_s):
    """
    Outlet temperature of ``mdot_kg_per_s`` entering at ``t_in_c`` and receiving ``q_kw``, with the heat capacity
    at the mean of the inlet and that outlet: ``mdot * cp(t_in, t_out) * (t_out - t_in) = q``.

    :param cp_kj_per_kgk: A constant heat capacity in kJ/(kg K) or a function ``cp(t_from_c, t_to_c)``
    :param t_in_c: The inlet temperature in °C
    :param q_kw: The heat received in kW (negative when the fluid gives heat up)
    :param mdot_kg_per_s: The mass flow in kg/s, > 0
    :return: The outlet temperature in °C
    """
    cp_function = as_heat_capacity_function(cp_kj_per_kgk)
    t_out_c = t_in_c + q_kw / (mdot_kg_per_s * cp_function(t_in_c, t_in_c))
    # Fixed point on the heat capacity, which varies slowly with the temperature: a few iterations
    for _ in range(_MAX_ITER):
        t_next_c = t_in_c + q_kw / (mdot_kg_per_s * cp_function(t_in_c, t_out_c))
        if abs(t_next_c - t_out_c) <= _TOL_C:
            return t_next_c
        t_out_c = t_next_c
    return t_out_c


def mass_flow_for_heat_kg_per_s(cp_kj_per_kgk, t_in_c, t_out_c, q_kw):
    """
    Mass flow that receives ``q_kw`` heated from ``t_in_c`` to ``t_out_c``, the inverse of
    :func:`heated_temperature_c`: ``q / (cp(t_in, t_out) * (t_out - t_in))``.

    :param cp_kj_per_kgk: A constant heat capacity in kJ/(kg K) or a function ``cp(t_from_c, t_to_c)``
    :param t_in_c: The inlet temperature in °C
    :param t_out_c: The outlet temperature in °C, different from ``t_in_c``
    :param q_kw: The heat received in kW
    :return: The mass flow in kg/s
    """
    return q_kw / (as_heat_capacity_function(cp_kj_per_kgk)(t_in_c, t_out_c) * (t_out_c - t_in_c))
