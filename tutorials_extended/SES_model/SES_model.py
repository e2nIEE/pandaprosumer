import numpy as np
import pandas as pd
import matplotlib.dates as mdates
import matplotlib.pyplot as plt
from pathlib import Path

from pandapower.timeseries.data_sources.frame_data import DFData
from pandaprosumer.create import create_empty_prosumer_container, create_period
from pandaprosumer.create_controlled import (create_controlled_const_profile, create_controlled_battery_storage,
                                             create_controlled_ice_chp,
                                             create_controlled_electrical_optimization_mpc)
from pandaprosumer.mapping import GenericMapping
from pandaprosumer.run_time_series import run_timeseries
from data.energy_paper_data_management_15min_timestep import ep_data_df

prosumer = create_empty_prosumer_container(check_order=False)

# Time-series dataframe
time_series_data = ep_data_df.copy()
time_series_data.index = pd.to_datetime(time_series_data.index)
time_series_data = time_series_data.sort_index()
time_series_data = time_series_data[~time_series_data.index.duplicated(keep="first")]
time_series_data.index = pd.to_datetime(
    time_series_data.index,
    utc=True
)

resolution_s = (time_series_data.index[1] - time_series_data.index[0]).total_seconds()

time_series_data["p_el_demand_kw"] = time_series_data["P el sc [kW]"].astype(float)
time_series_data["p_pv_in_kw"] = time_series_data["P pv [kW]"].astype(float)
time_series_data["p_contract_kw"] = time_series_data["P el contr [kW]"].astype(float)
time_series_data["p_flex_kw"] = time_series_data["P ext flex [kW]"].astype(float)
time_series_data["p_ev_charge_kw"] = time_series_data["P ev [kW]"].astype(float)
time_series_data["electricity_price_eur_per_mwh"] = time_series_data["C el [EUR/kWh]"].astype(float) * 1e3
time_series_data["gas_price_eur_per_mwh"] = time_series_data["C gas [EUR/kWh]"].astype(float) * 1e3
time_series_data["flex_revenue_eur_per_mwh"] = time_series_data["R flex aFRR [EUR/kWh]"].astype(float) * 1e3

time_series_data["cycle"] = 1
time_series_data["t_intake_k"] = 298.15

# One-week simulation with hourly resolution
week_start = pd.Timestamp("2025-07-08 00:00:00", tz="UTC")
week_end = week_start + pd.Timedelta(days=2)

time_series_data = time_series_data.loc[
    (time_series_data.index >= week_start)
    & (time_series_data.index < week_end)
]

start = time_series_data.index[0]
end = time_series_data.index[-1]

period = create_period(
    prosumer,
    resolution_s,
    start,
    end,
    "UTC",
    "default",
)
#
time_series_input = DFData(time_series_data)

print("Simulation start:", start)
print("Simulation end:", end)
print("Number of timesteps:", len(time_series_data))
print(time_series_data.head())
#
# Controller setup
# Constant profile
input_params = [
    "p_el_demand_kw",
    "p_pv_in_kw",
    "p_contract_kw",
    "p_flex_kw",
    "p_ev_charge_kw",
    "electricity_price_eur_per_mwh",
    "gas_price_eur_per_mwh",
    "cycle",
    "t_intake_k",
]

result_params = [
    "p_el_demand_cp_kw",
    "p_pv_in_cp_kw",
    "p_contract_cp_kw",
    "p_flex_cp_kw",
    "p_ev_charge_cp_kw",
    "electricity_price_cp_eur_per_mwh",
    "gas_price_cp_eur_per_mwh",
    "cycle_cp",
    "t_intake_cp_k",
]

cp_index = create_controlled_const_profile(
    prosumer,
    input_params,
    result_params,
    time_series_input,
    period,
    level=0,
    order=0,
)

# CHP
chp_name = "SES CHP"
chp_size_kw = 700
chp_fuel = "ng"
chp_altitude_m = 0

ice_chp_index = create_controlled_ice_chp(prosumer, chp_size_kw, chp_fuel, chp_altitude_m, chp_name, level=2, order=1)

