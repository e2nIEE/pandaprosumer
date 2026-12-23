"""
A re-fired GenericMapping replaces its own contribution within a time step; distinct mappings still sum.
"""
import numpy as np
import pytest

from pandaprosumer import create_empty_prosumer_container
from pandaprosumer.mapping import GenericMapping


class _StubController:
    """Minimal controller exposing what GenericMapping.map() uses; `time` stamps the time step."""

    def __init__(self, result_columns=None, input_columns=None, name="stub",
                 level=0, order=0, time="t0"):
        self.result_columns = result_columns or []
        self.input_columns = input_columns or []
        self.name = name
        self.level = level
        self.order = order
        self.time = time
        if self.result_columns:
            self.step_results = np.full([1, len(self.result_columns)], np.nan)
        if self.input_columns:
            self.inputs = np.full([1, len(self.input_columns)], np.nan)


def _make(container, initiator_col="q_kw", responder_col="qext_w", initiator_id=0, responder=None, **kw):
    initiator = _StubController(result_columns=[initiator_col], name=f"init_{initiator_id}", order=0)
    if responder is None:
        responder = _StubController(input_columns=[responder_col], name="resp", order=1)
    mapping = GenericMapping(container=container,
                             initiator_id=initiator_id, initiator_column=initiator_col,
                             responder_id=1, responder_column=responder_col,
                             order=0, no_chain=True, **kw)
    return initiator, responder, mapping


@pytest.mark.parametrize("kw, values, expected", [
    ({}, [995., 995.], 995.),
    ({}, [1000., 700.], 700.),
    ({"application_operation": "subtract"}, [400., 400.], -400.),
    ({"conversion_function": lambda q: q * 1000}, [995., 995.], 995000.),
])
def test_refire_in_same_step_keeps_latest_contribution(kw, values, expected):
    container = create_empty_prosumer_container()
    initiator, responder, mapping = _make(container, **kw)
    for value in values:
        initiator.step_results[0, 0] = value
        mapping.map(initiator, responder)

    assert responder.inputs[0, 0] == expected


def test_two_initiators_still_sum():
    container = create_empty_prosumer_container()
    init_a, responder, map_a = _make(container)
    init_b, _, map_b = _make(container, initiator_id=2, responder=responder)

    init_a.step_results[0, 0] = 300.0
    init_b.step_results[0, 0] = 200.0
    map_a.map(init_a, responder)
    map_b.map(init_b, responder)
    assert responder.inputs[0, 0] == 500.0

    # initiator A re-fires with a new value: replaces its contribution only
    init_a.step_results[0, 0] = 350.0
    map_a.map(init_a, responder)
    assert responder.inputs[0, 0] == 550.0


def test_new_time_step_accumulates_onto_inputs():
    """On a new step the mapping adds onto the responder's inputs; a previous step's contribution is never
    subtracted (the Supervisor resets its inputs in control_step)."""
    container = create_empty_prosumer_container()
    initiator, responder, mapping = _make(container)

    initiator.step_results[0, 0] = 26.0
    mapping.map(initiator, responder)
    assert responder.inputs[0, 0] == 26.0

    # responder consumes and resets its own inputs mid-lifecycle (Supervisor)
    responder.inputs[:] = np.nan

    initiator.time = "t1"   # next time step
    initiator.step_results[0, 0] = 30.0
    mapping.map(initiator, responder)
    assert responder.inputs[0, 0] == 30.0

    # and if inputs were NOT reset across steps, the values still accumulate
    initiator.time = "t2"
    initiator.step_results[0, 0] = 5.0
    mapping.map(initiator, responder)
    assert responder.inputs[0, 0] == 35.0


def test_refire_after_responder_reset_in_same_step():
    """A responder that consumed and reset its inputs within the step (Supervisor) holds no earlier
    contribution: a re-fire writes its new value, not new minus old."""
    container = create_empty_prosumer_container()
    initiator, responder, mapping = _make(container)

    initiator.step_results[0, 0] = 1000.0
    mapping.map(initiator, responder)
    responder.inputs[:] = np.nan  # the responder ran and reset its inputs

    initiator.step_results[0, 0] = 900.0
    mapping.map(initiator, responder)
    assert responder.inputs[0, 0] == 900.0


def test_supervisor_reset_forgets_contributions():
    """After the Supervisor resets its inputs, another mapping may write first: a re-fire still only replaces
    what it wrote since the reset."""
    from pandaprosumer.mapping.generic import reset_generic_mapping_contributions

    container = create_empty_prosumer_container()
    init_a, responder, map_a = _make(container)
    init_b, _, map_b = _make(container, initiator_id=2, responder=responder)

    init_a.step_results[0, 0] = 1000.0
    map_a.map(init_a, responder)
    responder.inputs[:] = np.nan
    reset_generic_mapping_contributions(responder)

    init_b.step_results[0, 0] = 200.0
    map_b.map(init_b, responder)
    init_a.step_results[0, 0] = 900.0
    map_a.map(init_a, responder)
    assert responder.inputs[0, 0] == 1100.0
