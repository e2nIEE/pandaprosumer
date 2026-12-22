"""Energy across a FluidMix boundary is booked with the temperatures really exchanged.

A model books its energy with the temperature and mass flow it really receives, never with the one it requested
(responder side) or the return its responders promised (initiator side). Each test drives one model into such a
branch and asserts that both sides of the boundary book the same energy.
"""

import numpy as np
import pandas as pd
import pytest

from pandaprosumer import (
    create_empty_prosumer_container,
    create_period,
    create_controlled_const_profile,
    create_controlled_electric_boiler,
    create_controlled_gas_boiler,
    create_controlled_heat_demand,
    create_controlled_heat_exchanger,
    DFData,
)
from pandaprosumer.mapping import GenericMapping, FluidMixMapping
from pandaprosumer.run_time_series import run_timeseries

TOL_KW = 0.1


def _prosumer(columns, n_steps=1, resol_s=1):
    prosumer = create_empty_prosumer_container()
    start = "2020-01-01 00:00:00"
    end = pd.Timestamp(start) + n_steps * pd.Timedelta(seconds=resol_s) - pd.Timedelta(seconds=1)
    period = create_period(prosumer, resol_s, start, end, "utc", "default")
    data = pd.DataFrame(columns, index=pd.date_range(start, periods=n_steps, freq=f"{resol_s}s", tz="utc"))
    cp = create_controlled_const_profile(prosumer, list(data.columns), list(data.columns), DFData(data), period, 0, 0)
    return prosumer, period, cp


def _results(prosumer):
    return [prosumer.time_series.loc[i].data_source.df for i in prosumer.time_series.index]


@pytest.mark.parametrize("t_primary_c", [30.0, 38.0])
def test_heat_exchanger_with_a_too_cold_primary_books_what_the_demand_receives(t_primary_c):
    """Primary at 30 or 38 degC for a 40/35 degC demand: the secondary cannot leave above the demand return, so
    the demand lets the water through at its own temperature and both sides book no exchange."""
    prosumer, period, cp = _prosumer({"t_feed_in_c": [t_primary_c], "q_demand_kw": [200.0]})
    hx = create_controlled_heat_exchanger(prosumer, period=period, level=1, order=0, name="hx",
                                          t_1_in_nom_c=80, t_1_out_nom_c=40, t_2_in_nom_c=17, t_2_out_nom_c=57,
                                          mdot_2_nom_kg_per_s=70.0, delta_t_hot_default_c=5, max_q_kw=4000)
    hd = create_controlled_heat_demand(prosumer, period=period, level=1, order=1, name="hd",
                                       t_feed_demand_c=40.0, t_return_demand_c=35.0)
    GenericMapping(container=prosumer, initiator_id=cp, initiator_column="t_feed_in_c",
                   responder_id=hx, responder_column="t_feed_in_c", order=0)
    GenericMapping(container=prosumer, initiator_id=cp, initiator_column="q_demand_kw",
                   responder_id=hd, responder_column="q_demand_kw", order=1)
    FluidMixMapping(container=prosumer, initiator_id=hx, responder_id=hd, order=0)
    run_timeseries(prosumer, period, False)
    hx_df, hd_df = _results(prosumer)
    q_hx, q_hd = hx_df.q_exchanged_kw.iloc[0], hd_df.q_received_kw.iloc[0]
    assert abs(q_hx - q_hd) <= TOL_KW, (
        f"exchanger books {q_hx:.1f} kW, demand receives {q_hd:.1f} kW "
        f"(secondary {hx_df.t_2_in_c.iloc[0]:.2f} -> {hx_df.t_2_out_c.iloc[0]:.2f} degC at "
        f"{hx_df.mdot_2_kg_per_s.iloc[0]:.2f} kg/s; the demand returns at {hd_df.t_out_c.iloc[0]:.2f} degC)")
    assert abs(hx_df.t_2_in_c.iloc[0] - hd_df.t_out_c.iloc[0]) <= 0.01


