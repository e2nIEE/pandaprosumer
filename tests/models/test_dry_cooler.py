import pytest
import numpy as np
from pandaprosumer import create_empty_prosumer_container, create_period, create_dry_cooler, create_controlled_dry_cooler
from pandaprosumer.mapping.fluid_mix import FluidMixMapping


def _default_argument():
    return {'n_nom_rpm': 730,
            'p_fan_nom_kw': 9.38,
            'qair_nom_m3_per_h': 138200}


def _default_period(prosumer):
    return create_period(prosumer, 1,
                         name="foo",
                         start="2020-01-01 00:00:00",
                         end="2020-01-01 11:59:59",
                         timezone="utc")


# Results of a 2 kg/s 80 -> 40 degC step with 20 degC air and the default fan bank (fan at ~14 % of nominal speed)
_DEMAND_INPUTS = [2, 80, 40, 20, np.nan]
_DEMAND_RESULTS = [334.81412, .027525388, 104.512057, 19785.70731,
                   5.9638259, 20., 75.75057,
                   2., 80., 40., 0.]
# Per-fan affinity coefficient of the default fan bank: p_fan = A_FAN * n_rpm**3
_A_FAN = _default_argument()['p_fan_nom_kw'] / _default_argument()['n_nom_rpm'] ** 3


def _run_step(inputs=_DEMAND_INPUTS, **params):
    """Run one control step of a dry cooler fed at (inputs[0] kg/s, inputs[1] degC); return its results by name."""
    prosumer = create_empty_prosumer_container()
    dc_controller_idx = create_controlled_dry_cooler(prosumer, period=_default_period(prosumer),
                                                     **{**_default_argument(), **params})
    dc_controller = prosumer.controller.iloc[dc_controller_idx].object
    dc_controller.inputs = np.array([inputs])
    dc_controller.input_mass_flow_with_temp[FluidMixMapping.TEMPERATURE_KEY] = inputs[1]
    dc_controller.input_mass_flow_with_temp[FluidMixMapping.MASS_FLOW_KEY] = inputs[0]
    dc_controller.time_step(prosumer, "2020-01-01 00:00:00")
    dc_controller.control_step(prosumer)
    return dict(zip(dc_controller.result_columns, dc_controller.step_results[0]))