# Battery storage
battery_capacity = 1e4
battery_index = create_controlled_battery_storage(prosumer=prosumer, e_capacity_kwh=battery_capacity, p_charge_max_kw=battery_capacity, p_discharge_max_kw=battery_capacity, eta_charge=0.95, eta_discharge=0.95, soc_min=0.10, soc_max=0.90,
                                                  self_discharge_per_hour=0.0001, init_soc=0.60, name="SES Battery", level=2, order=0)

# Columns handed to the MPC controller as forecast data (known ahead).
# The flexibility request (p_flex_kw) is deliberately NOT part of the
# forecast: it is only known spontaneously in each step and reaches the
# controller as a regular mapped step input.
forecast_columns = [
    "p_el_demand_kw",
    "p_pv_in_kw",
    "p_ev_charge_kw",
    "p_contract_kw",
    "electricity_price_eur_per_mwh",
    "gas_price_eur_per_mwh",
    "flex_revenue_eur_per_mwh"
]

horizon_hours = 24
horizon_steps = horizon_hours * 3600 / resolution_s

optimization_index = create_controlled_electrical_optimization_mpc(
    prosumer=prosumer,
    name="SES Electrical Optimization",
    period=period,
    level=1,
    order=0,
    solver_name="appsi_highs",
    horizon_steps=horizon_steps,
    contract_penalty_factor=0.5,
    chp_start_cost_eur=0.0,
    soc_target=0.80,
    weight_soc=2000.0,
    ev_charge_revenue_eur_per_mwh=100.0,
    grid_export_revenue_factor=0.1,
    forecast_data=time_series_data[forecast_columns].copy(),
    pad_forecast_end=True,
)
#
# Input mappings from the const profile controller to the CHP and the electrical optimizer
GenericMapping(
    prosumer,
    initiator_id=cp_index,
    initiator_column=[
        "p_el_demand_cp_kw",
        "p_pv_in_cp_kw",
        "p_contract_cp_kw",
        "p_flex_cp_kw",
        "p_ev_charge_cp_kw",
        "electricity_price_cp_eur_per_mwh",
        "gas_price_cp_eur_per_mwh",
    ],
    responder_id=optimization_index,
    responder_column=[
        "p_el_demand_kw",
        "p_pv_in_kw",
        "p_contract_kw",
        "p_flex_kw",
        "p_ev_charge_kw",
        "electricity_price_eur_per_mwh",
        "gas_price_eur_per_mwh",
    ],
)

GenericMapping(
    prosumer,
    initiator_id=cp_index,
    initiator_column=["cycle_cp", "t_intake_cp_k"],
    responder_id=ice_chp_index,
    responder_column=["cycle", "t_intake_k"]
)

# Optimizer output mappings
GenericMapping(
    prosumer,
    initiator_id=optimization_index,
    initiator_column="p_battery_kw",
    responder_id=battery_index,
    responder_column="p_requested_kw"
)

GenericMapping(
    prosumer,
    initiator_id=optimization_index,
    initiator_column="p_el_chp_kw",
    responder_id=ice_chp_index,
    responder_column="p_requested_kw"
)

run_timeseries(prosumer, period, verbose=True)

# Collect the optimization results
if not hasattr(prosumer, "optimizer_controller_results"):
    raise RuntimeError("No optimizer_controller_results were written by the electrical optimization controller")

optimized_results = pd.DataFrame.from_dict(prosumer.optimizer_controller_results, orient="index")
optimized_results.index = pd.to_datetime(optimized_results.index)
optimized_results = optimized_results.sort_index()

# Export the results to a csv file
output_file = Path(__file__).resolve().parent / "ses_electrical_optimization_results.csv"
optimized_results.to_csv(output_file, index_label="Timestamp")

print("\nElectrical optimization results:")
print(optimized_results.head())

print("\nResults written to:")
print(output_file)

# Compare the MPC CHP setpoints with the physical CHP output
actual_chp = {}

