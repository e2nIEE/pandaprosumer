"""ControllerStateError checks: the message without a prosumer, and no bare ``assert`` left in the library."""
import ast
from pathlib import Path

import pytest

from pandaprosumer import create_empty_prosumer_container, create_period, create_controlled_gas_boiler
from pandaprosumer.controller.mapped import ControllerStateError

SRC_DIR = Path(__file__).resolve().parents[2] / "src" / "pandaprosumer"


def test_check_without_prosumer_omits_it():
    prosumer = create_empty_prosumer_container()
    period = create_period(prosumer, 3600, "2020-01-01 00:00:00", "2020-01-01 11:59:59", "utc", "default")
    boiler = prosumer.controller.iloc[create_controlled_gas_boiler(prosumer, period=period, max_q_kw=100)].object
    boiler.time_step(prosumer, "2020-01-01 00:00:00")
    with pytest.raises(ControllerStateError) as exc_info:
        boiler._check(False, lambda: "something is wrong")
    assert str(exc_info.value).endswith(": something is wrong")
    assert "prosumer" not in str(exc_info.value)


def test_no_bare_assert_left_in_the_library():
    offenders = [f"{path.relative_to(SRC_DIR)}:{node.lineno}"
                 for path in sorted(SRC_DIR.rglob("*.py"))
                 for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
                 if isinstance(node, ast.Assert)]
    assert not offenders, f"Use self._check(...) or raise ControllerStateError instead of assert: {offenders}"
