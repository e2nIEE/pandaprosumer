"""
Module containing the MappedController class.
"""

from warnings import warn
import numpy as np
import pandaprosumer.create
import pandas as pd
import logging as pplog

from pandapower.control.basic_controller import Controller
from pandaprosumer.mapping.fluid_mix import FluidMixMapping

logger = pplog.getLogger(__name__)

#: Relative tolerance between the heat a producer books and the heat its labelled outlet stream carries (cp evaluated
#: at slightly different temperatures along a calculation)
LABEL_REL_TOL = 5e-3
#: A responder that finalizes on a return differing from its promise by more than this power warns (kW)
RETURN_CONTRACT_TOL_KW = 1.0


class EnergyLeakWarning(UserWarning):
    """
    Raised when a producer controller dispatches less mass flow (and thus
    less energy) through the FluidMixMapping than it recorded as its own
    output. This indicates an inconsistency between the producer's
    internal state and what reaches the mapped responders - i.e. energy
    that should be tracked has gone missing at the interface.

    Typical cause: ``overflow_strategy='cap'`` (the legacy backwards-
    compatible setting) on a heat pump clamped to ``min_p_comp_kw``.
    The default ``overflow_strategy='dump_proportional'`` avoids the leak
    by pushing the surplus to the responders; switch to it if the leak
    is unintentional. See the :ref:`overflow_strategy` docs.

    Filter with ``warnings.simplefilter("ignore", EnergyLeakWarning)`` if
    the mismatch is expected and accepted by your model.
    """
    pass


class ControllerStateError(AssertionError):
    """Inconsistent controller state; an AssertionError subclass that is still raised under ``python -O``."""


