from dataclasses import dataclass, field
from typing import List
from pandaprosumer.element.element_toolbox import enforce_types


@enforce_types
@dataclass
class StratifiedHeatStorageControllerData:
    """
    Data class for stratified heat storage controller.

    Attributes
    ----------
    element_index : List[int]
        List of element indices.
    element_name : str
        Name of the element.
    period_index : int, optional
        Index of the period, default is None.
    input_columns : List[str]
        List of input column names. Both inputs are optional external dispatch
        setpoints (e.g. an optimised schedule mapped as a time series).
        NaN (not mapped) or a negative value means "no setpoint":
        the storage's own charge/discharge logic applies for that timestep.
        ``0.0`` is a setpoint (force no charge / no discharge).

        **mdot_charge_setpoint_kg_per_s** - Imposed charge mass flow. Clamped to the
        mass flow actually received from upstream and ignored when the tank is full
        [kg/s].

        **mdot_discharge_setpoint_kg_per_s** - Imposed discharge mass flow through the
        ``discharge_out`` connection (the top by default). Clamped to zero when that layer
        is not warmer than the demand return temperature [kg/s].

    result_columns : List[str]
        List of result column names. Four flows are reported (received, charge,
        discharge, delivered); each as (mdot, t_in, t_out, q):

        **mdot_received_kg_per_s / t_received_in_c / t_received_out_c / q_received_kw** -
        Fluid received from upstream initiators (e.g. a heat pump) and the heat absorbed
        from that fluid by the storage [kg/s, °C, °C, kW].

        **mdot_charge_kg_per_s / t_charge_in_c / t_charge_out_c / q_charge_kw** -
        Portion of the received fluid that charges the storage (rest is bypass to
        delivered). ``t_charge_in_c`` is the storage inlet temperature (same as
        ``t_received_in_c``), ``t_charge_out_c`` is the bottom-of-storage extraction
        temperature [kg/s, °C, °C, kW].

        **mdot_discharge_kg_per_s / t_discharge_in_c / t_discharge_out_c / q_discharge_kw** -
        Fluid drawn through the ``discharge_out`` connection (the top by default) to satisfy
        demand. ``t_discharge_in_c`` is the return temperature from downstream,
        ``t_discharge_out_c`` the mean temperature of the water drawn [kg/s, °C, °C, kW].

        **mdot_delivered_kg_per_s / t_delivered_in_c / t_delivered_out_c / q_delivered_kw** -
        Total fluid sent to downstream demand (discharge + bypass mixed). ``t_delivered_in_c``
        is the return temperature from downstream [kg/s, °C, °C, kW].

        **e_stored_kwh** - The heat stored in every layer compared to the initial state (negative
        when the tank is colder than it started) [kWh]

        **e_usable_kwh** - The heat the demand can still draw: the layers not colder than
        ``min_useful_temp_c`` (minus ``MIN_USEFUL_MARGIN_K``), above the demand's return [kWh]

        **t_mean_c** - Mean temperature of the tank at the end of the step: the mass-weighted mean of the
        layer temperatures [°C]

    """
    element_index: List[int]
    element_name: str = 'stratified_heat_storage'
    period_index: int = None
    input_columns: List[str] = field(default_factory=lambda: ["mdot_charge_setpoint_kg_per_s",
                                                              "mdot_discharge_setpoint_kg_per_s"])
    result_columns: List[str] = field(default_factory=lambda: [
        "mdot_received_kg_per_s", "t_received_in_c", "t_received_out_c", "q_received_kw",
        "mdot_charge_kg_per_s", "t_charge_in_c", "t_charge_out_c", "q_charge_kw",
        "mdot_discharge_kg_per_s", "t_discharge_in_c", "t_discharge_out_c", "q_discharge_kw",
        "mdot_delivered_kg_per_s", "t_delivered_in_c", "t_delivered_out_c", "q_delivered_kw",
        "e_stored_kwh", "e_usable_kwh",
        "t_mean_c",
    ])
