# -*- coding: utf-8 -*-
"""
ENERGY PAPER

mkeber (12-10-2026)

DATA MANAGEMENT LAYER

::::::::::::::::::::::::::::::::::::::

Input data for the pandaprosumer model:

    - All data is in the 'energy_paper_data_df' dataframe

    - Relevant columns for model testing:

        - P el total [kW] ---> total electrical demand (for the demand element)

        - P pv [kW] ---> PV data

        - P el contr [kW] ---> internal flexibility ---> data for the first flexibility test of the model

        - P flex total [kW] ---> total flexibility ---> to be tested at the end

"""

# ESSENTIAL IMPORTS ---> don't change
import os
import pandas as pd
import matplotlib.pyplot as plt
import numpy as np

# Kernel path ---> check; not important ---> can be removed
#import sys
#print(sys.executable)

# SETTING THE PATH TO THE PANDAPROSUMER SOURCE ---> change to your setup or remove
from pathlib import Path
from pathlib import Path

data_dir = Path(__file__).resolve().parent


#====================================================================================================================================
#  READING DATA FROM FILES
#====================================================================================================================================
# (1) Demand data:
#demand_data_file = data_dir / "energy_paper_data.xlsx"
demand_data_file = data_dir / "energy_paper_data.xlsx"                                              # modified 1st line: added data for 1st timestamp 01.01.2025  00:00:00

print("Reading BASELINE data from:", demand_data_file)

if not demand_data_file.exists():
    raise FileNotFoundError(f"Excel file not found: {demand_data_file}")

ep_data_orig_df = pd.read_excel(demand_data_file, index_col=0)

ep_data_orig_df.index = pd.to_datetime(ep_data_orig_df.index)

ep_data_orig_df = ep_data_orig_df.sort_index()


# Transforming timestamps to UTC format (resolves the problem with the daylight savings time):
ep_data_df = ep_data_orig_df.copy()

ep_data_df.index = pd.date_range(
    start="2024-12-31 23:00:00",
    periods=len(ep_data_df),
    freq="15min",
    tz="UTC"
)

print(ep_data_df.head())                            # THE MAIN DATAFRAME ---> use 'ep_data_df' as the input for the pandaprosumer model


#====================================================================================================================================
#  FIXED / GLOBAL PARAMETER VALUES
#====================================================================================================================================
# (1) Time:
t_timestep_h = 0.25                 # 15-min timestep in the data
# Number of data points:
n_data_points = len(ep_data_df["P el sc [kW]"])
# Total time:
t_total_h = n_data_points * t_timestep_h

# (2) Electricity prices:
# Read hourly electricity price data from Excel:
el_price_file = data_dir / "energy_paper_el_prices.xlsx"                                            # the timestamp in the price file is already in UTC format
ep_el_price_1h_orig_df = pd.read_excel(el_price_file)
#
# Converting index to timestamp:
ep_el_price_1h_orig_df["Timestamp"] = pd.to_datetime(ep_el_price_1h_orig_df["Timestamp"])           # converts Timestep to datetime
#
ep_el_price_1h_orig_df = ep_el_price_1h_orig_df.set_index("Timestamp")                              # sets Timestep as the index
#
ep_el_price_1h_orig_df.index = (ep_el_price_1h_orig_df.index.tz_localize("UTC"))                    # localises the index to UTC ---> both dataframes have to be UTC
#
# Converting 1h data to 15min data:
#ep_el_price_1h_modified_df = ep_el_price_1h_orig_df[["C el [EUR/MWh]"]] * t_timestep_h                # values for 15-min transformation ---> NOT REQUIRED!!!
#ep_el_price_15min_df = ep_el_price_1h_modified_df.reindex(ep_data_df.index, method="ffill")
ep_el_price_15min_df = ep_el_price_1h_orig_df.reindex(ep_data_df.index, method="ffill")
#
# Adding electricity prices to the main dataframe:
ep_data_df["C el [EUR/kWh]"] = ep_el_price_15min_df["C el [EUR/MWh]"] / 1000                        # from [MWh] to [kWh]

