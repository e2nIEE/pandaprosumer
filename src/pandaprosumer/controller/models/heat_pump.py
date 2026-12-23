"""
Module containing the HeatPumpController class.
"""

import numpy as np
from math import log
from warnings import warn

from pandapipes import call_lib

from pandaprosumer.mapping.fluid_mix import FluidMixMapping
from pandaprosumer.constants import CELSIUS_TO_K, TEMPERATURE_CONVERGENCE_THRESHOLD_C, MAX_RERUN
from pandaprosumer.controller.base import BasicProsumerController
from pandaprosumer.controller.return_temperature import ReturnTemperatureSolver
from pandaprosumer.controller.min_on_off_time import MinOnOffTimeMixin
from pandaprosumer.controller.power_cap import _capped, _setpoint
from pandaprosumer.library.fluid_mixing import mix_temperature_c


class ShadowedInputWarning(UserWarning):
    """A heat pump's evaporator receives both a fluid and a mapped ``t_evap_in_c``: the fluid wins."""


class HeatPumpController(MinOnOffTimeMixin, BasicProsumerController):
    """
    Controller for heat pumps.

    :param prosumer: The prosumer object
    :param heat_pump_object: The heat pump object
    :param order: The order of the controller
    :param level: The level of the controller
    :param in_service: The in-service status of the controller
    :param index: The index of the controller
    :param kwargs: Additional keyword arguments
    """

    # The heat pump is running when its compressor consumes power
    _on_off_result_key = 'p_comp_kw'

    def name_class(self):
        return "heat_pump_controller"

    def __init__(self, prosumer, heat_pump_object, order, level, in_service=True, index=None, name=None, **kwargs):
        """
        Initializes the HeatPumpController.
        """
        super().__init__(prosumer, heat_pump_object, order=order, level=level, in_service=in_service, index=index,
                         name=name, **kwargs)

        cond_fluid = self._get_element_param(prosumer, 'cond_fluid')
        evap_fluid = self._get_element_param(prosumer, 'evap_fluid')
        if cond_fluid and cond_fluid != prosumer.fluid.name:
            self.cond_fluid = call_lib(cond_fluid)
        else:
            self.cond_fluid = prosumer.fluid
        if evap_fluid and evap_fluid != prosumer.fluid.name:
            self.evap_fluid = call_lib(evap_fluid)
        else:
            self.evap_fluid = prosumer.fluid
        # Any pandapipes fluid, a gas such as air included (see test_short_air_evaporator_books_heat_with_the_air_heat_capacity)
        self.t_previous_evap_out_c = np.nan
        self.t_previous_evap_in_c = np.nan
        self.mdot_previous_evap_kg_per_s = np.nan
        
        # Store the previous compressor power for applying ramp up / ramp down speed constraints
        self.p_comp_previous_kw = np.nan
        # Evaporator temperature difference of the previous time step (see _ramp_down)
        self.delta_t_evap_previous_c = np.nan
        # Whether the ShadowedInputWarning was already emitted (once per controller, not once per step)
        self._warned_shadowed_t_evap_in = False
        # The source stream of the series boost during the current control step (see _series_boost), or None
        self._boost_stream = None

        self._check_min_on_time(prosumer, 'min_p_comp_kw')

    def _series_boost(self, prosumer):
        """
        The source stream of the series boost, ``(t_source_c, mdot_source_kg_per_s, boost_k)``, or None when the
        boost is off.

        The boost is on when the element's ``evap_boost_k`` is set and both the source temperature
        (``t_evap_in_c``) and its flow (``mdot_evap_source_kg_per_s``) are mapped: the source stream flows through
        the unit on the evaporator's fluid input, which raises it by ``evap_boost_k``, then through the evaporator.
        """
        boost_k = self._get_element_param(prosumer, 'evap_boost_k')
        try:
            boost_k = float(boost_k)
        except (TypeError, ValueError):
            return None
        if not np.isfinite(boost_k):
            return None
        t_source_c = self._get_input("t_evap_in_c")
        mdot_source_kg_per_s = self._source_flow_kg_per_s()
        if np.isnan(t_source_c) or np.isnan(mdot_source_kg_per_s):
            return None
        self._check(mdot_source_kg_per_s >= 0, f"mdot_evap_source_kg_per_s is negative ({mdot_source_kg_per_s})",
                    prosumer)
        return float(t_source_c), mdot_source_kg_per_s, boost_k

    def _source_flow_kg_per_s(self):
        """The mapped ``mdot_evap_source_kg_per_s`` input, NaN when unmapped (or not declared, or inputs set
        narrower than declared, as model tests do)."""
        if "mdot_evap_source_kg_per_s" not in self.input_columns:
            return np.nan
        try:
            return float(self._get_input("mdot_evap_source_kg_per_s"))
        except (TypeError, ValueError, IndexError):
            return np.nan

    def _unit_stream(self):
        """``(t_c, mdot_kg_per_s)`` the unit on the evaporator's fluid input delivered: no flow when it delivered
        nothing (an idle or out of service unit)."""
        t_unit_c = self.input_mass_flow_with_temp[FluidMixMapping.TEMPERATURE_KEY]
        mdot_unit_kg_per_s = self.input_mass_flow_with_temp[FluidMixMapping.MASS_FLOW_KEY]
        if np.isnan(t_unit_c) or np.isnan(mdot_unit_kg_per_s) or mdot_unit_kg_per_s <= 0:
            return np.nan, 0.
        return float(t_unit_c), float(mdot_unit_kg_per_s)

    def _boosted_inlet(self):
        """
        ``(t_c, mdot_kg_per_s)`` at the evaporator inlet in series boost mode: what the unit delivered, mixed with
        the rest of the source stream, unheated (all of it when the unit delivered nothing).
        """
        t_source_c, mdot_source_kg_per_s, _ = self._boost_stream
        t_unit_c, mdot_unit_kg_per_s = self._unit_stream()
        mdot_rest_kg_per_s = max(mdot_source_kg_per_s - mdot_unit_kg_per_s, 0.)
        if mdot_unit_kg_per_s <= 0:
            return t_source_c, mdot_rest_kg_per_s
        t_inlet_c = mix_temperature_c(self.evap_fluid, [mdot_unit_kg_per_s, mdot_rest_kg_per_s],
                                      [t_unit_c, t_source_c], t_ref_c=t_source_c)
        return t_inlet_c, mdot_unit_kg_per_s + mdot_rest_kg_per_s

    @property
    def _t_evap_in_c(self):
        if self._boost_stream is not None:
            return self._boosted_inlet()[0]
        if not np.isnan(self.input_mass_flow_with_temp[FluidMixMapping.TEMPERATURE_KEY]):
            return self.input_mass_flow_with_temp[FluidMixMapping.TEMPERATURE_KEY]
        else:
            return self._get_input("t_evap_in_c")

    def _warn_if_t_evap_in_shadowed(self):
        """
        Warn (once) when both the evaporator fluid and the mapped ``t_evap_in_c`` input are set: the
        fluid's temperature wins and the mapped value is ignored. A ``t_evap_in_c`` given as a static
        element parameter is not reported - it is a default, not a conflicting mapping.
        """
        if self._warned_shadowed_t_evap_in or self._boost_stream is not None:
            # In series boost mode the fluid is the source stream heated by the unit: both are intended
            return
        t_fluid_c = self.input_mass_flow_with_temp[FluidMixMapping.TEMPERATURE_KEY]
        t_mapped_c = self._get_input("t_evap_in_c")
        if np.isnan(t_fluid_c) or np.isnan(t_mapped_c):
            return
        self._warned_shadowed_t_evap_in = True
        warn(
            (f"{self.name_class()} '{self.name}' at timestep {self.time}: t_evap_in_c is ignored, the evaporator "
             f"fluid ({t_fluid_c:.2f} C) takes precedence over the mapped value ({t_mapped_c:.2f} C)."),
            ShadowedInputWarning,
            stacklevel=2,
        )

    @property
    def _mdot_evap_in_kg_per_s(self):
        if self._boost_stream is not None:
            return self._boosted_inlet()[1]
        if not np.isnan(self.input_mass_flow_with_temp[FluidMixMapping.MASS_FLOW_KEY]):
            return self.input_mass_flow_with_temp[FluidMixMapping.MASS_FLOW_KEY]
        else:
            return np.nan

    def _t_m_to_receive_init(self, prosumer):
        """
        Return the expected received Feed temperature, return temperature and mass flow in °C and kg/s

        :param prosumer: The prosumer object
        :return: A Tuple (Feed temperature, return temperature and mass flow)
        """
        t_feed_demand_c, t_return_demand_c, mdot_demand_kg_per_s = self.t_m_to_deliver(prosumer)
        boost_stream = self._series_boost(prosumer)
        if boost_stream is not None:
            # Series boost: at every step, ask the unit to heat the source stream by the boost (nothing when the
            # condenser has no demand). Its return is the source stream, whatever the evaporator does with it
            t_source_c, mdot_source_kg_per_s, boost_k = boost_stream
            if not np.sum(mdot_demand_kg_per_s) > 0:
                mdot_source_kg_per_s = 0.
            return t_source_c + boost_k, t_source_c, mdot_source_kg_per_s
        if not np.isnan(self.t_previous_evap_out_c):
            return self.t_previous_evap_in_c, self.t_previous_evap_out_c, self.mdot_previous_evap_kg_per_s
        else:
            delta_t_hot_default_c = self._get_element_param(prosumer, 'delta_t_hot_default_c')
            return self.t_m_to_receive_for_t(prosumer, t_feed_demand_c - delta_t_hot_default_c)

    def t_m_to_receive_for_t(self, prosumer, t_feed_c):
        """
        For a given feed temperature in °C, calculate the required feed mass flow and the expected return temperature
        if this feed temperature is provided.

        :param prosumer: The prosumer object
        :param t_feed_c: The feed temperature
        :return: A Tuple (Feed temperature, return temperature and mass flow)
        """
        t_cond_out_required_c, t_cond_in_required_c, mdot_tab_required_kg_per_s = self.t_m_to_deliver(prosumer)
        mdot_cond_required_kg_per_s = np.sum(mdot_tab_required_kg_per_s)
        if mdot_cond_required_kg_per_s == 0:
            return t_cond_out_required_c, t_cond_in_required_c, 0
        pinch_c = self._get_element_param(prosumer, 'pinch_c')


        (q_cond_kw, p_comp_kw, q_evap_kw, cop_hp,
         mdot_cond_kg_per_s, t_cond_in_c, t_cond_out_c,
         mdot_evap_kg_per_s, t_evap_in_c, t_evap_out_c) = self._calculate_heat_pump(prosumer,
                                                                                    mdot_cond_required_kg_per_s,
                                                                                    t_cond_out_required_c,
                                                                                    t_cond_in_required_c,
                                                                                    t_feed_c,
                                                                                    pinch_c)
        if not np.isnan(self.t_previous_evap_out_c):
            return self.t_previous_evap_in_c, self.t_previous_evap_out_c, self.mdot_previous_evap_kg_per_s
        return t_feed_c, t_evap_out_c, mdot_evap_kg_per_s
    
    def _ramp_down(self, prosumer, t_cond_out_c, t_cond_in_c, t_evap_in_c, carnot_efficiency, default_delta_t_evap_c, max_decrease, pinch_c):
         # Need to ramp down gradually - maintain proportional operation
        p_comp_kw = max(0, self.p_comp_previous_kw - max_decrease)

        # Calculate operating percentage compared to previous state
        operating_ratio = p_comp_kw / self.p_comp_previous_kw

        # Maintain proportional temperatures (percentage of the previous time step's delta, stored with its
        # compressor power once converged: the t_previous_evap_* values are only the state of the rerun loop)
        if self.delta_t_evap_previous_c > 0.1:
            delta_t_evap_c = self.delta_t_evap_previous_c * operating_ratio
            t_evap_out_c = t_evap_in_c - delta_t_evap_c
        else:
            # Fallback: use default delta_t_evap_c
            delta_t_evap_c = default_delta_t_evap_c
            t_evap_out_c = t_evap_in_c - delta_t_evap_c * operating_ratio

        # Use proportional COP from previous calculation (stored in last_result)
        if hasattr(self, 'last_result') and 'cop_hp' in self.last_result:
            cop_hp = self.last_result['cop_hp']
        else:
            # Fallback: calculate basic COP
            cop_carnot = (t_cond_in_c + CELSIUS_TO_K) / max(1, (t_cond_in_c - t_evap_in_c))
            cop_hp = carnot_efficiency * cop_carnot

        # Recalculate heat flows
        q_cond_kw = p_comp_kw * cop_hp
        q_evap_kw = q_cond_kw - p_comp_kw

        # Maintain proportional condenser delta T
        if t_cond_out_c - t_cond_in_c > 1e-3:
            delta_t_cond = (t_cond_out_c - t_cond_in_c) * operating_ratio
        else:
            delta_t_cond_previous_c = self.last_result.get('t_cond_out_c', np.nan) - self.last_result.get('t_cond_in_c', np.nan)
            delta_t_cond = delta_t_cond_previous_c
            t_cond_out_c = t_cond_in_c + delta_t_cond
            cp_cond_kj_per_kgk = self.cond_fluid.get_heat_capacity(CELSIUS_TO_K + (t_cond_out_c + t_cond_in_c) / 2) / 1000
            mdot_cond_kg_per_s = q_cond_kw / (cp_cond_kj_per_kgk * delta_t_cond) if delta_t_cond > 0.1 else 0
            return self._calculate_heat_pump(prosumer,
                                             mdot_cond_kg_per_s,
                                             t_cond_out_c,
                                             t_cond_in_c,
                                             t_evap_in_c,
                                             pinch_c)
        t_cond_out_c = t_cond_in_c + delta_t_cond

        # Calculate mass flows
        cp_cond_kj_per_kgk = self.cond_fluid.get_heat_capacity(CELSIUS_TO_K + (t_cond_out_c + t_cond_in_c) / 2) / 1000
        mdot_cond_kg_per_s = q_cond_kw / (cp_cond_kj_per_kgk * delta_t_cond) if delta_t_cond > 0.1 else 0

        cp_evap_kj_per_kgk = self.evap_fluid.get_heat_capacity(CELSIUS_TO_K + (t_evap_in_c + t_evap_out_c) / 2) / 1000
        mdot_evap_kg_per_s = q_evap_kw / (cp_evap_kj_per_kgk * delta_t_evap_c) if delta_t_evap_c > 0.1 else 0

        return (q_cond_kw, p_comp_kw, q_evap_kw, cop_hp,
                mdot_cond_kg_per_s, t_cond_in_c, t_cond_out_c,
                mdot_evap_kg_per_s, t_evap_in_c, t_evap_out_c)

    def _cop_mode(self, prosumer):
        """
        The COP calculation mode: 'lorenz' when the parameter is unset (None, NaN or empty), else
        'carnot' or 'lorenz' (case insensitive).
        """
        mode = self._get_element_param(prosumer, 'mode')
        if mode is None or (isinstance(mode, float) and np.isnan(mode)) or str(mode).strip() == '':
            return 'lorenz'
        mode = str(mode).strip().lower()
        if mode not in ('carnot', 'lorenz'):
            raise ValueError(f"Heat pump '{self.name}': unknown COP mode '{mode}', expected 'carnot' or 'lorenz'")
        return mode

    @staticmethod
    def _cop_hp(cop_mode, carnot_efficiency, pinch_c, t_cond_in_c, t_cond_out_c, t_evap_in_c, t_evap_out_c):
        """
        COP of the heat pump for streams with a temperature lift. 'carnot' only sees the condenser outlet
        temperature (plus the pinch); 'lorenz' uses the log-mean temperatures of the condenser and evaporator
        streams, so a colder return raises the COP.
        """
        if cop_mode == 'carnot':
            return carnot_efficiency * (t_cond_out_c + pinch_c + CELSIUS_TO_K) / (t_cond_out_c - t_evap_in_c)
        # Log-mean temperatures in K (the difference is the same in C and K)
        mean_th_k = (t_cond_out_c - t_cond_in_c) / log((t_cond_out_c + CELSIUS_TO_K) / (t_cond_in_c + CELSIUS_TO_K))
        mean_tc_k = (t_evap_in_c - t_evap_out_c) / log((t_evap_in_c + CELSIUS_TO_K) / (t_evap_out_c + CELSIUS_TO_K))
        return carnot_efficiency * mean_th_k / (mean_th_k - mean_tc_k)

    def _calculate_heat_pump(self, prosumer, mdot_cond_kg_per_s, t_cond_out_c, t_cond_in_c, t_evap_in_c, pinch_c):
        """
        Main method for Heat Pump physical calculation during one time step
        COP: Carnot or Lorenz, from the element's 'mode' (default 'lorenz', see _cop_mode)
        FixMe: Check how the out of range cases should be manage (need data ?)
        """
        cp_cond_kj_per_kgk = self.cond_fluid.get_heat_capacity(CELSIUS_TO_K + (t_cond_out_c + t_cond_in_c) / 2) / 1000
        carnot_efficiency = self._get_element_param(prosumer, 'carnot_efficiency')

        # 1. Calculate power of condenser
        q_cond_kw = mdot_cond_kg_per_s * cp_cond_kj_per_kgk * (t_cond_out_c - t_cond_in_c)

        # 2. Calculate temp_out_evap in °C
        t_evap_out_c = t_evap_in_c - self._get_element_param(prosumer, 'delta_t_evap_c')
        cp_evap_kj_per_kgk = self.evap_fluid.get_heat_capacity(CELSIUS_TO_K + (t_evap_in_c + t_evap_out_c) / 2) / 1000

        # Heat pump is off whenever the required temperature lift is non-positive:
        # - t_cond_out_c <= t_cond_in_c: no heat added on the condenser side
        # - t_evap_in_c <= t_evap_out_c: no heat extracted on the evaporator side
        # - t_cond_out_c <= t_evap_in_c: would imply negative Carnot COP (denominator
        #   of (t_cond_out_c + pinch_c + CELSIUS_TO_K) / (t_cond_out_c - t_evap_in_c) <= 0)
        # - in 'lorenz' mode, a condenser log-mean temperature at or below the evaporator's: would
        #   imply a negative Lorenz COP, although the outlet may still be above the source
        #   (e.g. a 40 -> 80 °C stream heated from a 77 °C source)
        cop_mode = self._cop_mode(prosumer)
        no_lift = t_cond_out_c <= t_cond_in_c or t_evap_in_c <= t_evap_out_c or t_cond_out_c <= t_evap_in_c
        if not no_lift and cop_mode == 'lorenz':
            # Log-mean temperatures in K (the difference is the same in C and K)
            mean_th_k = (t_cond_out_c - t_cond_in_c) / log((t_cond_out_c + CELSIUS_TO_K) / (t_cond_in_c + CELSIUS_TO_K))
            mean_tc_k = (t_evap_in_c - t_evap_out_c) / log((t_evap_in_c + CELSIUS_TO_K) / (t_evap_out_c + CELSIUS_TO_K))
            no_lift = mean_th_k <= mean_tc_k
        if no_lift:
            # If there is no demand on the condenser, the Heat Pump is not running
            # We have to take into account ramp down constraints here
            max_ramp_down_kw_per_s = self._get_element_param(prosumer, 'max_ramp_down_kw_per_s')
            if np.isnan(max_ramp_down_kw_per_s):
                max_ramp_down_kw_per_s = None

            if not np.isnan(self.p_comp_previous_kw) and self.p_comp_previous_kw > 0 and max_ramp_down_kw_per_s is not None:
                time_step_s = self.resol
                max_decrease = max_ramp_down_kw_per_s * time_step_s
                delta_p = 0 - self.p_comp_previous_kw

                if delta_p < -max_decrease:
                    # Need to ramp down gradually - maintain proportional operation
                    default_delta_t_evap_c = self._get_element_param(prosumer, 'delta_t_evap_c')
                    return self._ramp_down(prosumer, t_cond_out_c, t_cond_in_c, t_evap_in_c, carnot_efficiency, default_delta_t_evap_c, max_decrease, pinch_c)
                   
            # Complete shutdown (no ramp constraint or already at zero): no condenser flow, so the responders
            # do not get a stream at a temperature the heat pump did not produce
            return (0, 0, 0, 0,
                    0, t_cond_in_c, t_cond_in_c,
                    0, t_evap_in_c, t_evap_in_c)

        # 3.-5. COP and compressor power. 'lorenz' (the default) uses the log-mean temperatures of the
        # condenser and evaporator streams, so a colder return raises the COP; 'carnot' only sees the
        # condenser outlet temperature
        cop_hp = self._cop_hp(cop_mode, carnot_efficiency, pinch_c, t_cond_in_c, t_cond_out_c, t_evap_in_c, t_evap_out_c)
        p_comp_kw = q_cond_kw / cop_hp

        # 6. Calculate power of evaporator Q_evap
        q_evap_kw = q_cond_kw - p_comp_kw

        # 7. Calculate mass flow of evaporator m_evap
        mdot_evap_kg_per_s = q_evap_kw / (cp_evap_kj_per_kgk * abs(t_evap_out_c - t_evap_in_c))

        # 8. Check parameters
        max_cop = self._get_element_param(prosumer, 'max_cop')
        if np.isnan(max_cop):
            max_cop = None
        if max_cop is not None and cop_hp > max_cop + 1e-3:
            # max_cop bounds efficiency: cap the COP, keep the requested t_cond_out.
            cop_hp = max_cop
            p_comp_kw = q_cond_kw / cop_hp
            q_evap_kw = q_cond_kw - p_comp_kw
            mdot_evap_kg_per_s = q_evap_kw / (cp_evap_kj_per_kgk * abs(t_evap_out_c - t_evap_in_c))
        max_t_cond_out_c = self._get_element_param(prosumer, 'max_t_cond_out_c')
        if np.isnan(max_t_cond_out_c):
            max_t_cond_out_c = None
        if max_t_cond_out_c is not None and t_cond_out_c > max_t_cond_out_c + 1e-3:
            # If the condenser output temperature is too high, recalculate everything with the max temperature
            t_cond_out_c = max_t_cond_out_c
            (q_cond_kw, p_comp_kw, q_evap_kw, cop_hp,
             mdot_cond_kg_per_s, t_cond_in_c, t_cond_out_c,
             mdot_evap_kg_per_s, t_evap_in_c, t_evap_out_c) = self._calculate_heat_pump(prosumer,
                                                                                        mdot_cond_kg_per_s,
                                                                                        t_cond_out_c,
                                                                                        t_cond_in_c,
                                                                                        t_evap_in_c,
                                                                                        pinch_c)
        min_p_comp_kw = self._get_element_param(prosumer, 'min_p_comp_kw')
        if np.isnan(min_p_comp_kw):
            min_p_comp_kw = None
        if min_p_comp_kw is not None and p_comp_kw < min_p_comp_kw - 1e-3:
            # If the compressor power is too low, the Heat Pump cannot run
            if self.p_comp_previous_kw < p_comp_kw:
                # If it was off before, it stays off
                return 0, 0, 0, 0, 0, t_cond_in_c, t_cond_in_c, 0, t_evap_in_c, t_evap_in_c
            else:
                # If it was on, it stays on at the minimum compressor power
                p_comp_kw = min_p_comp_kw
                mdot_cond_kg_per_s = p_comp_kw * cop_hp / (cp_cond_kj_per_kgk * (t_cond_out_c - t_cond_in_c))
                (q_cond_kw, p_comp_kw, q_evap_kw, cop_hp,
                mdot_cond_kg_per_s, t_cond_in_c, t_cond_out_c,
                mdot_evap_kg_per_s, t_evap_in_c, t_evap_out_c) = self._calculate_heat_pump(prosumer,
                                                                                            mdot_cond_kg_per_s,
                                                                                            t_cond_out_c,
                                                                                            t_cond_in_c,
                                                                                            t_evap_in_c,
                                                                                            pinch_c)
                

        max_p_comp_kw = _capped(self._get_element_param(prosumer, 'max_p_comp_kw'),
                                _setpoint(self, 'max_p_comp_kw_setpoint'))
        if max_p_comp_kw is not None and p_comp_kw > max_p_comp_kw + 1e-3:
            # If the compressor power is too high, consider that only the condenser mass flow will be affected
            # (not the temperatures) and recalculate everything
            mdot_cond_kg_per_s = max_p_comp_kw * cop_hp / (cp_cond_kj_per_kgk * (t_cond_out_c - t_cond_in_c))
            (q_cond_kw, p_comp_kw, q_evap_kw, cop_hp,
             mdot_cond_kg_per_s, t_cond_in_c, t_cond_out_c,
             mdot_evap_kg_per_s, t_evap_in_c, t_evap_out_c) = self._calculate_heat_pump(prosumer,
                                                                                        mdot_cond_kg_per_s,
                                                                                        t_cond_out_c,
                                                                                        t_cond_in_c,
                                                                                        t_evap_in_c,
                                                                                        pinch_c)
        
        # 9. Apply ramp up/down constraints
        if not np.isnan(self.p_comp_previous_kw):  # No constraint for the first timestep
            max_ramp_up_kw_per_s = self._get_element_param(prosumer, 'max_ramp_up_kw_per_s')
            if np.isnan(max_ramp_up_kw_per_s):
                max_ramp_up_kw_per_s = None
            max_ramp_down_kw_per_s = self._get_element_param(prosumer, 'max_ramp_down_kw_per_s')
            if np.isnan(max_ramp_down_kw_per_s):
                max_ramp_down_kw_per_s = None
            delta_p = (p_comp_kw - self.p_comp_previous_kw)
            delta_t_cond_previous_c = self.last_result.get('t_cond_out_c', np.nan) - self.last_result.get('t_cond_in_c', np.nan)
            if max_ramp_up_kw_per_s is not None and delta_p > max_ramp_up_kw_per_s * self.resol:
                # Limit ramp up
                p_comp_kw = self.p_comp_previous_kw + max_ramp_up_kw_per_s * self.resol
                # Recalculate only the affected outputs
                q_cond_kw = p_comp_kw * cop_hp
                if t_cond_out_c - t_cond_in_c > 1e-3:
                    mdot_cond_kg_per_s = q_cond_kw / (cp_cond_kj_per_kgk * (t_cond_out_c - t_cond_in_c))
                    q_evap_kw = q_cond_kw - p_comp_kw
                    mdot_evap_kg_per_s = q_evap_kw / (cp_evap_kj_per_kgk * abs(t_evap_out_c - t_evap_in_c))
                else:
                    t_cond_out_c = t_cond_in_c + delta_t_cond_previous_c
                    mdot_cond_kg_per_s = q_cond_kw / (cp_cond_kj_per_kgk * (t_cond_out_c - t_cond_in_c))
                    (q_cond_kw, p_comp_kw, q_evap_kw, cop_hp,
                     mdot_cond_kg_per_s, t_cond_in_c, t_cond_out_c,
                     mdot_evap_kg_per_s, t_evap_in_c, t_evap_out_c) = self._calculate_heat_pump(prosumer,
                                                                                                mdot_cond_kg_per_s,
                                                                                                t_cond_out_c,
                                                                                                t_cond_in_c,
                                                                                                t_evap_in_c,
                                                                                                pinch_c)

            elif max_ramp_down_kw_per_s is not None and delta_p < -1 * max_ramp_down_kw_per_s * self.resol:
                # Limit ramp down
                p_comp_kw = self.p_comp_previous_kw - max_ramp_down_kw_per_s * self.resol
                # Recalculate only the affected outputs
                q_cond_kw = p_comp_kw * cop_hp
                if t_cond_out_c - t_cond_in_c > 1e-3:
                    mdot_cond_kg_per_s = q_cond_kw / (cp_cond_kj_per_kgk * (t_cond_out_c - t_cond_in_c))
                    q_evap_kw = q_cond_kw - p_comp_kw
                    mdot_evap_kg_per_s = q_evap_kw / (cp_evap_kj_per_kgk * abs(t_evap_out_c - t_evap_in_c))
                else:
                    t_cond_out_c = t_cond_in_c + delta_t_cond_previous_c
                    mdot_cond_kg_per_s = q_cond_kw / (cp_cond_kj_per_kgk * (t_cond_out_c - t_cond_in_c))
                    (q_cond_kw, p_comp_kw, q_evap_kw, cop_hp,
                     mdot_cond_kg_per_s, t_cond_in_c, t_cond_out_c,
                     mdot_evap_kg_per_s, t_evap_in_c, t_evap_out_c) = self._calculate_heat_pump(prosumer,
                                                                                                mdot_cond_kg_per_s,
                                                                                                t_cond_out_c,
                                                                                                t_cond_in_c,
                                                                                                t_evap_in_c,
                                                                                                pinch_c)

        return (q_cond_kw, p_comp_kw, q_evap_kw, cop_hp,
                mdot_cond_kg_per_s, t_cond_in_c, t_cond_out_c,
                mdot_evap_kg_per_s, t_evap_in_c, t_evap_out_c)

    def _calculate_heat_pump_on_off(self, prosumer, mdot_cond_kg_per_s, t_cond_out_c, t_cond_in_c, t_evap_in_c,
                                    pinch_c, start_locked, stop_locked):
        """
        _calculate_heat_pump, enforcing the minimum running and stop times

        :param start_locked: The heat pump has not been stopped for min_off_time_s yet: it stays off
        :param stop_locked: The heat pump has not run for min_on_time_s yet: it runs at least at min_p_comp_kw
        """
        if start_locked:
            return (0, 0, 0, 0,
                    0, t_cond_in_c, t_cond_in_c,
                    0, t_evap_in_c, t_evap_in_c)

        result = self._calculate_heat_pump(prosumer, mdot_cond_kg_per_s, t_cond_out_c, t_cond_in_c, t_evap_in_c,
                                           pinch_c)
        p_comp_kw = result[1]
        min_p_comp_kw = self._get_element_param(prosumer, 'min_p_comp_kw')
        if not stop_locked or not p_comp_kw < min_p_comp_kw - 1e-3:
            return result

        # The demand would stop the heat pump: hold it at min_p_comp_kw instead.
        # Without a requested condenser temperature lift (no demand), keep the lift of the previous time step
        if t_cond_out_c - t_cond_in_c <= 1e-3:
            delta_t_cond_previous_c = self.last_result.get('t_cond_out_c', np.nan) - self.last_result.get('t_cond_in_c', np.nan)
            if not delta_t_cond_previous_c > 1e-3:
                return result
            t_cond_out_c = t_cond_in_c + delta_t_cond_previous_c
        # A negligible flow lets _calculate_heat_pump hold the compressor at min_p_comp_kw
        return self._calculate_heat_pump(prosumer, 1e-6, t_cond_out_c, t_cond_in_c, t_evap_in_c, pinch_c)

    def _calculate_heat_pump_reverse(self, prosumer, mdot_evap_kg_per_s, t_evap_in_c, t_evap_out_c, t_cond_in_c, t_cond_out_c):
        """
        Main method for Heat Pump physical calculation during one time step
        """
        cp_evap_kj_per_kgk = self.evap_fluid.get_heat_capacity(CELSIUS_TO_K + (t_evap_in_c + t_evap_out_c) / 2) / 1000
        carnot_efficiency = self._get_element_param(prosumer, 'carnot_efficiency')
        pinch_c = self._get_element_param(prosumer, 'pinch_c')

        q_evap_kw = mdot_evap_kg_per_s * cp_evap_kj_per_kgk * (t_evap_in_c - t_evap_out_c)

        # Same COP mode as the forward calculation, at the same temperatures
        cop_hp = self._cop_hp(self._cop_mode(prosumer), carnot_efficiency, pinch_c,
                              t_cond_in_c, t_cond_out_c, t_evap_in_c, t_evap_out_c)

        # Enforce max_cop here too: q_evap is fixed, so p_comp (and q_cond) rise.
        max_cop = self._get_element_param(prosumer, 'max_cop')
        if not np.isnan(max_cop) and cop_hp > max_cop + 1e-3:
            cop_hp = max_cop

        p_comp_kw = q_evap_kw / (cop_hp - 1)
        q_cond_kw = q_evap_kw + p_comp_kw

        # Keep the requested condenser outlet, deliver the flow the evaporator allows (as at max_p_comp_kw)
        cp_cond_kj_per_kgk = self.cond_fluid.get_heat_capacity(CELSIUS_TO_K + (t_cond_out_c + t_cond_in_c) / 2) / 1000
        mdot_cond_kg_per_s = p_comp_kw * cop_hp / (cp_cond_kj_per_kgk * (t_cond_out_c - t_cond_in_c))

        return (q_cond_kw, p_comp_kw, q_evap_kw, cop_hp,
                mdot_cond_kg_per_s, t_cond_in_c, t_cond_out_c,
                mdot_evap_kg_per_s, t_evap_in_c, t_evap_out_c)

    def _save_state(self):
        self._backup_state = {
            "t_previous_evap_out_c": self.t_previous_evap_out_c,
            "t_previous_evap_in_c": self.t_previous_evap_in_c,
            "mdot_previous_evap_kg_per_s": self.mdot_previous_evap_kg_per_s,
            "p_comp_previous_kw": self.p_comp_previous_kw,
            "delta_t_evap_previous_c": self.delta_t_evap_previous_c,
        }

    def _restore_state(self):
        if hasattr(self, "_backup_state"):
            self.t_previous_evap_out_c = self._backup_state["t_previous_evap_out_c"]
            self.t_previous_evap_in_c = self._backup_state["t_previous_evap_in_c"]
            self.mdot_previous_evap_kg_per_s = self._backup_state["mdot_previous_evap_kg_per_s"]
            self.p_comp_previous_kw = self._backup_state["p_comp_previous_kw"]
            self.delta_t_evap_previous_c = self._backup_state["delta_t_evap_previous_c"]

    def control_step(self, prosumer):
        """
        Executes the control step for the controller.

        :param prosumer: The prosumer object
        """
        if not prosumer.rerun:
            self._save_state()
        else:
            self._restore_state()

        if not (self.in_service and getattr(prosumer, self.obj.element_name).loc[self.obj.element_index[0], 'in_service']):
            self.applied = True
            return

        super().control_step(prosumer)
        self._boost_stream = self._series_boost(prosumer)

        if not self._are_initiators_converged(prosumer):
            # If some of the initiators are not converged, do not run the control step
            self._unapply_initiators(prosumer)
            self.input_mass_flow_with_temp = {FluidMixMapping.TEMPERATURE_KEY: np.nan,
                                              FluidMixMapping.MASS_FLOW_KEY: np.nan}
            return

        t_cond_out_required_c, t_cond_in_required_c, mdot_tab_required_kg_per_s = self.t_m_to_deliver(prosumer)
        mdot_cond_required_kg_per_s = np.sum(mdot_tab_required_kg_per_s)

        self._check_not_nan(prosumer, mdot_cond_required_kg_per_s=mdot_cond_required_kg_per_s,
                            t_cond_out_required_c=t_cond_out_required_c,
                            t_cond_in_required_c=t_cond_in_required_c, t_evap_in_c=self._t_evap_in_c)
        self._warn_if_t_evap_in_shadowed()
        self._check(t_cond_out_required_c >= t_cond_in_required_c, "t_cond_out_required_c < t_cond_in_required_c", prosumer)
        self._check(mdot_cond_required_kg_per_s >= 0, f"mdot_cond_kg_per_s is negative ({mdot_cond_required_kg_per_s})", prosumer)

        # A heat pump that has not been stopped for min_off_time_s yet stays off, whatever the demand
        start_locked = self._is_start_locked(prosumer)
        # A heat pump that has not run for min_on_time_s yet cannot stop: it runs at least at min_p_comp_kw
        stop_locked = self._is_stop_locked(prosumer)

        return_solver = ReturnTemperatureSolver()
        rerun = True
        nb_runs = 0
        while rerun:
            nb_runs += 1
            if nb_runs > MAX_RERUN:
                raise RuntimeError(
                    f"Heat Pump {self.name}: did not converge after {MAX_RERUN} iterations at "
                    f"timestep {self.time} in prosumer {prosumer.name}"
                )
            pinch_c = self._get_element_param(prosumer, 'pinch_c')

            (q_cond_kw, p_comp_kw, q_evap_kw, cop_hp,
             mdot_cond_kg_per_s, t_cond_in_c, t_cond_out_c,
             mdot_evap_kg_per_s, t_evap_in_c, t_evap_out_c) = self._calculate_heat_pump_on_off(prosumer,
                                                                                               mdot_cond_required_kg_per_s,
                                                                                               t_cond_out_required_c,
                                                                                               t_cond_in_required_c,
                                                                                               self._t_evap_in_c,
                                                                                               pinch_c,
                                                                                               start_locked,
                                                                                               stop_locked)
            if not np.isnan(self._mdot_evap_in_kg_per_s):
                # If the evaporator is fed with a fixed mass flow (not free air)
                if mdot_evap_kg_per_s > self._mdot_evap_in_kg_per_s:
                    # If the evaporator mass flow is higher than the one required by the Heat Pump,
                    # recalculate the secondary mass flow to reduce the heat demand to reduce the evaporator mass flow
                    cp_evap_kj_per_kgk = self.evap_fluid.get_heat_capacity(CELSIUS_TO_K + (t_evap_in_c + t_evap_out_c) / 2) / 1000
                    cp_cond_kj_per_kgk = self.cond_fluid.get_heat_capacity(CELSIUS_TO_K + (t_cond_out_c + t_cond_in_c) / 2) / 1000
                    q_evap_kw = self._mdot_evap_in_kg_per_s * (cp_evap_kj_per_kgk * abs(t_evap_out_c - t_evap_in_c))
                    p_comp_kw = q_cond_kw - q_evap_kw
                    mdot_cond_kg_per_s = p_comp_kw * cop_hp / (cp_cond_kj_per_kgk * (t_cond_out_c - t_cond_in_c))

                    (q_cond_kw, p_comp_kw, q_evap_kw, cop_hp,
                     mdot_cond_kg_per_s, t_cond_in_c, t_cond_out_c,
                     mdot_evap_kg_per_s, t_evap_in_c, t_evap_out_c) = self._calculate_heat_pump_reverse(prosumer,
                                                                                                        self._mdot_evap_in_kg_per_s,
                                                                                                        self._t_evap_in_c,
                                                                                                        t_evap_out_c,
                                                                                                        t_cond_in_c,
                                                                                                        t_cond_out_c)
                elif mdot_evap_kg_per_s < self._mdot_evap_in_kg_per_s:
                    # If the evaporator mass flow is lower than the one required by the Heat Pump,
                    # model a bypass on the evaporator side where the extra mass flow doesn't exchange heat.
                    # Mix the bypass by enthalpy from the inlet, so the source books the heat the evaporator takes
                    mdot_bypass_kg_per_s = self._mdot_evap_in_kg_per_s - mdot_evap_kg_per_s
                    t_evap_out_c = mix_temperature_c(self.evap_fluid, [mdot_bypass_kg_per_s, mdot_evap_kg_per_s],
                                                     [t_evap_in_c, t_evap_out_c], t_ref_c=t_evap_in_c)
                    mdot_evap_kg_per_s = self._mdot_evap_in_kg_per_s

            overflow_strategy = self._get_element_param(prosumer, 'overflow_strategy')
            if overflow_strategy is None or (isinstance(overflow_strategy, float) and np.isnan(overflow_strategy)):
                overflow_strategy = "cap"
            result_mdot_tab_kg_per_s = self._merit_order_mass_flow(prosumer,
                                                                   mdot_cond_kg_per_s,
                                                                   mdot_tab_required_kg_per_s,
                                                                   overflow_strategy=overflow_strategy)

            rerun = False
            t_cond_in_next_c = self._next_return_c(prosumer, return_solver,
                                                   mdot_cond_kg_per_s < mdot_cond_required_kg_per_s,
                                                   result_mdot_tab_kg_per_s, t_cond_in_required_c)
            if t_cond_in_next_c is not None:
                t_cond_in_required_c = t_cond_in_next_c
                rerun = True

        # After merit-order capping, ensure mass and energy balance at the interface.
        # If the effective condenser mass flow differs from what the model used, re-run the
        # heat pump physics with the new mdot_cond so COP, p_comp, t_cond_out, etc. are consistent.
        mdot_used_kg_per_s = np.sum(result_mdot_tab_kg_per_s)
        tol = 1e-9
        mdot_cond_new = None
        if abs(mdot_cond_kg_per_s - mdot_used_kg_per_s) > tol:
            if mdot_used_kg_per_s > tol:
                mdot_cond_new = mdot_used_kg_per_s
            elif -tol < mdot_used_kg_per_s < tol and q_cond_kw > tol:
                cp_cond_kj_per_kgk = self.cond_fluid.get_heat_capacity(
                    CELSIUS_TO_K + (t_cond_out_c + t_cond_in_c) / 2
                ) / 1000
                mdot_cond_new = q_cond_kw / (cp_cond_kj_per_kgk * (t_cond_out_c - t_cond_in_c))
                # distribute new mass flow evenly to responders
                if len(result_mdot_tab_kg_per_s) > 0:
                    result_mdot_tab_kg_per_s = np.array(result_mdot_tab_kg_per_s) + (
                        mdot_cond_new - mdot_used_kg_per_s
                    ) / len(result_mdot_tab_kg_per_s)
                else:
                    result_mdot_tab_kg_per_s = np.array([mdot_cond_new])

        if mdot_cond_new is not None:
            pinch_c = self._get_element_param(prosumer, 'pinch_c')
            (q_cond_kw, p_comp_kw, q_evap_kw, cop_hp,
             mdot_cond_kg_per_s, t_cond_in_c, t_cond_out_c,
             mdot_evap_kg_per_s, t_evap_in_c, t_evap_out_c) = self._calculate_heat_pump_on_off(
                prosumer,
                mdot_cond_new,
                t_cond_out_required_c,
                t_cond_in_required_c,
                self._t_evap_in_c,
                pinch_c,
                start_locked,
                stop_locked,
            )

        cp_cond_kj_per_kgk = self.cond_fluid.get_heat_capacity(
            CELSIUS_TO_K + (t_cond_out_c + t_cond_in_c) / 2) / 1000
        self._check_fluid_mix_balance(prosumer,
                                      q_kw=q_cond_kw,
                                      mdot_kg_per_s=mdot_cond_kg_per_s,
                                      t_out_c=t_cond_out_c,
                                      t_in_c=t_cond_in_c,
                                      result_mdot_tab_kg_per_s=result_mdot_tab_kg_per_s,
                                      cp_fluid_kj_per_kgk=cp_cond_kj_per_kgk)

        result_fluid_mix = []
        for mdot_kg_per_s in result_mdot_tab_kg_per_s:
            result_fluid_mix.append({FluidMixMapping.TEMPERATURE_KEY: t_cond_out_c,
                                     FluidMixMapping.MASS_FLOW_KEY: mdot_kg_per_s})

        # Forced ON at near-zero duty, COP < 1 makes q_evap slightly negative: floor it at 0, so no
        # heat is drawn from the source (no flow on a free source, a fixed supplied flow is bypassed).
        # q_cond and p_comp are kept: q_cond < p_comp, the difference is lost by the compressor (no heat created)
        if q_evap_kw < 0.0:
            self._check(q_evap_kw > -5.0, f"q_evap_kw grossly negative ({q_evap_kw})", prosumer)
            q_evap_kw = 0.0
            mdot_evap_kg_per_s = max(mdot_evap_kg_per_s, 0.0)
            t_evap_out_c = t_evap_in_c

        result = np.array([[q_cond_kw, p_comp_kw, q_evap_kw, cop_hp,
                            mdot_cond_kg_per_s, t_cond_in_c, t_cond_out_c,
                            mdot_evap_kg_per_s, t_evap_in_c, t_evap_out_c]])

        self.last_result = {
            "q_cond_kw": q_cond_kw,
            "p_comp_kw": p_comp_kw,
            "q_evap_kw": q_evap_kw,
            "cop_hp": cop_hp,
            "mdot_cond_kg_per_s": mdot_cond_kg_per_s,
            "t_cond_in_c": t_cond_in_c,
            "t_cond_out_c": t_cond_out_c,
            "mdot_evap_kg_per_s": mdot_evap_kg_per_s,
            "t_evap_in_c": t_evap_in_c,
            "t_evap_out_c": t_evap_out_c,
        }

        self._check_non_negative(prosumer, cop_hp=cop_hp, mdot_evap_kg_per_s=mdot_evap_kg_per_s,
                                 mdot_cond_kg_per_s=mdot_cond_kg_per_s, p_comp_kw=p_comp_kw,
                                 q_cond_kw=q_cond_kw, q_evap_kw=q_evap_kw)
        max_t_cond_out_c = self._get_element_param(prosumer, 'max_t_cond_out_c')
        if not np.isnan(max_t_cond_out_c):
            self._check(t_cond_out_c <= max_t_cond_out_c, f"t_cond_out_c is higher than the maximum ({t_cond_out_c} > {max_t_cond_out_c})", prosumer)

        if self._boost_stream is not None:
            # Series boost: the unit's inlet is the source stream, not the evaporator outlet (which leaves with the
            # source stream): the unit gets back the return it was promised, no reapply
            t_source_c = self._boost_stream[0]
            mdot_unit_kg_per_s = self._unit_stream()[1]
            self._check_return_contract(prosumer, t_source_c, mdot_unit_kg_per_s,
                                        float(self.evap_fluid.get_heat_capacity(
                                            CELSIUS_TO_K + (t_source_c + self.t_keep_return_c) / 2)) / 1e3)
            self._finalize_converged(prosumer, result, result_fluid_mix, p_comp_kw, t_evap_in_c, t_evap_out_c)
        elif np.isnan(self.t_keep_return_c) or mdot_evap_kg_per_s == 0 or abs(t_evap_out_c - self.t_keep_return_c) < TEMPERATURE_CONVERGENCE_THRESHOLD_C or len(self._get_mapped_initiators_on_same_level(prosumer)) == 0:
            # If the actual output temperature is the same as the promised one, the storage is correctly applied.
            # An evaporator source on another level is not rerun: report a return that differs from its promise
            self._check_return_contract(prosumer, t_evap_out_c, mdot_evap_kg_per_s,
                                        float(self.evap_fluid.get_heat_capacity(
                                            CELSIUS_TO_K + (t_evap_out_c + self.t_keep_return_c) / 2)) / 1e3)
            self._finalize_converged(prosumer, result, result_fluid_mix, p_comp_kw, t_evap_in_c, t_evap_out_c)
        else:
            # Else, reapply the upstream controllers with the new temperature so no energy appears or disappears
            self._unapply_initiators(prosumer)
            self.t_previous_evap_out_c = t_evap_out_c
            self.t_previous_evap_in_c = t_evap_in_c
            self.mdot_previous_evap_kg_per_s = mdot_evap_kg_per_s
            # self.p_comp_previous_kw = p_comp_kw
            self.input_mass_flow_with_temp = {FluidMixMapping.TEMPERATURE_KEY: np.nan,
                                              FluidMixMapping.MASS_FLOW_KEY: np.nan}

    def _finalize_converged(self, prosumer, result, result_fluid_mix, p_comp_kw, t_evap_in_c, t_evap_out_c):
        """Finalize the converged time step and keep the state the next one starts from."""
        self.finalize(prosumer, result, result_fluid_mix)
        self.applied = True
        # The previous evaporator values are the state of the rerun loop within a time step: reset once converged
        self.t_previous_evap_out_c = np.nan
        self.t_previous_evap_in_c = np.nan
        self.mdot_previous_evap_kg_per_s = np.nan
        self.p_comp_previous_kw = p_comp_kw  # Store the last compressor power value
        self.delta_t_evap_previous_c = t_evap_in_c - t_evap_out_c
