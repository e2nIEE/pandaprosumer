# -*- coding: utf-8 -*-
"""
ENERGY PAPER

mkeber (09-11-2026)

HEATING DATA MANAGEMENT

::::::::::::::::::::::::::::::::::::::

Input data for the pandaprosumer model:

    - Data is in the 'energy_paper_heating_space_water.xlsx' file

    - Relevant columns for model testing:

        - dQ space heating [kW] ---> heat flow time series for space heating

        - dQ sanitary water heating [kW] ---> heat flow time series for heating of sanitary water

"""

# ESSENTIAL IMPORTS ---> don't change
import os
#os.environ["KMP_DUPLICATE_LIB_OK"] = "TRUE"                                                         # OpenMP runtime conflict--->temp solution

import pandas as pd
import matplotlib.pyplot as plt
import numpy as np

# Kernel path ---> check; not important ---> can be removed
#import sys
#print(sys.executable)


# SETTING THE PATH TO THE PANDAPROSUMER SOURCE ---> change to your setup or remove
from pathlib import Path
import sys

heating_demand_data_dir = Path(__file__).resolve().parent                                           # current (results) directory
main_dir = heating_demand_data_dir.parent                                                           # tutorials_extended directory

sys.path.insert(0, str(main_dir))                                                                   # adding the tutorials_extended directory to Python's import path


#===================================================================================================
# READING DATA - HEATING
#===================================================================================================
heating_demand_file = heating_demand_data_dir / "energy_paper_heating_space_water.xlsx"

if not heating_demand_data_dir.exists():
    raise FileNotFoundError(f"Excel file not found: {heating_demand_file}")


# Reading data from a file and saving it in a dataframe:
heating_demand_data_df = pd.read_excel(heating_demand_file, index_col=0)


#===================================================================================================
# HEATING SUMS - ORIGINAL DATA - ANNUAL, MONTHLY
#===================================================================================================
heating_demand_space_total_ann_kwh = heating_demand_data_df["dQ space [kW]"].sum()                  # space heating

heating_demand_water_total_ann_kwh = heating_demand_data_df["dQ sanitary water [kW]"].sum()         # sanitary water heating

heating_demand_total_ann_kwh = heating_demand_space_total_ann_kwh + heating_demand_water_total_ann_kwh   # total annual heat demand


# Monthly demand:
heating_demand_monthly_df = heating_demand_data_df.resample('ME').sum()


#===================================================================================================
# HEATING SUMS - CHP DATA - ANNUAL, MONTHLY
#===================================================================================================
#
# TO BE INCLUDED ONCE THE PANDAPROSUMER MODEL BECOMES AVAILABLE
# PLACEHOLDER FOR DATA
#                                     Jan    Feb    Mar    Apr    May    Jun    Jul    Aug    Sep    Oct    Nov    Dec
heating_chp_wasteheat_monthly_kwh = [75000, 70000, 50000, 20000, 10000, 10000, 10000, 10000, 12000, 20000, 50000, 70000]


#===================================================================================================
# PLOTTING
#===================================================================================================
# # Monthly heat demand:
# plt.figure(figsize=(12, 6))

# plt.bar(
#     heating_demand_monthly_df.index.strftime('%B'),
#     heating_demand_monthly_df["dQ space [kW]"],
#     label="Space heating",
#     color="steelblue"
# )
# #
# plt.bar(
#     heating_demand_monthly_df.index.strftime('%B'),
#     heating_demand_monthly_df["dQ sanitary water [kW]"],
#     bottom=heating_demand_monthly_df["dQ space [kW]"],
#     label="Sanitary water heating",
#     color="orange"
# )
# #
# plt.xlabel("Month")
# plt.ylabel("$\dot{Q}_{DEMAND}$ [kWh]")
# #plt.title("Monthly Heat Demand")
# #
# plt.legend()
# plt.grid(axis="y", linestyle="--", alpha=0.5)
# plt.xticks(rotation=45)
# #
# plt.tight_layout()
# plt.show()

#...................................................................................................
fig, ax = plt.subplots(figsize=(12, 6))
#
# Bar positions
x = np.arange(len(heating_demand_monthly_df))
width = 0.35
#
# LEFT BAR: Space heating + sanitary water heating
ax.bar(
    x - width/2,
    heating_demand_monthly_df["dQ space [kW]"],
    width,
    label="Space heating",
    color="steelblue",
    edgecolor="black"
)
#
ax.bar(
    x - width/2,
    heating_demand_monthly_df["dQ sanitary water [kW]"],
    width,
    bottom=heating_demand_monthly_df["dQ space [kW]"],
    label="Sanitary water heating",
    color="orange",
    edgecolor="black"
)
#
# RIGHT BAR: CHP waste heat
ax.bar(
    x + width/2,
    #heating_demand_monthly_df["dQ sanitary water [kW]"],
    heating_chp_wasteheat_monthly_kwh,
    width,
    color="gray",
    edgecolor="black",
    label="CHP waste heat - !!! PLACEHOLDER !!!"
)
#
# Formatting
#ax.set_xlabel("Month")
ax.set_ylabel("Heat demand $Q_{SC}$ [kWh]")
#ax.set_title("Monthly Heat Demand - 2025")
#
ax.set_xticks(x)
ax.set_xticklabels(heating_demand_monthly_df.index.strftime('%B'))
#
ax.legend()
ax.grid(axis="y", linestyle="--", alpha=0.4)
#
plt.tight_layout()
plt.show()
