.. _heat_pump_element:

=============
Heat Pump
=============

.. seealso::
    :ref:`Unit Systems and Conventions <conventions>`

.. note::
    A heat pump consists of an element and a controller. The element defines its physical parameters,
    while the controller governs the operational logic.

    The create_controlled function creates both and connects them.

Create Controlled Function
=============================

.. autofunction:: pandaprosumer.create_controlled_heat_pump

Controller
===========

.. figure:: ../elements/controller_pics/heat_pump_controller.png
    :width: 50em
    :alt: Heat Pump Controller logic
    :align: center


.. raw:: html

   <br>


Input Static Data
--------------------

.. csv-table::
    :header: "Parameter", "Description", "Unit"

    "name", "A custom name for this heat pump", "N/A"
    "delta_t_evap_c", "Constant temperature difference at the evaporator", "Degree Celsius"
    "carnot_efficiency", "Carnot efficiency, usually between 0.4-0.6, used to simplify the calculation of the heat pump COP", "N/A"
    "pinch_c", "Minimum temperature difference between the heat pump and the heat source/sink (pinch temperature)", "Degree Celsius"
    "delta_t_hot_default_c", "Default temperature difference between condenser outlet and inlet on the hot side", "Degree Celsius"
    "max_p_comp_kw", "Maximum power of the compressor", "kW"
    "min_p_comp_kw", "Minimum working power of the compressor", "kW"
    "max_ramp_up_kw_per_s", "Maximum ramp-up rate of electrical power", "kW/s"
    "max_ramp_down_kw_per_s", "Maximum ramp-down rate of electrical power", "kW/s"
    "max_t_cond_out_c", "Maximum condenser outlet temperature", "Degree Celsius"
    "max_cop", "Maximum COP", "N/A"
    "min_on_time_s", "Minimum running time of the compressor. Once started, the heat pump cannot stop before it has run for this duration: until then it runs at least at ``min_p_comp_kw``. Requires a positive ``min_p_comp_kw``. See :ref:`heat_pump_min_on_off_time`.", "s"
    "min_off_time_s", "Minimum stop time of the compressor. Once stopped, the heat pump cannot restart before it has been stopped for this duration: until then it exchanges no heat, whatever the demand. See :ref:`heat_pump_min_on_off_time`.", "s"
    "cond_fluid", "Fluid at the condenser. If None, the prosumer’s fluid will be used", "N/A"
    "evap_fluid", "Fluid at the evaporator. If None, the prosumer’s fluid will be used", "N/A"
    "mode", "COP calculation mode. Options: 'carnot' (default) or 'lorenz'", "str", "'carnot' or 'lorenz'", "No"
    "overflow_strategy", "How to dispatch surplus mass flow to responders when the heat pump is clamped to ``min_p_comp_kw`` but the demand requires a smaller condenser mass flow. ``'dump_proportional'`` (default) splits the surplus across responders in proportion to their requests, closing the energy balance; ``'dump_on_last'`` pushes the surplus onto the last responder at ``t_cond_out_c``; ``'cap'`` drops the surplus and leaves a mismatch between ``q_cond_kw`` and the heat delivered to the responder (an ``EnergyLeakWarning`` is emitted). See :ref:`overflow_strategy`.", "str"
    "evap_boost_k", "Series boost of the evaporator source (default NaN = off). With ``t_evap_in_c`` and ``mdot_evap_source_kg_per_s`` mapped, the unit on the evaporator's fluid input heats the source stream by this much before the evaporator. See :ref:`heat_pump_evaporator_feeds`.", "K"
    "in_service", "True for in_service or False for out of service", "boolean"


Input Time Series
-------------------

.. csv-table::
    :header: "Parameter", "Description", "Unit"

    "t_evap_in_c", "Temperature of the heat source at the inlet of the evaporator.", "Degree Celsius"
    "max_p_comp_kw_setpoint", "Optional cap of the compressor power for the time step; negative or unmapped = no cap.", "kW"
    "mdot_evap_source_kg_per_s", "Optional flow of the source stream whose temperature is ``t_evap_in_c``, used by the series boost (``evap_boost_k``); ignored when unmapped.", "kg/s"


