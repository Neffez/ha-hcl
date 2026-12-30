"""The configuration schema, the zone model and hcl.yaml."""

from __future__ import annotations

import datetime as dt
from typing import Any
from zoneinfo import ZoneInfo

import pytest
import voluptuous as vol
import yaml

from custom_components.hcl.config import build_zones
from custom_components.hcl.store import ConfigFile, ConfigFileError, add, check, parse, render
from custom_components.hcl.sun import AstralSun

from .conftest import hcl_config

TZ = ZoneInfo("Europe/Berlin")
STAIRS = {"lights": ["light.stairs"], "brightness": {"curve": "day"}}


def build(config: dict[str, Any]) -> Any:
    """Check a config and build its zones."""
    return build_zones(check(config), AstralSun(51.0, 10.0, TZ), TZ, dt.date(2026, 1, 1))


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"dining": {"prewrite": ["kelvin"]}}, "prewrite only applies"),
        ({"second": {"lights": ["light.stairs"]}}, "needs 'brightness' or 'kelvin'"),
        ({"second": {**STAIRS, "lights": ["switch.stairs"]}}, "light"),
        ({"second": {**STAIRS, "lights": []}}, "length"),
        ({"second": {**STAIRS, "brightness": {"curve": "day", "range": [60, 10]}}}, "low, high"),
    ],
)
def test_schema_errors(overrides: dict[str, Any], message: str) -> None:
    """Mistakes inside one zone."""
    with pytest.raises(ConfigFileError, match=message):
        check(hcl_config(**overrides))


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"night_mode": STAIRS}, "cannot be a zone name"),
        ({"second": {**STAIRS, "lights": ["light.lamp"]}}, "light.lamp is in zone dining"),
        (
            {
                "second": {
                    **STAIRS,
                    "extra": {"ratio": {"curve": "day", "entities": ["input_number.ratio"]}},
                }
            },
            "input_number.ratio is in zone dining ratio",
        ),
        ({"second": {**STAIRS, "brightness": {"curve": "nope"}}}, "unknown curve 'nope'"),
        ({"dining": {"night": {"extra": {"warmth": 3}}}}, "no extra channel 'warmth'"),
        ({"second": {**STAIRS, "night": {"kelvin_range": [2000, 2500]}}}, "no kelvin curve"),
    ],
)
def test_zone_errors(overrides: dict[str, Any], message: str) -> None:
    """Mistakes between zones and curves."""
    with pytest.raises(vol.Invalid, match=message):
        build(hcl_config(**overrides))


def test_curve_error_names_the_curve() -> None:
    """Points that swap places over the year are refused."""
    config = hcl_config()
    config["curves"]["day"]["name"] = "Tagsüber"
    config["curves"]["day"]["points"][2] = {"at": "sunset", "value": 0}
    config["curves"]["day"]["points"].append({"at": "20:00", "value": 5})
    with pytest.raises(vol.Invalid, match=r"Tagsüber: points .*'20:00'.* swap places on"):
        build(config)


def test_file_round_trip(tmp_path: Any) -> None:
    """What is written reads back the same, in a readable form."""
    config = hcl_config(
        dining={
            "name": "Esstisch",
            "night": {"brightness": 5, "kelvin_range": [2000, 2500]},
            "output": "intercept",
        }
    )
    config["rhythm"] = {"wake": "06:30", "bed": "23:00"}
    config["curves"]["day"]["points"][1] = {
        "at": "sunset-6:00",
        "earliest": "11:30",
        "latest": "23:00",
        "value": 62.5,
    }
    file = ConfigFile(str(tmp_path / "hcl.yaml"))
    assert file.load()[0] == check({})  # no file yet
    revision = file.save(check(config))
    loaded, found = file.load()
    assert loaded == check(config)
    assert found == revision == file.revision()
    text = file.path.read_text(encoding="utf-8")
    assert "Esstisch" in text
    assert "- {at: 'sunset-6:00', earliest: '11:30', latest: '23:00', value: 62.5}" in text
    assert "brightness: {curve: day, range: [20, 100]}" in text
    assert "&" not in text  # no YAML references
    order = [text.index(key) for key in ("rhythm:", "curves:", "zones:", "kitchen:", "dining:")]
    assert order == sorted(order)


def test_parse_accepts_hcl_key() -> None:
    """Pasted YAML may sit below 'hcl:'."""
    config = hcl_config()
    assert parse(yaml.dump({"hcl": config})) == check(config)
    assert parse(render(check(config))) == check(config)


@pytest.mark.parametrize("text", ["zones: [", "- 1", "zones: {a: 5}", "rhythm: {wake: '25:00'}"])
def test_parse_errors(text: str) -> None:
    """Broken text is reported, not raised as something else."""
    with pytest.raises(ConfigFileError):
        parse(text)


def room(light: str, curve: str, **more: Any) -> dict[str, Any]:
    """Return a zone with one light."""
    return {"lights": [light], "brightness": {"curve": curve, "range": [1, 50]}, **more}


def test_add_keeps_everything_and_adds_what_is_missing() -> None:
    """An export of the whole house can be imported into one that has some rooms."""
    base = check({**hcl_config(), "rhythm": {"wake": "07:15", "bed": "22:00"}})
    other = [{"at": "10:00", "value": 5}, {"at": "18:00", "value": 90}]
    new = check(
        {
            "rhythm": {"wake": "05:00", "bed": "21:00"},
            "curves": {
                "day": {"points": other},  # adjusted here since: ours counts
                "evening": {"points": other},
                "unused": {"points": other},
            },
            "zones": {
                "kitchen": room("light.kitchen", "evening", name="Küche"),  # there already
                "dining": room("light.table", "day", name="Tisch"),  # same key, another light
                "stairs": room("light.stairs", "evening"),
                "number": room(
                    "light.other",
                    "day",
                    extra={"x": {"curve": "day", "entities": ["input_number.ratio"]}},
                ),
            },
        }
    )
    result, added, skipped = add(base, new)
    assert added == ["Tisch", "stairs"]
    assert skipped == ["Küche", "number"]
    assert result["rhythm"] == base["rhythm"]
    assert result["curves"]["day"] == base["curves"]["day"]
    assert set(result["curves"]) == {"day", "evening"}
    assert list(result["zones"]) == ["kitchen", "dining", "dining_2", "stairs"]
    assert {k: result["zones"][k] for k in base["zones"]} == base["zones"]
    assert set(base["zones"]) == {"kitchen", "dining"}  # not changed in place
    build(result)


def test_add_twice_changes_nothing() -> None:
    """Importing the same text again adds nothing."""
    config = check(hcl_config())
    result, added, skipped = add(config, config)
    assert (result, added, len(skipped)) == (config, [], 2)


def test_add_can_use_curves_that_are_there() -> None:
    """The text needs no curves if its zones follow existing ones."""
    result, added, _ = add(
        check(hcl_config()), check({"zones": {"stairs": room("light.stairs", "day")}})
    )
    assert added == ["stairs"]
    build(result)
