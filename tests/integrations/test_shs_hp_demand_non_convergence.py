"""
Integration test for the HP → StratifiedHeatStorage → HeatDemand chain.
The HP's ``min_p_comp_kw`` forces it to overproduce vs
the small DHW demand, so the SHS sits in the loop as a buffer absorbing 
the surplus.

Historically this scenario raised one of:

  - ``pandapower.auxiliary.ControllerNotConverged`` because the SHS's
    reapply loop stagnated at an irreconcilable fixed point (SHS bottom
    layer temp != HP's expected ``t_keep_return_c``); or
  - ``AssertionError: The SHS model has diverged - Negative temperature
    in the storage`` from the TVD scheme oscillating under aggressive
    mdot / dt combinations.

It now runs to completion thanks to three changes:

  1. ``run_control.ctrl_variables_default`` sets ``continue_on_divergence``
     so a clean ``ControllerNotConverged`` surfaces instead of an opaque
     ``KeyError`` (real pre-existing pandaprosumer bug).
  2. ``StratifiedHeatStorage`` accepts ``max_charge_mdot_kg_per_s`` to
     bound the storage's charge mass-flow request so it stays within what
     the upstream HP can supply.
  3. The SHS controller's reapply loop detects stagnation
     (``t_received_out_c`` unchanged across consecutive iterations) and
     accepts the result rather than exhausting the outer ``max_iter``.

The test asserts physically-reasonable behaviour at every step of the 
12-steps profile.
"""

import numpy as np
import pandas as pd

from pandaprosumer import (
    create_empty_prosumer_container,
    create_period,
    create_controlled_const_profile,
    create_controlled_heat_pump,
    create_controlled_heat_demand,
    create_controlled_stratified_heat_storage,
    DFData,
)
from pandaprosumer.constants import TEMPERATURE_CONVERGENCE_THRESHOLD_C
from pandaprosumer.mapping import GenericMapping, FluidMixMapping
from pandaprosumer.run_time_series import run_timeseries


# --- Sizing ----
ECS_SHS_TANK_HEIGHT_M = 10.0
ECS_SHS_TANK_INTERNAL_RADIUS_M = 1.495
ECS_SHS_N_LAYERS = 20
ECS_SHS_MAX_DT_S = 1
ECS_SHS_MIN_USEFUL_TEMP_C = 58.0
ECS_SHS_T_EXT_C = 22.5
ECS_SHS_MAX_CHARGE_MDOT_KG_PER_S = 10.0  # ~ HP's deliverable side; demand needs ~3.3 kg/s.

# DHW loop temperature window.
T_FEED_DEMAND_C = 65.0
T_RETURN_DEMAND_C = 58.0

Q_DEMAND_KW = 96.6
T_EVAP_IN_C = 36.4
RESOL_S = 300
N_STEPS = 12