Output Time Series
-------------------

.. csv-table::
    :header: "Parameter", "Description", "Unit"

    "q_cond_kw", "The provided power at the heat pump condenser", "kW"
    "p_comp_kw", "The compressor consumed electrical power", "kW"
    "q_evap_kw", "The extracted power at the heat pump evaporator", "kW"
    "cop", "The operating Coefficient Of Performance", "N/A"
    "mdot_cond_kg_per_s", "The mass flow rate at the condenser of the heat pump", "kg/s"
    "t_cond_in_c", "The input temperature at the condenser of the heat pump (return pipe)", "°C"
    "t_cond_out_c", "The output temperature at the condenser of the heat pump (feed pipe)", "°C"
    "mdot_evap_kg_per_s", "The mass flow rate at the evaporator of the heat pump", "kg/s"
    "t_evap_in_c", "The input temperature at the evaporator of the heat pump (feed pipe)", "°C"
    "t_evap_out_c", "The output temperature at the evaporator of the heat pump (return pipe)", "°C"


Mapping
----------------
The Heat Pump Controller can be mapped using :ref:`FluidMixMapping <FluidMixMapping>`.

- The heat pump can be used as responder for a FluidMix mapping, taking the output from another controller as its input

- The following outputs are mapped:

  - ``mdot_kg_per_s``
  - ``t_cond_out_c``


.. note::
    If the heat pump is not mapped as a responder, it is considered to be connected to free air.
    In this case, the input **t_evap_in_c** should be mapped from a timeseries of the ambient air temperature.

Model
=================

.. autoclass:: pandaprosumer.controller.models.heat_pump.HeatPumpController
    :members:


The evaporator of the heat pump should get heat from a District Heating Network or from the ambient air.

The condenser should be connected to downstream elements in the prosumer or to a District Heating Network.

.. figure:: heat_pump.png
    :width: 100em
    :alt: Schematic representation of a thermal-based heat pump
    :align: center

    Schematic representation of a thermal-based heat pump considered by EIFER during modeling (source: own creation)

To understand the thermal-based heat pump model developed by EIFER, it is first necessary to have an overview of the
technologies and parameters involved in the modelling of a heat pump.
Figure 4 offers a schematic representation of a thermal-based heat pump considered by EIFER during modelling.

The thermal-based heat pump modelled includes a compressor, a condenser, an expansion valve, and an evaporator.
In general terms, a heat pump requires a certain amount of power :math:`P_\text{comp}`, it transfers a certain
amount of heat :math:`Q_\text{cond}` to the heat sink, and it absorbs a certain amount of
heat :math:`Q_\text{evap}` from the heat source.

The thermal-based heat pump model developed by EIFER calculates the required heat pump mass flow on the
evaporator (:math:`\dot{m}_\text{evap}`) to produce enough heat (Qcond) to meet the requirements of the network
in terms of temperature increase (:math:`T_{\text{out}_\text{cond}} - T_{\text{in}_\text{cond}}`) with
a given mass flow (:math:`\dot{m}_\text{cond}`).

To do so, a series of parameters are required as a given input from the model developed:

* :math:`T_{\text{out}_\text{cond}}`: target temperature need from the network.
* :math:`T_{\text{in}_\text{cond}}`: return temperature from the network to the considered HP.
* :math:`\dot{m}_\text{cond}`: mass flow in the network, which for simplicity is considered water.
* :math:`T_{\text{in}_\text{evap}}`: temperature of the heat source at the inlet of the evaporator.
* :math:`\Delta T_\text{evap}`: it is the temperature difference between the inlet and outlet of the evaporator on the heat source side.
* :math:`Pinch`: it is a small temperature difference, usually in between 5-10 K, to account for
  temperature difference between the heat pump side and the heat source (or heat sink) side.
* :math:`\eta_\text{C}`: Carnot efficiency, usually between 0.4-0.6, used to simplify the calculation of the heat pump COP
* :math:`T_{\text{out}_{\text{cond}_\text{max}}}`: it is the maximum temperature that can be achieved at the outlet
  of the condenser on the heat sink side, it is usually given from the HP manufacturer and it depends on the refrigerant chosen.

