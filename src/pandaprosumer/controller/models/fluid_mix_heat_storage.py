"""
Module containing the FluidMixHeatStorageController class.

The FluidMix coupling shared by the hot-water storages (stratified, uniform): what the tank asks its sources
for, how it splits what it receives between its demand (bypass) and itself (charge), when it discharges, the
external charge / discharge setpoints, and the reapply loop that keeps the return temperature promised to the
sources. A storage model only provides the physics of its tank (see the hooks below).
"""

import logging

import numpy as np

from pandaprosumer.controller.base import BasicProsumerController
from pandaprosumer.controller.return_temperature import ReturnTemperatureSolver
from pandaprosumer.mapping import FluidMixMapping
from pandaprosumer.constants import CELSIUS_TO_K, TEMPERATURE_CONVERGENCE_THRESHOLD_C, MAX_RERUN, WATER_FREEZING_POINT_C
from pandaprosumer.controller.models.shs_ports import plug_order
from pandaprosumer.controller.power_cap import _setpoint

logger = logging.getLogger(__name__)

#: The tank is charged AT min_useful_temp_c, so a full tank sits on that threshold and the first wall
#: loss leaves its top a few mK below it. The residual-discharge gate accepts a top layer down to this
#: margin under the threshold, otherwise a full tank refuses to serve exactly when its source falls short.
MIN_USEFUL_MARGIN_K = 0.5
#: Below this charge ΔT (target − bottom layer) the tank is full: it asks its source for no charge.
MIN_CHARGE_DELTA_T_K = 0.5