class MappedController(Controller):
    """
    Base class for all prosumer controllers that are associated to an element and can be mapped.

    :param container: The prosumer/net/energy_system object
    :param basic_prosumer_object: The basic prosumer object
    :param order: The order of the controller
    :param level: The level of the controller
    :param in_service: The in-service status of the controller
    :param index: The index of the controller
    :param drop_same_existing_ctrl: Whether to drop existing controllers of the same type
    :param overwrite: Whether to overwrite existing controllers
    :param name: The name of the controller
    :param matching_params: Matching parameters for the controller
    :param kwargs: Additional keyword arguments
    """

    @classmethod
    def name(cls):
        """Return the controller class identifier used in results and logging."""
        return "mapped_controller"

    def __init__(self, container, basic_prosumer_object, order=0, level=0, in_service=True, index=None,
                 drop_same_existing_ctrl=False, overwrite=False, name=None, matching_params=None, **kwargs):
        """
        Initializes the BasicProsumerController.
        """
        # pandapower >= 3.3 Controller rejects **kwargs, so they are not forwarded
        super().__init__(container, name=name, in_service=in_service, order=order, level=level, index=index,
                         recycle=False, drop_same_existing_ctrl=drop_same_existing_ctrl, initial_run=True,
                         overwrite=overwrite, matching_params=matching_params)

        if getattr(container, "check_order", False):
            if isinstance(order, list):
                if len(order) == 1:
                    order = order[0]
                else:
                    raise ValueError("order must be an integer, or the check should be set to False.")
            self.order = int(order)

            if isinstance(level, list):
                if len(level) == 1:
                    level = level[0]
                else:
                    raise ValueError("order must be an integer, or the check should be set to False.")
            self.level = int(level)

        self.matching_params = dict() if matching_params is None else matching_params
        self.obj = basic_prosumer_object
        self.has_elements = hasattr(self.obj, "element_index") or np.iterable(self.obj) and hasattr(self.obj[0], "element_index")
        self._nb_elements = len(self.obj) if self.has_elements and np.iterable(self.obj) else 1
        self.has_period = False
        self.in_service = in_service

        if np.iterable(self.obj):
            self.input_columns = [name for obj in self.obj for name in obj.input_columns]  # [obj.input_columns for obj in self.obj]
            self.result_columns = [name for obj in self.obj for name in obj.result_columns]  # [obj.result_columns for obj in self.obj]
            self.inputs = np.full([self._nb_elements, len(self.input_columns)], np.nan)  # np.full([self._nb_elements, np.shape(self.input_columns)[1]], np.nan)
            self.step_results = np.full([self._nb_elements, len(self.result_columns)], np.nan)  # np.full([self._nb_elements, np.shape(self.result_columns)[1]], np.nan)
            if hasattr(self.obj[0], "period_index"):
                self.has_period = True
                self.period_index = self.obj[0].period_index
                self.start = container.period.at[self.obj[0].period_index, 'start']
                self.end = container.period.at[self.obj[0].period_index, 'end']
                self.tz = container.period.at[self.obj[0].period_index, 'timezone']
                self.resol = int(container.period.at[self.obj[0].period_index, 'resolution_s'])
                self.time_index = pd.date_range(self.start, self.end, freq='%ss' % self.resol, tz=self.tz)
                self.res = np.zeros([self._nb_elements, len(self.time_index), len(self.result_columns)])
            if self.has_elements:
                self.element_name = [obj.element_name for obj in self.obj]
                self.element_index = [obj.element_index for obj in self.obj]
                self.element_instance = [container[name].loc[index, :] for name, index in zip(self.element_name, self.element_index)]
        else:
            self.input_columns = self.obj.input_columns
            self.result_columns = self.obj.result_columns
            self.inputs = np.full([self._nb_elements, len(self.input_columns)], np.nan)
            self.step_results = np.full([self._nb_elements, len(self.result_columns)], np.nan)

            if hasattr(self.obj, "period_index") and self.obj.period_index is not None:
                if not hasattr(container, "period"):
                    ds = container.controller.object.at[0].df_data
                    if ds is None or ds.df is None:
                        raise ValueError(
                            "No period specified and the first controller doesn't have a data source. Please provide a period.")

                    # Try to detect a datetime column to use as time index
                    datetime_cols = [col for col in ds.df.columns if
                                     pd.api.types.is_datetime64_any_dtype(ds.df[col])]
                    if not datetime_cols:
                        raise ValueError("No datetime column found in the data source to infer the period.")

                    time_col = datetime_cols[0]
                    time_series = ds.df[time_col].sort_values()

                    start = time_series.iloc[0]
                    end = time_series.iloc[-1]

                    try:
                        inferred_freq = pd.infer_freq(time_series.astype("datetime64[ns]"))
                    except (ValueError, TypeError):
                        inferred_freq = None

                    if inferred_freq is None:
                        # Fallback: compute difference between first two timestamps
                        if len(time_series) < 2:
                            raise ValueError("Not enough timestamps to infer frequency.")
                        step = time_series.iloc[1] - time_series.iloc[0]
                    else:
                        step = pd.Timedelta(inferred_freq)
                    resolution_s = int(step.total_seconds())
                    dur = pd.date_range(start, end, freq='%ss' % 3600, tz='utc')
                    container.controller.object.at[0].df_data.df.index = dur
                    # Create the period in the container
                    pandaprosumer.create.create_period(
                        container,
                        resolution_s=resolution_s,
                        start=str(start),
                        end=str(end),
                        timezone='utc',
                        name='default'
                    )

                self.has_period = True
                self.period_index = self.obj.period_index
                self.start = container.period.at[self.obj.period_index, 'start']
                self.end = container.period.at[self.obj.period_index, 'end']
                self.tz = container.period.at[self.obj.period_index, 'timezone']
                self.resol = int(container.period.at[self.obj.period_index, 'resolution_s'])
                self.time_index = pd.date_range(self.start, self.end, freq='%ss' % self.resol, tz=self.tz)
                self.res = np.zeros([self._nb_elements, len(self.time_index), len(self.result_columns)])

            if self.has_elements:
                self.element_name = self.obj.element_name
                self.element_index = self.obj.element_index
                self.element_instance = container[self.element_name].loc[self.element_index, :]

        # Every controller carries the fluid input and outputs: a model without fluid input or output leaves them
        # unused
        self.input_mass_flow_with_temp = {FluidMixMapping.TEMPERATURE_KEY: np.nan,
                                          FluidMixMapping.MASS_FLOW_KEY: np.nan}
        self.result_mass_flow_with_temp = []
        self.time = None
        self.name = name
        self.applied = None
        # Keep the return temperature for the next time step (used only for models with fluid input)
        self.t_keep_return_c = np.nan

    def is_converged(self, container):
        """
            Check if controller already was applied
        """
        return self.applied

    def is_supervisor(self):
        """Return True if this controller is a Supervisor instance (overridden by Supervisor)."""
        return False

    def level_reset(self, container):
        """
        Resets the level for the controller.

        :param container: The container object
        """
        self.applied = False

    def _get_input(self, input_name, container=None):
        """
        Get the value of an input for the controller.

        If the input is not found in the input_columns, raise a KeyError.
        If the input value is nan (nothing is mapped to it), and if 'container' is provided,
        try to get the value from the element associated with the controller.

        :param input_name: The input name
        :param container: The container object
        :return: The value of the input for the controller
        """
        if input_name not in self.input_columns:
            raise KeyError(f"Input '{input_name}' not found in the input columns of the controller")

        index = self.input_columns.index(input_name)
        input_value = self.inputs[0, index]

        if np.isnan(input_value) and container:
            element_value = self._get_element_param(container, input_name)
            return element_value if element_value is not None else np.nan

        return input_value

    def _get_element_param(self, container, attr_name):
        """
        Get a value in the element associate with this controller
        Assume that len(self.element_index) == 1 (only one element associated with the controller)

        NB: Need the container reference, can't use self.element_instance as it is not a reference
        to the instance and will not be up-to-date if a value changed after the controller creation

        :param container: The container (prosumer) object
        :param attr_name: The attribute name
        :return: The value of the attribute for the element associated to the controller
        (default to None if the attribute does not exist)
        """
        if hasattr(container[self.element_name], attr_name):
            return container[self.element_name].loc[self.element_index[0], attr_name]
        else:
            return None

    def _get_mappings(self, container):
        """
        Returns a list of mappings for which this controller is the initiator.

        :param container: The container object
        :return: List of mappings
        """
        if hasattr(container, "mapping"):
            return [item for item in container.mapping[container.mapping["initiator"] == self.index]
            .sort_values("order")[["object", "responder"]].itertuples()]
        else:
            return []
        # return [item for item in container.mapping[container.mapping["initiator"] == self.index]
        # .sort_values("order")[["mapping", "responder"]].itertuples()]

    @staticmethod
    def _resolve_mapped_controller(mapping_obj, controller_index, role):
        """
        Return the controller object of a mapping endpoint, with a clear error if it does not exist.

        :param mapping_obj: The mapping object holding the responder network
        :param controller_index: The index of the controller to resolve
        :param role: 'initiator' or 'responder', used only for the error message
        :return: The resolved controller object
        """
        responder_net = mapping_obj.responder_net
        try:
            return responder_net.controller.loc[controller_index]["object"]
        except KeyError:
            mapping_name = getattr(mapping_obj, "name", type(mapping_obj).__name__)
            existing = list(responder_net.controller.index) if hasattr(responder_net, "controller") else []
            raise KeyError(f"{mapping_name} references a {role} controller #{controller_index} that does not exist "
                           f"in its target network (existing controller indices: {existing}).")

    def _get_mapped_responders(self, container, remove_duplicate=True):
        """
        Returns a list of all the controllers for which this controller is the initiator.

        :param container: The container object
        :return: List of mapped responders
        """
        if not hasattr(container, "mapping"):
            return []
        # Boolean mask for responders matching self.index
        mask_initiator = container.mapping["initiator"] == self.index

        # Boolean mask for objects where no_chain is False
        mask_no_chain = ~container.mapping["object"].apply(lambda r: r.no_chain)

        # Apply masks, sort, and select columns
        filtered_mapping = (
            container.mapping[mask_initiator & mask_no_chain]
            .sort_values("order")
            [["object", "responder"]]
        )

        # Build the list of initiators
        list_responders = [
            self._resolve_mapped_controller(obj, responder, "responder")
            for obj, responder in filtered_mapping.itertuples(index=False)
        ]

        if remove_duplicate:
            return list(dict.fromkeys(list_responders))
        else:
            return list_responders

    def _get_generic_mapped_responders(self, prosumer):
        """
        Returns a list of all the controllers for which this controller is the responder.

        :param prosumer: The prosumer object
        :return: List of mapped responders
        """
        mappings = prosumer.mapping[prosumer.mapping["initiator"] == self.index].sort_values("order")
        responders = []
        for mapping_obj, responder in mappings[["object", "responder"]].itertuples(index=False):
            # A mapping into another container (e.g. a pandapower net) indexes that
            # container's controllers, not this prosumer's.
            if getattr(mapping_obj, "responder_net", prosumer) is not prosumer:
                continue
            responders.append(prosumer.controller.loc[responder]["object"])
        return [responder for responder in responders if not responder.is_supervisor()]

    def _get_mapped_initiators(self, container, remove_duplicate=True):
        """
        Returns a list of all the controllers for which this controller is the responder.

        :param container: The container object
        :return: List of mapped initiators
        """
        if not hasattr(container, "mapping"):
            return []
        # Boolean mask for responders matching self.index
        mask_responder = container.mapping["responder"] == self.index

        # Boolean mask for objects where no_chain is False
        mask_no_chain = ~container.mapping["object"].apply(lambda r: r.no_chain)

        # Apply masks, sort, and select columns
        filtered_mapping = (
            container.mapping[mask_responder & mask_no_chain]
            .sort_values("order")
            [["object", "initiator"]]
        )

        # Build the list of initiators
        list_initiators = [
            self._resolve_mapped_controller(obj, initiator, "initiator")
            for obj, initiator in filtered_mapping.itertuples(index=False)
        ]

        if remove_duplicate:
            return list(dict.fromkeys(list_initiators))
        else:
            return list_initiators

    @staticmethod
    def _controller_level(container, controller):
        """
        Returns the level of a controller in the controller table of a container (an int, or a list of levels).
        The row is found by identity: ``==`` would match a distinct controller with the same parameters.

        :param container: The container object
        :param controller: The controller object
        :return: The level of the controller
        """
        mask = [obj is controller for obj in container.controller.object]
        return container.controller.loc[mask].level.values[0]

    def _get_mapped_initiators_on_same_level(self, container, remove_duplicate=True):
        """
        Returns a list of all the controllers for which this controller is the responder.

        :param container: The container object
        :return: List of mapped initiators
        """
        list_initiators = self._get_mapped_initiators(container, remove_duplicate)
        return [initiator for initiator in list_initiators if self._on_same_level(container, initiator)]

    @staticmethod
    def _levels_overlap(level_a, level_b):
        """
        True if two controller levels share a value. A level is an int or, without check_order, a list of levels.
        """
        return bool(set(np.atleast_1d(level_a).tolist()) & set(np.atleast_1d(level_b).tolist()))

    def _on_same_level(self, container, other):
        """
        True if the controller ``other`` runs on (one of) the level(s) of this controller.
        """
        return self._levels_overlap(self._controller_level(container, self), self._controller_level(container, other))

    def _unapply_initiators(self, container):
        """
        Unapply all the controllers for which this controller is the responder.

        :param container: The container object
        """
        # Recursive unapply all the controllers for which this controller is the responder at the same level
        # so they will be re-executed
        for initiator in self._get_mapped_initiators(container):
            if self._on_same_level(container, initiator) and initiator.applied:
                initiator.applied = False
                for initiator_initiator in initiator._get_mapped_initiators(container):
                    if initiator._on_same_level(container, initiator_initiator):
                        initiator.input_mass_flow_with_temp = {FluidMixMapping.TEMPERATURE_KEY: np.nan,
                                                               FluidMixMapping.MASS_FLOW_KEY: np.nan}
                initiator._unapply_initiators(container)
                initiator._unapply_responders(container)

    def _unapply_responders(self, container):
        """
        Unapply all the controllers for which this controller is the initiator.

        :param container: The container object
        """
        # Recursive unapply all the controllers for which this controller is the initiator
        # so they will be re-executed
        for responder in self._get_mapped_responders(container):
            if self._on_same_level(container, responder) and responder.applied:
                responder.applied = False
                responder.input_mass_flow_with_temp = {FluidMixMapping.TEMPERATURE_KEY: np.nan,
                                                       FluidMixMapping.MASS_FLOW_KEY: np.nan}
                responder._unapply_initiators(container)
                responder._unapply_responders(container)

    def _are_initiators_converged(self, prosumer):
        """
        Check if all the controllers for which this controller is the responder are converged.
        Return True if the controller has no initiator.
        An initiator runs on the same level as this controller or on an earlier one, which has converged already
        this time step: checking all of them only holds this controller back for the initiators of its own level.

        :param prosumer: The prosumer object
        :return: True if all the controllers are converged, False otherwise
        """
        for initiator in self._get_mapped_initiators(prosumer):
            if not initiator.is_converged(prosumer):
                return False
        return True

    def time_step(self, container, time):
        """
        Executes the time step for the controller.

        :param container: The container object
        :param time: The current time step
        """
        super().time_step(container, time)
        self.time = time
        self.step_results = np.full([1, len(self.result_columns)], np.nan)
        self.applied = False

    def control_step(self, container):
        """
        Executes the control step for the controller.

        :param container: The container object
        """
        super().control_step(container)

    def finalize_control(self, container):
        """
        Finalizes the step for the controller.

        :param container: The container object
        :param time: The current time step
        """
        super().finalize_control(container)
        self.inputs = np.full([self._nb_elements, len(self.input_columns)], np.nan)
        self.input_mass_flow_with_temp = {FluidMixMapping.TEMPERATURE_KEY: np.nan,
                                          FluidMixMapping.MASS_FLOW_KEY: np.nan}
        self.t_previous_return_out_c = np.nan
        self.t_previous_feed_in_c = np.nan
        self.mdot_previous_feed_kg_per_s = np.nan

    def time_series_initialization(self, container):
        """
        Initializes the time series for the controller.

        :param container: The prosumer/net/energy_system object
        :return: List of initializations
        """
        return []

    def time_series_finalization(self, container):
        """
        Finalizes the time series for the controller.

        :param container: The container object
        :return: List of finalizations
        """
        if self.has_period:
            return self.res
        else:
            return []

    def repair_control(self, container):
        super().repair_control(container)

    def restore_init_state(self, container):
        super().restore_init_state(container)

    def initialize_control(self, container):
        if getattr(container, "check_order", False): self.check_levels(container)
        super().initialize_control(container)

    def finalize_step(self, container, time):
        super().finalize_step(container, time)

    def set_active(self, container, in_service):
        super().set_active(container, in_service)

    def _merit_order_mass_flow(self, container, mdot_out_available_kg_per_s,
                               mdot_required_tab_kg_per_s, overflow_strategy="cap"):
        """
        Implement a merit order logic: the first mapped element is served first
        and the second one gets the remaining power (if there are two mapped controllers).

        When the available output mass flow exceeds the sum of the responder
        requests, ``overflow_strategy`` controls what happens to the surplus:

        - ``"cap"`` (default, historic behaviour): the surplus is silently
          dropped. Mass and energy delivered to responders will be less than
          what the producer recorded internally - producer controllers that
          want to stay consistent must compensate (typically by raising
          ``t_out_c`` after the call, see the gas/electric boiler).
        - ``"dump_on_last"``: the surplus is added to the last (lowest-priority)
          responder, which then receives more than it requested. This lets a
          producer pushed onto a thermal floor (``min_p_kw`` / ``min_p_comp_kw``)
          discharge the excess as extra mass flow at the producer's natural
          ``t_out_c`` - mirrors the boiler's overshoot pattern but through
          ``mdot`` rather than temperature.
        - ``"dump_proportional"``: the surplus is split across all responders
          in proportion to their original requests (or equally if every
          request is zero).

        :param container: The container object
        :param mdot_out_available_kg_per_s: The total mass flow available at the element output
        :param mdot_required_tab_kg_per_s: The list of the mass flows required by the mapped controllers
        :param overflow_strategy: How to dispatch surplus mass flow ("cap", "dump_on_last", "dump_proportional")

        :return mdot_res_tab_kg_per_s: The list of the mass flows delivered to the mapped controllers
        """

        mdot_res_tab_kg_per_s = []
        mdot_still_to_delivered_kg_per_s = mdot_out_available_kg_per_s
        for mdot_required_responder_i_kg_per_s in mdot_required_tab_kg_per_s:
            mdot_delivered_responder_i_kg_per_s = np.minimum(mdot_required_responder_i_kg_per_s,
                                                             mdot_still_to_delivered_kg_per_s)
            mdot_res_tab_kg_per_s.append(mdot_delivered_responder_i_kg_per_s)
            mdot_still_to_delivered_kg_per_s -= mdot_delivered_responder_i_kg_per_s

        if mdot_still_to_delivered_kg_per_s > 1e-9 and len(mdot_res_tab_kg_per_s) > 0:
            if overflow_strategy == "dump_on_last":
                mdot_res_tab_kg_per_s[-1] = (mdot_res_tab_kg_per_s[-1]
                                             + mdot_still_to_delivered_kg_per_s)
            elif overflow_strategy == "dump_proportional":
                total_req = float(np.sum(mdot_required_tab_kg_per_s))
                if total_req > 1e-9:
                    for i, req in enumerate(mdot_required_tab_kg_per_s):
                        mdot_res_tab_kg_per_s[i] = (mdot_res_tab_kg_per_s[i]
                                                    + mdot_still_to_delivered_kg_per_s * (req / total_req))
                else:
                    share = mdot_still_to_delivered_kg_per_s / len(mdot_res_tab_kg_per_s)
                    for i in range(len(mdot_res_tab_kg_per_s)):
                        mdot_res_tab_kg_per_s[i] = mdot_res_tab_kg_per_s[i] + share
            elif overflow_strategy != "cap":
                raise ValueError(
                    f"Unknown overflow_strategy '{overflow_strategy}'. "
                    "Expected one of: 'cap', 'dump_on_last', 'dump_proportional'."
                )

        return mdot_res_tab_kg_per_s

    def _check(self, condition, message, container=None):
        """
        Raise ControllerStateError, with the controller context, if ``condition`` is false.

        :param condition: The condition that must hold
        :param message: What is wrong (e.g. "t_out_c is NaN"), or a callable returning it, called only on failure
        :param container: The prosumer container, to name it in the message
        """
        if condition:
            return
        if callable(message):
            message = message()
        context = f"{self.name_class()} '{self.name}' at timestep {self.time}"
        if container is not None:
            context += f" in prosumer '{container.name}'"
        raise ControllerStateError(f"{context}: {message}")

    def _check_not_nan(self, container, **values):
        """:meth:`_check` that none of the keyword ``values`` (scalars or arrays) is NaN."""
        for name, value in values.items():
            self._check(not np.isnan(value).any(), f"{name} is NaN", container)

    def _check_non_negative(self, container, **values):
        """:meth:`_check` that each of the keyword ``values`` is >= 0."""
        for name, value in values.items():
            self._check(value >= 0, lambda: f"{name} is negative ({value})", container)

    def _check_fluid_mix_balance(self, container, q_kw, mdot_kg_per_s,
                                 t_out_c, t_in_c, result_mdot_tab_kg_per_s,
                                 cp_fluid_kj_per_kgk=None, tol_kw=1e-3):
        """
        Warn if the producer's recorded mass-flow / thermal output does not
        match what is dispatched to the FluidMix responders, i.e. detect
        an energy leak at the FluidMix interface.

        Should be called by producer controllers at the end of their
        ``control_step``, just before ``finalize``, with their final
        reported state (``q_kw``, ``mdot_kg_per_s``, ``t_out_c``,
        ``t_in_c``) and the per-responder dispatched mass flows.

        Emits ``EnergyLeakWarning`` with the gap in kW and a hint about
        ``overflow_strategy`` when the gap exceeds ``tol_kw``.

        :param container: The prosumer/net/energy_system object
        :param q_kw: Thermal power the producer claims to deliver [kW]
        :param mdot_kg_per_s: Mass flow the producer claims to deliver [kg/s]
        :param t_out_c: Producer outlet temperature [°C]
        :param t_in_c: Producer inlet temperature [°C]
        :param result_mdot_tab_kg_per_s: Per-responder mass flows actually dispatched
        :param cp_fluid_kj_per_kgk: Heat capacity to convert mdot gap to kW;
                                     defaults to 4.19 (water) if omitted
        :param tol_kw: Suppress the warning when |gap| < tol_kw
        """
        if cp_fluid_kj_per_kgk is not None:
            # The heat booked must be the heat the outlet stream carries: a producer that books power on a stream
            # it labels with requested temperatures (or that has no flow) books heat nobody receives
            carried_kw = (0.0 if mdot_kg_per_s is None else float(mdot_kg_per_s)) * cp_fluid_kj_per_kgk \
                * (float(t_out_c) - float(t_in_c))
            label_gap_kw = float(q_kw) - carried_kw
            if abs(label_gap_kw) > max(tol_kw, LABEL_REL_TOL * abs(float(q_kw))):
                warn((f"{self.name_class()} '{self.name}' at timestep {self.time}: books q_kw={q_kw:.3f} kW but "
                      f"its outlet stream ({mdot_kg_per_s} kg/s, {t_in_c:.3f} -> {t_out_c:.3f} degC) carries "
                      f"{carried_kw:.3f} kW: energy leak of {label_gap_kw:.3f} kW at the FluidMix interface."),
                     EnergyLeakWarning, stacklevel=3)
        if mdot_kg_per_s is None or mdot_kg_per_s <= 1e-9:
            return  # Producer is off
        dispatched_mdot = float(np.sum(result_mdot_tab_kg_per_s)) if len(result_mdot_tab_kg_per_s) else 0.0
        mdot_gap = float(mdot_kg_per_s) - dispatched_mdot
        if abs(mdot_gap) < 1e-9:
            return

        cp = cp_fluid_kj_per_kgk if cp_fluid_kj_per_kgk is not None else 4.19
        delta_t = float(t_out_c) - float(t_in_c)
        leak_kw = mdot_gap * cp * delta_t
        if abs(leak_kw) < tol_kw:
            return

        overflow_strategy = self._get_element_param(container, 'overflow_strategy')
        if overflow_strategy is None or (isinstance(overflow_strategy, float) and np.isnan(overflow_strategy)):
            overflow_strategy = "cap"
        hint = ""
        if overflow_strategy == "cap":
            hint = (" Consider setting overflow_strategy='dump_on_last' (or "
                    "'dump_proportional') on this producer to dispatch the surplus "
                    "to a responder instead.")

        warn(
            (f"{self.name_class()} '{self.name}' at timestep {self.time}: "
             f"energy leak of {leak_kw:.3f} kW at the FluidMix interface "
             f"(producer mdot={mdot_kg_per_s:.6f} kg/s, dispatched={dispatched_mdot:.6f} kg/s, "
             f"q_kw={q_kw:.3f} kW, overflow_strategy='{overflow_strategy}').{hint}"),
            EnergyLeakWarning,
            stacklevel=3,
        )

    def _check_return_contract(self, container, t_return_c, mdot_kg_per_s, cp_fluid_kj_per_kgk,
                               tol_kw=RETURN_CONTRACT_TOL_KW):
        """
        Warn when this responder finalizes with a return temperature that differs from the one it promised its
        initiators (``t_keep_return_c``, set in ``t_m_to_receive``), or from the one its single initiator says it
        booked against (``t_booked_return_c``, when it has one).

        The initiators booked their heat against the promise; a responder that accepts a different return (a
        reapply loop that stagnated, an initiator on another level) leaves
        ``mdot * cp * (t_keep_return - t_return)`` booked on one side of the boundary only. Call it in the branch
        that finalizes, with the return actually handed back.

        :param container: The container holding this controller (to find its initiators)
        :param t_return_c: Return temperature actually handed back to the initiators [°C]
        :param mdot_kg_per_s: Mass flow received from the initiators [kg/s]
        :param cp_fluid_kj_per_kgk: Heat capacity of the fluid [kJ/(kg.K)]
        :param tol_kw: Suppress the warning when the leak is below tol_kw
        """
        t_booked_c = self.t_keep_return_c
        # An initiator that heats the water it really gets back instead of the promise (a solar collector, whose
        # pump sets its flow) says which return it booked against.
        initiators = self._get_mapped_initiators(container)
        if len(initiators) == 1:
            t_initiator_c = getattr(initiators[0], "t_booked_return_c", np.nan)
            if t_initiator_c is not None and not np.isnan(t_initiator_c):
                t_booked_c = float(t_initiator_c)
        if np.isnan(t_booked_c) or mdot_kg_per_s is None or np.isnan(mdot_kg_per_s) \
                or mdot_kg_per_s <= 1e-9 or np.isnan(t_return_c):
            return
        leak_kw = float(mdot_kg_per_s) * cp_fluid_kj_per_kgk * (t_booked_c - float(t_return_c))
        if abs(leak_kw) < tol_kw:
            return
        warn((f"{self.name_class()} '{self.name}' at timestep {self.time}: finalizes with a return of "
              f"{t_return_c:.3f} degC to its initiators, which booked against {t_booked_c:.3f} "
              f"degC: energy leak of {leak_kw:.3f} kW at the FluidMix interface ({mdot_kg_per_s:.4f} kg/s)."),
             EnergyLeakWarning, stacklevel=3)

    def finalize(self, container, result, result_fluid_mix=None):
        """
        Function that should be called at the end of the control step of the controllers.
        Write the results of the controller in the result columns for mapping to other responder controllers
        and saving in result history to export to timeseries result data frame

        :param container: The container (prosumer) object
        :param result: The results of the controller
        :param result_fluid_mix: The fluid mixture model (list of dictionaries)
        """
        if len(result):
            if np.isnan(result).any():  # Check that no result is empty
                nan_indexes = np.where(np.isnan(result))[1]
                nan_columns = [self.result_columns[i] for i in nan_indexes]
                raise ValueError(f"Result contains NaN values for controller '{self.name}' in prosumer "
                                 f"'{container.name}' at timestep '{self.time}' for column.s {nan_columns}")
            # Write the result in step_results for GenericMapping
            self.step_results = result
            # Write the result in res tab for saving to timeseries result data frame
            if self.has_period:
                time_step_idx = np.where(self.time_index == self.time)[0][0]
                self.res[:, time_step_idx, :] = result
        # Write result_fluid_mix for FluidMixMapping
        self.result_mass_flow_with_temp = result_fluid_mix

        # Execute all the mappings for which this controller is the initiator
        for row in self._get_mappings(container):
            if row.object.responder_net == container:
                if container.check_order: self.check_mappings_orders(container)
                row.object.map(self, container.controller.loc[row.responder].object)
            else:
                row.object.map(self, row.responder)

        # # Empty the inputs columns to prepare next time step
        # self.inputs = np.full([self._nb_elements, len(self.input_columns)], np.nan)
        # self.input_mass_flow_with_temp = {FluidMixMapping.TEMPERATURE_KEY: np.nan,
        #                                   FluidMixMapping.MASS_FLOW_KEY: np.nan}

    def check_levels(self, container):
        """
        Check that all controllers in the prosumer have the same level, except for controllers of type
        ConstProfile (which are allowed to be executed first).

        Raises:
            ValueError: If there is more than one level among controllers.
        """
        levels = []
        # model = [ConstProfileController]
        for _, ctrl_row in container.controller.iterrows():
            ctrl = ctrl_row.object
            if not ctrl.name_class() == 'const_profile_control' and not ctrl.is_supervisor():
                levels.append(ctrl.level)
        if levels and not all(l == levels[0] for l in levels):
            raise ValueError(
                f"Level error: Not all controllers have the same level. "
                f"Found levels: {set(levels)}."
            )

    def check_mappings_orders(self, container):
        """
        For each initiator in FluidMixMappings, check that the mapping orders are unique and form
        a consecutive sequence of integers starting from 0.

        Raises:
            ValueError: If the order numbers for any initiator are not consecutive.
        """
        filtered_mapping = container.mapping[container.mapping["object"].apply(lambda obj: obj.name == "FluidMixMapping")]
        grouped = filtered_mapping.groupby("initiator")
        for initiator, group in grouped:
            initiator_name = container.controller.iloc[initiator].object.name
            sorted_orders = sorted(group["order"].tolist())
            expected_orders = list(range(len(sorted_orders)))
            if sorted_orders != expected_orders:
                raise ValueError(
                    f"Mapping order error: For initiator '{initiator_name}', the mapping orders {sorted_orders} "
                    f"are not consecutive integers starting at 0 (expected: {expected_orders})."
                )