Then, the calculation steps modelled follow the equations presented below:

1.	The first step is to calculate the condenser thermal demand :math:`Q_\text{cond}`, meaning the thermal need from the network

.. math::
    :nowrap:

    \begin{align*}
        Q_\text{cond} &= \dot{m}_\text{cond} * Cp_\text{cond} * (T_{\text{out}_\text{cond}} - T_{\text{in}_\text{cond}})  \\
    \end{align*}

Where :math:`Cp_\text{cond}` is the specific heat capacity at constant pressure of the fluid used in the heat network,
which is usually water

2. Then the temperature at the outlet of the evaporator is calculated (:math:`T_{\text{out}_\text{evap}}`)

.. math::
    :nowrap:

    \begin{align*}
        T_{\text{out}_\text{evap}} &= T_{\text{in}_\text{evap}} + \Delta T_\text{evap}  \\
    \end{align*}

3. Thanks to step n°2 it is possible to calculate the Carnot COP (:math:`COP_\text{C}`)

.. math::
    :nowrap:

    \begin{align*}
        COP_\text{C} &= \frac{T_{\text{out}_\text{cond}} + T_\text{pinch} + 273.15\text{K}}{T_{\text{out}_\text{cond}} - T_{\text{in}_\text{evap}}}  \\
    \end{align*}

4. Which allows a simplified calculation of the heat pump COP (:math:`COP_\text{HP}`)

.. math::
    :nowrap:

    \begin{align*}
        COP_\text{HP} &= \eta_\text{C} *  COP_\text{C} \\
    \end{align*}

5. The required electrical power :math:`P_\text{comp}` to provide :math:`Q_\text{cond}` is also calculated

.. math::
    :nowrap:

    \begin{align*}
        P_\text{comp} &= \frac{Q_\text{comp}}{COP_\text{HP}}  \\
    \end{align*}

6. From which it is possible to derive the heat required from the heat source :math:`Q_\text{evap}`

.. math::
    :nowrap:

    \begin{align*}
        Q_\text{evap} &= Q_\text{cond} - P_\text{comp}  \\
    \end{align*}

7. And finally the mass flow :math:`\dot{m}_\text{evap}` needed at the evaporator for the HP to provide the
   required :math:`Q_\text{cond}`
   Where :math:`Cp_\text{evap}` is the specific heat capacity at constant pressure of the fluid used in the heat sink

.. math::
    :nowrap:

    \begin{align*}
        \dot{m}_\text{evap} &= \frac{Q_\text{evap}}{Cp_\text{evap} * \Delta T_\text{evap}}  \\
    \end{align*}

8. It is important to check that the temperature at the outlet of the condenser is not above the maximum temperature
   achievable from the considered HP with the given refrigerant, otherwise that means that the maximum heat that can be
   provided to the network is lower than the requirement

.. math::
    :nowrap:

    \begin{align*}
        \text{if}\ T_{\text{out}_\text{cond}} > T_{\text{out}_{\text{cond}_\text{max}}}\
        \text{then}\ Q_\text{cond} &= \dot{m}_\text{cond} * Cp_\text{cond} * (T_{\text{out}_{\text{cond}_\text{max}}} - T_{\text{in}_\text{cond}})  \\
    \end{align*}

    The COP and power consumption are then recalculated based on the new :math:`Q_\text{cond}`.

9.  If the COP is higher than the maximum COP of the HP, the power consumption is set to the maximum power, 
    :math:`T_{\text{out}_\text{cond}}` is also recalculated based on the maximum COP.

10. If the power consumption is higher than the maximum power of the HP, :math:`\dot{m}_\text{cond}` is
    recalculated so that the power consumption is set to the maximum power.

.. math::
    :nowrap:

    \begin{align*}
        \text{if}\ P_\text{comp} > P_{\text{comp}_\text{max}}\
        \text{then}\ \dot{m}_\text{cond} &= \frac{P_{\text{comp}_\text{max}} * COP_\text{HP}}{Cp_\text{cond} * (T_{\text{out}_\text{cond}} - T_{\text{in}_\text{cond}})}  \\
    \end{align*}

