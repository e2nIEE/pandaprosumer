"""
Module containing the ElectricBoilerController class.
"""

import numpy as np

from pandaprosumer.mapping.fluid_mix import FluidMixMapping
from pandaprosumer.constants import CELSIUS_TO_K, MAX_RERUN
from pandaprosumer.controller.base import BasicProsumerController
from pandaprosumer.library.fluid_mixing import as_heat_capacity_function, heated_temperature_c, mean_heat_capacity_kj_per_kgk
from pandaprosumer.controller.return_temperature import ReturnTemperatureSolver
from pandaprosumer.controller.min_on_off_time import MinOnOffTimeMixin
from pandaprosumer.controller.power_cap import _capped, _setpoint

#: Required feed below the return by less than this is floating-point noise, not a real inversion.
TEMPERATURE_NOISE_K = 1e-9


def _carry_heat(q_fluid_kw, p_el_consumed_kw, mdot_kg_per_s, t_in_c, cp_fluid_kj_per_kgk, delta_t_previous_c):
    """
    Make the water carry ``q_fluid_kw`` when the requested lift is ~0 (a boiler held at its minimum power): raise the
    outlet temperature of the flow there is, else run at the previous step's lift (as the gas boiler does). With
    neither, the heat has nowhere to go and the boiler stops: booking it would book heat no one receives.

    :return: (mdot_kg_per_s, t_out_c, q_fluid_kw, p_el_consumed_kw)
    """
    _cp = as_heat_capacity_function(cp_fluid_kj_per_kgk)
    if mdot_kg_per_s > 1e-9:
        return mdot_kg_per_s, heated_temperature_c(cp_fluid_kj_per_kgk, t_in_c, q_fluid_kw, mdot_kg_per_s), q_fluid_kw, p_el_consumed_kw
    if not np.isnan(delta_t_previous_c) and delta_t_previous_c > 1e-3:
        return (q_fluid_kw / (_cp(t_in_c, t_in_c + delta_t_previous_c) * delta_t_previous_c), t_in_c + delta_t_previous_c,
                q_fluid_kw, p_el_consumed_kw)
    return 0.0, t_in_c, 0.0, 0.0


