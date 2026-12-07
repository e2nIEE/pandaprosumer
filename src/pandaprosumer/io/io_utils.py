"""
Helpers of `pandaprosumer.to_json` / `from_json`, on top of the pandapower and pandapipes JSON encoders.

The pandapower encoder writes every controller, mapping and data source (`JSONSerializableClass`) from its
attributes. Three kinds of attributes of pandaprosumer objects do not survive that as they are:

* a reference to a prosumer, a net or the energy system (a mapping keeps its containers): written in full it
  would loop for ever. It is replaced by a `ContainerReference` and linked again after loading;
* a dataclass (the `obj` of a controller): the encoder would write `str(obj)`. It is replaced by a
  `DataclassState` and built again after loading;
* a pandas object with a time index (the data of a `DFData`, the `time_index` of a controller): pandas' JSON
  reader does not bring the dates back. It is replaced by a `TimeIndexedState`;
* a `pandas.Timestamp` (the end of a period), as an attribute or in a cell of a table: the encoder would write
  a string or a number. It is replaced by a `TimestampState`;
* a lambda: it has no name to load it from, so saving raises an error that names it.

`detached` does the replacements for the time of the encoding and puts the objects back as they were.
"""

import dataclasses
import importlib
import types
from contextlib import contextmanager
from copy import deepcopy

import pandas as pd
from pandapipes.io.io_utils import FromSerializableRegistryPpipe
from pandapipes.io.io_utils import isinstance_partial as ppipes_isinstance
from pandapower.io_utils import JSONSerializableClass, to_serializable, with_signature

from pandaprosumer.energy_system.create_energy_system import create_empty_energy_system
from pandaprosumer.energy_system.energy_system import EnergySystem
from pandaprosumer.pandaprosumer_container import pandaprosumerContainer

#: Attributes that only live during a run (keyed on object ids): never written.
RUNTIME_ATTRIBUTES = ("_generic_mapping_contribs",)

ENERGY_SYSTEM = "energy_system"
PROSUMER = "prosumer"
NET = "net"


class ContainerReference(JSONSerializableClass):
    """Stands in a saved file for a prosumer (`kind` "prosumer"), a net ("net") or the energy system."""

    def __init__(self, kind, key=None):
        super().__init__()
        self.kind = kind
        self.key = key


class DataclassState(JSONSerializableClass):
    """Stands in a saved file for a dataclass instance: its class and its fields."""

    def __init__(self, module_name, class_name, fields):
        super().__init__()
        self.module_name = module_name
        self.class_name = class_name
        self.fields = fields


class TimeIndexedState(JSONSerializableClass):
    """
    Stands in a saved file for a `DatetimeIndex`, or for a DataFrame / Series that has one: the dates as
    nanoseconds since the epoch (UTC), their time zone, and the data with a plain index.
    """

    def __init__(self, time_index, data=None):
        super().__init__()
        self.tz = None if time_index.tz is None else str(time_index.tz)
        self.name = time_index.name
        self.epoch_ns = [int(value) for value in time_index.asi8]
        self.data = data

    def restore(self):
        time_index = pd.DatetimeIndex(pd.to_datetime(self.epoch_ns, unit="ns", utc=self.tz is not None),
                                      name=self.name)
        if self.tz is not None:
            time_index = time_index.tz_convert(self.tz)
        if len(time_index) > 2:  # the frequency a date_range had (pandas keeps none for shorter ones)
            try:
                time_index.freq = pd.infer_freq(time_index)
            except ValueError:
                pass
        if self.data is None:
            return time_index
        self.data.index = time_index
        return self.data


class TimestampState(JSONSerializableClass):
    """Stands in a saved file for a `pandas.Timestamp`: nanoseconds since the epoch (UTC) and its time zone."""

    def __init__(self, timestamp):
        super().__init__()
        self.tz = None if timestamp.tz is None else str(timestamp.tz)
        self.epoch_ns = int(timestamp.value)

    def restore(self):
        if self.tz is None:
            return pd.Timestamp(self.epoch_ns)
        return pd.Timestamp(self.epoch_ns, tz="UTC").tz_convert(self.tz)


def _object_columns(table):
    return table.columns[(table.dtypes == object).to_numpy()]