class TestDryCooler:
    """
    Tests the functionalities of a Dry Cooler element and controller
    """

    def test_define_element(self):
        """
        Test the creation of a Dry Cooler element with default parameters values
        """
        prosumer = create_empty_prosumer_container()
        create_period(prosumer, 1)

        create_dry_cooler(prosumer, **_default_argument())

        assert hasattr(prosumer, "dry_cooler")
        assert len(prosumer.dry_cooler) == 1
        expected_columns = ["name", "n_nom_rpm", "p_fan_nom_kw", "qair_nom_m3_per_h", "t_air_in_nom_c",
                            "t_air_out_nom_c", "t_fluid_in_nom_c", "t_fluid_out_nom_c", "fans_number",
                            "adiabatic_mode", "phi_adiabatic_sat_percent", "min_delta_t_air_c",
                            "min_fan_speed_pct", "min_p_fan_kw", "max_fan_speed_pct", "max_p_fan_kw",
                            "in_service"]
        expected_values = [None, 730, 9.38, 138200, 15, 35, 65, 40, 1, False, 99, 0,
                           None, None, None, None, True]

        assert sorted(prosumer.dry_cooler.columns) == sorted(expected_columns)

        # Convert the np.nan to None to check a test with approx values, None and np.nan values, and mixed types
        values = [v if not (isinstance(v, float) and np.isnan(v)) else None for v in prosumer.dry_cooler.iloc[0].values]
        assert values == pytest.approx(expected_values)

    def test_define_element_with_parameters(self):
        """
        Test the creation of a Dry Cooler element with custom parameters values
        """
        prosumer = create_empty_prosumer_container()
        create_period(prosumer, 1)

        params = {'fans_number': 3,
                  'n_nom_rpm': 5,
                  'p_fan_nom_kw': 15,
                  'qair_nom_m3_per_h': 300,
                  't_air_in_nom_c': 20,
                  't_air_out_nom_c': 25,
                  't_fluid_in_nom_c': 50,
                  't_fluid_out_nom_c': 38,
                  'adiabatic_mode': True,
                  'phi_adiabatic_sat_percent': 95,
                  'min_delta_t_air_c': 5}

        dc_idx = create_dry_cooler(prosumer, name='foo', in_service=False, custom='test', index=4, **params)
        assert hasattr(prosumer, "dry_cooler")
        assert len(prosumer.dry_cooler) == 1
        assert dc_idx == 4
        assert prosumer.dry_cooler.index[0] == dc_idx

        expected_columns = ["name", "n_nom_rpm", "p_fan_nom_kw", "qair_nom_m3_per_h", "t_air_in_nom_c",
                            "t_air_out_nom_c", "t_fluid_in_nom_c", "t_fluid_out_nom_c", "fans_number",
                            "adiabatic_mode", "phi_adiabatic_sat_percent", "min_delta_t_air_c",
                            "min_fan_speed_pct", "min_p_fan_kw", "max_fan_speed_pct", "max_p_fan_kw",
                            "in_service", "custom"]
        expected_values = ['foo', 5, 15, 300, 20, 25, 50, 38, 3, True, 95, 5,
                           np.nan, np.nan, np.nan, np.nan, False, 'test']
        assert sorted(prosumer.dry_cooler.columns) == sorted(expected_columns)
        assert prosumer.dry_cooler.iloc[0].values == pytest.approx(expected_values, nan_ok=True)

    def test_define_controller(self):
        """
        Test the creation of a Dry Cooler controller in a prosumer container
        """
        prosumer = create_empty_prosumer_container()

        create_controlled_dry_cooler(prosumer, period=_default_period(prosumer), **_default_argument())

        assert hasattr(prosumer, "controller")
        assert len(prosumer.controller) == 1

    def test_controller_columns_default(self):
        """
        Test the input and result columns of the Dry Cooler controller
        """
        prosumer = create_empty_prosumer_container()

        dc_controller_idx = create_controlled_dry_cooler(prosumer, period=_default_period(prosumer),
                                                         **_default_argument())
        dc_controller = prosumer.controller.iloc[dc_controller_idx].object

        input_columns_expected = ["mdot_fluid_kg_per_s", "t_in_c", "t_out_c", "t_air_in_c", "phi_air_in_percent"]
        result_columns_expected = ['q_exchanged_kw', 'p_fans_kw', 'n_rpm', 'mdot_air_m3_per_h',
                                   'mdot_air_kg_per_s', 't_air_in_c', 't_air_out_c',
                                   'mdot_fluid_kg_per_s', 't_fluid_in_c', 't_fluid_out_c',
                                   'mdot_water_kg_per_s']

        assert dc_controller.input_columns == input_columns_expected
        assert dc_controller.result_columns == result_columns_expected

    def test_controller_run_control_no_demand(self):
        """
        Test the Dry Cooler controller run_control method with no demand (same temperature in and out)"""

        prosumer = create_empty_prosumer_container()

        dc_controller_idx = create_controlled_dry_cooler(prosumer, period=_default_period(prosumer),
                                                         **_default_argument())
        dc_controller = prosumer.controller.iloc[dc_controller_idx].object

        dc_controller.inputs = np.array([[2, 80, 80, 20, np.nan]])
        dc_controller.input_mass_flow_with_temp[FluidMixMapping.TEMPERATURE_KEY] = 80
        dc_controller.input_mass_flow_with_temp[FluidMixMapping.MASS_FLOW_KEY] = 2
        dc_controller.time_step(prosumer, "2020-01-01 00:00:00")

        dc_controller.control_step(prosumer)
        expected = [0., 0., 0., 0., 0., 20., 20., 2., 80., 80., 0.]
        assert dc_controller.step_results == pytest.approx(np.array([expected]))

    def test_controller_run_control_demand(self):
        """
        Test the Dry Cooler controller run_control method with a demand
        """
        prosumer = create_empty_prosumer_container()

        dc_controller_idx = create_controlled_dry_cooler(prosumer, period=_default_period(prosumer),
                                                         **_default_argument())
        dc_controller = prosumer.controller.iloc[dc_controller_idx].object

        dc_controller.inputs = np.array([_DEMAND_INPUTS])
        dc_controller.input_mass_flow_with_temp[FluidMixMapping.TEMPERATURE_KEY] = 80
        dc_controller.input_mass_flow_with_temp[FluidMixMapping.MASS_FLOW_KEY] = 2
        dc_controller.time_step(prosumer, "2020-01-01 00:00:00")
        dc_controller.control_step(prosumer)

        assert dc_controller.step_results == pytest.approx(np.array([_DEMAND_RESULTS]))

    def test_controller_run_control_nominal(self):
        """
        Test the Dry Cooler controller run_control method with nominal values
        """
        prosumer = create_empty_prosumer_container()

        params = {'fans_number': 3,
                  'n_nom_rpm': 300,
                  'p_fan_nom_kw': 15,
                  'qair_nom_m3_per_h': 200,
                  't_air_in_nom_c': 20,
                  't_air_out_nom_c': 25,
                  't_fluid_in_nom_c': 50,
                  't_fluid_out_nom_c': 38}

        dc_controller_idx = create_controlled_dry_cooler(prosumer, period=_default_period(prosumer), **params)
        dc_controller = prosumer.controller.iloc[dc_controller_idx].object

        q_w = 200 / 3600 * 1.177 * 1007 * (25 - 20)
        mdot_water_kg_per_s = q_w / (4180 * (50 - 38))

        dc_controller.inputs = np.array([[mdot_water_kg_per_s, 50, 38, 20, np.nan]])
        dc_controller.input_mass_flow_with_temp[FluidMixMapping.TEMPERATURE_KEY] = 50
        dc_controller.input_mass_flow_with_temp[FluidMixMapping.MASS_FLOW_KEY] = mdot_water_kg_per_s
        dc_controller.time_step(prosumer, "2020-01-01 00:00:00")
        dc_controller.control_step(prosumer)

        expected = [q_w / 1000, 15 * 3, 300, 200,
                    .06510377, 20., 25.,
                    mdot_water_kg_per_s, 50., 38., 0.]
        assert dc_controller.step_results == pytest.approx(np.array([expected]), .015)

    def test_controller_run_control_adiabatic_nominal(self):
        """
        Test the Dry Cooler controller run_control method with nominal values in adiabatic mode
        with 100% relative humidity -> no air pre-cooling
        """
        prosumer = create_empty_prosumer_container()

        params = {'fans_number': 3,
                  'n_nom_rpm': 300,
                  'p_fan_nom_kw': 15,
                  'qair_nom_m3_per_h': 200,
                  't_air_in_nom_c': 20,
                  't_air_out_nom_c': 25,
                  't_fluid_in_nom_c': 50,
                  't_fluid_out_nom_c': 38,
                  'adiabatic_mode': True}

        dc_controller_idx = create_controlled_dry_cooler(prosumer, period=_default_period(prosumer), **params)
        dc_controller = prosumer.controller.iloc[dc_controller_idx].object

        q_w = 200 / 3600 * 1.177 * 1007 * (25 - 20)
        mdot_water_kg_per_s = q_w / (4180 * (50 - 38))

        dc_controller.inputs = np.array([[mdot_water_kg_per_s, 50, 38, 20, 100]])
        dc_controller.input_mass_flow_with_temp[FluidMixMapping.TEMPERATURE_KEY] = 50
        dc_controller.input_mass_flow_with_temp[FluidMixMapping.MASS_FLOW_KEY] = mdot_water_kg_per_s
        dc_controller.time_step(prosumer, "2020-01-01 00:00:00")
        dc_controller.control_step(prosumer)

        expected = [q_w / 1000, 15 * 3, 300, 200,
                    .06510377, 20., 25.02236376,
                    mdot_water_kg_per_s, 50., 38., 0.]
        assert dc_controller.step_results == pytest.approx(np.array([expected]), .015)

    def test_controller_run_control_adiabatic(self):
        """
        Test the Dry Cooler controller run_control method with nominal values in adiabatic mode
        with relative humidity < 100% -> air pre-cooling -> lower power consumption
        """

        prosumer = create_empty_prosumer_container()

        params = {'fans_number': 3,
                  'n_nom_rpm': 300,
                  'p_fan_nom_kw': 15,
                  'qair_nom_m3_per_h': 200,
                  't_air_in_nom_c': 20,
                  't_air_out_nom_c': 25,
                  't_fluid_in_nom_c': 50,
                  't_fluid_out_nom_c': 38,
                  'adiabatic_mode': True,
                  'phi_adiabatic_sat_percent': 100}

        dc_controller_idx = create_controlled_dry_cooler(prosumer, period=_default_period(prosumer), **params)
        dc_controller = prosumer.controller.iloc[dc_controller_idx].object

        q_w = 200 / 3600 * 1.177 * 1007 * (25 - 20)
        mdot_water_kg_per_s = q_w / (4180 * (50 - 38))

        dc_controller.inputs = np.array([[mdot_water_kg_per_s, 50, 38, 20, 20]])
        dc_controller.input_mass_flow_with_temp[FluidMixMapping.TEMPERATURE_KEY] = 50
        dc_controller.input_mass_flow_with_temp[FluidMixMapping.MASS_FLOW_KEY] = mdot_water_kg_per_s
        dc_controller.time_step(prosumer, "2020-01-01 00:00:00")
        dc_controller.control_step(prosumer)

        expected = [q_w / 1000, .327555633, 58.1405016, 38.7603344,
                    .0127564, 9.1619787, 34.7959426,
                    mdot_water_kg_per_s, 50., 38., 0.00005752]
        assert dc_controller.step_results == pytest.approx(np.array([expected]), .015)

    def test_controller_run_control_adiabatic_no_sat(self):
        """
        Test the Dry Cooler controller run_control method with nominal values in adiabatic mode
        with relative humidity after air pre-cooling < 100% -> higher power consumption
        """

        prosumer = create_empty_prosumer_container()

        params = {'fans_number': 3,
                  'n_nom_rpm': 300,
                  'p_fan_nom_kw': 15,
                  'qair_nom_m3_per_h': 200,
                  't_air_in_nom_c': 20,
                  't_air_out_nom_c': 25,
                  't_fluid_in_nom_c': 50,
                  't_fluid_out_nom_c': 38,
                  'adiabatic_mode': True,
                  'phi_adiabatic_sat_percent': 95
                  }

        dc_controller_idx = create_controlled_dry_cooler(prosumer, period=_default_period(prosumer), **params)
        dc_controller = prosumer.controller.iloc[dc_controller_idx].object

        q_w = 200 / 3600 * 1.177 * 1007 * (25 - 20)
        mdot_water_kg_per_s = q_w / (4180 * (50 - 38))

        dc_controller.inputs = np.array([[mdot_water_kg_per_s, 50, 38, 20, 20]])
        dc_controller.input_mass_flow_with_temp[FluidMixMapping.TEMPERATURE_KEY] = 50
        dc_controller.input_mass_flow_with_temp[FluidMixMapping.MASS_FLOW_KEY] = mdot_water_kg_per_s
        dc_controller.time_step(prosumer, "2020-01-01 00:00:00")
        dc_controller.control_step(prosumer)

        expected = [q_w / 1000, .36699935, 60.38635981, 40.2575732,
                    .0131884, 9.6682871, 34.461331,
                    mdot_water_kg_per_s, 50., 38., 0.00005624]
        assert dc_controller.step_results == pytest.approx(np.array([expected]), .015)

    def test_controller_run_control_adiabatic_outrange(self):
        """
        Test the Dry Cooler controller run_control method in adiabatic mode
        with demand way larger than nominal values -> reduced water mass flow rate
        """

        prosumer = create_empty_prosumer_container()

        params = {'fans_number': 3,
                  'n_nom_rpm': 300,
                  'p_fan_nom_kw': 15,
                  'qair_nom_m3_per_h': 200,
                  't_air_in_nom_c': 20,
                  't_air_out_nom_c': 25,
                  't_fluid_in_nom_c': 50,
                  't_fluid_out_nom_c': 38,
                  'adiabatic_mode': True,
                  'phi_adiabatic_sat_percent': 100,
                  'min_delta_t_air_c': 5}

        dc_controller_idx = create_controlled_dry_cooler(prosumer,
                                                         period=_default_period(prosumer),
                                                         **params)
        dc_controller = prosumer.controller.iloc[dc_controller_idx].object

        q_w = 2000 / 3600 * 1.177 * 1007 * (25 - 20)  # 10 times higher demand
        mdot_water_kg_per_s = q_w / (4180 * (50 - 38))

        dc_controller.inputs = np.array([[mdot_water_kg_per_s, 50, 38, 20, 20]])
        dc_controller.input_mass_flow_with_temp[FluidMixMapping.TEMPERATURE_KEY] = 50
        dc_controller.input_mass_flow_with_temp[FluidMixMapping.MASS_FLOW_KEY] = mdot_water_kg_per_s
        dc_controller.time_step(prosumer, "2020-01-01 00:00:00")
        dc_controller.control_step(prosumer)

        expected = [0.49796684, 138.996498, 436.903009, 291.268673,
                    .098901, 9.161978, 14.161978,
                    mdot_water_kg_per_s, 50., 48.1851619, 0.00044576]
        assert dc_controller.step_results == pytest.approx(np.array([expected]), .015)

    def test_controller_run_control_data(self):
        """
        Test the Dry Cooler controller run_control method with inputs different from the nominal values
        """
        prosumer = create_empty_prosumer_container()

        dc_controller_idx = create_controlled_dry_cooler(prosumer, period=_default_period(prosumer),
                                                         **_default_argument())
        dc_controller = prosumer.controller.iloc[dc_controller_idx].object

        dc_controller.inputs = np.array([[141 / 3.6, 53, 48, 10, np.nan]])
        dc_controller.input_mass_flow_with_temp[FluidMixMapping.TEMPERATURE_KEY] = 53
        dc_controller.input_mass_flow_with_temp[FluidMixMapping.MASS_FLOW_KEY] = 141 / 3.6
        dc_controller.time_step(prosumer, "2020-01-01 00:00:00")
        dc_controller.control_step(prosumer)

        # Q = [280586.083333333, (280586.083333333), (280586.083333333), (280586.083333333), (280586.083333333)]
        # N =  [(147.46), (144.54), (147.46), (144.10199999999998), (140.379)]
        # P_elec = [77.31378704, (72.81123695999999), (77.31378704000002), (72.15132041711996), (66.70228184045999)]
        # F = [(27916.4), (27363.6), (27916.4), (27280.679999999993), (26575.859999999997)]
        # P_elec_tot = (366.29241329757997)

        expected = [818.9229, 2.572381, 474.27876, 89788.117,
                    29.23532, 10., 37.8167,
                    39.16667, 53., 48., 0.]
        assert dc_controller.step_results == pytest.approx(np.array([expected]))

    def test_controller_t_m_to_receive(self):
        """
        Test the Dry Cooler controller t_m_to_receive method
        """
        prosumer = create_empty_prosumer_container()

        dc_controller_idx = create_controlled_dry_cooler(prosumer, period=_default_period(prosumer),
                                                         **_default_argument())
        dc_controller = prosumer.controller.iloc[dc_controller_idx].object

        q_demand_kw = 104.58385
        mdot_demand_kg_per_s = .5
        t_feed_demand_c = 80
        cp_kj_per_kgk = prosumer.fluid.get_heat_capacity(273.15 + t_feed_demand_c) / 1000
        t_return_demand_c = t_feed_demand_c - q_demand_kw / (mdot_demand_kg_per_s * cp_kj_per_kgk)
        t_air_c = 20

        dc_controller.inputs = np.array([[mdot_demand_kg_per_s, t_feed_demand_c, t_return_demand_c, t_air_c, np.nan]])

        assert dc_controller.t_m_to_receive(prosumer) == pytest.approx((t_feed_demand_c,
                                                                        t_return_demand_c,
                                                                        mdot_demand_kg_per_s),
                                                                       .001)

        dc_controller.input_mass_flow_with_temp[FluidMixMapping.TEMPERATURE_KEY] = t_feed_demand_c
        dc_controller.input_mass_flow_with_temp[FluidMixMapping.MASS_FLOW_KEY] = mdot_demand_kg_per_s
        assert dc_controller.t_m_to_receive(prosumer) == pytest.approx((t_feed_demand_c,
                                                                        t_return_demand_c,
                                                                        0.),
                                                                       .001)

        dc_controller.input_mass_flow_with_temp[FluidMixMapping.TEMPERATURE_KEY] = t_feed_demand_c
        dc_controller.input_mass_flow_with_temp[FluidMixMapping.MASS_FLOW_KEY] = mdot_demand_kg_per_s / 3
        assert dc_controller.t_m_to_receive(prosumer) == pytest.approx((t_feed_demand_c,
                                                                        t_return_demand_c,
                                                                        mdot_demand_kg_per_s * 2 / 3),
                                                                       .001)

        dc_controller.input_mass_flow_with_temp[FluidMixMapping.TEMPERATURE_KEY] = t_feed_demand_c / 2
        dc_controller.input_mass_flow_with_temp[FluidMixMapping.MASS_FLOW_KEY] = mdot_demand_kg_per_s / 2
        assert dc_controller.t_m_to_receive(prosumer) == pytest.approx((t_feed_demand_c * 1.5,
                                                                        t_return_demand_c,
                                                                        mdot_demand_kg_per_s / 2),
                                                                       .001)

        dc_controller.input_mass_flow_with_temp[FluidMixMapping.TEMPERATURE_KEY] = t_feed_demand_c / 2
        dc_controller.input_mass_flow_with_temp[FluidMixMapping.MASS_FLOW_KEY] = mdot_demand_kg_per_s + 1
        assert dc_controller.t_m_to_receive(prosumer) == pytest.approx((t_feed_demand_c,
                                                                        t_return_demand_c,
                                                                        0.),
                                                                       .001)

    def test_controller_run_control_infeasible_setpoint(self):
        """
        An external t_out_c above the supplied inlet saturates at the inlet: the fluid passes through unchanged.
        """
        params = {'n_nom_rpm': 300, 'p_fan_nom_kw': 0.671, 'qair_nom_m3_per_h': 9900 * 70,
                  't_air_in_nom_c': 20, 't_air_out_nom_c': 42, 't_fluid_in_nom_c': 50, 't_fluid_out_nom_c': 41,
                  'fans_number': 70, 'adiabatic_mode': True, 'min_delta_t_air_c': 3}
        res = _run_step([80, 30, 39, 26, 50], **params)

        assert res["q_exchanged_kw"] == pytest.approx(0, abs=1e-6)
        assert res["t_fluid_out_c"] == pytest.approx(30, abs=1e-6)
        assert res["mdot_air_kg_per_s"] == pytest.approx(0, abs=1e-6)


