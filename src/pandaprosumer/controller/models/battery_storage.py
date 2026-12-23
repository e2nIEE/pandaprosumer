"""
Module containing the BatteryStorageController class.
"""
from collections import namedtuple

import numpy as np

from pandaprosumer.controller.base import BasicProsumerController

BatteryParams = namedtuple("BatteryParams", [
    "e_capacity_kwh", "p_charge_max_kw", "p_discharge_max_kw", "eta_charge", "eta_discharge",
    "soc_min", "soc_max", "self_discharge_per_hour",
])


class BatteryStorageController(BasicProsumerController):
    """
    Controller for battery storage systems.

    Sign convention
    ---------------
    p_requested_kw > 0:
        Battery discharge

    p_requested_kw < 0:
        Battery charge
    """

    def name_class(self):
        return "battery_storage_controller"

    def __init__(self, prosumer, battery_storage_object, order, level, init_soc=0., in_service=True, index=None, **kwargs):
        """Initialize the BatteryStorageController"""
        super().__init__(prosumer, battery_storage_object, order=order, level=level, in_service=in_service, index=index, **kwargs)

        self._soc = float(init_soc)

        self.p_requested_kw = 0.0
        self.p_storage_kw = 0.0
        self.p_charge_kw = 0.0
        self.p_discharge_kw = 0.0
        self.p_charge_available_kw = 0.0
        self.p_discharge_available_kw = 0.0
        self.p_request_unmet_kw = 0.0

        self._validate_parameters(prosumer)
        # SOC at the start of the current time step: every control_step of that step starts from it, so a
        # prosumer that runs the controller more than once in a step does not move the SOC twice.
        self._soc_at_step_start = self._soc
        self._step_time = None

    @property
    def soc(self):
        """Return the current state of charge."""
        return self._soc

    @soc.setter
    def soc(self, value):
        self._soc = float(value)

    def _params(self, prosumer):
        """The element parameters as floats, read from the prosumer so later changes to the element apply."""
        return BatteryParams(*(float(self._get_element_param(prosumer, name)) for name in BatteryParams._fields))

    def _validate_parameters(self, prosumer):
        """Validate battery parameters and the initial SOC"""
        p = self._params(prosumer)
        if p.e_capacity_kwh <= 0.0:
            raise ValueError("e_capacity_kwh must be greater than zero.")
        if p.p_charge_max_kw < 0.0:
            raise ValueError("p_charge_max_kw must not be negative.")
        if p.p_discharge_max_kw < 0.0:
            raise ValueError("p_discharge_max_kw must not be negative.")
        if not 0.0 < p.eta_charge <= 1.0:
            raise ValueError("eta_charge must be within the range (0, 1].")
        if not 0.0 < p.eta_discharge <= 1.0:
            raise ValueError("eta_discharge must be within the range (0, 1].")
        if not 0.0 <= p.soc_min < p.soc_max <= 1.0:
            raise ValueError("SOC limits must satisfy 0 <= soc_min < soc_max <= 1.")
        if not p.soc_min <= self._soc <= p.soc_max:
            raise ValueError(f"init_soc={self._soc} is outside the permitted range [{p.soc_min}, {p.soc_max}].")
        if p.self_discharge_per_hour < 0.0:
            raise ValueError("self_discharge_per_hour must not be negative.")

    def _requested_power_kw(self):
        """Return the mapped signed requested power, 0 when nothing is mapped."""
        value = float(np.asarray(self._get_input("p_requested_kw")).reshape(-1)[0])
        return 0.0 if np.isnan(value) else value

    def _retention(self, p):
        """Fraction of the stored energy left after one time step of self-discharge."""
        return max(0.0, 1.0 - p.self_discharge_per_hour * self.resol / 3600.0)

    def available_power_kw(self, prosumer):
        """Calculate feasible charge and discharge power for this timestep."""
        p = self._params(prosumer)
        dt_h = self.resol / 3600.0
        soc_after_loss = np.clip(self._soc * self._retention(p), p.soc_min, p.soc_max)

        p_charge_soc_limit_kw = (p.soc_max - soc_after_loss) * p.e_capacity_kwh / (p.eta_charge * dt_h)
        p_discharge_soc_limit_kw = p.eta_discharge * (soc_after_loss - p.soc_min) * p.e_capacity_kwh / dt_h

        p_charge_available_kw = max(0.0, min(p.p_charge_max_kw, p_charge_soc_limit_kw))
        p_discharge_available_kw = max(0.0, min(p.p_discharge_max_kw, p_discharge_soc_limit_kw))
        return p_charge_available_kw, p_discharge_available_kw

    def time_step(self, prosumer, time):
        """Start a time step: the SOC reached at the end of the previous one becomes its starting point."""
        super().time_step(prosumer, time)
        if self._step_time is None or time != self._step_time:
            self._soc_at_step_start = self._soc
            self._step_time = time

    def _update_soc(self, prosumer):
        """Update battery SOC using the accepted battery power."""
        p = self._params(prosumer)
        dt_h = self.resol / 3600.0
        stored_energy_kwh = self._soc * p.e_capacity_kwh * self._retention(p)
        stored_energy_kwh += p.eta_charge * self.p_charge_kw * dt_h
        stored_energy_kwh -= self.p_discharge_kw * dt_h / p.eta_discharge
        self._soc = float(np.clip(stored_energy_kwh / p.e_capacity_kwh, p.soc_min, p.soc_max))

    def control_step(self, prosumer):
        """Apply requested battery power and update the battery SOC."""
        self._soc = self._soc_at_step_start

        element_table = getattr(prosumer, self.obj.element_name)
        element_index = self.obj.element_index[0]

        if not (self.in_service and element_table.at[element_index, 'in_service']):
            self.p_requested_kw = 0.0
            self.p_storage_kw = 0.0
            self.p_charge_kw = 0.0
            self.p_discharge_kw = 0.0
            self.p_charge_available_kw = 0.0
            self.p_discharge_available_kw = 0.0
            self.p_request_unmet_kw = 0.0
            self._finalize_results(prosumer)
            self.applied = True
            return

        super().control_step(prosumer)

        self.p_requested_kw = self._requested_power_kw()
        self.p_charge_available_kw, self.p_discharge_available_kw = self.available_power_kw(prosumer)

        self.p_storage_kw = float(np.clip(self.p_requested_kw, -self.p_charge_available_kw, self.p_discharge_available_kw))
        self.p_charge_kw = max(-self.p_storage_kw, 0.0)
        self.p_discharge_kw = max(self.p_storage_kw, 0.0)
        self.p_request_unmet_kw = self.p_requested_kw - self.p_storage_kw

        self._update_soc(prosumer)
        self._finalize_results(prosumer)
        self.applied = True

    def _finalize_results(self, prosumer):
        """Build the result array and call the pandaprosumer finalize method."""
        self.last_result = {
            "soc": self._soc,
            "p_storage_kw": self.p_storage_kw,
            "p_charge_kw": self.p_charge_kw,
            "p_discharge_kw": self.p_discharge_kw,
            "p_charge_available_kw": self.p_charge_available_kw,
            "p_discharge_available_kw": self.p_discharge_available_kw,
            "e_stored_kwh": self._soc * self._params(prosumer).e_capacity_kwh,
            "p_request_unmet_kw": self.p_request_unmet_kw,
        }
        self.finalize(prosumer, np.array([[self.last_result[column] for column in self.result_columns]]))