def _swap_cells(table, is_target, swap):
    """A copy of `table` with `swap(cell)` in place of the cells `is_target` picks, or None if there is none."""
    swapped = None
    for column in _object_columns(table):
        targets = table[column].map(is_target).to_numpy(dtype=bool)
        if targets.any():
            swapped = table.copy() if swapped is None else swapped
            values = table[column].to_numpy(dtype=object).copy()
            values[targets] = [swap(cell) for cell in values[targets]]
            swapped[column] = pd.Series(values, index=table.index, dtype=object)
    return swapped


def _swap_table_cells(container, is_target, swap):
    """Swap cells through the tables of `container`; returns the original tables that were replaced."""
    originals = {}
    for key, table in list(container.items()):
        if isinstance(table, pd.DataFrame) and not key.startswith("_"):
            swapped = _swap_cells(table, is_target, swap)
            if swapped is not None:
                originals[key] = table
                container[key] = swapped
    return originals


def isinstance_partial(obj, cls):
    """Send the pandaprosumer containers to their `to_serializable` function instead of the dict encoder."""
    if isinstance(obj, (EnergySystem, pandaprosumerContainer)):
        return False
    return ppipes_isinstance(obj, cls)


def _public_entries(container):
    return {key: item for key, item in container.items() if not key.startswith("_")}


@to_serializable.register(EnergySystem)
def json_energy_system(obj):
    return with_signature(obj, _public_entries(obj))


@to_serializable.register(pandaprosumerContainer)
def json_prosumer(obj):
    return with_signature(obj, _public_entries(obj))


class FromSerializableRegistryPprosumer(FromSerializableRegistryPpipe):
    from_serializable = deepcopy(FromSerializableRegistryPpipe.from_serializable)
    class_name = ''
    module_name = ''

    @from_serializable.register(class_name='EnergySystem', module_name='pandaprosumer.energy_system.energy_system')
    def EnergySystem(self):
        energy_system = create_empty_energy_system()
        energy_system.update(self.obj)
        return energy_system

    @from_serializable.register(class_name='pandaprosumerContainer',
                                module_name='pandaprosumer.pandaprosumer_container')
    def pandaprosumerContainer(self):
        # not `create_empty_prosumer_container`: the file holds every table, with its dtypes
        prosumer = pandaprosumerContainer({})
        prosumer.update(self.obj)
        return prosumer


def containers_of(obj):
    """`{id(container): (container, ContainerReference)}` for `obj` and, in an energy system, its members."""
    if isinstance(obj, EnergySystem):
        containers = {id(obj): (obj, ContainerReference(ENERGY_SYSTEM))}
        for key, prosumer in obj.get("prosumer", {}).items():
            containers[id(prosumer)] = (prosumer, ContainerReference(PROSUMER, key))
        for key, net in obj.get("nets", {}).items():
            containers[id(net)] = (net, ContainerReference(NET, key))
        return containers
    return {id(obj): (obj, ContainerReference(PROSUMER))}


def _serializable_objects(container):
    """The `JSONSerializableClass` objects a container holds, as entries or in the cells of its tables."""
    for value in container.values():
        if isinstance(value, JSONSerializableClass):
            yield value
        elif isinstance(value, pd.DataFrame):
            for column in _object_columns(value):
                for cell in value[column]:
                    if isinstance(cell, JSONSerializableClass):
                        yield cell


def _is_container(value):
    return isinstance(value, (EnergySystem, pandaprosumerContainer)) or (
        hasattr(value, "items") and type(value).__name__ in ("pandapipesNet", "pandapowerNet"))


class _Rewriter:
    """Replace attribute values through the objects of some containers, remembering how to undo it."""

    def __init__(self, replace):
        self.replace = replace
        self.seen = set()
        self.originals = []

    def rewrite_object(self, obj):
        if id(obj) in self.seen:
            return
        self.seen.add(id(obj))
        original = dict(obj.__dict__)
        self.originals.append((obj, original))
        for name, value in original.items():
            if name in RUNTIME_ATTRIBUTES:
                del obj.__dict__[name]
                continue
            new_value = self.rewrite_value(value, f"{type(obj).__name__}.{name}")
            if new_value is not value:
                obj.__dict__[name] = new_value

    def rewrite_value(self, value, where):
        replaced = self.replace(self, value, where)
        if replaced is not value:
            return replaced
        if isinstance(value, JSONSerializableClass):
            self.rewrite_object(value)
        elif isinstance(value, (list, tuple)) and not hasattr(value, "_fields"):
            items = [self.rewrite_value(item, where) for item in value]
            if any(new is not old for new, old in zip(items, value)):
                return type(value)(items)
        elif type(value) is dict:
            items = {key: self.rewrite_value(item, where) for key, item in value.items()}
            if any(items[key] is not value[key] for key in value):
                return items
        return value

    def undo(self):
        for obj, original in reversed(self.originals):
            obj.__dict__.clear()
            obj.__dict__.update(original)


