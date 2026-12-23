import pytest
import numpy as np
from pandaprosumer import create_empty_prosumer_container, create_period, create_chiller, create_controlled_chiller


def _default_argument():
    return {
        'name': None,
        'cp_water': 4.186,
        't_sh': 5.0,
        't_sc': 2.0,
        'pp_cond': 5.0,
        'pp_evap': 5.0,
        'w_cond_pump': 200.0,
        'w_evap_pump': 200.0,
        'plf_cc': 0.9,
        'eng_eff': 1.0,
        'n_ref': 'R410A',
        'in_service': True
    }

def _default_period(prosumer):
    return create_period(prosumer, 3600,
                               name="foo",
                               start='2020-01-01 00:00:00',
                               end = '2020-01-01 01:59:59',
                               timezone="utc")

class TestChiller:
    """
    Tests the functionalities of a Chiller element and controller
    """

    def test_define_element(self):
        """
        Test the creation of a Chiller element with default parameters values
        """
        prosumer = create_empty_prosumer_container()
        create_period(prosumer, 1)

        create_chiller(prosumer, **_default_argument())
        assert hasattr(prosumer, "chiller")
        assert len(prosumer.chiller) == 1

        # Adjusted expected columns based on the output structure
        expected_columns = ["name", "in_service", "cp_water", "t_sh", "t_sc",
                            "pp_cond", "pp_evap", "w_cond_pump", "w_evap_pump",
                            "plf_cc", "eng_eff", "n_ref"]

        expected_values = [None, True, 4.186, 5.0, 2.0, 5.0, 5.0, 200.0,
                           200.0, 0.9, 1.0, 'R410A']

        assert sorted(prosumer.chiller.columns) == sorted(expected_columns)
        assert list(prosumer.chiller.iloc[0]) == expected_values

    def test_define_element_with_parameters(self):
        """
        Test the creation of a Chiller element with specific custom parameters values.
        """
        prosumer = create_empty_prosumer_container()
        create_period(prosumer, 1)

        # Custom parameters for the chiller
        params = {
            'cp_water': 4.186,
            't_sh': 2.0,
            't_sc': 5.0,
            'pp_cond': 6.0,
            'pp_evap': 6.0,
            'w_cond_pump': 220,
            'w_evap_pump': 220,
            'plf_cc': 0.9,
            'eng_eff': 0.85,
        }

        chiller_idx = create_chiller(prosumer, name='foo', in_service=False,
                                     n_ref="R410A", index=4, **params)

        # Check if the chiller is added under the expected attribute
        assert hasattr(prosumer, "chiller"), "Chiller was not added to prosumer."

        # Check the length and index
        assert len(prosumer.chiller) == 1
        assert prosumer.chiller.index[0] == chiller_idx

        expected_columns = [
            "name", "in_service", "cp_water", "t_sh", "t_sc",
            "pp_cond", "pp_evap", "w_cond_pump", "w_evap_pump",
            "plf_cc", "eng_eff", "n_ref"
        ]

        expected_values = ['foo', False, 4.186, 2.0, 5.0, 6.0, 6.0, 220, 220, 0.9, 0.85, "R410A"]

        # Check if the columns match expected columns
        assert sorted(prosumer.chiller.columns) == sorted(expected_columns)

        # Use pytest.approx for floating point comparisons
        actual_values = prosumer.chiller.iloc[0].values
        assert actual_values[0] == expected_values[0]
        assert actual_values[1] == expected_values[1]
        assert actual_values[2] == pytest.approx(expected_values[2])
        assert actual_values[3] == pytest.approx(expected_values[3])
        assert actual_values[4] == pytest.approx(expected_values[4])
        assert actual_values[5] == pytest.approx(expected_values[5])
        assert actual_values[6] == pytest.approx(expected_values[6])
        assert actual_values[7] == pytest.approx(expected_values[7])
        assert actual_values[8] == pytest.approx(expected_values[8])
        assert actual_values[9] == pytest.approx(expected_values[9])
        assert actual_values[10] == pytest.approx(expected_values[10])
        assert actual_values[11] == expected_values[11]

    def test_define_chiller_controller(self):
        """
        Test the creation of a Chiller controller in a prosumer container
        """
        prosumer = create_empty_prosumer_container()
        create_controlled_chiller(
            prosumer, order=0, period=_default_period(prosumer), name='foo', in_service=True)

        assert hasattr(prosumer, "controller")
        assert len(prosumer.controller) == 1

    def test_controller_columns_default(self):
        """
        Test the input and result columns of the Chiller controller.
        """
        prosumer = create_empty_prosumer_container()
        chiller_controller_index = create_controlled_chiller(prosumer, period=_default_period(prosumer),
                                                             **_default_argument())
        chiller_controller = prosumer.controller.iloc[chiller_controller_index].object

        # Expected input and result columns for the chiller controller
        input_columns_expected = ["t_set_pt_c", "t_in_ev_c", "t_in_cond_c", "dt_cond_c", "q_load_kw", "n_is",
                                  "q_max_kw", "ctrl"]
        result_columns_expected = [
            "q_evap_kw",
            "unmet_load_kw",
            "w_in_tot_kw",
            "eer",
            "plr",
            "t_out_ev_in_c",
            "t_out_cond_in_c",
            "m_evap_kg_per_s",
            "m_cond_kg_per_s",
            "q_cond_kw",
        ]

        assert chiller_controller.input_columns == input_columns_expected
        assert chiller_controller.result_columns == result_columns_expected

    def test_controller_run_control_no_demand(self):
        """
        Test the Chiller controller without any demand.
        Expect the Chiller to be off and results to be zero.
        """
        prosumer = create_empty_prosumer_container()
        chiller_controller_idx = create_controlled_chiller(
            prosumer, order=0, period=_default_period(prosumer), n_ref="R410A"
        )
        chiller_controller = prosumer.controller.iloc[chiller_controller_idx].object

        # Set inputs with no demand
        chiller_controller.inputs = np.array([[280.15, 285.15, 303.15, 5, 0, 0.85, 337320, 0]])
        chiller_controller.time_step(prosumer, "2020-01-01 00:00:00")

        chiller_controller.control_step(prosumer)

        expected_results = [0.0, 0.0, 0.0, 0.0, 0.0, 285.15, 303.15, 0.0, 0.0,
                            0.0]

        # Assertions to verify chiller is off and results are as expected
        assert chiller_controller.step_results[0, 0] == 0.0
        assert chiller_controller.step_results[0, 1] == 0.0
        assert chiller_controller.step_results[0, 2] == 0.0
        assert chiller_controller.step_results[0, 3] == 0.0
        assert chiller_controller.step_results[0, 4] == 0.0
        assert chiller_controller.step_results[0, 5] == 285.15
        assert chiller_controller.step_results[0, 6] == 303.15
        assert chiller_controller.step_results[0, 7] == 0.0
        assert chiller_controller.step_results[0, 8] == 0.0
        assert chiller_controller.step_results[0, 9] == 0.0

        # Check that the results match expected values
        assert chiller_controller.step_results == pytest.approx(np.array([expected_results]), rel=1e-2)


    def test_controller_run_control_with_demand(self):
        """
        Test the Chiller controller with a cooling demand, so that the refrigerant cycle is computed.
        Expect finite results and an evaporator power equal to the demand (below the maximum capacity).
        Guards the CoolProp calls against multi-dimensional inputs, rejected by CoolProp 8.
        """
        prosumer = create_empty_prosumer_container()
        chiller_controller_idx = create_controlled_chiller(
            prosumer, order=0, period=_default_period(prosumer), n_ref="R410A"
        )
        chiller_controller = prosumer.controller.iloc[chiller_controller_idx].object
        q_load_kw = 10000.

        chiller_controller.inputs = np.array([[7., 12., 30., 5, q_load_kw, 0.85, 337320, 1]])
        chiller_controller.time_step(prosumer, "2020-01-01 00:00:00")
        chiller_controller.control_step(prosumer)

        assert chiller_controller.step_results.shape == (1, len(chiller_controller.result_columns))
        assert np.isfinite(chiller_controller.step_results).all()
        q_evap_kw = chiller_controller.step_results[0, chiller_controller.result_columns.index("q_evap_kw")]
        assert q_evap_kw == pytest.approx(q_load_kw)

    def test_controller_run_control_switched_off(self):
        """
        A chiller switched off (ctrl = 0) does not run, whatever its cooling load.
        """
        prosumer = create_empty_prosumer_container()
        period_idx = _default_period(prosumer)

        chiller_controller_idx = create_controlled_chiller(
            prosumer, order=0, period=period_idx, n_ref="R410A"
        )
        chiller_controller = prosumer.controller.iloc[chiller_controller_idx].object

        # t_set_pt_c, t_in_ev_c, t_in_cond_c, dt_cond_c, q_load_kw, n_is, q_max_kw, ctrl
        chiller_controller.inputs = np.array([[7.0, 12.0, 30.0, 5, 100, 0.85, 200, 0]])

        chiller_controller.time_step(prosumer, "2020-01-01 00:00:00")
        chiller_controller.control_step(prosumer)

        # Chiller should not run
        assert chiller_controller.step_results[0, 0] == 0.0
        assert chiller_controller.step_results[0, 3] == 0.0
        assert chiller_controller.step_results[0, 7] == 0.0

    def test_chiller_does_not_activate_when_setpoint_higher_than_inlet(self):
        """
        Chiller should not activate if the set point temp is higher than or equal to inlet.
        """
        prosumer = create_empty_prosumer_container()
        period_idx = _default_period(prosumer)
        idx = create_controlled_chiller(prosumer, order=0, period=period_idx, n_ref="R410A")
        chiller = prosumer.controller.iloc[idx].object

        # Providing inputs with control flag ON (1), but setpoint (14 degC) > inlet (12 degC)
        chiller.inputs = np.array([[14.0, 12.0, 30.0, 5, 150, 0.85, 200, 1]])

        chiller.time_step(prosumer, prosumer.period.iloc[0]["start"])
        chiller.control_step(prosumer)

        expected_outputs = np.array([[0.0, 0.0, 0.0, 0.0, 0.0, 12.0, 30.0, 0.0, 0.0, 0.0]])

        assert np.allclose(chiller.step_results, expected_outputs, rtol=1e-3)










    def test_running_chiller_takes_its_temperatures_in_celsius(self):
        """
        The ``*_c`` inputs are °C (as their names say): a 7 °C set point, 12 °C chilled-water return
        and 30 °C condenser inlet run the chiller with a plausible EER, and the outlets stay in °C.
        """
        prosumer = create_empty_prosumer_container()
        idx = create_controlled_chiller(prosumer, order=0, period=_default_period(prosumer), n_ref="R410A",
                                        w_evap_pump=0.0, w_cond_pump=0.0)  # the refrigeration cycle alone
        chiller = prosumer.controller.iloc[idx].object
        # t_set_pt_c, t_in_ev_c, t_in_cond_c, dt_cond_c, q_load_kw, n_is, q_max_kw, ctrl: a 100 kW cooling load
        chiller.inputs = np.array([[7.0, 12.0, 30.0, 5.0, 100.0, 0.7, 200.0, 1]])
        chiller.time_step(prosumer, prosumer.period.iloc[0]["start"])
        chiller.control_step(prosumer)

        q_evap, _, w_in_tot, eer, _, t_out_ev, t_out_cond, _, _, q_cond = chiller.step_results[0]
        assert q_evap == pytest.approx(100.0)
        assert 2.0 < eer < 8.0
        assert q_cond > q_evap  # the condenser rejects the cooling plus the compressor work
        assert t_out_ev == pytest.approx(7.0)
        assert t_out_cond == pytest.approx(35.0)

    @pytest.mark.parametrize("q_load_kw, heat_asked_kw, q_evap_kw, unmet_kw", [
        (50.0, 0.0, 50.0, 0.0),
        (50.0, 75.0, 50.0, 0.0),
        (50.0, 500.0, 50.0, 0.0),  # the heat its condenser's consumer asks for is not a cooling load
        (0.0, 75.0, 0.0, None),  # no cooling load: off
        (np.nan, 60.0, 60.0, None),  # an unmapped load falls back on what the responders ask for
        (260.0, 0.0, 200.0, 60.0),  # capped at the capacity
    ])
    def test_the_cooling_load_drives_the_evaporator(self, q_load_kw, heat_asked_kw, q_evap_kw, unmet_kw):
        """The evaporator follows ``q_load_kw`` when mapped, whatever the heat its responders ask for."""
        prosumer = create_empty_prosumer_container()
        idx = create_controlled_chiller(prosumer, order=0, period=_default_period(prosumer), n_ref="R410A")
        chiller = prosumer.controller.iloc[idx].object

        class _HeatConsumer:  # e.g. a heat demand fed from the condenser
            def q_to_receive_kw(self, _prosumer):
                return heat_asked_kw

        chiller._get_generic_mapped_responders = lambda _prosumer: [_HeatConsumer()]
        # t_set_pt_c, t_in_ev_c, t_in_cond_c, dt_cond_c, q_load_kw, n_is, q_max_kw, ctrl
        chiller.inputs = np.array([[7.0, 12.0, 30.0, 5.0, q_load_kw, 0.7, 200.0, 1]])
        chiller.time_step(prosumer, prosumer.period.iloc[0]["start"])
        chiller.control_step(prosumer)

        res = dict(zip(chiller.obj.result_columns, chiller.step_results[0]))
        assert res["q_evap_kw"] == pytest.approx(q_evap_kw)
        if unmet_kw is not None:
            assert res["unmet_load_kw"] == pytest.approx(unmet_kw, abs=1e-9)
        if q_evap_kw == 0:
            assert res["q_cond_kw"] == 0.0