# (3) Gas prices:
# Quarter-year gas prices:
#              2025        Q1      Q2       Q3      Q4
gas_price_eur_per_kwh = (0.0730, 0.0657, 0.0638, 0.0672)                                            # natural gas prices for non-household consumers (Slovenia, 2025)
#
ep_data_df["C gas [EUR/kWh]"] = ep_data_df.index.quarter.map({q: price for q, price in enumerate(gas_price_eur_per_kwh, start=1)})  # adds the gas price to each row in the dataframe

# (4) Flexibility prices:
#                               Jan    Feb    Mar    Apr    May    Jun    Jul    Aug    Sep    Oct    Nov    Dec
flex_afrr_price_eur_per_kwh = (0.231, 0.252, 0.189, 0.164, 0.159, 0.164, 0.181, 0.138, 0.164, 0.185, 0.193, 0.189)
#
flex_afrr_price_per_month = {month: price for month, price in enumerate(flex_afrr_price_eur_per_kwh, start=1)}    # adding the aFRR values to the dataframe
ep_data_df["R flex aFRR [EUR/kWh]"] = (ep_data_df.index.month.map(flex_afrr_price_per_month))
#
#                               Jan  Feb    Mar   Apr   May  Jun   Jul    Aug  Sep    Oct   Nov   Dec
flex_mfrr_price_eur_per_kwh = (3.12, 1.95, 2.50, 2.01, 0.00, 2.74, 0.00, 2.58, 2.17, 0.00, 0.00, 1.98)
#
flex_mfrr_price_per_month = {month: price for month, price in enumerate(flex_mfrr_price_eur_per_kwh, start=1)}
ep_data_df["R flex mFRR [EUR/kWh]"] = (ep_data_df.index.month.map(flex_mfrr_price_per_month))

# (5) EV charging prices:
# HDEV charging price (= revenue for the shopping centre)
r_ev_high_eur_per_kwh = 0.75                                                                        # high - inc VAT public charging
r_ev_mid_eur_per_kwh = 0.40                                                                         # medium - ex VAT public charging
r_ev_low_eur_per_kwh = 0.22                                                                         # low - depo charging
# HDEV charging expense (= cost for the shopping centre)
c_ev_high_eur_per_kwh = 0.27                                                                        # high - 2025 estimate
c_ev_low_eur_per_kwh = 0.17                                                                         # low - 2025 estimate

# (6) Price factors:
# Import from grid
f_cg = 1
# Penalty for exceeding import (above contractual limit)
f_cp = 0.5
# Revenue - export to grid
f_rg = 0.2


#====================================================================================================================================
#  EV DEMAND
#====================================================================================================================================
#
# EV power requirements
# Assumptions:
# - MCS (Megawatt Charging System)
# - Charging power: 1-1.2 MW
# - Theoretical max. charging power: 3.75 MW
# - Battery capacities: 600-1000 kWh
# - CCS chargers: 350 kW
p_el_mcscharge_max_kw = 1200            # max. MCS charging power of the system ---> charging power per charger
#p_el_ccscharge_max_kw = 350             # max. CCS charging power of the system ---> charging power per charger

n_charger = 3                           # number of chargers at loading bays

p_el_charge_kw = p_el_mcscharge_max_kw * n_charger    # total charging power at the shopping centre

# Charging times
t_ev_charge_start1 = "06:00"
t_ev_charge_end1 = "10:00"
#
t_ev_charge_start2 = "08:00"
t_ev_charge_end2 = "10:00"

# Charging schedule
schedule_ev_charging = {
 #day: [(start time, end time, power)]
    0: [(t_ev_charge_start1, t_ev_charge_end1, p_el_charge_kw)],   # Monday
    1: [(t_ev_charge_start1, t_ev_charge_end1, p_el_charge_kw)],   # Tuesday
    2: [(t_ev_charge_start1, t_ev_charge_end1, p_el_charge_kw)],   # Wednesday
    3: [(t_ev_charge_start1, t_ev_charge_end1, p_el_charge_kw)],   # Thursday
    4: [(t_ev_charge_start1, t_ev_charge_end1, p_el_charge_kw)],   # Friday
    5: [(t_ev_charge_start2, t_ev_charge_end2, p_el_charge_kw)],   # Saturday
    #6: [(t_ev_charge_start2, t_ev_charge_end2, p_el_charge_kw)],   # Sunday
}