for timestamp, controller_data in (prosumer.controller_results.items()):
    chp_data = controller_data.get(ice_chp_index, {})
    if "p_el_out_kw" in chp_data:
        actual_chp[pd.Timestamp(timestamp)] = float(np.asarray(chp_data["p_el_out_kw"]).reshape(-1)[0])

actual_chp = pd.Series(actual_chp, dtype=float)
actual_chp.index = pd.to_datetime(actual_chp.index, utc=True)

optimized_results.index = pd.to_datetime(optimized_results.index, utc=True)

optimized_results["chp_actual_kw"] = (actual_chp.reindex(optimized_results.index))

if optimized_results["chp_actual_kw"].isna().any():
    raise ValueError("Missing actual CHP output")

optimized_results["chp_tracking_error_kw"] = (optimized_results["chp_actual_kw"] - optimized_results["dispatch_p_el_chp_kw"])

print("Max CHP tracking error [kW]:", optimized_results["chp_tracking_error_kw"].abs().max())

# Plot the results
results = optimized_results.copy()

# Use a consistent UTC time index
results.index = pd.to_datetime(results.index, utc=True)

inputs = time_series_data[
    ["electricity_price_eur_per_mwh"]
].copy()

inputs.index = pd.to_datetime(inputs.index, utc=True)

# Align the electricity prices with the optimization results
results = (
    results
    .drop(
        columns=["electricity_price_eur_per_mwh"],
        errors="ignore",
    )
    .join(inputs, how="left")
)

if results["electricity_price_eur_per_mwh"].isna().any():
    raise ValueError(
        "Electricity prices and optimization results are not "
        "fully aligned in time."
    )

# Positive power represents discharging; negative power represents charging
battery_power = (
    results["dispatch_p_battery_discharge_kw"]
    - results["dispatch_p_battery_charge_kw"]
)

chp_on = (results["dispatch_p_el_chp_kw"] > 1e-6).astype(int)

# Assumes the CHP is initially OFF
startup_events = (chp_on.diff().fillna(chp_on.iloc[0]) == 1)
print("CHP startups", int(startup_events.sum()))
print("Startup cost [EUR]:", results["cost_startup_current_eur"].sum())
print("Expected startup cost [EUR]:", startup_events.sum() * 50.0)
print("Operational cost sum [EUR]:", results["cost_current_step_eur"].sum())
energy_kwh = (
    time_series_data["p_el_demand_kw"]
    - time_series_data["p_pv_in_kw"]
    + time_series_data["p_ev_charge_kw"]
).sum() * resolution_s / 3600.0

print("Cost per MWh:", results["cost_current_step_eur"].sum() / energy_kwh * 1e3)


def combined_legend(left_axis, right_axis=None):
    handles, labels = left_axis.get_legend_handles_labels()

    if right_axis is not None:
        handles_right, labels_right = right_axis.get_legend_handles_labels()
        handles += handles_right
        labels += labels_right

    left_axis.legend(
        handles,
        labels,
        loc="upper left",
        fontsize=8,
        framealpha=0.8,
    )

plt.rcParams.update({
    "font.size": 9,
    "axes.labelsize": 10,
    "axes.titlesize": 11,
    "xtick.labelsize": 9,
    "ytick.labelsize": 9,
    "legend.fontsize": 8,
    "figure.titlesize": 13,
})

fig, ax = plt.subplots(
    4,
    1,
    figsize=(16, 12),
    sharex=True,
    gridspec_kw={"hspace": 0.25}
)



x = results.index

# 1. Grid import and contract limit
ax[0].step(
    x,
    results["p_grid_baseline_kw"],
    where="post",
    color="tab:gray",
    label="Baseline",
)

ax[0].step(
    x,
    results["p_grid_dispatch_kw"],
    where="post",
    color="tab:blue",
    label="Optimized",
)

ax[0].step(
    x,
    results["p_contract_kw"],
    where="post",
    color="tab:red",
    linestyle="--",
    label="Contract limit",
)

contract = results["p_contract_kw"].to_numpy(dtype=float)
grid = results["p_grid_dispatch_kw"].to_numpy(dtype=float)