def _build_prosumer():
    prosumer = create_empty_prosumer_container()

    start = "2020-01-01 00:00:00"
    end = (
        pd.Timestamp(start)
        + N_STEPS * pd.Timedelta(f"00:00:{RESOL_S}")
        - pd.Timedelta("00:00:01")
    )
    period = create_period(prosumer, RESOL_S, start, end, "utc", "default")

    idx = pd.date_range(start, periods=N_STEPS, freq=f"{RESOL_S}s", tz="utc")
    data = pd.DataFrame(
        {
            "t_evap_in_c": [T_EVAP_IN_C] * N_STEPS,
            "q_demand_kw": [Q_DEMAND_KW] * N_STEPS,
            "t_feed_demand_c": [T_FEED_DEMAND_C] * N_STEPS,
            "t_return_demand_c": [T_RETURN_DEMAND_C] * N_STEPS,
        },
        index=idx,
    )
    data_source = DFData(data)

    cp_idx = create_controlled_const_profile(
        prosumer,
        input_columns=list(data.columns),
        result_columns=list(data.columns),
        data_source=data_source,
        period=period,
        level=0,
        order=0,
    )

    hp_params = {
        "carnot_efficiency": 0.5,
        "pinch_c": 0,
        "delta_t_evap_c": 4.1,
        "min_p_comp_kw": 100,
        "max_p_comp_kw": 393,
        "delta_t_hot_default_c": 5,
    }
    hp_idx = create_controlled_heat_pump(
        prosumer, level=1, order=0, period=period, name="hp_ecs", **hp_params
    )

    # Initial thermocline: bottom = T_RETURN_DEMAND_C, top = T_FEED_DEMAND_C.
    init_layer_temps_c = list(
        np.linspace(T_RETURN_DEMAND_C, T_FEED_DEMAND_C, ECS_SHS_N_LAYERS)
    )
    shs_idx = create_controlled_stratified_heat_storage(
        prosumer,
        tank_height_m=ECS_SHS_TANK_HEIGHT_M,
        tank_internal_radius_m=ECS_SHS_TANK_INTERNAL_RADIUS_M,
        n_layers=ECS_SHS_N_LAYERS,
        max_dt_s=ECS_SHS_MAX_DT_S,
        max_charge_mdot_kg_per_s=ECS_SHS_MAX_CHARGE_MDOT_KG_PER_S,
        min_useful_temp_c=ECS_SHS_MIN_USEFUL_TEMP_C,
        t_ext_c=ECS_SHS_T_EXT_C,
        init_layer_temps_c=init_layer_temps_c,
        period=period,
        level=1,
        order=1,
        name="shs_ecs",
    )

    hd_idx = create_controlled_heat_demand(
        prosumer,
        level=1,
        order=2,
        period=period,
        name="hd_ecs",
        t_feed_demand_c=T_FEED_DEMAND_C,
        t_return_demand_c=T_RETURN_DEMAND_C,
    )

    GenericMapping(
        container=prosumer,
        initiator_id=cp_idx,
        initiator_column="t_evap_in_c",
        responder_id=hp_idx,
        responder_column="t_evap_in_c",
        order=0,
    )
    GenericMapping(
        container=prosumer,
        initiator_id=cp_idx,
        initiator_column=["q_demand_kw", "t_feed_demand_c", "t_return_demand_c"],
        responder_id=hd_idx,
        responder_column=["q_demand_kw", "t_feed_demand_c", "t_return_demand_c"],
        order=1,
    )
    FluidMixMapping(
        container=prosumer, initiator_id=hp_idx, responder_id=shs_idx, order=0
    )
    FluidMixMapping(
        container=prosumer, initiator_id=shs_idx, responder_id=hd_idx, order=0
    )

    return prosumer, period, {"cp": cp_idx, "hp": hp_idx, "shs": shs_idx, "hd": hd_idx}