def _calculate_electric_boiler_temp(mdot_kg_per_s, t_out_c, t_in_c, cp_fluid_kj_per_kgk, 
                                    efficiency_percent, max_p_kw, min_p_kw, p_el_consumed_previous_kw,
                                    max_ramp_up_kw_per_s, max_ramp_down_kw_per_s, time_step_s, 
                                    allow_stop, max_t_out_c=None, delta_t_previous_c=np.nan):
    # cp_fluid_kj_per_kgk: a constant, or cp(t_in_c, t_out_c) re-evaluated each time the outlet changes
    _cp = as_heat_capacity_function(cp_fluid_kj_per_kgk)
    # Calculate thermal power
    q_fluid_kw = mdot_kg_per_s * _cp(t_in_c, t_out_c) * (t_out_c - t_in_c)

    # Calculate electric power
    p_el_consumed_kw = q_fluid_kw / (efficiency_percent / 100)
    
    # Handle case where input temperature exceeds maximum output temperature
    if max_t_out_c is not None and t_in_c > max_t_out_c + 1e-3:
        # When t_in_c > max_t_out_c, set t_out_c = t_in_c but mdot = 0 and q_kw = 0
        t_out_c = t_in_c
        mdot_kg_per_s = 0
        q_fluid_kw = 0
        p_el_consumed_kw = 0
    # Apply maximum temperature constraint by keeping power constant and adjusting mass flow
    elif max_t_out_c is not None and t_out_c > max_t_out_c:
        t_out_c = max_t_out_c
        # Keep power constant and recalculate mass flow
        if t_out_c - t_in_c > 1e-3:
            mdot_kg_per_s = q_fluid_kw / (_cp(t_in_c, t_out_c) * (t_out_c - t_in_c))
        else:
            # If temperature difference is too small, set mass flow to zero
            mdot_kg_per_s = 0
            q_fluid_kw = 0
            p_el_consumed_kw = 0

    # Apply ramp up/down constraints
    if not np.isnan(p_el_consumed_previous_kw):  # Constraint not applicable for the first timestep
        delta_p = (p_el_consumed_kw - p_el_consumed_previous_kw)
        if max_ramp_up_kw_per_s is not None and delta_p > max_ramp_up_kw_per_s * time_step_s:
            # Limit ramp up speed
            p_el_consumed_kw = p_el_consumed_previous_kw + max_ramp_up_kw_per_s * time_step_s
            # Recalculate the affected outputs
            q_fluid_kw = p_el_consumed_kw * (efficiency_percent / 100)
            mdot_kg_per_s = q_fluid_kw / (_cp(t_in_c, t_out_c) * (t_out_c - t_in_c))
        if max_ramp_down_kw_per_s is not None and delta_p < -1 * max_ramp_down_kw_per_s * time_step_s:
            # Limit ramp down speed
            p_el_consumed_kw = p_el_consumed_previous_kw - max_ramp_down_kw_per_s * time_step_s
            # Recalculate the affected outputs
            q_fluid_kw = p_el_consumed_kw * (efficiency_percent / 100)
            mdot_kg_per_s = q_fluid_kw / (_cp(t_in_c, t_out_c) * (t_out_c - t_in_c))

    # Apply minimum power constraint
    if min_p_kw is not None:
        if 1e-3 < p_el_consumed_kw < min_p_kw - 1e-3:
            # If the electrical power is too low but not null, apply min power constraint
            p_el_consumed_kw = min_p_kw
            q_fluid_kw = p_el_consumed_kw * (efficiency_percent / 100)
            # Always recalculate the fluid mass flow to maintain the requested temperature
            # This ensures we deliver the minimum power at the requested temperature
            if t_out_c - t_in_c > 1e-3:
                mdot_kg_per_s = q_fluid_kw / (_cp(t_in_c, t_out_c) * (t_out_c - t_in_c))
            else:
                # No usable lift: the minimum power must leave in the water, at a higher outlet temperature
                mdot_kg_per_s, t_out_c, q_fluid_kw, p_el_consumed_kw = _carry_heat(
                    q_fluid_kw, p_el_consumed_kw, mdot_kg_per_s, t_in_c, cp_fluid_kj_per_kgk, delta_t_previous_c)
        elif p_el_consumed_kw < 1e-3 and allow_stop == False and not np.isnan(p_el_consumed_previous_kw) and p_el_consumed_previous_kw > 1e-3:
            # If power would drop to zero but previous power was non-zero and allow_stop is False, maintain minimum power
            p_el_consumed_kw = min_p_kw
            q_fluid_kw = p_el_consumed_kw * (efficiency_percent / 100)
            # Always recalculate the fluid mass flow to maintain the requested temperature
            if t_out_c - t_in_c > 1e-3:
                mdot_kg_per_s = q_fluid_kw / (_cp(t_in_c, t_out_c) * (t_out_c - t_in_c))
            else:
                mdot_kg_per_s, t_out_c, q_fluid_kw, p_el_consumed_kw = _carry_heat(
                    q_fluid_kw, p_el_consumed_kw, mdot_kg_per_s, t_in_c, cp_fluid_kj_per_kgk, delta_t_previous_c)
    
    # Check maximum power constraint
    if max_p_kw is not None and p_el_consumed_kw > max_p_kw + 1e-3:
        # If the consumed electrical power is too high, recalculate the output mass flow rate
        p_el_consumed_kw = max_p_kw
        q_fluid_kw = p_el_consumed_kw * (efficiency_percent / 100)
        # FixMe: Should update the output temperature or the mass flow rate ?
        # t_out_c = heated_temperature_c(cp_fluid_kj_per_kgk, t_in_c, q_fluid_kw, mdot_kg_per_s)
        mdot_kg_per_s = q_fluid_kw / (_cp(t_in_c, t_out_c) * (t_out_c - t_in_c))

    # Apply maximum temperature constraint after all other calculations by keeping power constant
    if max_t_out_c is not None and t_in_c > max_t_out_c + 1e-3:
        # When t_in_c > max_t_out_c, we already handled this case above
        # Just ensure the values remain consistent
        t_out_c = t_in_c
        mdot_kg_per_s = 0
        q_fluid_kw = 0
        p_el_consumed_kw = 0
    elif max_t_out_c is not None and t_out_c > max_t_out_c:
        t_out_c = max_t_out_c
        # Keep power constant and recalculate mass flow
        if t_out_c - t_in_c > 1e-3:
            mdot_kg_per_s = q_fluid_kw / (_cp(t_in_c, t_out_c) * (t_out_c - t_in_c))
        else:
            # If temperature difference is too small, set mass flow to zero
            mdot_kg_per_s = 0
            q_fluid_kw = 0
            p_el_consumed_kw = 0

    return q_fluid_kw, mdot_kg_per_s, t_in_c, t_out_c, p_el_consumed_kw


