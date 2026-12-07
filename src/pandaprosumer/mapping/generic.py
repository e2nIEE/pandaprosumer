import numpy as np

from .base import BaseMapping
from .conversion import identity


_CONTRIBUTIONS_ATTR = "_generic_mapping_contribs"


def reset_generic_mapping_contributions(responder_controller):
    """Forget the contributions the GenericMappings stored on a responder that has just reset its inputs."""
    responder_controller.__dict__.pop(_CONTRIBUTIONS_ATTR, None)


def _column_index(columns, column, controller, kind, mapping):
    """
    Index of ``column`` in the ``kind`` ("result" or "input") columns of ``controller``, with an error naming the
    mapping, the controller and the available columns if it is not one of them.
    """
    try:
        return list(columns).index(column)
    except ValueError:
        mapping_name = getattr(mapping, "name", "GenericMapping")
        raise ValueError(f"{mapping_name}: '{column}' is not a {kind} column of controller "
                         f"'{getattr(controller, 'name', controller)}' (its {kind} columns: {list(columns)})") from None


def _apply_mapping(mapping, initiator_controller, responder_controller, initiator_column, responder_column,
                   conversion_function, sign):
    """
    Add (sign=1) or subtract (sign=-1) one mapped column onto the responder input, NaN counting as 0.

    Idempotent across reapply re-fires: each mapping's last contribution is stored on the responder, stamped with the
    time step, and replaced on a re-fire within the same step; distinct mappings still sum. Across time steps the value
    accumulates onto the responder input as before (a responder such as the Supervisor resets it in control_step).
    An input reset to NaN holds no earlier contribution, and a responder that resets its inputs forgets the stored
    ones (:func:`reset_generic_mapping_contributions`).
    """
    init_col_idx = _column_index(initiator_controller.result_columns, initiator_column,
                                 initiator_controller, "result", mapping)
    resp_col_idx = _column_index(responder_controller.input_columns, responder_column,
                                 responder_controller, "input", mapping)
    initiator_result = initiator_controller.step_results[:, init_col_idx]
    mapped_value = sign * conversion_function(initiator_result)
    book = responder_controller.__dict__.setdefault(_CONTRIBUTIONS_ATTR, {})
    key = (id(mapping), responder_column)
    now = getattr(initiator_controller, "time", None)
    stamp, previous_contrib = book.get(key, (None, 0.))
    if stamp is None or now is None or stamp != now:
        previous_contrib = 0.
    current_value = responder_controller.inputs[:, resp_col_idx]
    previous_contrib = np.where(np.isnan(current_value), 0., previous_contrib)
    previous_value = np.nan_to_num(current_value, nan=0.)
    responder_controller.inputs[:, resp_col_idx] = previous_value - previous_contrib + mapped_value
    book[key] = (now, mapped_value)


class GenericMapping(BaseMapping):
    """
    Generic mapping between controllers.

    Map the data in initiator_column in the step results of the initiator to the responder_column input
    columns of the responder.
    initiator_column and responder_column can be strings or lists of strings with the same length
    """

    def __init__(self, container, initiator_id, initiator_column, responder_id, responder_column,
                 order=0, application_operation="add", no_chain=True, conversion_function=None, index=None):
        """
        Initializes the GenericWiseMapping.

        :param container: The container object (network, prosumer, energy system)
        :param initiator_id: int - The initiating controller
        :param initiator_column: The column in the initiating controller (string or list of strings)
        :param responder_id: The responding controller
        :param responder_column: The column in the responding controller (string or list of strings)
        :param order: The order of mapping application
        :param application_operation: The operation to apply ("add" or "subtract" - default: "add")
        :param no_chain: Boolean (default: True)
        :param conversion_function: function to apply to the mapping results (default if None: identity function).
            A lambda works for a run but cannot be saved with `pandaprosumer.to_json`: use a module-level
            function or `pandaprosumer.mapping.ScaleConversion` for a mapping that must be saved
        :param index: The index of the mapping
        """
        super().__init__(container, initiator_id, initiator_column, responder_id, responder_column, order, no_chain, index)
        self.application_operation = application_operation
        self.responder_net = container
        self.initiator = initiator_id
        self.responder = responder_id
        if conversion_function is None:
            self.conversion_function = identity
        else:
            self.conversion_function = conversion_function

    def __str__(self):
        return "GenericMapping"

    @property
    def name(self):
        return "GenericMapping"

    def _validate(self):
        """
        Validates the generic mapping.
        """
        super()._validate()

    def _check_order(self):
        return hasattr(self.responder_net, "check_order") and self.responder_net.check_order

    def map(self, initiator_controller, responder_controller):
        """
        Applies the element-wise mapping between the initiator and responder controllers.

        :param initiator_controller: The initiating controller
        :param responder_controller: The responding controller
        """
        if self._check_order(): self.check_controllers_orders(initiator_controller, responder_controller)
        sign = {"add": 1.0, "subtract": -1.0}.get(self.application_operation)
        if sign is None:
            raise ValueError(f"Application operation '{self.application_operation}' not supported for GenericMapping"
                             f"from controller '{initiator_controller.name}' on column '{self.initiator_column}' "
                             f"to controller '{responder_controller.name}' on column '{self.responder_column}'")
        if isinstance(self.initiator_column, list):
            columns = zip(self.initiator_column, self.responder_column)
        else:
            columns = [(self.initiator_column, self.responder_column)]
        for initiator_column, responder_column in columns:
            _apply_mapping(self, initiator_controller, responder_controller, initiator_column, responder_column,
                           self.conversion_function, sign)
