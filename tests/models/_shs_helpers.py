"""Helpers shared by the stratified heat storage model tests."""
import numpy as np

from pandaprosumer import create_empty_prosumer_container, create_period, create_controlled_stratified_heat_storage

N_LAYERS = 20


def stub_tank(demand, init_c, layers_c=None, tank_height_m=5.0, tank_internal_radius_m=1.25,
              time="2020-01-01 10:00:00"):
    """
    A stratified heat storage (50 degC useful temperature) whose downstream demand is stubbed, stepped to ``time``.

    :param demand: What ``t_m_to_deliver`` returns: (feed temperature °C, return temperature °C, [mass flows kg/s])
    :param init_c: Initial temperature of every layer (°C)
    :param layers_c: Layer temperatures the step starts from (°C), default: the initial ones
    :return: A Tuple (prosumer, storage controller)
    """
    prosumer = create_empty_prosumer_container()
    period = create_period(prosumer, 3600, name="foo", start="2020-01-01 00:00:00", end="2020-01-01 11:59:59",
                           timezone="utc")
    index = create_controlled_stratified_heat_storage(prosumer, order=0, period=period, tank_height_m=tank_height_m,
                                                      tank_internal_radius_m=tank_internal_radius_m,
                                                      n_layers=N_LAYERS, min_useful_temp_c=50., t_ext_c=10.,
                                                      max_dt_s=10, init_layer_temps_c=[init_c] * N_LAYERS)
    shs = prosumer.controller.iloc[index].object
    if layers_c is not None:
        shs._layer_temps_c = np.array(layers_c, dtype=float)
    shs.t_m_to_deliver = lambda _: demand
    shs.time_step(prosumer, time)
    return prosumer, shs