ep_data_df["P ev [kW]"] = 0.0

#ev_presence = "off"                                                                                # defines whether ev-charging is active or not
ev_presence = "on"

if ev_presence == "on":
    # Fills the dataframe with the EV charging power requirements
    for day, periods in schedule_ev_charging.items():
        for start, end, power in periods:
            start_time = pd.to_datetime(start).time()
            end_time = pd.to_datetime(end).time()
            #
            mask = (
                (ep_data_df.index.dayofweek == day) &
                (ep_data_df.index.time >= start_time) &
                (ep_data_df.index.time < end_time)
            )
            #
            ep_data_df.loc[mask, "P ev [kW]"] = power
#
elif ev_presence == "off":
    pass

# Total elelctrical power demand ---> shopping centre power + EV charge power
ep_data_df["P el total [kW]"] = ep_data_df["P el sc [kW]"] + ep_data_df["P ev [kW]"]


#====================================================================================================================================
#  EXTERNAL FLEXIBILITY - FOR DETERMINISTIC ANALYSES ONLY(!)
#====================================================================================================================================
"""
# External flexibility
# Assumptions:
# - Step change only
# - Negative values for flexibilty to represent the DSO's request

p_el_flex_kw = 700

ep_data_df["P ext flex [kW]"] = 0.0                        # adding a column to the input dataframe ---> external flexibility

# Days and times for external flexibility
schedule_flex = {
    #(start date & time, end date &time, power)]
    ("2025-07-08 08:00", "2025-07-08 10:00", p_el_flex_kw),
    ("2025-07-09 08:00", "2025-07-09 09:00", p_el_flex_kw),
    ("2025-07-10 08:00", "2025-07-10 10:00", p_el_flex_kw)
}

# Fills the dataframe with external flexibility data
for start, end, value in schedule_flex:
    ep_data_df.loc[start:end, "P ext flex [kW]"] = p_el_flex_kw

External flexibility
Assumptions:
- Step change only
- Negative values for flexibilty to represent the DSO's request to consume more
p_el_flex_kw = 700

ep_data_df["P ext flex [kW]"] = 0.0                        # adding a column to the input dataframe ---> external flexibility
"""
#
# External flexibility:
 # Definition:
# - External flexibility = reduction in contractual power p_contr_kw to zero.
# - Applied Mon–Sat (day 0–5) at:
#     07:00–07:30
#     08:00–08:30
#     09:00–09:30
# - For each time step in these windows, flexibility = p_contr_kw

ep_data_df["P ext flex [kW]"] = 0.0                                  # initialize external flexibility column with zeros

#flex_presence = "off"                                               # defines whether external flexibility is present or not
flex_presence = "on"

flex_day_period = "morning"                                          # defines when flexibility occurs ---> "morning" or "afternoon"