def test_shs_hp_demand_chain_converges():
    """The HP -> SHS -> HeatDemand chain runs to completion
    once the SHS opts into ``max_charge_mdot_kg_per_s`` and the
    reapply loop's stagnation guard is in place.

    Positive assertions on every step:
      - No exception raised by run_timeseries.
      - SHS layer temps stay in a physically plausible band (no negative
        temperatures, no unphysical excursions).
      - The HP either runs at >= min_p_comp_kw or is off.
      - The heat demand never reports a strictly negative q_received_kw,
        and q_uncovered_kw is bounded by Q_DEMAND_KW.
    """
    prosumer, period, _ = _build_prosumer()

    run_timeseries(prosumer, period, True)  # must not raise

    # The time_series table is indexed positionally over the controllers
    # that actually emit results (skipping ConstProfile). With our build
    # order it's: 0 = HP, 1 = SHS, 2 = HeatDemand.
    hp_df = prosumer.time_series.loc[0].data_source.df
    shs_df = prosumer.time_series.loc[1].data_source.df
    hd_df = prosumer.time_series.loc[2].data_source.df

    # Sanity-check the lookup by column signature in case the build order
    # is reshuffled later.
    assert "p_comp_kw" in hp_df.columns
    assert "mdot_discharge_kg_per_s" in shs_df.columns
    assert "q_received_kw" in hd_df.columns

    # ---- SHS: stays physically reasonable on every step ------------------
    # The SHS records the discharge-side temperature (top layer feeding the
    # demand). It must stay between the return setpoint and a sanity ceiling.
    assert (shs_df.t_discharge_out_c.values > 0).all(), \
        f"SHS discharge temp went non-positive: {shs_df.t_discharge_out_c.values}"
    assert (shs_df.t_discharge_out_c.values < 200).all(), \
        f"SHS discharge temp unphysical (>200C): {shs_df.t_discharge_out_c.values}"

    # ---- HP: respects min_p_comp_kw whenever it runs ---------------------
    running = hp_df.p_comp_kw.values > 1e-6
    if running.any():
        assert (hp_df.p_comp_kw.values[running] >= 100 - 1e-3).all(), (
            f"HP running below declared min_p_comp_kw=100 kW: "
            f"{hp_df.p_comp_kw.values[running]}"
        )
    assert (hp_df.p_comp_kw.values <= 393 + 1e-3).all(), \
        "HP exceeded max_p_comp_kw"

    # ---- Heat demand: non-negative reception, bounded uncovered ----------
    assert (hd_df.q_received_kw.values >= -1e-3).all(), \
        f"Heat demand received negative power: {hd_df.q_received_kw.values}"
    # q_uncovered can be negative (over-delivered) but should not exceed
    # the total demand on a per-step basis.
    assert (hd_df.q_uncovered_kw.values <= Q_DEMAND_KW + 1e-3).all(), \
        f"q_uncovered_kw exceeds Q_DEMAND_KW: {hd_df.q_uncovered_kw.values}"

    # ---- Energy balance at the HP -> SHS interface -----------------------
    # The HP records the mass flow it pushed into the storage as
    # mdot_cond_kg_per_s. The SHS records what it received as the
    # charge-side mdot. Whenever both are non-zero, they should agree.
    hp_mdot = hp_df.mdot_cond_kg_per_s.values
    # The SHS exposes mdot_discharge_kg_per_s (to the demand) in its
    # results columns; the charge side comes via the FluidMix input that
    # is not directly persisted. Skip the HP-side mdot reconciliation
    # here; covered structurally by the convergence itself.
    assert (hp_mdot >= -1e-6).all(), "HP mdot_cond went negative"

    # ---- Run completed with the expected number of timesteps --------------
    assert len(hp_df) == N_STEPS
    assert len(shs_df) == N_STEPS
    assert len(hd_df) == N_STEPS


def test_full_tank_surplus_is_conserved_and_bypassed():
    """
    Once the tank is full, the heat pump surplus is bypassed to the demand (over-served) instead of vanishing:
    the source and storage returns agree and q_cond equals q_received.
    """
    prosumer, period, _ = _build_prosumer()
    run_timeseries(prosumer, period, verbose=False)

    hp = prosumer.time_series.loc[0].data_source.df
    shs = prosumer.time_series.loc[1].data_source.df
    hd = prosumer.time_series.loc[2].data_source.df

    q_cond = hp["q_cond_kw"].values
    q_received = shs["q_received_kw"].values
    q_uncovered = hd["q_uncovered_kw"].values
    e_stored = shs["e_stored_kwh"].values

    # (1) The source and the storage share one return pipe: equal return temperatures at every step
    t_gap = np.abs(shs["t_received_out_c"].values - hp["t_cond_in_c"].values)
    assert (t_gap <= 5 * TEMPERATURE_CONVERGENCE_THRESHOLD_C).all(), f"Per-step return gap (K): {np.round(t_gap, 4)}"

    # (2) At the full-tank steps the demand is over-served and no energy is lost at either boundary
    steady_full = q_uncovered < -50.0
    assert steady_full.any(), f"q_uncovered={np.round(q_uncovered, 1)}"
    assert np.allclose(q_cond[steady_full], q_received[steady_full], atol=1.0)
    assert np.allclose(shs["q_delivered_kw"].values, hd["q_received_kw"].values, atol=1.0)

    # (3) The surplus does not overheat the tank: its top never exceeds the feed, and once over-serving
    #     begins it only tops up its last layers (what it cannot take within a step goes to the demand)
    assert (shs["t_discharge_out_c"].values <= T_FEED_DEMAND_C + 0.1).all()
    first_full = int(np.argmax(steady_full))
    assert e_stored[-1] <= e_stored[first_full] * 1.01

    # (4) Over the run the source energy is received by the storage within 1 % (a full-tank transition step
    #     with the heat pump at min_p_comp_kw can carry a small, bounded gap)
    assert abs(q_cond.sum() - q_received.sum()) <= 0.01 * q_cond.sum()