ax[0].fill_between(
    x,
    contract,
    np.maximum(grid, contract),
    step="post",
    color="tab:red",
    alpha=0.25,
    label="Contract violation",
)

ax[0].set_ylabel("Grid power [kW]")
ax[0].legend(loc="upper left")

# 2. Electricity price and battery operation
ax_price = ax[1]
ax_battery = ax_price.twinx()

ax_price.step(
    x,
    results["electricity_price_eur_per_mwh"],
    where="post",
    color="black",
    label="Electricity price",
)

ax_battery.step(
    x,
    battery_power,
    where="post",
    color="tab:blue",
    label="Battery (+ discharge / − charge)",
)

ax_battery.axhline(
    0.0,
    color="gray",
    linewidth=0.8,
)

ax_price.set_ylabel("Price [EUR/MWh]")
ax_battery.set_ylabel("Battery power [kW]")
combined_legend(ax_price, ax_battery)

# 3. Battery SOC and CHP output
ax_chp = ax[2]
ax_soc = ax_chp.twinx()

ax_soc.step(
    x,
    results["dispatch_battery_soc"] * 100.0,
    color="tab:purple",
    label="Battery SOC",
)

ax_chp.step(
    x,
    results["dispatch_p_el_chp_kw"],
    where="post",
    color="tab:orange",
    label="CHP output",
)

ax_soc.set_ylabel("SOC [%]")
ax_chp.set_ylabel("CHP power [kW]")
combined_legend(ax_chp, ax_soc)

# 4. Flexibility request and delivery
ax[3].step(
    x,
    results["p_flex_request_kw"],
    where="post",
    color="tab:red",
    linestyle=":",
    label="Flexibility request",
)

ax[3].step(
    x,
    results["p_flex_delivered_kw"],
    where="post",
    color="tab:green",
    label="Delivered flexibility",
)

ax[3].set_ylabel("Flexibility [kW]")
ax[3].legend(loc="upper left")

for axis in ax:
    axis.grid(True, alpha=0.3)

ax[-1].xaxis.set_major_formatter(
    mdates.DateFormatter(
        "%d.%m\n%H:%M",
        tz=results.index.tz,
    )
)

fig.suptitle("Cost Optimization Results")
fig.subplots_adjust(
    left=0.09,
    right=0.91,
    top=0.94,
    bottom=0.08,
    hspace=0.3
)

plt.show()


# Hourly cost and revenue composition
fig, ax = plt.subplots(figsize=(15, 5))

x = mdates.date2num(results.index.to_pydatetime())
width = 0.9 * resolution_s / 86400.0 # ≈ 0.009375 Tage ≈ 13.5 min

positive_bottom = np.zeros(len(results))
negative_bottom = np.zeros(len(results))

components = {
    "Electricity": results["cost_grid_current_eur"],
    "Gas": results["cost_gas_current_eur"],
    "Contract penalty": results["cost_contract_current_eur"],
    "CHP startup": results["cost_startup_current_eur"],
    "Flexibility revenue": -results["revenue_flex_current_eur"],
    "EV charge revenue": -results["revenue_ev_charge_current_eur"],
    "Grid export revenue": -results["revenue_grid_export_current_eur"]
}

for name, values in components.items():
    v = values.to_numpy(dtype=float)
    bottom = np.where(v >= 0, positive_bottom, negative_bottom)

    ax.bar(x, v, bottom=bottom, width=width, label=name)

    positive_bottom += np.maximum(v, 0)
    negative_bottom += np.minimum(v, 0)

ax.plot(
    results.index,
    results["cost_current_step_eur"],
    color="black",
    linewidth=1.2,
    label="Net operating cost"
)

ax.xaxis_date()
ax.xaxis.set_major_locator(mdates.DayLocator())
ax.xaxis.set_major_formatter(mdates.DateFormatter("%d.%m"))
ax.set_ylabel("Hourly cost / revenue [EUR]")
ax.set_xlabel("Date")
ax.legend(ncol=3)
ax.grid(alpha=0.2)
plt.tight_layout()
plt.show()
