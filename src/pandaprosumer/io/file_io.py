"""Save and load an energy system or a prosumer as JSON, like `pandapower.to_json` and `pandapipes.to_json`."""

import json
import os

import pandapipes
from pandapipes import pandapipesNet
from pandapower.io_utils import PPJSONDecoder, PPJSONEncoder

from pandaprosumer.energy_system.energy_system import EnergySystem
from pandaprosumer.io.io_utils import FromSerializableRegistryPprosumer, attach, detached, isinstance_partial
from pandaprosumer.pandaprosumer_container import pandaprosumerContainer


def to_json(obj, filename=None):
    """
    Save an energy system (its pandapipes and pandapower nets, its prosumers, their controllers, mappings and
    time series data) or a single prosumer in JSON format.

    Entries whose name begins with "_" (the internal tables of the nets) are not saved. The object is left
    unchanged. A mapping whose `conversion_function` is a lambda cannot be saved: see
    `pandaprosumer.mapping.ScaleConversion`.

    :param obj: the energy system or the prosumer to save
    :type obj: EnergySystem, pandaprosumerContainer
    :param filename: path of the output file or a writable file-like object. If None, the JSON string is returned.
    :type filename: str, file-object, default None
    :return: the JSON string (only if filename is None)

    :Example:
        >>> pandaprosumer.to_json(energy_system, "energy_system.json")
    """
    if not isinstance(obj, (EnergySystem, pandaprosumerContainer)):
        raise TypeError(f"to_json saves an EnergySystem or a pandaprosumerContainer, not a {type(obj).__name__} "
                        "(use pandapower.to_json or pandapipes.to_json for a single net).")
    with detached(obj):
        json_string = json.dumps(obj, cls=PPJSONEncoder, indent=2, isinstance_func=isinstance_partial)
    if filename is None:
        return json_string
    if hasattr(filename, 'write'):
        filename.write(json_string)
    else:
        with open(filename, "w") as fp:
            fp.write(json_string)


def from_json(filename, solve_nets=True):
    """
    Load an energy system or a prosumer from a JSON file written by `to_json`.

    The file does not hold the internal tables of the pandapipes solver. With `solve_nets`, every pandapipes
    net that was solved when it was saved is solved again in steady state, so the loaded energy system runs like
    the saved one (a transient run starts from that state). Its result tables then hold that steady state: pass
    ``solve_nets=False`` to read the results of an energy system saved after a run.

    Only load files you trust: like the pandapower and pandapipes loaders, this one imports the classes and
    functions the file names.

    :param filename: path of the input file or a readable file-like object
    :type filename: str, file-object
    :param solve_nets: solve again the pandapipes nets that were solved when saved
    :type solve_nets: bool, default True
    :return: the saved energy system or prosumer, ready to run
    :rtype: EnergySystem, pandaprosumerContainer

    :Example:
        >>> from pandaprosumer.energy_system.timeseries.run_time_series_energy_system import run_timeseries
        >>> energy_system = pandaprosumer.from_json("energy_system.json")
        >>> run_timeseries(energy_system)
    """
    if hasattr(filename, 'read'):
        json_string = filename.read()
    elif not os.path.isfile(filename):
        raise UserWarning("File {} does not exist!!".format(filename))
    else:
        with open(filename) as fp:
            json_string = fp.read()
    return from_json_string(json_string, solve_nets=solve_nets)


def from_json_string(json_string, solve_nets=True):
    """
    Load an energy system or a prosumer from a JSON string written by `to_json`.

    :param json_string: the JSON string
    :type json_string: str
    :param solve_nets: solve again the pandapipes nets that were solved when saved (see `from_json`)
    :type solve_nets: bool, default True
    :return: the saved energy system or prosumer, ready to run
    :rtype: EnergySystem, pandaprosumerContainer
    """
    obj = json.loads(json_string, cls=PPJSONDecoder, registry_class=FromSerializableRegistryPprosumer)
    if not isinstance(obj, (EnergySystem, pandaprosumerContainer)):
        raise ValueError("The JSON does not hold a pandaprosumer energy system or prosumer "
                         f"(found a {type(obj).__name__}).")
    attach(obj)
    if solve_nets and isinstance(obj, EnergySystem):
        for net in obj['nets'].values():
            if isinstance(net, pandapipesNet) and net.get('converged', False) and '_pit' not in net:
                pandapipes.pipeflow(net, transient=False)
    return obj