if flex_presence == "on":
    #
    if flex_day_period == "morning":
        #flex_windows = [                                            # defines the daily flexibility windows (start, end) in 24h format
        #                ("07:00", "07:30"),
        #                ("08:00", "08:30"),
        #                ("09:00", "09:30"),
        #]
        flex_windows = [
                        ("07:00", "08:00"),
                        ("09:00", "10:00"),
                        ("11:00", "12:00"),
        ]
        #
        for day in range(0, 5):  # 0=Mon, ..., 4=Fri                 # applies external flexibility Mon (0) to Fri (4)
            for start_str, end_str in flex_windows:
                start_time = pd.to_datetime(start_str).time()
                end_time = pd.to_datetime(end_str).time()
                #
                mask = (
                    (ep_data_df.index.dayofweek == day) &
                    (ep_data_df.index.time >= start_time) &
                    (ep_data_df.index.time < end_time)
                )
                #
                ep_data_df.loc[mask, "P ext flex [kW]"] = - ep_data_df.loc[mask, "P el contr [kW]"]    # during these windows, flexibility = contractual power ---> when external and internal flexibility are added = 0
    #
    elif flex_day_period == "afternoon":
        flex_windows = [                                                  # defines the daily flexibility windows (start, end) in 24h format
            ("16:00", "16:30"),
            ("17:00", "17:30"),
            ("18:00", "18:30"),
            ("19:00", "19:30"),
        ]
        for day in range(0, 5):  # 0=Mon, ..., 4=Fri                      # applies external flexibility Mon (0) to Fri (4)
            for start_str, end_str in flex_windows:
                start_time = pd.to_datetime(start_str).time()
                end_time = pd.to_datetime(end_str).time()
                #
                mask = (
                    (ep_data_df.index.dayofweek == day) &
                    (ep_data_df.index.time >= start_time) &
                    (ep_data_df.index.time < end_time)
                )
                #
                ep_data_df.loc[mask, "P ext flex [kW]"] = - ep_data_df.loc[mask, "P el contr [kW]"]      # during these windows, flexibility = contractual power ---> when external and internal flexibility are added = 0
#
elif flex_presence == "off":
    pass

"""        ??? I don't know what this code does ???
# Additional column in the dataframe only for plotting external flexibility:
flex_column = ep_data_df["P ext flex [kW]"]

old_values = ep_data_df["P ext flex [kW]"].to_numpy()
new_values = old_values.copy()

n = len(old_values)
modified_idx = set()   # indices touched by the shifting transformation

i = 0
while i < n - 1:
    if old_values[i] == 0 and old_values[i + 1] != 0 and i + 6 < n:
        new_values[i]     = -old_values[i + 1]
        new_values[i + 1] = 0
        new_values[i + 2] = -old_values[i + 3]
        new_values[i + 3] = 0
        new_values[i + 4] = -old_values[i + 5]
        new_values[i + 5] = 0
        new_values[i + 6] = -old_values[i + 5]
        #
        modified_idx.update(range(i, i + 7))  # this whole block is "protected"
        #
        i += 7
        continue
    i += 1

# Set all zero rows to NaN, except the zeros inside modified blocks
for idx in range(n):
    if new_values[idx] == 0 and idx not in modified_idx:
        new_values[idx] = np.nan

flex_column = new_values

ep_data_df["P exter flex [kW]"] = flex_column

ep_data_df["P exter flex [kW]"] = ep_data_df["P exter flex [kW]"].shift(-1)

#ep_data_df["P ext flex [kW]"] = ep_data_df["P ext flex [kW]"].shift(-1)
"""


#====================================================================================================================================
#  TOTAL DEMAND & FLEXIBILITY
#====================================================================================================================================
#  Grid baseline ---> Total demand (shopping centre + EV) - self consumption (PV)
ep_data_df["P grid baseline [kW]"] = ep_data_df["P el total [kW]"] - ep_data_df["P pv [kW]"]
#ep_data_df["P grid baseline [kW]"] = ep_data_df["P el total [kW]"]

# Grid target ---> baseline - flexibility
#ep_data_df["P grid target [kW]"] = (ep_data_df["P grid baseline [kW]"] - ep_data_df["P ext flex [kW]"])    # original ---> flexibility imposed on the baseline demand = flexibility provision subtracted from the demand
ep_data_df["P grid target [kW]"] = ep_data_df["P grid baseline [kW]"]     # UPDATED: the target becomes the actual demand ---> actual demand = shopping centre demand - part of deman satisfied internally by PV

# Total flexibility requirement:
# Total flexibility = internal flexibility + external flexibility
ep_data_df["P total limit [kW]"] = ep_data_df["P el contr [kW]"] + ep_data_df["P ext flex [kW]"]


#====================================================================================================================================
#  PLOTTING
#====================================================================================================================================
#
# GLOBAL FIG SETTINGS:
plt.rcParams.update({
    'font.size': 18,
    'axes.labelsize': 18,
    'axes.titlesize': 18,
    'xtick.labelsize': 16,
    'ytick.labelsize': 16,
    'legend.fontsize': 16
})