11.  If the power consumption is lower than the minimum power of the HP, the heat pump is considered off and
     the power consumption is set to zero,

.. note::
    **Limitations of the model:**

    * Assume a constant :math:`\Delta T_\text{evap}`

    * Assume a constant :math:`\eta_\text{C}`

    * The model does not account for dynamic effects such as thermal inertia or transient behavior.

    * The model assumes ideal behavior and does not include efficiency losses due to real-world factors like friction or heat loss.

Edge Cases and Error Handling
------------------------------

The heat pump model includes several edge case handling mechanisms:

1. **Ramp Up/Down Constraints**: The model has the option to enforce maximum ramp-up and ramp-down rates for the compressor power to simulate realistic operational constraints.

2. **Temperature Limits**: The model checks and enforces maximum condenser outlet temperature limits to stay in realistic ranges.

3. **COP Limits**: The model enforces maximum COP limits to ensure realistic performance characteristics.

4. **Power Limits**: The model enforces both minimum and maximum power limits for the compressor. The option to add a minimum power ensures a simulation operating closer to real systems contraints.

5. **Mass Flow Constraints**: The model handles cases where the evaporator mass flow differs from the required mass flow by implementing bypass logic (to handle any extra mass flow at the evaporator) or recalculating the heat demand (if the available mass flow at the evaporator is not enough for the heat pump to satisfy the demand).

6. **Shutdown Conditions**: The model properly handles shutdown conditions when there is no demand on the condenser or when operational limits are exceeded.

.. _heat_pump_evaporator_feeds:

Evaporator Feeds: Source, Unit, Cascade and Series Boost
--------------------------------------------------------

The evaporator can be fed in three ways:

- **A source only** (``t_evap_in_c`` mapped, or a source fluid on the evaporator's FluidMix input): the source
  stream gives up heat to the evaporator.
- **A unit only** (a boiler, a storage, another heat pump's condenser, ... mapped with a FluidMix mapping on the
  evaporator): a closed loop. The heat pump asks the unit for ``t_feed_demand - delta_t_hot_default_c`` at the first
  pass of a time step, then for the state of its evaporator, and gives back the water cooled by ``delta_t_evap_c``.
  ``delta_t_hot_default_c`` must leave a lift: on a 85 degC demand, 5 K asks for 80 degC and the heat pump stays off,
  45 K asks for 40 degC. Two heat pumps chained this way make a **cascade**: the first one's condenser target is
  the second one's evaporator target.
- **A source and a unit in series** (``evap_boost_k`` set, ``t_evap_in_c`` and ``mdot_evap_source_kg_per_s``
  mapped, a unit on the evaporator's FluidMix input): the source stream flows through the unit, then through the
  evaporator. At every time step the heat pump asks the unit to heat the source stream from ``t_evap_in_c`` to
  ``t_evap_in_c + evap_boost_k`` (no flow when the condenser has no demand); the unit's return is the source
  stream at ``t_evap_in_c``. The evaporator runs on what the unit delivered, mixed with the unheated rest of the
  source stream when the unit delivered less (an idle unit, a boiler at its limit), and the whole stream leaves at
  the evaporator outlet. The warning about a fluid shadowing ``t_evap_in_c`` is not emitted in this mode.

.. _heat_pump_min_on_off_time:

Minimum Running and Stop Times
------------------------------

``min_on_time_s`` and ``min_off_time_s`` work as for the gas boiler (see :ref:`gas_boiler_min_on_off_time`),
the heat pump running when its compressor consumes power (:math:`P_\text{comp} > 0`).

- **Minimum running time**: when the demand drops to zero, the compressor is held at ``min_p_comp_kw`` with the
  condenser temperature lift of the previous time step, the surplus heat being dispatched according to
  ``overflow_strategy``. Without any lift between the evaporator inlet and the condenser outlet, it stops anyway.
- **Minimum stop time**: the heat pump exchanges no heat and consumes no electricity, whatever the demand.
