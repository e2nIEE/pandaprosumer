import pytest
import numpy as np
from pandaprosumer import create_empty_prosumer_container, create_period, create_heat_exchanger, create_controlled_heat_exchanger
from pandaprosumer.mapping.fluid_mix import FluidMixMapping
from pandaprosumer.library.fluid_mixing import enthalpy_change_j_per_kg


def _default_argument():
    return {}


def _default_period(prosumer):
    return create_period(prosumer, 1,
                         name="foo",
                         start="2020-01-01 00:00:00",
                         end="2020-01-01 11:59:59",
                         timezone="utc")


class TestHeatExchanger:
    """
    Tests the functionalities of a Heat Exchanger element and controller
    """

    def test_define_element(self):
        """
        Test the definition of a Heat Exchanger element with default parameters values
        """
        prosumer = create_empty_prosumer_container()
        create_period(prosumer, 1)

        create_heat_exchanger(prosumer)
        assert hasattr(prosumer, "heat_exchanger")
        assert len(prosumer.heat_exchanger) == 1

        expected_columns = ['name', 't_1_in_nom_c', 't_1_out_nom_c', 't_2_in_nom_c', 't_2_out_nom_c',
                            'mdot_2_nom_kg_per_s', 'delta_t_hot_default_c', 'max_q_kw', 'min_delta_t_1_c',
                            'primary_fluid', 'secondary_fluid', 'in_service']
        expected_values = [None, 90, 65, 50, 60, 0.4, 5., np.nan, 5., 'water', 'water', True]

        assert sorted(prosumer.heat_exchanger.columns) == sorted(expected_columns)
        assert prosumer.heat_exchanger.iloc[0].values == pytest.approx(expected_values, nan_ok=True)

    def test_define_element_param(self):
        """
        Test the definition of a Heat Exchanger element with custom parameters values
        """
        prosumer = create_empty_prosumer_container()
        create_period(prosumer, 1)

        params = {'t_1_in_nom_c': 85,
                  't_1_out_nom_c': 67,
                  't_2_in_nom_c': 48,
                  't_2_out_nom_c': 62,
                  'mdot_2_nom_kg_per_s': 0.35,
                  'delta_t_hot_default_c': 10,
                  'max_q_kw': 100,
                  'min_delta_t_1_c': 10,
                  'primary_fluid': 'air',
                  'secondary_fluid': 'water'}

        hx_idx = create_heat_exchanger(prosumer, name='foo', in_service=False, index=4, custom='test', **params)
        assert hasattr(prosumer, "heat_exchanger")
        assert len(prosumer.heat_exchanger) == 1
        assert hx_idx == 4
        assert prosumer.heat_exchanger.index[0] == hx_idx

        expected_columns = ['name', 't_1_in_nom_c', 't_1_out_nom_c', 't_2_in_nom_c', 't_2_out_nom_c',
                            'mdot_2_nom_kg_per_s', 'delta_t_hot_default_c', 'max_q_kw', 'min_delta_t_1_c',
                            'primary_fluid', 'secondary_fluid', 'in_service', 'custom']
        expected_values = ['foo', 85, 67, 48, 62, 0.35, 10, 100, 10, 'air', 'water', False, 'test']

        assert sorted(prosumer.heat_exchanger.columns) == sorted(expected_columns)
        assert prosumer.heat_exchanger.iloc[0].values == pytest.approx(expected_values)

    def test_define_element_param_fail(self):
        """
        Test the definition of a Heat Exchanger element with invalid custom parameters values that should fail
        """
        prosumer = create_empty_prosumer_container()
        create_period(prosumer, 1)

        params = {'t_1_in_nom_c': 85,
                  't_1_out_nom_c': 90,
                  't_2_in_nom_c': 48,
                  't_2_out_nom_c': 62,
                  'mdot_2_nom_kg_per_s': 0.35,
                  'primary_fluid': 'air',
                  'secondary_fluid': 'water'}
        with pytest.raises(ValueError):
            create_heat_exchanger(prosumer, name='foo', in_service=False, index=4, custom='test', **params)

        params = {'t_1_in_nom_c': 85,
                  't_1_out_nom_c': 67,
                  't_2_in_nom_c': 48,
                  't_2_out_nom_c': 45,
                  'mdot_2_nom_kg_per_s': 0.35,
                  'primary_fluid': 'air',
                  'secondary_fluid': 'water'}
        with pytest.raises(ValueError):
            create_heat_exchanger(prosumer, name='foo', in_service=False, index=4, custom='test', **params)

    def test_define_controller(self):
        """
        Test the definition of a Heat Exchanger controller in a prosumer container
        """
        prosumer = create_empty_prosumer_container()
        create_controlled_heat_exchanger(prosumer, order=0, period=_default_period(prosumer), **_default_argument())

        assert hasattr(prosumer, "controller")
        assert len(prosumer.controller) == 1

    def test_controller_columns(self):
        """
        Check the input and result columns of the Heat Exchanger controller
        """
        prosumer = create_empty_prosumer_container()
        hx_controller_idx = create_controlled_heat_exchanger(prosumer, order=0, period=_default_period(prosumer),
                                                             **_default_argument())
        hx_controller = prosumer.controller.iloc[hx_controller_idx].object
        input_columns_expected = ['t_feed_in_c']
        result_columns_expected = ["q_exchanged_kw",
                                   "mdot_1_kg_per_s", "t_1_in_c", "t_1_out_c",
                                   "mdot_2_kg_per_s", "t_2_in_c", "t_2_out_c"]

        assert hx_controller.input_columns == input_columns_expected
        assert hx_controller.result_columns == result_columns_expected

    def test_controller_run_control_no_demand(self):
        """
        Test the control step of a Heat Exchanger controller with no downstream demand.
        Expect no mass flow and no temperature change at the primary and secondary.
        """
        prosumer = create_empty_prosumer_container()
        hx_controller_idx = create_controlled_heat_exchanger(prosumer, order=0, period=_default_period(prosumer),
                                                             **_default_argument())
        hx_controller = prosumer.controller.iloc[hx_controller_idx].object
        hx_controller.inputs = np.array([[110]])
        hx_controller.time_step(prosumer, "2020-01-01 00:00:00")
        hx_controller.control_step(prosumer)

        expected = [0., 0., 110., 110., 0., 0., 0.]
        assert hx_controller.step_results == pytest.approx(np.array([expected]))

    def test_controller_run_control_demand_nominal(self):
        """
        Test the control step of a Heat Exchanger controller with downstream demand at the nominal conditions.
        Expect the mass flow and temperatures at the primary and secondary to be the same as the nominal.
        """
        prosumer = create_empty_prosumer_container()
        hx_controller_idx = create_controlled_heat_exchanger(prosumer, order=0, period=_default_period(prosumer),
                                                             **_default_argument())
        hx_controller = prosumer.controller.iloc[hx_controller_idx].object
        hx_controller.inputs = np.array([[90]])
        hx_controller.t_m_to_deliver = lambda x: (60, 50, [.4])
        hx_controller.time_step(prosumer, "2020-01-01 00:00:00")
        hx_controller.control_step(prosumer)

        q_exchanged_kw = .4 * 4.1834 * (60 - 50)  # the secondary's heat, cp at its 55 degC mean
        mdot_1_kg_per_s = q_exchanged_kw / (4.1934 * (90 - 65))  # cp at the primary's 77.5 degC mean
        expected = [q_exchanged_kw, mdot_1_kg_per_s, 90., 65., .4, 50., 60.]
        assert hx_controller.step_results == pytest.approx(np.array([expected]), .001)
        assert hx_controller.result_mass_flow_with_temp == [{FluidMixMapping.TEMPERATURE_KEY: 60.,
                                                             FluidMixMapping.MASS_FLOW_KEY: .4}]

    def test_controller_run_control_demand_nominal_dt_hot_is_dt_cold(self):
        """
        Test the control step of a Heat Exchanger controller with downstream demand at the nominal conditions.
        Expect the mass flow and temperatures at the primary and secondary to be the same as the nominal.
        Check the limit case where delta_t_hot_nom_c = delta_t_cold_nom_c
        """
        prosumer = create_empty_prosumer_container()
        hx_params = {
            "t_1_in_nom_c": 90,
            "t_1_out_nom_c": 75,
            "t_2_in_nom_c": 45,
            "t_2_out_nom_c": 60,
            "mdot_2_nom_kg_per_s": 0.4,
            "delta_t_hot_default_c": 5
        }
        hx_controller_idx = create_controlled_heat_exchanger(prosumer, order=0, period=_default_period(prosumer),
                                                             **hx_params)
        hx_controller = prosumer.controller.iloc[hx_controller_idx].object
        hx_controller.inputs = np.array([[90]])
        hx_controller.t_m_to_deliver = lambda x: (60, 45, [.4])
        hx_controller.time_step(prosumer, "2020-01-01 00:00:00")
        hx_controller.control_step(prosumer)

        q_exchanged_kw = .4 * 4.186 * (60 - 45)
        mdot_1_kg_per_s = q_exchanged_kw / (4.186 * (90 - 75))

        expected = [q_exchanged_kw, mdot_1_kg_per_s, 90., 75., .4, 45., 60.]
        assert hx_controller.step_results == pytest.approx(np.array([expected]), .006)
        assert hx_controller.result_mass_flow_with_temp == [{FluidMixMapping.TEMPERATURE_KEY: 60.,
                                                             FluidMixMapping.MASS_FLOW_KEY: .4}]

    def test_controller_run_control_demand(self):
        """
        Test the control step of a Heat Exchanger controller with downstream demand different from the nominal conditions.
        """
        prosumer = create_empty_prosumer_container()
        hx_controller_idx = create_controlled_heat_exchanger(prosumer, order=0, period=_default_period(prosumer),
                                                             **_default_argument())
        hx_controller = prosumer.controller.iloc[hx_controller_idx].object
        hx_controller.inputs = np.array([[93]])
        hx_controller.t_m_to_deliver = lambda x: (70, 55, [.45])
        hx_controller.time_step(prosumer, "2020-01-01 00:00:00")
        hx_controller.control_step(prosumer)

        expected = [21.41882, 1.018526, 93., 88, .3410815, 55., 70.]
        assert hx_controller.step_results == pytest.approx(np.array([expected]), .001)
        assert hx_controller.result_mass_flow_with_temp == [{FluidMixMapping.TEMPERATURE_KEY: 70.,
                                                             FluidMixMapping.MASS_FLOW_KEY: pytest.approx(.3410815)}]

    def test_secondary_outlet_clamped_to_primary_inlet(self):
        """Secondary outlet cannot exceed the primary inlet (thermodynamic limit).

        A fixed-ΔT virtual demand may request t_2_out above the primary feed; the HX
        must clamp t_2_out to t_1_in and derate q rather than report an above-source
        outlet. Regression for a DHN HX overshoot (the HX reported a secondary-side
        feed driving a downstream junction to ~92 °C, above the 80 °C primary).
        """
        prosumer = create_empty_prosumer_container()
        hx_params = {
            "t_1_in_nom_c": 80, "t_1_out_nom_c": 40,
            "t_2_in_nom_c": 17, "t_2_out_nom_c": 57,
            "mdot_2_nom_kg_per_s": 1.0, "delta_t_hot_default_c": 23,
        }
        hx_controller_idx = create_controlled_heat_exchanger(prosumer, order=0,
                                                             period=_default_period(prosumer), **hx_params)
        hx_controller = prosumer.controller.iloc[hx_controller_idx].object
        hx_controller.inputs = np.array([[80]])               # primary inlet = 80 °C
        hx_controller.t_m_to_deliver = lambda x: (95, 17, [1.0])  # demand a 95 °C feed (> 80)
        hx_controller.time_step(prosumer, "2020-01-01 00:00:00")
        hx_controller.control_step(prosumer)

        t_2_out = hx_controller.step_results[0][6]
        # The physical guarantee: secondary outlet never exceeds the primary inlet.
        # (The exact settled value is model-internal: the clamp caps t_2_out at the
        # 80 °C primary, then the min-Δt contract-shift relaxes it further — 75 °C
        # here. Pre-fix it passed the demanded 95 °C straight through.)
        assert t_2_out <= 80 + 1e-6, f"t_2_out {t_2_out} exceeds primary inlet 80 °C"
        assert t_2_out < 95, "demanded 95 °C feed must not pass through unclamped"
        # q is bounded by the clamped rise, not the demanded (95-17) one.
        q = hx_controller.step_results[0][0]
        assert q <= 1.0 * 4.186 * (80 - 17) + 1e-6

    def test_controller_run_control_2demands(self):
        """
        Test the control step of a Heat Exchanger controller with two downstream demands.
        Expect the same mass flow and temperatures as with one demand.
        """
        prosumer = create_empty_prosumer_container()
        hx_controller_idx = create_controlled_heat_exchanger(prosumer, order=0, period=_default_period(prosumer),
                                                             **_default_argument())
        hx_controller = prosumer.controller.iloc[hx_controller_idx].object
        hx_controller.inputs = np.array([[110]])
        hx_controller.t_m_to_deliver = lambda x: (70, 55, [.4, .2])
        hx_controller.time_step(prosumer, "2020-01-01 00:00:00")
        hx_controller.control_step(prosumer)

        expected = [34.652, 1.642249, 110., 105, .5518196, 55., 70.]
        assert hx_controller.step_results == pytest.approx(np.array([expected]), .001)
        assert hx_controller.result_mass_flow_with_temp == [{FluidMixMapping.TEMPERATURE_KEY: 70.,
                                                             FluidMixMapping.MASS_FLOW_KEY: .4},
                                                            {FluidMixMapping.TEMPERATURE_KEY: 70.,
                                                             FluidMixMapping.MASS_FLOW_KEY: pytest.approx(.1518196)}]

    def test_controller_run_control_demand_outrange(self):
        """
        Test the control step of a Heat Exchanger controller with downstream demand out of the working conditions.
        Expect no heat transfer and the return temperature to be the same as the feed temperature.
        """
        prosumer = create_empty_prosumer_container()
        hx_controller_idx = create_controlled_heat_exchanger(prosumer, order=0, period=_default_period(prosumer),
                                                             **_default_argument())
        hx_controller = prosumer.controller.iloc[hx_controller_idx].object
        hx_controller.inputs = np.array([[95]])
        hx_controller.t_m_to_deliver = lambda x: (60, 50, [2])
        hx_controller.time_step(prosumer, "2020-01-01 00:00:00")
        hx_controller.control_step(prosumer)

        expected = [28.95379, 1.37628, 95., 90., .692119, 50., 60.]
        assert hx_controller.step_results == pytest.approx(np.array([expected]), .001)
        assert hx_controller.result_mass_flow_with_temp == [{FluidMixMapping.TEMPERATURE_KEY: 60.,
                                                             FluidMixMapping.MASS_FLOW_KEY: pytest.approx(.692119)}]

    def test_controller_run_control_2demands_outrange(self):
        """
        Test the control step of a Heat Exchanger controller with two downstream demands out of the working conditions.
        Expect no heat transfer and the return temperature to be the same as the feed temperature for both demands.
        """
        prosumer = create_empty_prosumer_container()
        hx_controller_idx = create_controlled_heat_exchanger(prosumer, order=0, period=_default_period(prosumer),
                                                             **_default_argument())
        hx_controller = prosumer.controller.iloc[hx_controller_idx].object
        hx_controller.inputs = np.array([[95]])
        hx_controller.t_m_to_deliver = lambda x: (80, 30, [1.5, .5])
        hx_controller.time_step(prosumer, "2020-01-01 00:00:00")
        hx_controller.control_step(prosumer)

        expected = [25.100124, 1.193106, 95., 90., .12, 30., 80.]
        assert hx_controller.step_results == pytest.approx(np.array([expected]))
        assert hx_controller.result_mass_flow_with_temp == [{FluidMixMapping.TEMPERATURE_KEY: 80.,
                                                             FluidMixMapping.MASS_FLOW_KEY: pytest.approx(.12)},
                                                            {FluidMixMapping.TEMPERATURE_KEY: 80.,
                                                             FluidMixMapping.MASS_FLOW_KEY: 0.}]

    def test_controller_t_m_to_receive(self):
        """
        Test the method t_m_to_receive_for_t of a Heat Exchanger controller with no downstream demand.
        Expect no heat transfer and the return temperature to be the same as the feed temperature.
        """
        prosumer = create_empty_prosumer_container()
        hx_controller_idx = create_controlled_heat_exchanger(prosumer, order=0, period=_default_period(prosumer),
                                                             delta_t_hot_default_c=30,
                                                             **_default_argument())
        hx_controller = prosumer.controller.iloc[hx_controller_idx].object
        t_feed_c, t_out_1_c, mdot_1_kg_per_s = hx_controller.t_m_to_receive(prosumer)
        assert (t_feed_c, t_out_1_c, mdot_1_kg_per_s) == (30, 30, 0)

    def test_controller_t_m_to_receive_demand(self):
        """
        Test the method t_m_to_receive_for_t of a Heat Exchanger controller with a downstream demand.
        """
        prosumer = create_empty_prosumer_container()
        hx_controller_idx = create_controlled_heat_exchanger(prosumer, order=0, period=_default_period(prosumer),
                                                             delta_t_hot_default_c=30,
                                                             **_default_argument())
        hx_controller = prosumer.controller.iloc[hx_controller_idx].object
        hx_controller.t_m_to_deliver = lambda x: (60, 50, [.4])
        t_feed_c, t_out_1_c, mdot_1_kg_per_s = hx_controller.t_m_to_receive(prosumer)
        assert t_feed_c == 90.
        assert t_out_1_c == pytest.approx(65, .01)
        assert mdot_1_kg_per_s == pytest.approx(0.159543, .01)

    def test_controller_t_m_to_receive_for_t(self):
        """
        Test the method t_m_to_receive_for_t of a Heat Exchanger controller with no downstream demand.
        Expect no heat transfer and the return temperature to be the same as the feed temperature.
        """
        prosumer = create_empty_prosumer_container()
        hx_controller_idx = create_controlled_heat_exchanger(prosumer, order=0, period=_default_period(prosumer),
                                                             **_default_argument())
        hx_controller = prosumer.controller.iloc[hx_controller_idx].object
        t_feed_c, t_out_1_c, mdot_1_kg_per_s = hx_controller.t_m_to_receive_for_t(prosumer, 90)
        assert (t_feed_c, t_out_1_c, mdot_1_kg_per_s) == (90, 90, 0)

    def test_controller_t_m_to_receive_for_t_demand(self):
        """
        Test the method t_m_to_receive_for_t of a Heat Exchanger controller with a downstream demand.
        """
        prosumer = create_empty_prosumer_container()
        hx_controller_idx = create_controlled_heat_exchanger(prosumer, order=0, period=_default_period(prosumer),
                                                             **_default_argument())
        hx_controller = prosumer.controller.iloc[hx_controller_idx].object
        hx_controller.t_m_to_deliver = lambda x: (60, 50, [.4])
        t_feed_c, t_out_1_c, mdot_1_kg_per_s = hx_controller.t_m_to_receive_for_t(prosumer, 90)
        assert t_feed_c == 90.
        assert t_out_1_c == pytest.approx(65, .01)
        assert mdot_1_kg_per_s == pytest.approx(0.159543, .01)

    def test_controller_run_control_demand_air(self):
        """
        Test the control step of a Heat Exchanger controller with downstream demand different from the nominal conditions.
        """
        prosumer = create_empty_prosumer_container()
        hx_controller_idx = create_controlled_heat_exchanger(prosumer, order=0, period=_default_period(prosumer),
                                                             **_default_argument())
        hx_controller = prosumer.controller.iloc[hx_controller_idx].object
        hx_controller.inputs = np.array([[]])
        hx_controller.input_mass_flow_with_temp[FluidMixMapping.TEMPERATURE_KEY] = 93
        hx_controller.input_mass_flow_with_temp[FluidMixMapping.MASS_FLOW_KEY] = np.nan
        hx_controller.t_m_to_deliver = lambda x: (70, 55, [.45])
        hx_controller.time_step(prosumer, "2020-01-01 00:00:00")
        hx_controller.control_step(prosumer)

        expected = [21.41882, 1.018526, 93., 88, .3410815, 55., 70.]
        assert hx_controller.step_results == pytest.approx(np.array([expected]), .001)
        assert hx_controller.result_mass_flow_with_temp == [{FluidMixMapping.TEMPERATURE_KEY: 70.,
                                                             FluidMixMapping.MASS_FLOW_KEY: pytest.approx(.3410815)}]

    def test_controller_run_control_demand_higher_mass_flow(self):
        """
        Test the control step of a Heat Exchanger controller with downstream demand different from the nominal conditions.
        """
        prosumer = create_empty_prosumer_container()
        hx_controller_idx = create_controlled_heat_exchanger(prosumer, order=0, period=_default_period(prosumer),
                                                             **_default_argument())
        hx_controller = prosumer.controller.iloc[hx_controller_idx].object
        hx_controller.inputs = np.array([[]])
        hx_controller.input_mass_flow_with_temp[FluidMixMapping.TEMPERATURE_KEY] = 93
        hx_controller.input_mass_flow_with_temp[FluidMixMapping.MASS_FLOW_KEY] = 1.018526 + .5
        hx_controller.t_m_to_deliver = lambda x: (70, 55, [.45])
        hx_controller.time_step(prosumer, "2020-01-01 00:00:00")
        hx_controller.control_step(prosumer)

        expected = [21.42234, 1.018526 + .5, 93., 89.64633, .3410815, 55., 70.]
        assert hx_controller.step_results == pytest.approx(np.array([expected]), .001)
        assert hx_controller.result_mass_flow_with_temp == [{FluidMixMapping.TEMPERATURE_KEY: 70.,
                                                             FluidMixMapping.MASS_FLOW_KEY: pytest.approx(.3410815)}]

    def test_controller_run_control_demand_lower_mass_flow(self):
        """
        Test the control step of a Heat Exchanger controller with downstream demand different from the nominal conditions.
        """
        prosumer = create_empty_prosumer_container()
        hx_controller_idx = create_controlled_heat_exchanger(prosumer, order=0, period=_default_period(prosumer),
                                                             **_default_argument())
        hx_controller = prosumer.controller.iloc[hx_controller_idx].object
        hx_controller.inputs = np.array([[]])
        hx_controller.input_mass_flow_with_temp[FluidMixMapping.TEMPERATURE_KEY] = 93
        hx_controller.input_mass_flow_with_temp[FluidMixMapping.MASS_FLOW_KEY] = 1.018526 - .5
        hx_controller.t_m_to_deliver = lambda x: (70, 55, [.45])
        hx_controller.time_step(prosumer, "2020-01-01 00:00:00")
        hx_controller.control_step(prosumer)

        # Half the primary flow the demand needs: the exchanger keeps the 70 degC outlet asked and delivers the
        # secondary flow that primary heats to it (the inverse of the nominal calculation), 19.96 kW on both sides
        mdot_2_kg_per_s = .3178352
        q_kw = 19.95903
        assert q_kw == pytest.approx(mdot_2_kg_per_s * 4.18530 * (70 - 55), .001)  # cp at the secondary mean
        expected = [q_kw, 0.518526, 93., 83.84421, mdot_2_kg_per_s, 55., 70.]
        assert hx_controller.step_results == pytest.approx(np.array([expected]), .001)
        assert hx_controller.result_mass_flow_with_temp == [
            {FluidMixMapping.TEMPERATURE_KEY: pytest.approx(70., .001),
             FluidMixMapping.MASS_FLOW_KEY: pytest.approx(mdot_2_kg_per_s, .001)}]