class TestDryCoolerFanLimits:
    """
    Minimum / maximum fan speed and fan power bounds of the Dry Cooler controller
    """

    @pytest.mark.parametrize("limits, expected_n_rpm", [
        ({'min_fan_speed_pct': 30}, .3 * 730),
        ({'min_p_fan_kw': 2.}, (2. / _A_FAN) ** (1 / 3)),
        ({'min_p_fan_kw': 2., 'min_fan_speed_pct': 30}, (2. / _A_FAN) ** (1 / 3)),  # power floor is the larger
        ({'min_p_fan_kw': .1, 'min_fan_speed_pct': 30}, .3 * 730),  # speed floor is the larger
        ({'max_fan_speed_pct': 10}, .1 * 730),
        ({'max_p_fan_kw': .02}, (.02 / _A_FAN) ** (1 / 3)),
        ({'max_p_fan_kw': .02, 'max_fan_speed_pct': 10}, .1 * 730),  # speed cap is the smaller
    ])
    def test_binding_limit(self, limits, expected_n_rpm):
        """The binding limit sets n_rpm and p_fans_kw; the thermal duty is unchanged."""
        res = _run_step(**limits)

        assert res["n_rpm"] == pytest.approx(expected_n_rpm, rel=1e-6)
        assert res["p_fans_kw"] == pytest.approx(_A_FAN * expected_n_rpm ** 3, rel=1e-6)
        assert [res["q_exchanged_kw"], res["mdot_air_m3_per_h"], res["t_fluid_out_c"]] == \
               pytest.approx([_DEMAND_RESULTS[0], _DEMAND_RESULTS[3], _DEMAND_RESULTS[9]], rel=1e-4)

    @pytest.mark.parametrize("limits", [{'min_fan_speed_pct': 5, 'min_p_fan_kw': .001},
                                        {'max_fan_speed_pct': 50, 'max_p_fan_kw': 5.}])
    def test_inactive_limits(self, limits):
        """Floors below and caps above the operating point leave the fan regime unchanged."""
        res = _run_step(**limits)
        assert [res["p_fans_kw"], res["n_rpm"]] == pytest.approx(_DEMAND_RESULTS[1:3], rel=1e-4)

    @pytest.mark.parametrize("limit_name, limit_kw", [('min_p_fan_kw', 2.), ('max_p_fan_kw', .02)])
    def test_power_limit_is_per_fan(self, limit_name, limit_kw):
        """The power bounds apply per fan, so the total scales with fans_number."""
        res = _run_step(fans_number=4, **{limit_name: limit_kw})
        assert res["p_fans_kw"] == pytest.approx(4 * limit_kw, rel=1e-6)

    def test_no_limit_when_idle(self):
        """With no heat to reject, no limit energises the fans."""
        res = _run_step([2, 80, 80, 20, np.nan], min_fan_speed_pct=30, min_p_fan_kw=2., max_fan_speed_pct=10,
                        max_p_fan_kw=.02)
        assert [res["p_fans_kw"], res["n_rpm"], res["mdot_air_m3_per_h"]] == pytest.approx([0, 0, 0])

    def test_table_without_limit_columns(self):
        """A dry cooler table saved before the limit columns existed runs as if no limit were set."""
        prosumer = create_empty_prosumer_container()
        dc_controller_idx = create_controlled_dry_cooler(prosumer, period=_default_period(prosumer),
                                                         **_default_argument())
        prosumer.dry_cooler = prosumer.dry_cooler.drop(
            columns=['min_fan_speed_pct', 'max_fan_speed_pct', 'min_p_fan_kw', 'max_p_fan_kw'])
        dc_controller = prosumer.controller.iloc[dc_controller_idx].object
        dc_controller.inputs = np.array([_DEMAND_INPUTS])
        dc_controller.input_mass_flow_with_temp[FluidMixMapping.TEMPERATURE_KEY] = _DEMAND_INPUTS[1]
        dc_controller.input_mass_flow_with_temp[FluidMixMapping.MASS_FLOW_KEY] = _DEMAND_INPUTS[0]
        dc_controller.time_step(prosumer, "2020-01-01 00:00:00")
        dc_controller.control_step(prosumer)
        assert dc_controller.step_results[0] == pytest.approx(_DEMAND_RESULTS, rel=1e-4)