class FluidMixHeatStorageController(BasicProsumerController):
    """
    Base controller of a hot-water storage mapped with :class:`FluidMixMapping`.

    The tank is described as layers of uniform temperature, bottom first (a single layer for a uniform tank),
    with four connections placed on them (``self._ports``: charge inlet, charge outlet, discharge outlet,
    discharge inlet). The base class handles the coupling with the sources (initiators) and the demands
    (responders). A subclass sets, in its constructor after calling this one, ``self._layer_temps_c`` (list,
    bottom first), ``self.N_l`` (number of layers), ``self._ports`` and ``self.init_layer_temps_c`` (the
    reference of ``e_stored_kwh``), and implements the tank-physics hooks below (the optional ones have a
    default).

    The element must have the parameters ``min_useful_temp_c``, ``max_remaining_capacity_kwh``,
    ``t_discharge_out_tol_c``, ``max_charge_mdot_kg_per_s`` and ``t_charge_target_c``, and its data model the
    optional inputs ``mdot_charge_setpoint_kg_per_s`` and ``mdot_discharge_setpoint_kg_per_s``.
    """

    def __init__(self, prosumer, storage_object, order, level, bypass=True, in_service=True, index=None,
                 name=None, **kwargs):
        """
        Constructor method
        """
        super().__init__(prosumer, storage_object, order=order, level=level, in_service=in_service,
                         index=index, name=name, **kwargs)
        self.fluid = prosumer.fluid
        self.bypass = bypass

        self.t_previous_out_charge_c = np.nan
        self.t_previous_in_charge_c = np.nan
        self.mdot_previous_in_kg_per_s = np.nan
        # Return the source was promised and demand flow the split saw on the pass being reapplied: with the
        # two above they anchor the reapply request on the energy the source delivered (see _reapply_request)
        self.t_previous_keep_return_c = np.nan
        self.mdot_previous_demand_kg_per_s = np.nan

        # Stagnation guard of the reapply loop (see control_step)
        self._reapply_last_t_received_out_c = np.nan
        self._reapply_stagnation_count = 0
        self._reapply_last_time = None

    # ------------------------------------------------------------------------------------------------------
    # Tank physics: implemented by the storage models
    # ------------------------------------------------------------------------------------------------------

    def _layer_masses_kg(self):
        """Mass of each layer (kg), bottom first."""
        raise NotImplementedError

    def _outlet_c(self, mass_kg, from_top, t_inflow_c):
        """
        Mean temperature (°C) of ``mass_kg`` of water leaving the tank over a step: through the charge outlet
        (``from_top=False``, the return to the source) or the discharge outlet (``from_top=True``, the feed
        of the demand), while the same mass enters at ``t_inflow_c``.
        """
        raise NotImplementedError

    def _discharge_mass_for_heat_kg(self, heat_kgk, t_return_c):
        """
        Mass (kg) a discharge must draw over a step to deliver ``heat_kgk`` (kg·K, i.e. energy / cp) above
        ``t_return_c``: the inverse of ``_outlet_c`` on the discharge side. A tank holding less delivers what
        it holds.
        """
        raise NotImplementedError

    def _charge_mass_for_heat_kg(self, heat_kgk, t_charge_in_c):
        """
        Mass (kg) a charge at ``t_charge_in_c`` pushes out of its outlet over a step to store ``heat_kgk``
        (kg·K, i.e. energy / cp): the inverse of ``_outlet_c`` on the charge side.
        """
        raise NotImplementedError

    def _charge_mdot_to_fill(self, t_charge_in_c):
        """Charge mass flow (kg/s) that fills the tank at ``t_charge_in_c`` within one step."""
        raise NotImplementedError

    def _exchange(self, prosumer, mdot_charge_kg_per_s, t_charge_in_c, mdot_discharge_kg_per_s,
                  t_discharge_out_c, t_return_c):
        """
        Move the tank over the step (updates ``self._layer_temps_c``) with the charge and the discharge the
        split decided. The discharge was sized on the discharge outlet's temperature at the start of the step
        (``t_discharge_out_c``): keep the heat it carries, ``mdot_discharge · (t_discharge_out − t_return)``,
        drawing the mass that really carries it.

        :return: ``(mdot_discharge_kg_per_s, t_charge_out_c, t_discharge_out_c)``: the discharge flow and the
            mean temperatures of the water that left through the charge outlet (back to the source) and the
            discharge outlet (to the demand) over the step
        """
        raise NotImplementedError

    def _resolve_ports(self, prosumer, t_charge_c, t_return_c, t_feed_c):
        """
        The layers of the four connections for this step, ``(charge_in, charge_out, discharge_out,
        discharge_in)``. Fixed by default.
        """
        return self._ports

    def _short_circuits(self, t_charge_in_c):
        """
        Whether a charge and a discharge running at once short-circuit the tank (the charge water reaches the
        discharge outlet straight). No by default.
        """
        return False

    def _short_circuit_flow(self, charge, heat, t_charge_in_c, t_demand_in_c):
        """
        Part of the ``charge`` (a mass or a mass flow) that short-circuits to the discharge (see
        ``_short_circuits``): what carries ``heat`` (kg·K, or kg·K/s with a mass flow) from ``t_charge_in_c``
        down to the demand's return ``t_demand_in_c``, at most the whole charge; 0 without a short circuit.
        """
        delta_t_c = t_charge_in_c - t_demand_in_c
        if charge <= 0 or heat <= 0 or not delta_t_c > 1e-9 or not self._short_circuits(t_charge_in_c):
            return 0.0
        return min(charge, heat / delta_t_c)

    def _extra_result_values(self, prosumer):
        """Values of the result columns that follow the common ones, in the data model's order."""
        return []

    def _record_step(self, t_received_in_c, t_demand_in_c, mdot_charge_kg_per_s, mdot_discharge_kg_per_s):
        """Called once per finalized step, for a model that keeps a debug history."""

    # ------------------------------------------------------------------------------------------------------
    # Coupling
    # ------------------------------------------------------------------------------------------------------

    @property
    def _t_received_in_c(self):
        return self.input_mass_flow_with_temp[FluidMixMapping.TEMPERATURE_KEY]

    @property
    def _mdot_received_kg_per_s(self):
        return self.input_mass_flow_with_temp[FluidMixMapping.MASS_FLOW_KEY]

    def _setpoints(self):
        """
        The external ``(charge, discharge)`` mass-flow setpoints (kg/s), NaN when none applies (input not mapped,
        or negative). ``0.0`` is a setpoint: force no charge / no discharge.
        """
        return _setpoint(self, 'mdot_charge_setpoint_kg_per_s'), _setpoint(self, 'mdot_discharge_setpoint_kg_per_s')

    def _min_useful_temp_c(self, prosumer, t_demand_in_c):
        """``min_useful_temp_c``, or 1 K above the demand's return when unset (°C)."""
        t_min_useful_c = self._get_element_param(prosumer, 'min_useful_temp_c')
        if t_min_useful_c is None or np.isnan(t_min_useful_c):
            return t_demand_in_c + 1.0
        return t_min_useful_c

    def _usable_layers(self, prosumer, temps_c, t_demand_in_c):
        """Mask of the layers warm enough to serve the demand: above ``min_useful_temp_c`` (with
        ``MIN_USEFUL_MARGIN_K`` margin) and the demand's return."""
        return ((temps_c >= self._min_useful_temp_c(prosumer, t_demand_in_c) - MIN_USEFUL_MARGIN_K)
                & (temps_c > t_demand_in_c))

    @staticmethod
    def _iso_energy_bypass_mdot(mdot_demand_kg_per_s, t_demand_out_c, t_demand_in_c, t_supply_c):
        """
        Bypass flow that carries the demand energy when it is supplied at ``t_supply_c`` and returns at
        ``t_demand_in_c``: ``mdot_demand·(t_demand_out − t_demand_in)/(t_supply − t_demand_in)``, the same flow
        as a mixing valve blending the supply with the return; ``mdot_demand`` when the supply is not warmer.
        """
        if t_supply_c - t_demand_in_c > 1e-9:
            return mdot_demand_kg_per_s * (t_demand_out_c - t_demand_in_c) / (t_supply_c - t_demand_in_c)
        return mdot_demand_kg_per_s

    def _cap_charge_mdot(self, prosumer, mdot_charge_kg_per_s):
        """Cap the requested charge mass flow at max_charge_mdot_kg_per_s, if set."""
        max_charge_mdot = self._get_element_param(prosumer, 'max_charge_mdot_kg_per_s')
        if max_charge_mdot is not None and not np.isnan(max_charge_mdot):
            return min(mdot_charge_kg_per_s, float(max_charge_mdot))
        return mdot_charge_kg_per_s

    def _is_tank_full(self, prosumer, t_charge_c, mdot_demand_kg_per_s):
        """
        Whether the energy the tank can still store when charged at t_charge_c is below max_remaining_capacity_kwh.
        Shared by the request (_t_m_to_receive_init) and the split (_calculate_heat_storage) so that they agree.
        Without demand the tank is never full, as a surplus could not be diverted.
        """
        t_useful_c = self._get_element_param(prosumer, 'min_useful_temp_c')
        remaining_capacity_kwh = self._get_remaining_capacity_kwh(t_useful_c, t_charge_c)
        return bool(mdot_demand_kg_per_s > 0
                    and remaining_capacity_kwh < self._get_element_param(prosumer, "max_remaining_capacity_kwh"))

    def _responders_served_in_parallel(self, prosumer):
        """
        For each FluidMix responder (in ``t_m_to_deliver`` order), whether one of this storage's own initiators
        also feeds it directly, i.e. the storage sits in parallel with that source on that responder.
        """
        directly_fed = [responder for initiator in self._get_mapped_initiators(prosumer)
                        for responder in initiator._get_mapped_responders(prosumer) if responder is not self]
        return np.array([any(responder is fed for fed in directly_fed)
                         for responder in self._get_mapped_responders(prosumer)], dtype=bool)

    def _residual_discharge_mdot(self, prosumer, e_residual_kgk, t_discharge_out_c, t_demand_in_c):
        """
        Discharge mass flow that carries the residual demand energy ``e_residual_kgk`` (in kg/s·K, i.e.
        mdot·ΔT) at the discharge outlet's temperature, or 0 when the tank is spent.

        Once the outlet layer has fallen below ``min_useful_temp_c`` (minus ``MIN_USEFUL_MARGIN_K``) the tank is
        spent and the demand goes uncovered: otherwise the divisor (t_discharge_out − t_demand_in) → 0 as the
        tank drains and the mass flow explodes. The flow never carries more over the step than the energy
        stored above ``t_demand_in_c``.
        """
        t_min_useful_c = self._min_useful_temp_c(prosumer, t_demand_in_c)
        if t_discharge_out_c >= t_min_useful_c - MIN_USEFUL_MARGIN_K and t_discharge_out_c - t_demand_in_c > 0.5:
            mdot_kg_per_s = max(0.0, e_residual_kgk / (t_discharge_out_c - t_demand_in_c))
            # The flow is sized on the outlet layer's temperature for the whole step: a nearly spent tank (a
            # thin hot top over cold water) would deliver more than it stores. Cap it at the energy stored
            # above the demand return, spread over the step.
            order = self._discharge_order()
            stored_kgk = float(np.sum(self._layer_masses_kg()[order]
                                      * np.maximum(0.0, np.asarray(self._layer_temps_c, dtype=float)[order] - t_demand_in_c)))
            return min(mdot_kg_per_s, stored_kgk / (self.resol * (t_discharge_out_c - t_demand_in_c)))
        return 0.0

    def _usable_discharge_kgk(self, prosumer, t_demand_in_c):
        """
        Heat (kg·K, i.e. energy / cp) a discharge can draw from the tank above ``t_demand_in_c``: the layers
        from the discharge outlet down to the first one under ``min_useful_temp_c`` (``MIN_USEFUL_MARGIN_K``
        margin) or not warmer than the return. Below them the water is too cold to serve the demand.
        """
        order = self._discharge_order()
        temps_c = np.asarray(self._layer_temps_c, dtype=float)[order]
        usable = self._usable_layers(prosumer, temps_c, t_demand_in_c)
        n_usable = len(usable) if usable.all() else int(np.argmin(usable))
        return float(np.sum(self._layer_masses_kg()[order][:n_usable] * (temps_c[:n_usable] - t_demand_in_c)))

    def _forced_discharge_mdot(self, prosumer, mdot_discharge_setpoint_kg_per_s, t_discharge_out_c, t_demand_in_c):
        """
        Discharge flow a forced discharge really gets, expressed as the split sizes discharges (on the outlet
        layer, ``t_discharge_out_c``): the heat the setpoint's MASS carries out of the tank over the step
        (``_outlet_c``), capped at the heat the tank holds above ``min_useful_temp_c``
        (``_usable_discharge_kgk``); 0 when the outlet layer is not warmer than the return. The request side
        (``_t_m_to_receive_init``) and the split (``_apply_setpoints``) must use this same flow.
        """
        delta_t_discharge_c = t_discharge_out_c - t_demand_in_c
        if not delta_t_discharge_c > 0.5:
            return 0.0
        mass_kg = mdot_discharge_setpoint_kg_per_s * self.resol
        heat_kgk = mass_kg * max(0.0, self._outlet_c(mass_kg, True, t_demand_in_c) - t_demand_in_c)
        heat_kgk = min(heat_kgk, self._usable_discharge_kgk(prosumer, t_demand_in_c))
        return heat_kgk / (self.resol * delta_t_discharge_c)

    def _apply_setpoints(self, prosumer, mdot_charge_setpoint_kg_per_s, mdot_discharge_setpoint_kg_per_s,
                         mdot_charge_kg_per_s, mdot_bypass_kg_per_s, mdot_discharge_kg_per_s,
                         mdot_received_kg_per_s, mdot_demand_kg_per_s,
                         t_received_in_c, t_demand_out_c, t_demand_in_c, t_discharge_out_c):
        """
        Override the free charge / bypass / discharge split with the external setpoints, closing the
        mass balance ``charge + bypass == received`` and sizing the remaining free flow so the demand
        energy is met when possible.

        - charge setpoint: clamped to ``[0, received]`` (the tank cannot be charged with mass it never
          received) and ignored when the tank is full; the bypass is the rest of the received stream;
          a free discharge covers the demand energy the bypass does not carry.
        - discharge setpoint: capped at the heat the tank holds above ``min_useful_temp_c`` (zero when the
          outlet layer is not warmer than the return, see ``_forced_discharge_mdot``); a free
          bypass covers the demand energy the discharge does not carry, and the received surplus charges
          the tank (unless it is full, in which case the whole stream is bypassed, as in the free path).

        Returns ``(mdot_charge, mdot_bypass, mdot_discharge)`` in kg/s.
        """
        charge_forced = not np.isnan(mdot_charge_setpoint_kg_per_s)
        discharge_forced = not np.isnan(mdot_discharge_setpoint_kg_per_s)
        if not charge_forced and not discharge_forced:
            return mdot_charge_kg_per_s, mdot_bypass_kg_per_s, mdot_discharge_kg_per_s

        e_demand_kgk = mdot_demand_kg_per_s * (t_demand_out_c - t_demand_in_c)
        delta_t_bypass_c = t_received_in_c - t_demand_in_c
        delta_t_discharge_c = t_discharge_out_c - t_demand_in_c
        tank_full = self._is_tank_full(prosumer, t_received_in_c, mdot_demand_kg_per_s)

        if discharge_forced:
            mdot_discharge_kg_per_s = self._forced_discharge_mdot(prosumer, mdot_discharge_setpoint_kg_per_s,
                                                                  t_discharge_out_c, t_demand_in_c)

        if charge_forced:
            mdot_charge_kg_per_s = 0.0 if tank_full else min(mdot_charge_setpoint_kg_per_s, mdot_received_kg_per_s)
            mdot_bypass_kg_per_s = mdot_received_kg_per_s - mdot_charge_kg_per_s
            if not discharge_forced:
                e_residual_kgk = e_demand_kgk - mdot_bypass_kg_per_s * delta_t_bypass_c
                mdot_discharge_kg_per_s = self._residual_discharge_mdot(prosumer, e_residual_kgk,
                                                                        t_discharge_out_c, t_demand_in_c)
        else:
            # Only the discharge is forced: the bypass covers the demand energy left over, the surplus charges.
            e_residual_kgk = max(0.0, e_demand_kgk - mdot_discharge_kg_per_s * delta_t_discharge_c)
            if delta_t_bypass_c > 1e-9:
                mdot_bypass_needed_kg_per_s = e_residual_kgk / delta_t_bypass_c
            else:
                mdot_bypass_needed_kg_per_s = mdot_demand_kg_per_s if e_residual_kgk > 0 else 0.0
            mdot_bypass_kg_per_s = min(mdot_received_kg_per_s, mdot_bypass_needed_kg_per_s)
            mdot_charge_kg_per_s = mdot_received_kg_per_s - mdot_bypass_kg_per_s
            if tank_full and mdot_charge_kg_per_s > 0:
                mdot_charge_kg_per_s = 0.0
                mdot_bypass_kg_per_s = mdot_received_kg_per_s

        return mdot_charge_kg_per_s, mdot_bypass_kg_per_s, mdot_discharge_kg_per_s

    def _charge_order(self):
        """Layers in the order a charge pushes them out (from its outlet towards its inlet)."""
        charge_in, charge_out, _, _ = self._ports
        return plug_order(charge_out, charge_in)

    def _discharge_order(self):
        """Layers in the order a discharge draws them (from its outlet towards the return inlet)."""
        _, _, discharge_out, discharge_in = self._ports
        return plug_order(discharge_out, discharge_in)

    def _t_m_demand(self, prosumer):
        """
        ``t_m_to_deliver`` with the responders' return bounded by ``WATER_FREEZING_POINT_C``: a network not yet
        settled within a step can report water colder than that, which would otherwise be stored in the tank
        as liquid water below 0 °C.

        :param prosumer: The prosumer object
        :return: A Tuple (Feed temperature, return temperature, mass flows)
        """
        t_demand_out_c, t_demand_in_c, mdot_demand_tab_kg_per_s = self.t_m_to_deliver(prosumer)
        if t_demand_in_c < WATER_FREEZING_POINT_C:
            t_demand_in_c = WATER_FREEZING_POINT_C
            t_demand_out_c = max(t_demand_out_c, t_demand_in_c)
        return t_demand_out_c, t_demand_in_c, mdot_demand_tab_kg_per_s

    def _t_m_to_receive_init(self, prosumer):
        """
        Return the expected received Feed temperature, return temperature and mass flow in °C and kg/s

        :param prosumer: The prosumer object
        :return: A Tuple (Feed temperature, return temperature and mass flow)
        """
        t_demand_out_c, t_demand_in_c, mdot_demand_tab_required_kg_per_s = self._t_m_demand(prosumer)
        has_downstream_demand = np.sum(mdot_demand_tab_required_kg_per_s) >= 1e-6
        # A responder one of the tank's own sources also feeds directly is served by that source: do not ask for
        # its flow a second time (the discharge covers what the source leaves uncovered)
        mdot_demand_tab_required_kg_per_s = np.asarray(mdot_demand_tab_required_kg_per_s, dtype=float)
        served_in_parallel = self._responders_served_in_parallel(prosumer)
        if served_in_parallel.shape != mdot_demand_tab_required_kg_per_s.shape:
            served_in_parallel = np.zeros(mdot_demand_tab_required_kg_per_s.shape, dtype=bool)
        mdot_demand_kg_per_s = float(np.sum(mdot_demand_tab_required_kg_per_s[~served_in_parallel]))
        t_charge_in_c = self._get_element_param(prosumer, 'min_useful_temp_c')

        # If the required feed downstream temperature is null, it means that there is no downstream mapped controller
        # so ask treturn_required_c charge the storage at the min_useful_temp_c
        # (a demand served in parallel still sets the charge temperature: the tank is charged for it)
        if t_demand_out_c < 1e-6 or not has_downstream_demand:
            t_required_in_c = t_charge_in_c
        else:
            t_required_in_c = t_demand_out_c

        # Optional charge target, e.g. the source's design outlet: without it a demand asking for the minimum
        # usable feed has the tank charged at that threshold, with no margin stored
        t_charge_target_c = self._get_element_param(prosumer, 't_charge_target_c')
        if t_charge_target_c is not None and not np.isnan(t_charge_target_c):
            t_required_in_c = max(t_required_in_c, float(t_charge_target_c))

        self._resolve_ports(prosumer, t_required_in_c, t_demand_in_c, t_demand_out_c)

        # The setpoints shape the request as they shape the split (_calculate_heat_storage)
        mdot_charge_setpoint_kg_per_s, mdot_discharge_setpoint_kg_per_s = self._setpoints()

        # Share of the demand the bypass has to serve: all of it, unless a forced
        # discharge already carries part of the demand energy from the outlet layer.
        mdot_bypass_demand_kg_per_s = mdot_demand_kg_per_s
        e_demand_kgk = mdot_demand_kg_per_s * (t_demand_out_c - t_demand_in_c)
        if not np.isnan(mdot_discharge_setpoint_kg_per_s) and e_demand_kgk > 0:
            t_discharge_out_c = self._layer_temps_c[self._ports[2]]
            mdot_discharge_kg_per_s = self._forced_discharge_mdot(prosumer, mdot_discharge_setpoint_kg_per_s,
                                                                  t_discharge_out_c, t_demand_in_c)
            e_residual_kgk = max(0.0, e_demand_kgk - mdot_discharge_kg_per_s * (t_discharge_out_c - t_demand_in_c))
            mdot_bypass_demand_kg_per_s = mdot_demand_kg_per_s * e_residual_kgk / e_demand_kgk

        # If the storage is full -> do not required heat from upstream for charging
        if self._is_tank_full(prosumer, t_required_in_c, mdot_demand_kg_per_s):
            # FixMe: Go here if min_useful_temp_c = t_charge_in_c > t_required_in_c = t_demand_out_c
            forward_request = (t_demand_out_c, t_demand_in_c, mdot_bypass_demand_kg_per_s)
            if np.isnan(self.t_previous_out_charge_c) or not np.isnan(mdot_charge_setpoint_kg_per_s):
                return forward_request
            # A source that delivered more than this bypass (held at its minimum) is re-asked, like a charging
            # tank's source, for what it delivered at the return its surplus gives back (_reapply_request)
            return self._reapply_request(prosumer, t_demand_out_c, t_demand_in_c, mdot_bypass_demand_kg_per_s,
                                         self._t_charge_out, forward_request)

        if not np.isnan(mdot_charge_setpoint_kg_per_s):
            # Forced charge: ask upstream for exactly that (the cap below still applies).
            mdot_charge_kg_per_s = mdot_charge_setpoint_kg_per_s
        else:
            mdot_charge_kg_per_s = self._charge_mdot_to_fill(t_required_in_c)

        # Optional cap so the storage doesn't ask the upstream producer for more mass flow than it can supply
        mdot_charge_kg_per_s = self._cap_charge_mdot(prosumer, mdot_charge_kg_per_s)

        # Iso-energy bypass at the feed the source is asked for, as the split in _calculate_heat_storage
        delta_t_demand_c = t_demand_out_c - t_demand_in_c
        mdot_bypass_kg_per_s = mdot_bypass_demand_kg_per_s
        if t_required_in_c > t_demand_out_c:
            mdot_bypass_kg_per_s = self._iso_energy_bypass_mdot(mdot_bypass_demand_kg_per_s, t_demand_out_c,
                                                                t_demand_in_c, t_required_in_c)

        t_charge_out_c = self._outlet_c(mdot_charge_kg_per_s * self.resol, False, t_required_in_c)
        if t_charge_out_c >= t_required_in_c - 1e-6:
            # The water the charge would push out is no colder than the charge (a tank heated above the
            # source's feed by another source): this source cannot charge it.
            mdot_charge_kg_per_s = 0.0
            t_charge_out_c = t_required_in_c
        mdot_required_kg_per_s = mdot_bypass_kg_per_s + mdot_charge_kg_per_s
        if mdot_required_kg_per_s == 0:
            t_required_out_c = t_required_in_c
        else:
            t_required_out_c = (mdot_bypass_kg_per_s * t_demand_in_c + mdot_charge_kg_per_s * t_charge_out_c) / mdot_required_kg_per_s

        if not np.isnan(self.t_previous_out_charge_c):
            if not np.isnan(mdot_charge_setpoint_kg_per_s):
                # A forced charge keeps the forward request, unless the source delivered less (it is capped):
                # the return then comes from the mass it delivered, never more than the setpoint asked.
                if not self.mdot_previous_in_kg_per_s < mdot_required_kg_per_s - 1e-9:
                    return t_required_in_c, t_required_out_c, mdot_required_kg_per_s
                return self._forced_charge_reapply_request(mdot_charge_kg_per_s,
                                                           (t_required_in_c, t_required_out_c, mdot_required_kg_per_s),
                                                           mdot_bypass_demand_kg_per_s * delta_t_demand_c,
                                                           t_demand_in_c)
            # The bypass share of the demand (all of it unless a forced discharge carries part of it).
            return self._reapply_request(prosumer, t_demand_out_c, t_demand_in_c, mdot_bypass_demand_kg_per_s,
                                         t_charge_out_c,
                                         (t_required_in_c, t_required_out_c, mdot_required_kg_per_s))

        return t_required_in_c, t_required_out_c, mdot_required_kg_per_s

    def _forced_charge_reapply_request(self, mdot_charge_setpoint_kg_per_s, forward_request,
                                       e_demand_kgk_per_s=0.0, t_demand_in_c=np.nan):
        """
        Reapply request of a forced charge the source could not deliver in full: ``_apply_setpoints`` puts
        what arrives into the tank first (up to the setpoint), so all the energy the source delivered charges
        it. Request the mass that energy pushes out of the charge outlet, at its mean temperature.

        The demand ``e_demand_kgk_per_s`` (kg·K/s) is then served by the discharge, and when the tank
        short-circuits (see ``_short_circuits``) the charge water goes to it first: that share comes back at
        the demand's return ``t_demand_in_c``, only the rest pushes water out of the charge outlet.
        """
        t_in_c = self.t_previous_in_charge_c
        t_keep_prev_c = self.t_previous_keep_return_c
        mdot_prev_kg_per_s = self.mdot_previous_in_kg_per_s
        if np.isnan(t_in_c) or np.isnan(t_keep_prev_c) or not mdot_prev_kg_per_s > 0 or t_in_c - t_keep_prev_c <= 1e-9:
            return forward_request
        heat_kgk = mdot_prev_kg_per_s * (t_in_c - t_keep_prev_c) * self.resol
        short_kg = self._short_circuit_flow(mdot_charge_setpoint_kg_per_s * self.resol,
                                            min(heat_kgk, e_demand_kgk_per_s * self.resol), t_in_c, t_demand_in_c)
        if short_kg > 0:
            heat_kgk -= short_kg * (t_in_c - t_demand_in_c)
        net_kg = min(self._charge_mass_for_heat_kg(heat_kgk, t_in_c),
                     mdot_charge_setpoint_kg_per_s * self.resol - short_kg) if heat_kgk > 0 else 0.0
        mass_kg = short_kg + net_kg
        if mass_kg <= 0:
            return forward_request
        t_out_c = self._outlet_c(net_kg, False, t_in_c) if net_kg > 0 else t_in_c
        if short_kg > 0:
            t_out_c = (short_kg * t_demand_in_c + net_kg * t_out_c) / mass_kg
        return t_in_c, t_out_c, mass_kg / self.resol

    def _reapply_request(self, prosumer, t_demand_out_c, t_demand_in_c, mdot_demand_kg_per_s,
                         t_charge_out_c, forward_request):
        """
        Request to send upstream on a reapply pass of the convergence loop, anchored on the energy the source
        delivered on the previous pass (``mdot_previous_in_kg_per_s`` from ``t_previous_keep_return_c`` up to
        ``t_previous_in_charge_c``) rather than on its mass flow: a power-limited source keeps its feed and cuts
        its flow when promised a colder return, so re-requesting the mass does not converge. The energy is split
        as ``_calculate_heat_storage`` does (iso-energy demand bypass first, the rest to charge, no charge when
        the tank is full), so the promised return is the one the split will produce. No
        ``max_charge_mdot_kg_per_s`` cap: it bounds the forward request, and a source pinned at a minimum power
        delivers that energy whatever is asked.

        :return: (feed temperature, return temperature, mass flow) to request
        """
        t_in_c = self.t_previous_in_charge_c
        mdot_prev_kg_per_s = self.mdot_previous_in_kg_per_s
        t_keep_prev_c = self.t_previous_keep_return_c
        if (np.isnan(t_in_c) or np.isnan(mdot_prev_kg_per_s) or np.isnan(t_keep_prev_c)
                or mdot_prev_kg_per_s <= 0 or t_in_c - t_keep_prev_c <= 1e-9):
            return forward_request  # no delivery to anchor on
        self._resolve_ports(prosumer, t_in_c, t_demand_in_c, t_demand_out_c)
        # What each demand asks for: the split dispatches the bypass over them in merit order
        mdot_demand_tab_kg_per_s = np.asarray(self._t_m_demand(prosumer)[2], dtype=float)

        if not np.isnan(self.mdot_previous_demand_kg_per_s):
            # Split as the previous pass's split did: a demand already served in parallel takes no bypass.
            mdot_demand_kg_per_s = min(mdot_demand_kg_per_s, self.mdot_previous_demand_kg_per_s)

        cp_src_j_per_kgk = float(self.fluid.get_heat_capacity(CELSIUS_TO_K + (t_in_c + t_keep_prev_c) / 2))
        q_prev_w = mdot_prev_kg_per_s * cp_src_j_per_kgk * (t_in_c - t_keep_prev_c)

        # Iso-energy demand bypass at the delivered feed temperature
        delta_t_bypass_c = t_in_c - t_demand_in_c
        if delta_t_bypass_c > 1e-9:
            mdot_bypass_full_kg_per_s = self._iso_energy_bypass_mdot(mdot_demand_kg_per_s, t_demand_out_c,
                                                                     t_demand_in_c, t_in_c)
            cp_bypass_j_per_kgk = float(self.fluid.get_heat_capacity(CELSIUS_TO_K + (t_in_c + t_demand_in_c) / 2))
            q_bypass_full_w = mdot_bypass_full_kg_per_s * cp_bypass_j_per_kgk * delta_t_bypass_c
        else:
            mdot_bypass_full_kg_per_s = 0.0
            cp_bypass_j_per_kgk = np.nan
            q_bypass_full_w = 0.0

        # A full tank bypasses the whole stream
        if q_prev_w >= q_bypass_full_w and not self._is_tank_full(prosumer, t_in_c, mdot_demand_kg_per_s):
            # Source covers the demand bypass; the surplus energy charges the tank. The charge mass and its
            # return come from the same outflow the split will book (the return depends on the mass).
            mdot_bypass_kg_per_s = mdot_bypass_full_kg_per_s
            cp_charge_j_per_kgk = float(self.fluid.get_heat_capacity(CELSIUS_TO_K + (t_in_c + t_charge_out_c) / 2))
            heat_kgk = max(0.0, q_prev_w - q_bypass_full_w) * self.resol / cp_charge_j_per_kgk
            mass_kg = self._charge_mass_for_heat_kg(heat_kgk, t_in_c)
            if mdot_demand_kg_per_s > 0:
                # The split sends what the tank cannot take within the step to the demand
                mass_kg = min(mass_kg, self._charge_mdot_to_fill(t_in_c) * self.resol)
            mdot_charge_kg_per_s = mass_kg / self.resol
            t_charge_out_c = self._outlet_c(mass_kg, False, t_in_c)
            stored_kgk = mass_kg * (t_in_c - t_charge_out_c)
            if mdot_demand_kg_per_s > 0 and heat_kgk - stored_kgk > 1e-9 and delta_t_bypass_c > 1e-9:
                mdot_bypass_kg_per_s += (heat_kgk - stored_kgk) / self.resol / delta_t_bypass_c
            t_bypass_return_c, _ = self._bypass_return_c(prosumer, mdot_bypass_kg_per_s, mdot_demand_tab_kg_per_s,
                                                         t_demand_in_c)
        else:
            # The source cannot even cover the bypass (the tank discharges the rest), or the tank is full:
            # no charge, the delivered energy goes to the demand
            mdot_charge_kg_per_s = 0.0
            mdot_bypass_kg_per_s = 0.0
            t_bypass_return_c = t_demand_in_c
            if delta_t_bypass_c > 1e-9:
                # A source held at its minimum delivers more than the demands ask for: the surplus goes to the
                # last demand, so the return is their mix for those flows, which sets the bypass flow (fixed point)
                return_solver = ReturnTemperatureSolver()
                for _ in range(MAX_RERUN):
                    cp_bypass_j_per_kgk = float(self.fluid.get_heat_capacity(
                        CELSIUS_TO_K + (t_in_c + t_bypass_return_c) / 2))
                    mdot_bypass_kg_per_s = q_prev_w / (cp_bypass_j_per_kgk * (t_in_c - t_bypass_return_c))
                    t_mixed_c, t_returns_c = self._bypass_return_c(prosumer, mdot_bypass_kg_per_s,
                                                                   mdot_demand_tab_kg_per_s, t_demand_in_c)
                    t_next_c = return_solver.next_guess(t_bypass_return_c, t_mixed_c, t_returns_c)
                    if t_next_c is None or t_in_c - t_next_c <= 1e-9:
                        break
                    t_bypass_return_c = t_next_c

        mdot_required_kg_per_s = mdot_bypass_kg_per_s + mdot_charge_kg_per_s
        if mdot_required_kg_per_s > 1e-12:
            t_required_out_c = (mdot_charge_kg_per_s * t_charge_out_c
                                + mdot_bypass_kg_per_s * t_bypass_return_c) / mdot_required_kg_per_s
        else:
            t_required_out_c = t_in_c
        return t_in_c, t_required_out_c, mdot_required_kg_per_s

    def _bypass_return_c(self, prosumer, mdot_bypass_kg_per_s, mdot_demand_tab_kg_per_s, t_demand_in_c):
        """
        Return (°C) of a bypass of ``mdot_bypass_kg_per_s`` to the demands: the demanded mix ``t_demand_in_c``
        up to what they ask for; beyond it, their mix for the flows the split dispatches, the surplus going to
        the last one (``dump_on_last``, as in :meth:`control_step`).

        :return: A Tuple (return (float), the demands' returns (np.array[float]))
        """
        if mdot_bypass_kg_per_s <= np.sum(mdot_demand_tab_kg_per_s) + 1e-9:
            return t_demand_in_c, self.get_treturn_tab_c(prosumer)
        result_mdot_tab_kg_per_s = self._merit_order_mass_flow(prosumer, mdot_bypass_kg_per_s,
                                                               mdot_demand_tab_kg_per_s,
                                                               overflow_strategy="dump_on_last")
        return self._mixed_return_temperature_c(prosumer, result_mdot_tab_kg_per_s, t_demand_in_c)

    @property
    def _t_charge_out(self):
        """
        Temperature of the fluid returned to the initiator in °C (the charge outlet's layer)
        """
        return self._layer_temps_c[self._ports[1]]

    def _get_remaining_capacity_kwh(self, extraction_temp_c, t_charge_c):
        """
        Heat (kWh) a charge at ``t_charge_c`` can still put into the tank: every current layer colder than the
        charge brought up to it. Zero when the charge is not warmer than the useful extraction temperature (it
        would store nothing usable).

        :param extraction_temp_c: Useful extraction temperature (°C)
        :param t_charge_c: Charge temperature (°C)
        :return: Remaining capacity (kWh)
        """
        if t_charge_c < extraction_temp_c - .1:
            return 0.
        temps_c = np.asarray(self._layer_temps_c, dtype=float)
        per_layer_j = (self._layer_masses_kg() * np.asarray(self.fluid.get_heat_capacity(CELSIUS_TO_K + temps_c))
                       * np.maximum(0., t_charge_c - temps_c))
        return float(np.sum(per_layer_j)) / 3.6e6

    def _get_stored_energy_kwh(self, t_extraction_c):
        """
        Stored energy E(t) at any time, compared to the initial state (``init_layer_temps_c``)

        :param t_extraction_c: Useful Extraction temperature (only the layers above this level are counted) (°C)
        :type t_extraction_c: float
        :return: Stored energy E(t) compared to initial state (kWh)
        """
        temps_c = np.asarray(self._layer_temps_c, dtype=float)
        per_layer_j = (self._layer_masses_kg() * np.asarray(self.fluid.get_heat_capacity(CELSIUS_TO_K + temps_c))
                       * (temps_c - np.asarray(self.init_layer_temps_c, dtype=float)))
        return float(np.sum(per_layer_j[temps_c >= t_extraction_c - .1])) / 3.6e6

    def _calculate_heat_storage(self, prosumer, mdot_demand_kg_per_s, t_received_in_c, t_demand_out_c, t_demand_in_c,
                                t_discharge_out_c, mdot_received_kg_per_s):

        # The received stream is NaN when no source is running: it carries no flow. Make it a zero flow, else
        # NaN would propagate to every layer.
        if np.isnan(mdot_received_kg_per_s):
            mdot_received_kg_per_s = 0.0
        if np.isnan(t_received_in_c):
            assert mdot_received_kg_per_s == 0, (
                f"Storage {self.name}: received {mdot_received_kg_per_s} kg/s at a NaN temperature at timestep "
                f"{self.time}")
            t_received_in_c = float(self._layer_temps_c[-1])
        if np.isnan(t_demand_in_c):
            assert mdot_demand_kg_per_s == 0, (
                f"Storage {self.name}: demand of {mdot_demand_kg_per_s} kg/s with a NaN return temperature at "
                f"timestep {self.time}")
            t_demand_in_c = float(self._layer_temps_c[0])
        self._resolve_ports(prosumer, t_received_in_c, t_demand_in_c, t_demand_out_c)

        if not self.bypass:
            mdot_charge_kg_per_s = mdot_received_kg_per_s
            mdot_discharge_kg_per_s = mdot_demand_kg_per_s
            mdot_bypass_kg_per_s = 0
            t_bypass_in_c = t_received_in_c
        else:
            # Iso-energy bypass: the received stream delivered straight to the demand at t_received_in_c
            mdot_toprovide_kg_per_s = self._iso_energy_bypass_mdot(mdot_demand_kg_per_s, t_demand_out_c,
                                                                   t_demand_in_c, t_received_in_c)
            if mdot_toprovide_kg_per_s > mdot_received_kg_per_s:
                # If this energy cannot be provided, no charging but discharge
                mdot_bypass_kg_per_s = mdot_received_kg_per_s
                t_bypass_in_c = t_received_in_c
                mdot_charge_kg_per_s = 0
                # Demand energy the bypass does not carry (iso-energy)
                e_residual_kgk = (mdot_demand_kg_per_s * (t_demand_out_c - t_demand_in_c)
                                  - mdot_bypass_kg_per_s * (t_received_in_c - t_demand_in_c))
                # If the required output temperature is between the feed and outlet layer temperature, calculate
                # the discharge mass flow to get this required temperature
                if abs(t_demand_out_c - t_discharge_out_c) > self._get_element_param(prosumer, "t_discharge_out_tol_c"):
                    mdot_discharge_kg_per_s = mdot_bypass_kg_per_s * (t_received_in_c - t_demand_out_c) / (
                            t_demand_out_c - t_discharge_out_c)
                    if mdot_discharge_kg_per_s > 0:
                        # Capped at the residual energy: with the outlet layer just under the demand's feed, the
                        # mixing formula draws an unbounded flow of lukewarm water
                        delta_t_discharge_c = t_discharge_out_c - t_demand_in_c
                        mdot_discharge_kg_per_s = (min(mdot_discharge_kg_per_s,
                                                       max(0.0, e_residual_kgk) / delta_t_discharge_c)
                                                   if delta_t_discharge_c > 1e-9 else 0.0)
                else:
                    mdot_discharge_kg_per_s = mdot_demand_kg_per_s - mdot_bypass_kg_per_s
                if mdot_discharge_kg_per_s <= 0 and mdot_demand_kg_per_s > 0:
                    # No bypass flow (no source running): the mixing formula gives no discharge. Discharge the
                    # demand energy the bypass does not carry instead (see _residual_discharge_mdot).
                    mdot_discharge_kg_per_s = self._residual_discharge_mdot(prosumer, e_residual_kgk,
                                                                            t_discharge_out_c, t_demand_in_c)
            else:
                # The bypass serves the demand, the surplus charges the tank. A full tank cannot store it: bypass
                # the whole received stream to the demand (over-serving it, q_uncovered < 0), so the return stays
                # the demand return the source was promised and no energy is lost.
                if self._is_tank_full(prosumer, t_received_in_c, mdot_demand_kg_per_s):
                    mdot_charge_kg_per_s = 0.0
                    mdot_bypass_kg_per_s = mdot_received_kg_per_s
                else:
                    mdot_bypass_kg_per_s = mdot_toprovide_kg_per_s
                    mdot_charge_kg_per_s = mdot_received_kg_per_s - mdot_bypass_kg_per_s
                mdot_discharge_kg_per_s = 0
                t_bypass_in_c = t_received_in_c

        # External setpoints override the free split above, keeping charge + bypass == received
        mdot_charge_setpoint_kg_per_s, mdot_discharge_setpoint_kg_per_s = self._setpoints()
        mdot_charge_kg_per_s, mdot_bypass_kg_per_s, mdot_discharge_kg_per_s = self._apply_setpoints(
            prosumer, mdot_charge_setpoint_kg_per_s, mdot_discharge_setpoint_kg_per_s,
            mdot_charge_kg_per_s, mdot_bypass_kg_per_s, mdot_discharge_kg_per_s,
            mdot_received_kg_per_s, mdot_demand_kg_per_s,
            t_received_in_c, t_demand_out_c, t_demand_in_c, t_discharge_out_c)

        # A NaN flow reaching the layer solver would corrupt every layer
        if np.isnan(mdot_charge_kg_per_s):
            mdot_charge_kg_per_s = 0.0
        if np.isnan(mdot_discharge_kg_per_s):
            mdot_discharge_kg_per_s = 0.0

        # A charge larger than what fills the tank within the step would pass through and return hot: with a
        # demand downstream, the excess goes to it instead (over-serving it, like the full-tank bypass)
        if mdot_demand_kg_per_s > 0 and np.isnan(mdot_charge_setpoint_kg_per_s):
            mdot_fill_kg_per_s = self._charge_mdot_to_fill(t_received_in_c)
            if mdot_charge_kg_per_s > mdot_fill_kg_per_s:
                mdot_bypass_kg_per_s += mdot_charge_kg_per_s - mdot_fill_kg_per_s
                mdot_charge_kg_per_s = mdot_fill_kg_per_s
                t_bypass_in_c = t_received_in_c

        mdot_discharge_kg_per_s, t_charge_out_c, t_discharge_out_c = self._exchange(
            prosumer, mdot_charge_kg_per_s, t_received_in_c, mdot_discharge_kg_per_s, t_discharge_out_c,
            t_demand_in_c)

        cp_discharge_j_per_kgk = float(self.fluid.get_heat_capacity(CELSIUS_TO_K + (t_discharge_out_c + t_demand_in_c) / 2))
        q_discharge_kw = mdot_discharge_kg_per_s * cp_discharge_j_per_kgk * (t_discharge_out_c - t_demand_in_c) / 1e3

        # Stored: every layer against the initial state. Usable: the layers the demand can still draw (see
        # _residual_discharge_mdot), above its return.
        e_stored_kwh = self._get_stored_energy_kwh(-np.inf)
        temps_c = np.asarray(self._layer_temps_c, dtype=float)
        usable = self._usable_layers(prosumer, temps_c, t_demand_in_c)
        e_usable_kwh = float(np.sum((self._layer_masses_kg() * np.asarray(self.fluid.get_heat_capacity(CELSIUS_TO_K + temps_c))
                                     * (temps_c - t_demand_in_c))[usable])) / 3.6e6

        cp_bypass_j_per_kgk = self.fluid.get_heat_capacity(CELSIUS_TO_K + (t_bypass_in_c + t_demand_in_c) / 2)
        q_bypass_kw = mdot_bypass_kg_per_s * cp_bypass_j_per_kgk * (t_bypass_in_c - t_demand_in_c) / 1e3
        q_delivered_kw = q_discharge_kw + q_bypass_kw

        mdot_delivered_kg_per_s = mdot_bypass_kg_per_s + mdot_discharge_kg_per_s

        if mdot_delivered_kg_per_s > 0:
            t_delivered_out_c = (t_bypass_in_c * mdot_bypass_kg_per_s + t_discharge_out_c * mdot_discharge_kg_per_s) / mdot_delivered_kg_per_s
        else:
            t_delivered_out_c = t_discharge_out_c

        if abs(mdot_charge_kg_per_s + mdot_bypass_kg_per_s) < 1e-3:
            # Idle storage (no charge / no bypass): return the (NaN-cleaned) inflow temperature, q_received = 0
            t_received_out_c = t_received_in_c
        else:
            t_received_out_c = (mdot_charge_kg_per_s * t_charge_out_c + mdot_bypass_kg_per_s * t_demand_in_c) / (mdot_charge_kg_per_s + mdot_bypass_kg_per_s)

        cp_received_j_per_kgk = self.fluid.get_heat_capacity(CELSIUS_TO_K + (t_received_in_c + t_received_out_c) / 2)
        q_received_kw = mdot_received_kg_per_s * cp_received_j_per_kgk * (t_received_in_c - t_received_out_c) / 1e3

        cp_charge_j_per_kgk = self.fluid.get_heat_capacity(CELSIUS_TO_K + (t_received_in_c + t_charge_out_c) / 2)
        q_charge_kw = mdot_charge_kg_per_s * cp_charge_j_per_kgk * (t_received_in_c - t_charge_out_c) / 1e3

        return (q_delivered_kw, q_bypass_kw, q_discharge_kw, q_received_kw, q_charge_kw, e_stored_kwh, e_usable_kwh,
                mdot_received_kg_per_s, t_received_in_c, t_received_out_c,
                mdot_delivered_kg_per_s, t_demand_in_c, t_delivered_out_c,
                mdot_charge_kg_per_s, t_charge_out_c,
                mdot_discharge_kg_per_s, t_discharge_out_c)

    def _save_state(self):
        """Backup states before Run"""
        self._backup_state = {
            "layer_temps_c": list(self._layer_temps_c),
        }

    def _restore_state(self):
        """Restore states before Rerun"""
        if hasattr(self, "_backup_state"):
            self._layer_temps_c = self._backup_state["layer_temps_c"]

    def control_step(self, prosumer):
        """
        Executes the control step for the controller.

        :param prosumer: The prosumer object
        """

        if not prosumer.rerun:
            self._save_state()
        else:
            self._restore_state()

        if not (self.in_service and getattr(prosumer, self.obj.element_name).iloc[self.obj.element_index[0]].in_service):
            self.applied = True
            return

        super().control_step(prosumer)

        if not self._are_initiators_converged(prosumer):
            # If some of the initiators are not converged, do not run the control step
            self._unapply_initiators(prosumer)
            self.input_mass_flow_with_temp = {FluidMixMapping.TEMPERATURE_KEY: np.nan,
                                              FluidMixMapping.MASS_FLOW_KEY: np.nan}
            return

        # When discharging, the temperature of the fluid that will be added at the discharge inlet of the storage
        # is the temperature returned by the downstream elements.
        # Simple average of the temperatures but will have to be weighted by the mass flows in the future
        t_demand_out_c, t_demand_in_c, mdot_demand_tab_kg_per_s = self._t_m_demand(prosumer)
        mdot_demand_kg_per_s = sum(mdot_demand_tab_kg_per_s)
        # The discharge temperature is the one of the discharge outlet's layer (the top by default)
        self._resolve_ports(prosumer, self._t_received_in_c, t_demand_in_c, t_demand_out_c)
        t_discharge_out_c = self._layer_temps_c[self._ports[2]]

        assert mdot_demand_kg_per_s >= 0, f"Storage {self.name} mdot_demand_kg_per_s is negative ({mdot_demand_kg_per_s}) for timestep {self.time} in prosumer {prosumer.name}"
        assert t_demand_out_c >= t_demand_in_c, f"Storage {self.name} t_demand_out_c < t_demand_in_c is negative ({t_demand_out_c} < {t_demand_in_c}) for timestep {self.time} in prosumer {prosumer.name}"
        assert t_demand_in_c >= 0, f"Storage {self.name} t_demand_in_c is negative ({t_demand_in_c}) for timestep {self.time} in prosumer {prosumer.name}"

        layer_temp_init_c = self._layer_temps_c.copy()
        # Every pass starts from the tank as it is, not from the previous pass's outlet temperature: otherwise
        # the discharge sizing can switch formula between passes and the return has no fixed point
        t_discharge_out_init_c = t_discharge_out_c

        return_solver = ReturnTemperatureSolver()
        rerun = True
        nb_runs = 0
        while rerun:
            nb_runs += 1
            self._layer_temps_c = layer_temp_init_c.copy()

            (q_delivered_kw, q_bypass_kw, q_discharge_kw, q_received_kw, q_charge_kw, e_stored_kwh, e_usable_kwh,
             mdot_received_kg_per_s, t_received_in_c, t_received_out_c,
             mdot_delivered_kg_per_s, t_demand_in_c, t_delivered_out_c,
             mdot_charge_kg_per_s, t_charge_out_c,
             mdot_discharge_kg_per_s, t_discharge_out_c) = self._calculate_heat_storage(prosumer,
                                                                                        mdot_demand_kg_per_s,
                                                                                        self._t_received_in_c,
                                                                                        t_demand_out_c,
                                                                                        t_demand_in_c,
                                                                                        t_discharge_out_init_c,
                                                                                        self._mdot_received_kg_per_s)

            # dump_on_last: a surplus the full tank could not store over-serves the last demand instead of being dropped
            result_mdot_tab_kg_per_s = self._merit_order_mass_flow(prosumer,
                                                                   mdot_delivered_kg_per_s,
                                                                   mdot_demand_tab_kg_per_s,
                                                                   overflow_strategy="dump_on_last")

            rerun = False
            # Short of the requested flow, or dumping a surplus on the last demand: the return is the demands' mix
            t_return_next_c = self._next_return_c(prosumer, return_solver,
                                                  abs(mdot_delivered_kg_per_s - mdot_demand_kg_per_s) > 1e-9,
                                                  result_mdot_tab_kg_per_s, t_demand_in_c)
            if t_return_next_c is not None:
                if nb_runs >= MAX_RERUN:
                    logger.warning(
                        f"Storage {self.name}: return of its demands not converged after {MAX_RERUN} iterations "
                        f"({t_demand_in_c:.3f} °C calculated, {t_return_next_c:.3f} °C next) at "
                        f"timestep {self.time} in prosumer {prosumer.name}")
                else:
                    t_demand_in_c = t_return_next_c
                    rerun = True

        self.last_result = {
            "mdot_received_kg_per_s": mdot_received_kg_per_s,
            "t_received_in_c": t_received_in_c,
            "t_received_out_c": t_received_out_c,
            "q_received_kw": q_received_kw,
            "mdot_charge_kg_per_s": mdot_charge_kg_per_s,
            "t_charge_in_c": t_received_in_c,
            "t_charge_out_c": t_charge_out_c,
            "q_charge_kw": q_charge_kw,
            "mdot_discharge_kg_per_s": mdot_discharge_kg_per_s,
            "t_discharge_in_c": t_demand_in_c,
            "t_discharge_out_c": t_discharge_out_c,
            "q_discharge_kw": q_discharge_kw,
            "mdot_delivered_kg_per_s": mdot_delivered_kg_per_s,
            "t_delivered_in_c": t_demand_in_c,
            "t_delivered_out_c": t_delivered_out_c,
            "q_delivered_kw": q_delivered_kw,
            "e_stored_kwh": e_stored_kwh,
            "e_usable_kwh": e_usable_kwh,
        }
        extra_values = self._extra_result_values(prosumer)
        extra_columns = self.result_columns[len(self.last_result):]
        if len(extra_values) != len(extra_columns):
            raise ValueError(f"{type(self).__name__}._extra_result_values returned {len(extra_values)} values for the "
                             f"{len(extra_columns)} columns after the common ones: {list(extra_columns)}")
        self.last_result.update(zip(extra_columns, extra_values))
        result = np.array([[mdot_received_kg_per_s, t_received_in_c, t_received_out_c, q_received_kw,
                            mdot_charge_kg_per_s, t_received_in_c, t_charge_out_c, q_charge_kw,
                            mdot_discharge_kg_per_s, t_demand_in_c, t_discharge_out_c, q_discharge_kw,
                            mdot_delivered_kg_per_s, t_demand_in_c, t_delivered_out_c, q_delivered_kw,
                            e_stored_kwh, e_usable_kwh, *extra_values]])

        result_fluid_mix = []
        for mdot_kg_per_s in result_mdot_tab_kg_per_s:
            result_fluid_mix.append({FluidMixMapping.TEMPERATURE_KEY: t_delivered_out_c,
                                     FluidMixMapping.MASS_FLOW_KEY: mdot_kg_per_s})

        self._record_step(t_received_in_c, t_demand_in_c, mdot_charge_kg_per_s, mdot_discharge_kg_per_s)

        # A return that no longer moves over consecutive reapply passes of a step is a fixed point the source
        # cannot reconcile: accept it rather than exhaust the outer max_iter budget
        STAGNATION_TOL_C = 1e-2
        MAX_REAPPLY_STAGNATION_COUNT = 3
        if self._reapply_last_time != self.time:
            # New timestep -- reset stagnation tracking.
            self._reapply_last_time = self.time
            self._reapply_last_t_received_out_c = np.nan
            self._reapply_stagnation_count = 0
        if (not np.isnan(self._reapply_last_t_received_out_c)
                and not np.isnan(t_received_out_c)
                and abs(t_received_out_c - self._reapply_last_t_received_out_c) < STAGNATION_TOL_C):
            self._reapply_stagnation_count += 1
        else:
            self._reapply_stagnation_count = 0
        self._reapply_last_t_received_out_c = t_received_out_c
        stagnated = self._reapply_stagnation_count >= MAX_REAPPLY_STAGNATION_COUNT

        if np.isnan(self.t_keep_return_c) or mdot_received_kg_per_s == 0 or abs(t_received_out_c - self.t_keep_return_c) < TEMPERATURE_CONVERGENCE_THRESHOLD_C or len(self._get_mapped_initiators_on_same_level(prosumer)) == 0 or stagnated:
            # If the actual output temperature is the same as the promised one, the storage is correctly applied.
            # Also break out when the reapply loop has stagnated -- see comment above. Then the return differs from
            # the promise the sources booked against: say so (EnergyLeakWarning) rather than lose it silently.
            self._check_return_contract(prosumer, t_received_out_c, mdot_received_kg_per_s,
                                        float(self.fluid.get_heat_capacity(
                                            CELSIUS_TO_K + (t_received_out_c + self.t_keep_return_c) / 2)) / 1e3)
            self.finalize(prosumer, result, result_fluid_mix)
            self.applied = True
            self.t_previous_out_charge_c = np.nan
            self.t_previous_in_charge_c = np.nan
            self.mdot_previous_in_kg_per_s = np.nan
            self.t_previous_keep_return_c = np.nan
            self.mdot_previous_demand_kg_per_s = np.nan
            self._reapply_last_t_received_out_c = np.nan
            self._reapply_stagnation_count = 0
        else:
            # Else, reapply the upstream controllers with the new temperature so no energy appears or disappears
            self._layer_temps_c = layer_temp_init_c
            self._unapply_initiators(prosumer)
            self.t_previous_out_charge_c = t_received_out_c
            self.t_previous_in_charge_c = t_received_in_c
            # What the source delivered on this pass and the return it was promised anchor the next request
            self.mdot_previous_in_kg_per_s = mdot_received_kg_per_s
            self.t_previous_keep_return_c = self.t_keep_return_c
            self.mdot_previous_demand_kg_per_s = mdot_demand_kg_per_s
            self.input_mass_flow_with_temp = {FluidMixMapping.TEMPERATURE_KEY: np.nan,
                                              FluidMixMapping.MASS_FLOW_KEY: np.nan}
