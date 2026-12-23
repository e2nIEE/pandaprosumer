"""
Conversion functions for `GenericMapping` that can be saved with `pandaprosumer.to_json`.

A lambda cannot be written to a file. These callables can: `identity` is a module-level function and
`ScaleConversion` a serializable object holding its two numbers.
"""

from pandapower.io_utils import JSONSerializableClass


def identity(value):
    """Return `value` unchanged (the default conversion of a `GenericMapping`)."""
    return value


class ScaleConversion(JSONSerializableClass):
    """
    Unit conversion `value * factor / divisor`, e.g. `ScaleConversion(factor=1000)` for kW to W and
    `ScaleConversion(divisor=1000)` for W to kW.
    """

    def __init__(self, factor=1.0, divisor=1.0):
        super().__init__()
        self.factor = factor
        self.divisor = divisor

    def __call__(self, value):
        return value * self.factor / self.divisor

    def __repr__(self):
        return f"ScaleConversion(factor={self.factor}, divisor={self.divisor})"