def _detach_value(references):
    def replace(rewriter, value, where):
        if id(value) in references:
            return references[id(value)][1]
        if _is_container(value):
            raise ValueError(f"{where} refers to a prosumer or a net that is not part of the saved object: "
                             "save the energy system that holds both.")
        if isinstance(value, pd.Timestamp):
            return TimestampState(value)
        if isinstance(value, pd.DatetimeIndex):
            return TimeIndexedState(value)
        if isinstance(value, (pd.DataFrame, pd.Series)) and isinstance(value.index, pd.DatetimeIndex):
            return TimeIndexedState(value.index, value.reset_index(drop=True))
        if dataclasses.is_dataclass(value) and not isinstance(value, type):
            fields = {field.name: rewriter.rewrite_value(getattr(value, field.name), where)
                      for field in dataclasses.fields(value)}
            return DataclassState(type(value).__module__, type(value).__qualname__, fields)
        if isinstance(value, types.FunctionType) and ("<lambda>" in value.__qualname__
                                                      or "<locals>" in value.__qualname__):
            raise ValueError(
                f"{where} is a lambda or a local function ({value.__qualname__}), which cannot be saved. Use a "
                "module-level function, or pandaprosumer.mapping.ScaleConversion for a unit conversion.")
        return value
    return replace


def _load_dataclass(state):
    if not str(state.module_name).split(".")[0] == "pandaprosumer":
        raise ValueError(f"Refusing to load the class {state.module_name}.{state.class_name}: "
                         "only pandaprosumer dataclasses are loaded from a file.")
    class_ = getattr(importlib.import_module(state.module_name), state.class_name)
    if not (isinstance(class_, type) and dataclasses.is_dataclass(class_)):
        raise ValueError(f"{state.module_name}.{state.class_name} is not a dataclass.")
    init_fields = {field.name for field in dataclasses.fields(class_) if field.init}
    instance = class_(**{name: value for name, value in state.fields.items() if name in init_fields})
    for name, value in state.fields.items():
        if name not in init_fields:
            setattr(instance, name, value)
    return instance


def _attach_value(containers_by_reference):
    def replace(rewriter, value, where):
        if isinstance(value, ContainerReference):
            try:
                return containers_by_reference[(value.kind, value.key)]
            except KeyError:
                raise ValueError(f"{where} refers to the {value.kind} '{value.key}', "
                                 "which is not in the file.") from None
        if isinstance(value, (TimeIndexedState, TimestampState)):
            return value.restore()
        if isinstance(value, DataclassState):
            state = DataclassState(value.module_name, value.class_name,
                                   {name: rewriter.rewrite_value(item, where)
                                    for name, item in value.fields.items()})
            return _load_dataclass(state)
        return value
    return replace


@contextmanager
def detached(obj):
    """Put `obj` (an energy system or a prosumer) in its saved form for the time of the `with` block."""
    references = containers_of(obj)
    rewriter = _Rewriter(_detach_value(references))
    tables = []
    try:
        for container, _ in references.values():
            for serializable in _serializable_objects(container):
                rewriter.rewrite_object(serializable)
            tables.append((container, _swap_table_cells(
                container, lambda cell: isinstance(cell, pd.Timestamp), TimestampState)))
        yield obj
    finally:
        for container, originals in tables:
            container.update(originals)
        rewriter.undo()


def attach(obj):
    """Link a loaded energy system or prosumer again: container references, dataclasses and dates come back."""
    references = containers_of(obj)
    by_reference = {(reference.kind, reference.key): container for container, reference in references.values()}
    rewriter = _Rewriter(_attach_value(by_reference))
    for container, _ in references.values():
        _swap_table_cells(container, lambda cell: isinstance(cell, TimestampState), TimestampState.restore)
        for serializable in _serializable_objects(container):
            rewriter.rewrite_object(serializable)
    return obj