# FULL DATA PLOT - ONLY ORIGINAL DEMAND + LIMITS:
ep_data_df_subset2 = ep_data_df.loc["2025-08-14 23:00:00" : "2025-08-18 05:00:00"]      # highest contractual power
ep_data_df_subset3 = ep_data_df.loc["2025-10-14 23:00:00" : "2025-10-18 05:00:00"]      # low contractual power

fig, ax = plt.subplots(figsize=(10, 4))
#
ax.plot(ep_data_df.index, ep_data_df["P el sc [kW]"], label="P el sc [kW]")
ax.plot(ep_data_df.index, ep_data_df["P el contr [kW]"], label="P el contr [kW]")
#ax.plot(ep_data_df_subset.index, ep_data_df_subset["P pv [kW]"], label="P pv [kW]")
#ax.plot(ep_data_df_subset.index, ep_data_df_subset["P total limit [kW]"], linestyle="--", linewidth=2, label="P total limit [kW]")    # dashed line
#
ax.set_ylabel("P [kW]")
#ax.set_title("Shopping centre")
#
#ax.legend(
#    loc="upper center",
#    bbox_to_anchor=(0.5, -0.1),
#    ncol=5,
#    frameon=False
#)
#
fig.subplots_adjust(bottom=0.25)
plt.show()

# PLOTTING DATAFRAMES:
ep_data_df_subset = ep_data_df.loc["2025-07-08" : "2025-07-10"]

fig, ax = plt.subplots(figsize=(10, 5))
#
ax.plot(ep_data_df_subset.index, ep_data_df_subset["P el total [kW]"], label="P el total [kW]", color="orange")      # total el. demand
ax.plot(ep_data_df_subset.index, ep_data_df_subset["P el sc [kW]"], label="P el sc [kW]", color="brown")             # shopping centre demand
ax.plot(ep_data_df_subset.index, ep_data_df_subset["P el contr [kW]"], label="P el contr [kW]", linestyle="--", linewidth=1, color="red")  # internal flexibility
ax.plot(ep_data_df_subset.index, ep_data_df_subset["P pv [kW]"], label="P pv [kW]", color="yellow")     # PV (self consumption)
ax.plot(ep_data_df_subset.index, ep_data_df_subset["P grid baseline [kW]"], label="Baseline grid import", color="grey")   # total demand - self consumption
ax.plot(ep_data_df_subset.index, ep_data_df_subset["P grid target [kW]"], label="Requested grid target", color="blue")    # the same as grid baseline, if external flexibility not applied to the demand
ax.plot(ep_data_df_subset.index, ep_data_df_subset["P total limit [kW]"], label="External flexibility", color="green", linestyle="--")
ax.set_ylabel("P [kW]")
#ax.set_ylim(0, 4500)
#
ev_label = "with EV charging" if ev_presence == "on" else "without EV charging"                         # title changes depending on the simulation (ex. flex. and EV charging on or off)
flex_label = f"with {flex_day_period} flexibility" if flex_presence == "on" else "without flexibility"
ax.set_title(f"Shopping centre demand, {ev_label}, {flex_label}")
#
ax.legend(
    loc="upper center",
    bbox_to_anchor=(0.5, -0.22),
    ncol=5,
    frameon=False
)
#
fig.subplots_adjust(bottom=0.25)
plt.show()


# HIGH CONTRACTUAL LIMIT
fig, ax = plt.subplots(figsize=(10, 4), constrained_layout=True)
#
ax.plot(ep_data_df_subset2.index, ep_data_df_subset2["P el sc [kW]"], label="P el sc [kW]", linewidth=2)
ax.plot(ep_data_df_subset2.index, ep_data_df_subset2["P el contr [kW]"], label="P el contr [kW]", linewidth=2)
#
# Fill the area between the demand and the contractual limit:
#ax.fill_between(ep_data_df_subset2.index, ep_data_df_subset2["P el sc [kW]"], ep_data_df_subset2["P el contr [kW]"], color="gray", alpha=0.2, label="Flexibility availability")
ax.fill_between(ep_data_df_subset2.index, ep_data_df_subset2["P el sc [kW]"], ep_data_df_subset2["P el contr [kW]"],
    where=(ep_data_df_subset2["P el contr [kW]"] > ep_data_df_subset2["P el sc [kW]"]),
    color="lightblue", alpha=0.2)
