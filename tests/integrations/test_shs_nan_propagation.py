"""
A stratified heat storage with no upstream producer (NaN received temperature and mass flow) and no demand
stays idle and finite: a NaN on a zero-flow side must not reach the layer solver.
"""

import numpy as np
import pandas as pd

from pandaprosumer import (
    create_empty_prosumer_container,
    create_period,
    create_controlled_const_profile,
    create_controlled_heat_demand,
    create_controlled_stratified_heat_storage,
    DFData,
)
from pandaprosumer.mapping import GenericMapping, FluidMixMapping
from pandaprosumer.run_time_series import run_timeseries


RESOL_S = 300
N_STEPS = 30   # a NaN takes several steps to spread through the layers

SHS_PARAMS = dict(
    tank_height_m=10.0,
    tank_internal_radius_m=1.495,
    n_layers=20,
    max_dt_s=30.0,
    min_useful_temp_c=58.0,
    t_ext_c=22.5,
)

T_FEED_DEMAND_C = 65.0
T_RETURN_DEMAND_C = 58.0


def _build_prosumer(q_demand_kw):
    """Build a const profile -> heat demand chain fed by a storage that has no upstream producer."""
    prosumer = create_empty_prosumer_container()

    start = "2026-06-09 00:00:00"
    end = (
        pd.Timestamp(start)
        + N_STEPS * pd.Timedelta(f"00:00:{RESOL_S}")
        - pd.Timedelta("00:00:01")
    )
    period = create_period(prosumer, RESOL_S, start, end, "utc", "default")

    idx = pd.date_range(start, periods=N_STEPS, freq=f"{RESOL_S}s", tz="utc")
    data = pd.DataFrame(
        {
            "q_demand_kw": [q_demand_kw] * N_STEPS,
            "t_feed_demand_c": [T_FEED_DEMAND_C] * N_STEPS,
            "t_return_demand_c": [T_RETURN_DEMAND_C] * N_STEPS,
        },
        index=idx,
    )

    cp_idx = create_controlled_const_profile(
        prosumer,
        input_columns=list(data.columns),
        result_columns=list(data.columns),
        data_source=DFData(data),
        period=period,
        level=0, order=0,
    )

    # Initial thermocline: bottom = T_RETURN_DEMAND_C, top = T_FEED_DEMAND_C.
    init_layer_temps_c = list(
        np.linspace(T_RETURN_DEMAND_C, T_FEED_DEMAND_C, SHS_PARAMS["n_layers"])
    )
    shs_idx = create_controlled_stratified_heat_storage(
        prosumer,
        init_layer_temps_c=init_layer_temps_c,
        period=period,
        level=1, order=0,
        name="shs_dhw",
        **SHS_PARAMS,
    )

    hd_idx = create_controlled_heat_demand(
        prosumer,
        level=1, order=1,
        period=period,
        name="hd_dhw",
        t_feed_demand_c=T_FEED_DEMAND_C,
        t_return_demand_c=T_RETURN_DEMAND_C,
    )

    GenericMapping(
        container=prosumer, initiator_id=cp_idx,
        initiator_column=["q_demand_kw", "t_feed_demand_c", "t_return_demand_c"],
        responder_id=hd_idx,
        responder_column=["q_demand_kw", "t_feed_demand_c", "t_return_demand_c"],
        order=0,
    )
    FluidMixMapping(
        container=prosumer, initiator_id=shs_idx, responder_id=hd_idx, order=0,
    )

    return prosumer, period, shs_idx


def test_shs_idle_with_nan_upstream_does_not_diverge():
    """With no producer and no demand, the storage layers and results stay finite, with zero flows."""
    prosumer, period, shs_idx = _build_prosumer(q_demand_kw=0.0)
    run_timeseries(prosumer, period, verbose=False)

    shs_ctrl = prosumer.controller.loc[shs_idx].object
    assert np.all(np.array(shs_ctrl._layer_temps_c) > 0), f"SHS layer temps: {shs_ctrl._layer_temps_c}"

    shs_df = prosumer.time_series.loc[0].data_source.df
    assert not shs_df.isna().any().any()
    np.testing.assert_allclose(
        shs_df["mdot_charge_kg_per_s"].to_numpy(), np.zeros(N_STEPS), atol=1e-6
    )
    np.testing.assert_allclose(
        shs_df["mdot_discharge_kg_per_s"].to_numpy(), np.zeros(N_STEPS), atol=1e-6
    )
    np.testing.assert_allclose(
        shs_df["q_received_kw"].to_numpy(), np.zeros(N_STEPS), atol=1e-6
    )
    np.testing.assert_allclose(
        shs_df["q_delivered_kw"].to_numpy(), np.zeros(N_STEPS), atol=1e-6
    )

    # Only heat losses and diffusion: the end layers stay near the initial thermocline
    assert abs(shs_ctrl._layer_temps_c[0] - T_RETURN_DEMAND_C) < 2.0
    assert abs(shs_ctrl._layer_temps_c[-1] - T_FEED_DEMAND_C) < 2.0
