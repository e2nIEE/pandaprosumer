"""
Module containing the BasicProsumerController class.
"""

import logging as pplog

import numpy as np

from .mapped import MappedController
from ..constants import CELSIUS_TO_K, TEMPERATURE_NOISE_K
from ..mapping import FluidMixMapping

logger = pplog.getLogger(__name__)


def clamp_temperature_noise(t_out_c, t_in_c):
    """Return ``t_in_c`` when ``t_out_c`` is below it by floating-point noise only (nothing to heat)."""
    return t_in_c if t_in_c - TEMPERATURE_NOISE_K <= t_out_c < t_in_c else t_out_c


class BasicProsumerController(MappedController):
    """
    Base class for all prosumer controllers that can be part of a 'get_t_m' chain.

    :param container: The prosumer object.
    :param basic_prosumer_object: The basic prosumer object.
    :param order: The order of the controller.
    :param level: The level of the controller.
    :param in_service: The in-service status of the controller.
    :param index: The index of the controller.
    :param drop_same_existing_ctrl: Whether to drop existing controllers of the same type.
    :param overwrite: Whether to overwrite existing controllers.
    :param name: The name of the controller.
    :param matching_params: Matching parameters for the controller.
    :param kwargs: Additional keyword arguments.
    """

    def name_class(self):
        """Return the controller class identifier used in results and logging."""
        return "basic_controller"

    def __init__(self, container, basic_prosumer_object, order=0, level=0, in_service=True, index=None,
                 drop_same_existing_ctrl=False, overwrite=False, name=None, matching_params=None, **kwargs):
        """
        Initializes the BasicProsumerController.
        """
        super().__init__(container, basic_prosumer_object, order, level, in_service, index,
                         drop_same_existing_ctrl, overwrite, name, matching_params, **kwargs)
        self.last_result = {}

    def control_step(self, prosumer):
        """
        Executes the control step for the controller.

        :param prosumer: The prosumer object
        """
        super().control_step(prosumer)

    def get_treturn_tab_c(self, prosumer):
        """
        Calculates the feed temperature and mass flow to deliver
        as well as the expected return temperature in °C and kg/s.

        Get the expected temperatures and mass flow of the responders (mapped downstream controllers)

        Provide the maximal feed temperature.
        Calculate the mass flows to feed to the other responders to provide the same power
        (assuming that the return temperature is not changed!).
        Calculate the return temperature as the average of the expected return temperatures weighted by the mass flows.


        :param prosumer: The prosumer object
        :return: A Tuple (Feed temperature (float), Return Temperature (float), Mass Flow to deliver (np.array[float])
        """
        responders = self._get_mapped_responders(prosumer)
        if len(responders) == 0:
            return np.array([])

        # Get the expected temperatures and mass flow of all the responders
        tfeed_tab_c, treturn_tab_c, mdot_tab_kg_per_s = np.array([]), np.array([]), np.array([])
        for responder in responders:
            tfeed_i, treturn_i, mdot_i = responder.t_m_to_receive(prosumer)
            tfeed_tab_c = np.append(tfeed_tab_c, tfeed_i)
            treturn_tab_c = np.append(treturn_tab_c, treturn_i)
            mdot_tab_kg_per_s = np.append(mdot_tab_kg_per_s, mdot_i)

        return treturn_tab_c

    def _mixed_return_temperature_c(self, prosumer, result_mdot_tab_kg_per_s, default_c):
        """
        Return temperature the responders give back for the mass flows dispatched to them.

        The responders' expected returns (:meth:`get_treturn_tab_c`) weighted by the flows the
        producer actually sends them, assuming each one returns the same temperature whatever flow
        it gets.

        :param prosumer: The prosumer object
        :param result_mdot_tab_kg_per_s: Mass flow dispatched to each responder (kg/s)
        :param default_c: Mix returned when no flow is dispatched (°C)
        :return: A Tuple (mixed return (float), the responders' returns (np.array[float]))
        """
        t_return_tab_c = self.get_treturn_tab_c(prosumer)
        mdot_total_kg_per_s = np.sum(result_mdot_tab_kg_per_s)
        if abs(mdot_total_kg_per_s) <= 1e-8:
            return default_c, t_return_tab_c
        t_mixed_c = np.sum(np.asarray(result_mdot_tab_kg_per_s) * t_return_tab_c) / mdot_total_kg_per_s
        return t_mixed_c, t_return_tab_c

    def _next_return_c(self, prosumer, solver, short, result_mdot_tab_kg_per_s, t_tried_c):
        """
        Next return temperature to try when the producer does not deliver the flows its responders ask for,
        or None once converged. The return is the mix its responders give back for the flows delivered
        (:meth:`_mixed_return_temperature_c`), which depends on the return tried: ``solver`` finds the fixed point.

        :param prosumer: The prosumer object
        :param solver: The :class:`ReturnTemperatureSolver` of this time step
        :param short: Whether the flow delivered differs from the flow requested
        :param result_mdot_tab_kg_per_s: Mass flow dispatched to each responder (kg/s)
        :param t_tried_c: Return temperature the producer was calculated with (°C)
        """
        if len(self._get_mapped_responders(prosumer)) <= 1 or not (short or solver.started):
            return None
        t_mixed_c, t_returns_c = self._mixed_return_temperature_c(prosumer, result_mdot_tab_kg_per_s, t_tried_c)
        return solver.next_guess(t_tried_c, t_mixed_c, t_returns_c)

    def t_m_to_deliver(self, prosumer):
        """
        Calculates the feed temperature and mass flow to deliver
        as well as the expected return temperature in °C and kg/s.

        Get the expected temperatures and mass flow of the responders (mapped downstream controllers).

        Provide the maximal feed temperature.
        Calculate the mass flows to feed to the other responders to provide the same power
        (assuming that the return temperature is not changed!).
        Calculate the return temperature as the average of the expected return temperatures weighted by the mass flows.

        :param prosumer: The prosumer object.
        :return: A Tuple (Feed temperature (float), Return Temperature (float), Mass Flow to deliver (np.array[float]).
        """
        responders = self._get_mapped_responders(prosumer)
        if len(responders) == 0:
            return 0, 0, np.array([])

        # Get the expected temperatures and mass flow of all the responders
        tfeed_tab_c, treturn_tab_c, mdot_tab_kg_per_s = np.array([]), np.array([]), np.array([])
        for responder in responders:
            same_container = False
            for _, controller_row in prosumer.controller.iterrows():
                if controller_row.object is responder:
                    same_container = True
            if same_container:
                tfeed_i, treturn_i, mdot_i = responder.t_m_to_receive(prosumer)
            else:
                for _, mapping_row in prosumer.mapping.iterrows():
                    found_container = False
                    if found_container:
                        break
                    for _, controller_row in mapping_row.object.responder_net.controller.iterrows():
                        if controller_row.object is responder:
                            found_container = True
                            container = mapping_row.object.responder_net
                            tfeed_i, treturn_i, mdot_i = responder.t_m_to_receive(container)
                            break
            tfeed_tab_c = np.append(tfeed_tab_c, tfeed_i)
            treturn_tab_c = np.append(treturn_tab_c, treturn_i)
            mdot_tab_kg_per_s = np.append(mdot_tab_kg_per_s, mdot_i)

        # Provide the maximal feed temperature
        tfeed_res_c = max(tfeed_tab_c)

        # Calculate the mass flows to feed to the other responders to provide the same power
        delta_t_c = np.full(len(treturn_tab_c), tfeed_res_c) - treturn_tab_c
        # Safely compute the flow rate change where the condition is met
        valid_delta_t_c = np.where(delta_t_c != 0, delta_t_c, np.nan)  # Replace 0 with NaN for safety
        mdot_tab_temp_kg_per_s = mdot_tab_kg_per_s * (tfeed_tab_c - treturn_tab_c) / valid_delta_t_c  # Compute safely
        # Replace NaN with 0
        mdot_tab_updated_kg_per_s = np.where(np.isnan(mdot_tab_temp_kg_per_s), 0, mdot_tab_temp_kg_per_s)

        # Calculate the return temperature as the average of the expected return temperatures weighted by the mass flows
        mdot_kg_per_s = np.sum(mdot_tab_updated_kg_per_s)
        treturn_res_c = np.sum(mdot_tab_updated_kg_per_s * treturn_tab_c) / mdot_kg_per_s if abs(mdot_kg_per_s) > 1e-8 else tfeed_res_c

        return tfeed_res_c, treturn_res_c, mdot_tab_updated_kg_per_s

    def _t_m_to_receive_init(self, prosumer):
        """
        Return the expected received Feed temperature, return temperature and mass flow in °C and kg/s.
        This superclass method implements a default behavior that should normally be overridden in the subclasses.

        :param prosumer: The prosumer object
        :return: A Tuple (Feed temperature, return temperature and mass flow)
        """
        tfeed_required_c, treturn_required_c, m_tab = self.t_m_to_deliver(prosumer)
        mdot_required_kg_per_s = sum(m_tab)
        return tfeed_required_c, treturn_required_c, mdot_required_kg_per_s

    def t_m_to_receive(self, prosumer):
        """
        Return the expected received Feed temperature, return temperature and mass flow in °C and kg/s.
        Call the function _t_m_to_receive_init that should normally be overridden in the subclasses, to
        get the expected temperatures and mass flow of the controller
        and calculate the required mass flow and feed temperature that should still be provided
        given the values already mapped in the input to provide the expected values.

        :param prosumer: The prosumer object
        :return: A Tuple (Feed temperature, return temperature and mass flow)
        """
        tfeed_required_c, treturn_required_c, mdot_required_kg_per_s = self._t_m_to_receive_init(prosumer)

        # self.input_mass_flow_with_temp[FluidMixMapping.MASS_FLOW_KEY] = np.nan
        # self.input_mass_flow_with_temp[FluidMixMapping.TEMPERATURE_KEY] = np.nan

        mdot_supplied_kg_per_s = self.input_mass_flow_with_temp[FluidMixMapping.MASS_FLOW_KEY]
        tfeedin_supplied_c = self.input_mass_flow_with_temp[FluidMixMapping.TEMPERATURE_KEY]

        if not np.isnan(mdot_supplied_kg_per_s) and (mdot_required_kg_per_s - mdot_supplied_kg_per_s) < 1e-5:
            # If already all mass flow is supplied, don't required more (even if the temperature is not good)
            mdot_required_kg_per_s = 0
        elif not (np.isnan(mdot_supplied_kg_per_s) or np.isnan(tfeedin_supplied_c)):
            # Else calculate which mass flow and feed temp would provide the required values
                mdot_required_kg_per_s_tmp = mdot_required_kg_per_s - mdot_supplied_kg_per_s
                # tfeed_required_c = (mdot_supplied_kg_per_s * tfeedin_supplied_c) / (mdot_required_kg_per_s * treturn_required_c) / mdot_required_kg_per_s_tmp
                tfeed_required_c = treturn_required_c + ((tfeed_required_c - treturn_required_c) * mdot_required_kg_per_s - (tfeedin_supplied_c - treturn_required_c) * mdot_supplied_kg_per_s) / mdot_required_kg_per_s_tmp
                mdot_required_kg_per_s = mdot_required_kg_per_s_tmp

        self.t_keep_return_c = treturn_required_c

        return tfeed_required_c, treturn_required_c, mdot_required_kg_per_s

    def t_m_to_deliver_for_t(self, prosumer, t_feed_c):
        """
        For a given feed temperature in °C,
        Calculates the mass flow to deliver as well as the expected return temperature in °C and kg/s.

        Used for the element directly connected to a District Heating Network (Heat Exchanger, Heat Pump)
        to assess what would be the required mass flow through the substation for a given feed temperature.

        For a given feed temperature in °C, calculate the required feed mass flow and the expected return temperature
        if this feed temperature is provided.
        This superclass method implement a default behavior that should normally be overridden in the subclasses
        if the model is dependent on the feed temperature.

        :param prosumer: The prosumer object
        :param t_feed_c: The feed temperature
        :return: A Tuple (Feed temperature (float), Return Temperature (float), Mass Flow to deliver (np.array[float])
        """
        responders = self._get_mapped_responders(prosumer)
        # If there is no responder, required no energy
        if len(responders) == 0:
            return 0, 0, np.array([])

        # Get the expected temperatures and mass flow of all responders
        tfeed_tab_c, treturn_tab_c, mdot_tab_kg_per_s = np.array([]), np.array([]), np.array([])
        for responder in responders:
            tfeed_i, treturn_i, mdot_i = responder.t_m_to_receive_for_t(prosumer, t_feed_c)
            tfeed_tab_c = np.append(tfeed_tab_c, tfeed_i)
            treturn_tab_c = np.append(treturn_tab_c, treturn_i)
            mdot_tab_kg_per_s = np.append(mdot_tab_kg_per_s, mdot_i)

        tfeed_res_c = max(tfeed_tab_c)

        # Calculate the mass flows to feed to the other responders to provide the same power
        delta_t_c = np.full(len(treturn_tab_c), tfeed_res_c) - treturn_tab_c
        condition = abs(delta_t_c) > 1e-8
        mdot_tab_kg_per_s *= np.where(condition, (tfeed_tab_c - treturn_tab_c) / delta_t_c, 0)

        # Calculate the return temperature as the average of the expected return temperatures weighted by the mass flows
        mdot_kg_per_s = np.sum(mdot_tab_kg_per_s)
        treturn_res_c = np.sum(mdot_tab_kg_per_s * treturn_tab_c) / mdot_kg_per_s if abs(mdot_kg_per_s) > 1e-8 else tfeed_res_c

        return tfeed_res_c, treturn_res_c, mdot_tab_kg_per_s

    def is_supervisor(self):
        """Return True if this controller is a Supervisor instance (overridden by Supervisor)."""
        return False

    def _t_out_carrying_c(self, q_kw, mdot_kg_per_s, t_in_c, cp_fluid_kj_per_kgk):
        """
        Outlet temperature at which ``mdot_kg_per_s`` heated from ``t_in_c`` carries exactly ``q_kw``, with the
        fluid's cp re-evaluated at the mean temperature.

        :return: (t_out_c, cp_fluid_kj_per_kgk at the mean temperature)
        """
        for _ in range(5):
            t_out_c = t_in_c + q_kw / (cp_fluid_kj_per_kgk * mdot_kg_per_s)
            cp_fluid_kj_per_kgk = self.fluid.get_heat_capacity(CELSIUS_TO_K + (t_out_c + t_in_c) / 2) / 1000
        return t_out_c, cp_fluid_kj_per_kgk