# Capped at 500 kW: the drawn primary leaves close to the secondary inlet, far from the bypassed inlet
BYPASS_HX_PARAMS = {"t_1_in_nom_c": 80., "t_1_out_nom_c": 45., "t_2_in_nom_c": 39., "t_2_out_nom_c": 45.,
                    "mdot_2_nom_kg_per_s": 30., "max_q_kw": 500.}


@pytest.mark.parametrize("mdot_1_provided_kg_per_s", [10., 50., 500., 1e3])
def test_primary_books_the_heat_the_secondary_receives_with_a_bypass(mdot_1_provided_kg_per_s):
    """Fed more primary flow than it draws, the exchanger books on its primary the 500 kW its secondary receives."""
    prosumer = create_empty_prosumer_container()
    idx = create_controlled_heat_exchanger(prosumer, order=0, period=_default_period(prosumer), **BYPASS_HX_PARAMS)
    hx = prosumer.controller.iloc[idx].object
    hx.inputs = np.array([[]])
    hx.input_mass_flow_with_temp[FluidMixMapping.TEMPERATURE_KEY] = 76.85
    hx.input_mass_flow_with_temp[FluidMixMapping.MASS_FLOW_KEY] = mdot_1_provided_kg_per_s
    hx.t_m_to_deliver = lambda x: (45., 39., [30.])
    hx.time_step(prosumer, "2020-01-01 00:00:00")
    hx.control_step(prosumer)

    q_exchanged_kw, mdot_1_kg_per_s, t_1_in_c, t_1_out_c, mdot_2_kg_per_s, t_2_in_c, t_2_out_c = hx.step_results[0]
    assert mdot_1_kg_per_s == mdot_1_provided_kg_per_s  # the bypass is part of the primary flow
    assert t_1_out_c < t_1_in_c
    q_secondary_kw = mdot_2_kg_per_s * enthalpy_change_j_per_kg(hx.secondary_fluid, t_2_in_c, t_2_out_c) / 1e3
    assert q_secondary_kw == pytest.approx(500., rel=1e-9)
    assert q_exchanged_kw == pytest.approx(500., rel=1e-9)