class ElectricBoilerController(MinOnOffTimeMixin, BasicProsumerController):
    """
    Controller for electric boilers.

    :param prosumer: The prosumer object
    :param electric_boiler_object: The electric boiler object
    :param order: The order of the controller
    :param level: The level of the controller
    :param in_service: The in-service status of the controller
    :param index: The index of the controller
    :param kwargs: Additional keyword arguments
    """

    def name_class(self):
        return "electric_boiler_controller"

    def __init__(self, prosumer, electric_boiler_object, order, level, in_service=True, index=None,
                 name=None, **kwargs):
        """
        Initializes the ElectricBoilerController.
        """
        super().__init__(prosumer, electric_boiler_object, order=order, level=level, in_service=in_service,
                         index=index, name=name, **kwargs)
        self.fluid = prosumer.fluid
        self._check_min_on_time(prosumer, 'min_p_kw', "Electric Boiler")
        self._reset_on_off_state()

    def _get_allow_stop(self, prosumer):
        """
        The allow_stop element parameter, True if it is not set
        """
        allow_stop = self._get_element_param(prosumer, 'allow_stop')
        if allow_stop is None or np.isnan(allow_stop):
            allow_stop = True
        return allow_stop

    def _calculate_electric_boiler(self, prosumer, mdot_kg_per_s, t_out_c, t_in_c, allow_stop=None):
        """
        Main method for Electric Boiler physical calculation during one time step

        :param mdot_kg_per_s: Mass flow rate in kg/s
        :param t_out_c: Output provided temperature to the feed pipe in °C
        :param t_in_c: Input temperature from return pipe in °C
        :param allow_stop: Whether the boiler may stop at this time step (default: the element parameter)

        """
        efficiency_percent = self._get_element_param(prosumer, 'efficiency_percent')
        max_p_kw = _capped(self._get_element_param(prosumer, 'max_p_kw'), _setpoint(self, 'max_p_kw_setpoint'))
        min_p_kw = self._get_element_param(prosumer, 'min_p_kw')
        if np.isnan(min_p_kw):
            min_p_kw = None
        p_el_consumed_previous_kw = self.last_result.get('p_kw', np.nan)
        delta_t_previous_c = self.last_result.get('t_out_c', np.nan) - self.last_result.get('t_in_c', np.nan)
        max_ramp_up_kw_per_s = self._get_element_param(prosumer, 'max_ramp_up_kw_per_s')
        if np.isnan(max_ramp_up_kw_per_s):
            max_ramp_up_kw_per_s = None
        max_ramp_down_kw_per_s = self._get_element_param(prosumer, 'max_ramp_down_kw_per_s')
        if np.isnan(max_ramp_down_kw_per_s):
            max_ramp_down_kw_per_s = None
        if allow_stop is None:
            allow_stop = self._get_allow_stop(prosumer)

        max_t_out_c = self._get_element_param(prosumer, 'max_t_out_c')
        if np.isnan(max_t_out_c):
            max_t_out_c = None

        q_fluid_kw, mdot_kg_per_s, t_in_c, t_out_c, p_el_consumed_kw = _calculate_electric_boiler_temp(mdot_kg_per_s,
                                                                                                       t_out_c,
                                                                                                       t_in_c,
                                                                                                       mean_heat_capacity_kj_per_kgk(self.fluid),
                                                                                                       efficiency_percent,
                                                                                                       max_p_kw,
                                                                                                       min_p_kw,
                                                                                                       p_el_consumed_previous_kw,
                                                                                                       max_ramp_up_kw_per_s,
                                                                                                       max_ramp_down_kw_per_s,
                                                                                                       self.resol,
                                                                                                       allow_stop,
                                                                                                       max_t_out_c,
                                                                                                       delta_t_previous_c)

        return q_fluid_kw, mdot_kg_per_s, t_in_c, t_out_c, p_el_consumed_kw

    def control_step(self, prosumer):
        """
        Executes the control step for the controller.

        :param prosumer: The prosumer object
        """
        if not (self.in_service and getattr(prosumer, self.obj.element_name).iloc[self.obj.element_index[0]].in_service):
            self.applied = True
            return

        super().control_step(prosumer)

        t_out_required_c, t_in_required_c, mdot_tab_required_kg_per_s = self.t_m_to_deliver(prosumer)
        mdot_required_kg_per_s = np.sum(mdot_tab_required_kg_per_s)

        assert not np.isnan(t_out_required_c), f"Electric Boiler {self.name} t_out_required_c is NaN for timestep {self.time} in prosumer {prosumer.name}"
        assert not np.isnan(t_in_required_c), f"Electric Boiler {self.name} t_in_required_c is NaN for timestep {self.time} in prosumer {prosumer.name}"
        assert not np.isnan(mdot_required_kg_per_s).any(), f"Electric Boiler {self.name} mdot_required_kg_per_s is NaN for timestep {self.time} in prosumer {prosumer.name}"
        if t_in_required_c - TEMPERATURE_NOISE_K <= t_out_required_c < t_in_required_c:
            # rounding noise of a fully-served responder (e.g. an upstream tank covered it): nothing left to heat
            t_out_required_c = t_in_required_c
        assert t_out_required_c >= t_in_required_c, f"Electric Boiler {self.name} t_out_required_c is lower than t_in_required_c for timestep {self.time} in prosumer {prosumer.name}"

        # A boiler that has not run for min_on_time_s yet behaves as if it could not stop
        allow_stop = self._get_allow_stop(prosumer) and not self._is_stop_locked(prosumer)
        # A boiler that has not been stopped for min_off_time_s yet stays off, whatever the demand
        start_locked = self._is_start_locked(prosumer)

        return_solver = ReturnTemperatureSolver()
        rerun = True
        nb_runs = 0
        while rerun:
            nb_runs += 1
            if nb_runs > MAX_RERUN:
                raise RuntimeError(
                    f"Electric Boiler {self.name}: did not converge after {MAX_RERUN} iterations at "
                    f"timestep {self.time} in prosumer {prosumer.name}"
                )
            if start_locked:
                q_kw, mdot_delivered_kg_per_s, t_in_c, t_out_c, p_kw = 0., 0., t_in_required_c, t_in_required_c, 0.
            else:
                q_kw, mdot_delivered_kg_per_s, t_in_c, t_out_c, p_kw = self._calculate_electric_boiler(prosumer,
                                                                                                       mdot_required_kg_per_s,
                                                                                                       t_out_required_c,
                                                                                                       t_in_required_c,
                                                                                                       allow_stop)

            overflow_strategy = self._get_element_param(prosumer, 'overflow_strategy')
            if overflow_strategy is None or (isinstance(overflow_strategy, float) and np.isnan(overflow_strategy)):
                overflow_strategy = "cap"
            result_mdot_tab_kg_per_s = self._merit_order_mass_flow(prosumer,
                                                                   mdot_delivered_kg_per_s,
                                                                   mdot_tab_required_kg_per_s,
                                                                   overflow_strategy=overflow_strategy)
            rerun = False
            if (len(self._get_mapped_responders(prosumer)) > 1
                    and (mdot_delivered_kg_per_s < mdot_required_kg_per_s or return_solver.started)):
                # If the electric boiler is not able to deliver the required mass flow, its return is the mix
                # of what its responders give back for the flows it delivers, each one returning the same
                # temperature whatever flow it gets: rerun until the return it is calculated with is that mix
                t_in_mixed_c, t_returns_c = self._mixed_return_temperature_c(prosumer, result_mdot_tab_kg_per_s,
                                                                             t_in_required_c)
                t_in_next_c = return_solver.next_guess(t_in_required_c, t_in_mixed_c, t_returns_c)
                if t_in_next_c is not None:
                    t_in_required_c = t_in_next_c
                    rerun = True

        # After merit-order capping, ensure mass and energy balance at the interface:
        # use the actually delivered mass flow (sum of responder flows) and, if necessary,
        # increase the outlet temperature so that the same thermal power q_kw is carried
        # by this mass flow.
        mdot_used_kg_per_s = np.sum(result_mdot_tab_kg_per_s)
        tol = 1e-9
        if abs(mdot_delivered_kg_per_s - mdot_used_kg_per_s) > tol:
            cp_mean_kj_per_kgk = mean_heat_capacity_kj_per_kgk(self.fluid)
            efficiency_percent = self._get_element_param(prosumer, 'efficiency_percent')
            if mdot_used_kg_per_s > tol:
                # cp at the new mean temperature, so the stream carries exactly q_kw
                t_out_c = heated_temperature_c(cp_mean_kj_per_kgk, t_in_c, q_kw, mdot_used_kg_per_s)
                mdot_delivered_kg_per_s = mdot_used_kg_per_s
                # Reapply max_t_out_c constraint after mass/energy balance adjustment
                max_t_out_c = self._get_element_param(prosumer, 'max_t_out_c')
                if not np.isnan(max_t_out_c) and t_out_c > max_t_out_c:
                    t_out_c = max_t_out_c
                    # Recalculate power to maintain consistency
                    q_kw = mdot_delivered_kg_per_s * cp_mean_kj_per_kgk(t_in_c, t_out_c) * (t_out_c - t_in_c)
                    # Recalculate electric power to maintain consistency with new thermal power
                    p_kw = q_kw / (efficiency_percent / 100)

                    # A boiler that may not stop keeps its minimum power at the capped outlet: raise the
                    # delivered flow (as the gas boiler does) instead of falling below min_p_kw
                    min_p_kw = self._get_element_param(prosumer, 'min_p_kw')
                    if (not np.isnan(min_p_kw) and allow_stop == False
                            and p_kw > 1e-3 and p_kw < min_p_kw - 1e-3):
                        p_kw = min_p_kw
                        q_kw = p_kw * (efficiency_percent / 100)
                        mdot_delivered_kg_per_s = q_kw / (cp_mean_kj_per_kgk(t_in_c, t_out_c) * (t_out_c - t_in_c))
                        if len(result_mdot_tab_kg_per_s) > 0:
                            result_mdot_tab_kg_per_s = (np.array(result_mdot_tab_kg_per_s)
                                                        * (mdot_delivered_kg_per_s / mdot_used_kg_per_s))
            elif -tol < mdot_used_kg_per_s < tol and q_kw > tol:
                mdot_delivered_kg_per_s = q_kw / (cp_mean_kj_per_kgk(t_in_c, t_out_c) * (t_out_c - t_in_c))
                # update result_mdot_tab_kg_per_s with the new mass flow, distribute evenly if several responders
                if len(result_mdot_tab_kg_per_s) > 0:
                    result_mdot_tab_kg_per_s = np.array(result_mdot_tab_kg_per_s) + (mdot_delivered_kg_per_s - mdot_used_kg_per_s) / len(result_mdot_tab_kg_per_s)
                else:
                    result_mdot_tab_kg_per_s = np.array([mdot_delivered_kg_per_s])

        assert q_kw >= 0, f"Electric Boiler {self.name} q_kw is negative ({q_kw}) for timestep {self.time} in prosumer {prosumer.name}"
        assert p_kw >= 0, f"Electric Boiler {self.name} p_kw is negative ({p_kw}) for timestep {self.time} in prosumer {prosumer.name}"

        cp_fluid_kj_per_kgk = self.fluid.get_heat_capacity(CELSIUS_TO_K + (t_out_c + t_in_c) / 2) / 1000
        self._check_fluid_mix_balance(prosumer,
                                      q_kw=q_kw,
                                      mdot_kg_per_s=mdot_delivered_kg_per_s,
                                      t_out_c=t_out_c,
                                      t_in_c=t_in_c,
                                      result_mdot_tab_kg_per_s=result_mdot_tab_kg_per_s,
                                      cp_fluid_kj_per_kgk=cp_fluid_kj_per_kgk)

        result_fluid_mix = []
        for mdot_kg_per_s in result_mdot_tab_kg_per_s:
            result_fluid_mix.append({FluidMixMapping.TEMPERATURE_KEY: t_out_c,
                                     FluidMixMapping.MASS_FLOW_KEY: mdot_kg_per_s})

        result = np.array([[q_kw, mdot_delivered_kg_per_s, t_in_c, t_out_c, p_kw]])

        self.last_result = {
            "q_kw": q_kw,
            "mdot_delivered_kg_per_s": mdot_delivered_kg_per_s,
            "t_in_c": t_in_c,
            "t_out_c": t_out_c,
            "p_kw": p_kw,
        }

        self.finalize(prosumer, result, result_fluid_mix)

        self.applied = True
