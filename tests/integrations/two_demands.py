"""Helpers for one-step integration tests of a producer serving two heat demands (FluidMix, merit order)."""
import io
import contextlib

import pandas as pd
import pytest

from pandaprosumer.run_time_series import run_timeseries
from pandaprosumer.mapping import GenericMapping, FluidMixMapping
from pandaprosumer import (create_period, DFData, create_controlled_const_profile,
                           create_controlled_heat_demand)


def one_step(prosumer, resol, **profile):
    """A one-step period and a const profile holding ``profile`` (column -> value): ``(period, profile id)``."""
    start = '2020-01-01 00:00:00'
    end = pd.Timestamp(start) + pd.Timedelta(seconds=resol) - pd.Timedelta("00:00:01")
    period = create_period(prosumer, resol, start, end, 'utc', 'default')
    data = pd.DataFrame({column: [value] for column, value in profile.items()},
                        index=pd.date_range(start, end, freq=f'{resol}s', tz='utc'))
    cp = create_controlled_const_profile(prosumer, list(data.columns), list(data.columns), DFData(data), period, 0, 0)
    return period, cp


def add_two_demands(prosumer, period, cp, feeder, first_order, t_feed_c, t_returns_c):
    """Two heat demands fed by ``feeder`` in that merit order, asking the profile's ``q_1_kw`` and ``q_2_kw``."""
    demands = [create_controlled_heat_demand(prosumer, period=period, level=1, order=first_order + i,
                                             t_feed_demand_c=t_feed_c, t_return_demand_c=t_return_c)
               for i, t_return_c in enumerate(t_returns_c)]
    for i, hd in enumerate(demands):
        GenericMapping(container=prosumer, initiator_id=cp, initiator_column=f"q_{i + 1}_kw",
                       responder_id=hd, responder_column="q_demand_kw", order=i)
    for i, hd in enumerate(demands):
        FluidMixMapping(container=prosumer, initiator_id=feeder, responder_id=hd, order=i)


def run_and_rows(prosumer, period, n):
    """Run the period and return the result row of the first ``n`` time series."""
    with contextlib.redirect_stderr(io.StringIO()):  # progress bar
        run_timeseries(prosumer, period, True)
    ts = prosumer.time_series
    return [ts.loc[i].data_source.df.iloc[0] for i in range(n)]


def mixed_return_c(hd_1, hd_2):
    """Return of the two demands, weighted by the flows they received."""
    return ((hd_1.mdot_kg_per_s * hd_1.t_out_c + hd_2.mdot_kg_per_s * hd_2.t_out_c)
            / (hd_1.mdot_kg_per_s + hd_2.mdot_kg_per_s))


def assert_two_demand_interface(hd_1, hd_2, mdot_kg_per_s, t_return_c, q_kw, q_rel, t_feed_c=None):
    """The feeder's mass flow, return and heat agree with its two demands' (and its feed, if given)."""
    if t_feed_c is not None:
        assert hd_1.t_in_c == pytest.approx(t_feed_c, abs=1e-3)
        assert hd_2.t_in_c == pytest.approx(t_feed_c, abs=1e-3)
    assert mdot_kg_per_s == pytest.approx(hd_1.mdot_kg_per_s + hd_2.mdot_kg_per_s, rel=1e-6)
    assert t_return_c == pytest.approx(mixed_return_c(hd_1, hd_2), abs=.01)
    assert q_kw == pytest.approx(hd_1.q_received_kw + hd_2.q_received_kw, rel=q_rel)
