"""PvProduction reports an unreachable PVGIS service with a readable error."""

import json

import pytest

import pandaprosumer.data_sources.pv_production as pv_module
from pandaprosumer.data_sources.pv_production import PvgisUnavailableError, PvProduction

INPUTS = {
    "latitude": 45.0,
    "longitude": 8.0,
    "raddatabase": "PVGIS-ERA5",
    "surface_tilt": 30,
    "surface_azimuth": 180,
    "peakpower": 1.0,
    "loss": 14,
}


def _raise(exc):
    def fake(**_kwargs):
        raise exc

    return fake


@pytest.mark.parametrize(
    "exc",
    [json.JSONDecodeError("Expecting value", "", 0), ConnectionError("no route")],
)
def test_unreachable_service_gives_readable_error(monkeypatch, exc):
    monkeypatch.setattr(pv_module, "get_pvgis_hourly", _raise(exc))
    with pytest.raises(PvgisUnavailableError, match="PVGIS") as info:
        PvProduction(dict(INPUTS)).calculate_pv()
    assert info.value.__cause__ is exc


def test_missing_keys_still_raise_value_error():
    with pytest.raises(ValueError, match="keys are missing"):
        PvProduction({"latitude": 45.0}).calculate_pv()
