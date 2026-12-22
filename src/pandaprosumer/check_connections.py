"""
Structural checks of the controller/mapping graph of a prosumer, run once before a time series simulation so that
an ill-connected network fails with a clear message instead of an opaque error inside the control loop.
"""

from warnings import warn


class OrphanedControllerWarning(UserWarning):
    """
    Warned when a controller of a network with mappings is used by no mapping, neither as initiator nor as
    responder. Filter it with ``warnings.simplefilter("ignore", OrphanedControllerWarning)`` if this is intentional.
    """


# Controllers that may stand alone (a const profile only feeds time-series data)
_ORPHAN_EXEMPT_CLASSES = ("const_profile_control",)


def _controller_label(net, idx):
    """Return a ``#idx ('name')`` label for a controller index."""
    name = getattr(net.controller.loc[idx, "object"], "name", None)
    return f"#{idx} ('{name}')" if name else f"#{idx}"


def _existing_controllers_hint(net):
    """Return a string listing the controller indices and names that do exist."""
    if not hasattr(net, "controller") or len(net.controller) == 0:
        return "the network has no controller at all"
    labels = [_controller_label(net, idx) for idx in net.controller.index]
    return "existing controllers: " + ", ".join(labels)


def check_controller_connections(container):
    """
    Validate that every mapping of ``container`` points to controllers that
    actually exist, and warn about controllers that are left unconnected.

    :param container: The prosumer (or compatible container) object to check
    :raises ValueError: If a mapping references an initiator or a responder
        controller index that does not exist in the relevant network.
    """
    if not hasattr(container, "mapping") or len(container.mapping) == 0:
        return
    if not hasattr(container, "controller") or len(container.controller) == 0:
        return

    container_name = getattr(container, "name", "<unnamed>")
    errors = []
    referenced = set()

    for mapping_idx, row in container.mapping.iterrows():
        mapping_obj = row["object"]
        initiator_id = row["initiator"]
        responder_id = row["responder"]
        mapping_name = getattr(mapping_obj, "name", type(mapping_obj).__name__)
        initiator_net = getattr(mapping_obj, "initiator_net", container)
        responder_net = getattr(mapping_obj, "responder_net", container)

        referenced.add(initiator_id)
        # A responder in another container is not a controller of this one
        if responder_net is container:
            referenced.add(responder_id)

        if not hasattr(initiator_net, "controller") or initiator_id not in initiator_net.controller.index:
            errors.append(
                f"  - mapping #{mapping_idx} ({mapping_name}): initiator controller "
                f"#{initiator_id} does not exist ({_existing_controllers_hint(initiator_net)})."
            )
        if not hasattr(responder_net, "controller") or responder_id not in responder_net.controller.index:
            errors.append(
                f"  - mapping #{mapping_idx} ({mapping_name}): responder controller "
                f"#{responder_id} does not exist ({_existing_controllers_hint(responder_net)})."
            )

    if errors:
        raise ValueError(f"Invalid controller mapping(s) in prosumer '{container_name}', "
                         f"a mapping references a controller that does not exist:\n" + "\n".join(errors))

    for idx in container.controller.index:
        ctrl = container.controller.loc[idx, "object"]
        if idx in referenced:
            continue
        if getattr(ctrl, "name_class", lambda: "")() in _ORPHAN_EXEMPT_CLASSES:
            continue
        if hasattr(ctrl, "is_supervisor") and ctrl.is_supervisor():
            continue
        warn(f"Controller {_controller_label(container, idx)} in prosumer '{container_name}' is not connected "
             f"to any other controller: no mapping uses it as an initiator or a responder.",
             OrphanedControllerWarning, stacklevel=2)