@pytest.mark.parametrize("kind", ["electric", "gas"])
@pytest.mark.parametrize("q2_kw, max_kw", [(5.0, 102.5), (30.0, 110.0)])
def test_boiler_short_of_power_books_the_heat_its_two_demands_receive(kind, q2_kw, max_kw):
    """One boiler short of power for two demands (100 kW at 70/30 degC, q2 at 70/50 degC) books its heat on the
    return of the flows it really delivers."""
    prosumer, period, cp = _prosumer({"q1": [100.0], "q2": [q2_kw]})
    if kind == "electric":
        b = create_controlled_electric_boiler(prosumer, period=period, level=1, order=0, max_p_kw=max_kw,
                                              efficiency_percent=100, overflow_strategy="cap")
    else:
        b = create_controlled_gas_boiler(prosumer, period=period, level=1, order=0, max_q_kw=max_kw,
                                         overflow_strategy="cap")
    h1 = create_controlled_heat_demand(prosumer, period=period, level=1, order=1, t_feed_demand_c=70,
                                       t_return_demand_c=30)
    h2 = create_controlled_heat_demand(prosumer, period=period, level=1, order=2, t_feed_demand_c=70,
                                       t_return_demand_c=50)
    GenericMapping(container=prosumer, initiator_id=cp, initiator_column="q1", responder_id=h1,
                   responder_column="q_demand_kw", order=0)
    GenericMapping(container=prosumer, initiator_id=cp, initiator_column="q2", responder_id=h2,
                   responder_column="q_demand_kw", order=1)
    FluidMixMapping(container=prosumer, initiator_id=b, responder_id=h1, order=0)
    FluidMixMapping(container=prosumer, initiator_id=b, responder_id=h2, order=1)
    run_timeseries(prosumer, period, False)
    b_df, d1, d2 = _results(prosumer)
    q_booked = b_df.q_kw.iloc[0]
    q_received = d1.q_received_kw.iloc[0] + d2.q_received_kw.iloc[0]
    assert abs(q_booked - q_received) <= TOL_KW, (
        f"{kind} boiler books {q_booked:.3f} kW (t_in {b_df.t_in_c.iloc[0]:.3f} degC), "
        f"the demands receive {q_received:.3f} kW")


@pytest.mark.parametrize("q_kw, t_feed_c, t_return_c, boiler_kwargs", [
    ([0.2, 0.2], 30.0005, 30.0, {}),                    # no usable lift: the outlet rises to carry the 20 kW
    ([50.0, 0.0, 0.0], 70.0, 30.0, {"allow_stop": False}),  # no demand: runs at its previous lift
], ids=["no-lift", "cannot-stop"])
def test_electric_boiler_at_min_power_hands_over_the_heat_it_books(q_kw, t_feed_c, t_return_c, boiler_kwargs):
    """A boiler held at its 20 kW minimum power books only the heat its water carries to the demand."""
    prosumer, period, cp = _prosumer({"q": q_kw}, n_steps=len(q_kw))
    b = create_controlled_electric_boiler(prosumer, period=period, level=1, order=0, max_p_kw=100, min_p_kw=20,
                                          efficiency_percent=100, overflow_strategy="cap", **boiler_kwargs)
    hd = create_controlled_heat_demand(prosumer, period=period, level=1, order=1, t_feed_demand_c=t_feed_c,
                                       t_return_demand_c=t_return_c)
    GenericMapping(container=prosumer, initiator_id=cp, initiator_column="q", responder_id=hd,
                   responder_column="q_demand_kw", order=0)
    FluidMixMapping(container=prosumer, initiator_id=b, responder_id=hd, order=0)
    run_timeseries(prosumer, period, False)
    b_df, hd_df = _results(prosumer)
    gap = (b_df.q_kw - hd_df.q_received_kw).abs()
    assert (gap <= TOL_KW).all(), (f"boiler books {b_df.q_kw.values} kW at {b_df.mdot_kg_per_s.values} kg/s, "
                                   f"demand receives {hd_df.q_received_kw.values} kW")