#
ax.plot(ep_data_df_subset2.index, ep_data_df_subset2["P ev [kW]"], label="P ev [kW]", linewidth=2)
#ax.plot(ep_data_df_subset.index, ep_data_df_subset["P pv [kW]"], label="P pv [kW]")
#ax.plot(ep_data_df_subset.index, ep_data_df_subset["P total limit [kW]"], linestyle="--", linewidth=2, label="P total limit [kW]")    # dashed line
#
ax.set_ylabel("P [kW]")
ax.set_ylim(0, 4700)
#ax.set_xlabel("Date-hour")
#
ax.margins(x=0.01, y=0.1)
#
fig.subplots_adjust(bottom=0.2)
#
fig.savefig("max_p_contr.png", dpi=600, bbox_inches="tight")
fig.savefig("max_p_contr.pdf", bbox_inches="tight")
#
plt.show()


# LOW CONTRACTUAL LIMIT
fig, ax = plt.subplots(figsize=(10, 4), constrained_layout=True)
#
ax.plot(ep_data_df_subset3.index, ep_data_df_subset3["P el sc [kW]"], label="P el sc [kW]", linewidth=2)
ax.plot(ep_data_df_subset3.index, ep_data_df_subset3["P el contr [kW]"], label="P el contr [kW]", linewidth=2)
#
# Fill the area between the demand and the contractual limit:
ax.fill_between(ep_data_df_subset3.index, ep_data_df_subset3["P el sc [kW]"], ep_data_df_subset3["P el contr [kW]"],
    where=(ep_data_df_subset3["P el contr [kW]"] > ep_data_df_subset3["P el sc [kW]"]),
    color="lightblue", alpha=0.2)
#
ax.plot(ep_data_df_subset3.index, ep_data_df_subset2["P ev [kW]"], label="P ev [kW]", linewidth=2)
#ax.plot(ep_data_df_subset.index, ep_data_df_subset["P pv [kW]"], label="P pv [kW]")
#ax.plot(ep_data_df_subset.index, ep_data_df_subset["P total limit [kW]"], linestyle="--", linewidth=2, label="P total limit [kW]")    # dashed line
#
ax.set_ylabel("P [kW]")
ax.set_ylim(0, 4700)
#ax.set_xlabel("Date-hour")
#
ax.margins(x=0.01, y=0.1)
#
fig.subplots_adjust(bottom=0.2)
#
fig.savefig("min_p_contr.png", dpi=600, bbox_inches="tight")
fig.savefig("min_p_contr.pdf", bbox_inches="tight")
#
plt.show()


#.........................|| PLOTS FOR THE PAPER ||.................................................
# PLOTTING DATAFRAMES:
# (1) Scenario 1 (baseline):
ep_data_df_subset_fig1 = ep_data_df.loc["2025-07-08" : "2025-07-10"]
#
fig, ax = plt.subplots(figsize=(10, 5))
#
#ax.plot(ep_data_df_subset_fig1.index, ep_data_df_subset_fig1["P total limit [kW]"], label="External flexibility", color="green", linestyle="--")
#ax.plot(ep_data_df_subset_fig1.index, ep_data_df_subset_fig1["P el total [kW]"], label="P el total [kW]", color="black")      # total el. demand
#ax.plot(ep_data_df_subset_fig1.index, ep_data_df_subset_fig1["P el sc [kW]"], label="P el sc [kW]", color="brown")             # shopping centre demand
ax.plot(ep_data_df_subset_fig1.index, ep_data_df_subset_fig1["P el sc [kW]"], label="P el sc [kW]", color="blue", linewidth=2)  # shopping centre demand
ax.plot(ep_data_df_subset_fig1.index, ep_data_df_subset_fig1["P el contr [kW]"], label="P el contr [kW]", linestyle="--", color="red", linewidth=2)  # internal flexibility
#ax.plot(ep_data_df_subset_fig1.index, ep_data_df_subset_fig1["P pv [kW]"], label="P pv [kW]", color="yellow")                 # PV (self consumption)
#ax.plot(ep_data_df_subset_fig1.index, ep_data_df_subset_fig1["P grid baseline [kW]"], label="Baseline grid import", color="grey")   # total demand - self consumption
#ax.plot(ep_data_df_subset_fig1.index, ep_data_df_subset_fig1["P grid target [kW]"], label="Requested grid target", color="blue")    # the same as grid baseline, if external flexibility not applied to the demand
ax.set_ylabel("P [kW]")
ax.set_ylim(0, 5200)
#
# ev_label = "with EV charging" if ev_presence == "on" else "without EV charging"                         # title changes depending on the simulation (ex. flex. and EV charging on or off)
# flex_label = f"with {flex_day_period} flexibility" if flex_presence == "on" else "without flexibility"
# ax.set_title(f"Shopping centre demand, {ev_label}, {flex_label}")
# #
# ax.legend(
#     loc="upper center",
#     bbox_to_anchor=(0.5, -0.22),
#     ncol=5,
#     frameon=False
# )
#
fig.subplots_adjust(bottom=0.25)
plt.show()


# (2) Scenario 2 (HDEV charging):
fig, ax = plt.subplots(figsize=(10, 5))
#
#ax.plot(ep_data_df_subset_fig1.index, ep_data_df_subset_fig1["P total limit [kW]"], label="External flexibility", color="green", linestyle="--")
ax.plot(ep_data_df_subset_fig1.index, ep_data_df_subset_fig1["P el total [kW]"], label="P el total [kW]", color="black")      # total el. demand
#ax.plot(ep_data_df_subset_fig1.index, ep_data_df_subset_fig1["P el sc [kW]"], label="P el sc [kW]", color="brown")             # shopping centre demand
ax.plot(ep_data_df_subset_fig1.index, ep_data_df_subset_fig1["P el sc [kW]"], label="P el sc [kW]", color="blue", linewidth=2)  # shopping centre demand
ax.plot(ep_data_df_subset_fig1.index, ep_data_df_subset_fig1["P el contr [kW]"], label="P el contr [kW]", linestyle="--", color="red", linewidth=2)  # internal flexibility
#ax.plot(ep_data_df_subset_fig1.index, ep_data_df_subset_fig1["P pv [kW]"], label="P pv [kW]", color="yellow")                 # PV (self consumption)
#ax.plot(ep_data_df_subset_fig1.index, ep_data_df_subset_fig1["P grid baseline [kW]"], label="Baseline grid import", color="grey")   # total demand - self consumption
#ax.plot(ep_data_df_subset_fig1.index, ep_data_df_subset_fig1["P grid target [kW]"], label="Requested grid target", color="blue")    # the same as grid baseline, if external flexibility not applied to the demand
ax.set_ylabel("P [kW]")
ax.set_ylim(0, 5200)
#
# ev_label = "with EV charging" if ev_presence == "on" else "without EV charging"                         # title changes depending on the simulation (ex. flex. and EV charging on or off)
# flex_label = f"with {flex_day_period} flexibility" if flex_presence == "on" else "without flexibility"
# ax.set_title(f"Shopping centre demand, {ev_label}, {flex_label}")
# #
# ax.legend(
#     loc="upper center",
#     bbox_to_anchor=(0.5, -0.22),
#     ncol=5,
#     frameon=False
# )
#
fig.subplots_adjust(bottom=0.25)
plt.show()


# (3) Scenario 3 (external flexibility):
fig, ax = plt.subplots(figsize=(10, 5))
#
ax.plot(ep_data_df_subset_fig1.index, ep_data_df_subset_fig1["P total limit [kW]"], label="External flexibility", color="green", linestyle="--", linewidth=2)
#ax.plot(ep_data_df_subset_fig1.index, ep_data_df_subset_fig1["P el total [kW]"], label="P el total [kW]", color="black")      # total el. demand
#ax.plot(ep_data_df_subset_fig1.index, ep_data_df_subset_fig1["P el sc [kW]"], label="P el sc [kW]", color="brown")             # shopping centre demand
ax.plot(ep_data_df_subset_fig1.index, ep_data_df_subset_fig1["P el sc [kW]"], label="P el sc [kW]", color="blue", linewidth=2)  # shopping centre demand
ax.plot(ep_data_df_subset_fig1.index, ep_data_df_subset_fig1["P el contr [kW]"], label="P el contr [kW]", linestyle="--", color="red", linewidth=2)  # internal flexibility
#ax.plot(ep_data_df_subset_fig1.index, ep_data_df_subset_fig1["P pv [kW]"], label="P pv [kW]", color="yellow")                 # PV (self consumption)
#ax.plot(ep_data_df_subset_fig1.index, ep_data_df_subset_fig1["P grid baseline [kW]"], label="Baseline grid import", color="grey")   # total demand - self consumption
#ax.plot(ep_data_df_subset_fig1.index, ep_data_df_subset_fig1["P grid target [kW]"], label="Requested grid target", color="blue")    # the same as grid baseline, if external flexibility not applied to the demand
ax.set_ylabel("P [kW]")
ax.set_ylim(0, 5200)
#
# ev_label = "with EV charging" if ev_presence == "on" else "without EV charging"                         # title changes depending on the simulation (ex. flex. and EV charging on or off)
# flex_label = f"with {flex_day_period} flexibility" if flex_presence == "on" else "without flexibility"
# ax.set_title(f"Shopping centre demand, {ev_label}, {flex_label}")
# #
# ax.legend(
#     loc="upper center",
#     bbox_to_anchor=(0.5, -0.22),
#     ncol=5,
#     frameon=False
# )
#
fig.subplots_adjust(bottom=0.25)
plt.show()


# (4) Scenario 4 (HDEV charging + external flexibility):
fig, ax = plt.subplots(figsize=(10, 5))
#
ax.plot(ep_data_df_subset_fig1.index, ep_data_df_subset_fig1["P total limit [kW]"], label="External flexibility", color="green", linestyle="--", linewidth=2)
ax.plot(ep_data_df_subset_fig1.index, ep_data_df_subset_fig1["P el total [kW]"], label="P el total [kW]", color="black")      # total el. demand
#ax.plot(ep_data_df_subset_fig1.index, ep_data_df_subset_fig1["P el sc [kW]"], label="P el sc [kW]", color="brown")             # shopping centre demand
ax.plot(ep_data_df_subset_fig1.index, ep_data_df_subset_fig1["P el sc [kW]"], label="P el sc [kW]", color="blue", linewidth=2)  # shopping centre demand
ax.plot(ep_data_df_subset_fig1.index, ep_data_df_subset_fig1["P el contr [kW]"], label="P el contr [kW]", linestyle="--", color="red", linewidth=2)  # internal flexibility
#ax.plot(ep_data_df_subset_fig1.index, ep_data_df_subset_fig1["P pv [kW]"], label="P pv [kW]", color="yellow")                 # PV (self consumption)
#ax.plot(ep_data_df_subset_fig1.index, ep_data_df_subset_fig1["P grid baseline [kW]"], label="Baseline grid import", color="grey")   # total demand - self consumption
#ax.plot(ep_data_df_subset_fig1.index, ep_data_df_subset_fig1["P grid target [kW]"], label="Requested grid target", color="blue")    # the same as grid baseline, if external flexibility not applied to the demand
ax.set_ylabel("P [kW]")
ax.set_ylim(0, 5200)
#
# ev_label = "with EV charging" if ev_presence == "on" else "without EV charging"                         # title changes depending on the simulation (ex. flex. and EV charging on or off)
# flex_label = f"with {flex_day_period} flexibility" if flex_presence == "on" else "without flexibility"
# ax.set_title(f"Shopping centre demand, {ev_label}, {flex_label}")
# #
# ax.legend(
#     loc="upper center",
#     bbox_to_anchor=(0.5, -0.22),
#     ncol=5,
#     frameon=False
# )
#
fig.subplots_adjust(bottom=0.25)
plt.show()


print("THE END")