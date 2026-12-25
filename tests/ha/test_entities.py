"""Zone switches, night mode, target sensors and services."""

from __future__ import annotations

from typing import Any

import pytest
import voluptuous as vol
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.service import _SERVICES_SCHEMA

from custom_components.hcl.const import DOMAIN
from custom_components.hcl.controller import Mode

from .conftest import Lights, advance, setup_hcl

NIGHT = {"dining": {"night": {"brightness": 5, "kelvin": 2200}}}


def state(hass: HomeAssistant, entity_id: str) -> str:
    """Return an entity's state."""
    return hass.states.get(entity_id).state


async def call(hass: HomeAssistant, domain: str, service: str, **data: Any) -> None:
    """Call a service and let everything settle."""
    await hass.services.async_call(domain, service, data, blocking=True)
    await hass.async_block_till_done()


async def test_entities(hass: HomeAssistant, lights: Lights) -> None:
    """Every zone gets a switch and a sensor per channel."""
    await setup_hcl(hass)
    assert state(hass, "switch.hcl_kitchen") == "on"
    assert state(hass, "switch.hcl_night_mode") == "off"
    assert state(hass, "sensor.hcl_kitchen_brightness") == "100.0"
    assert state(hass, "sensor.hcl_kitchen_kelvin") == "5000.0"
    assert state(hass, "sensor.hcl_dining_brightness") == "60.0"
    assert state(hass, "sensor.hcl_dining_ratio") == "100.0"
    assert hass.states.get("sensor.hcl_kitchen_ratio") is None  # no ratio entities
    attributes = hass.states.get("switch.hcl_kitchen").attributes
    assert attributes["lights"] == {"light.kitchen": "off", "light.hall": "off"}
    assert attributes["curves"] == {"brightness": "day", "kelvin": "day"}
    assert attributes["override"] is None


async def test_sensors_follow_curve(hass: HomeAssistant, lights: Lights, freezer: Any) -> None:
    """The sensors move with the curve."""
    await setup_hcl(hass)
    await advance(hass, freezer, 4 * 3600)
    assert state(hass, "sensor.hcl_kitchen_brightness") == "60.0"


async def test_zone_switch(hass: HomeAssistant, lights: Lights, freezer: Any) -> None:
    """A zone switched off is left alone; switched on, it catches up at once."""
    await setup_hcl(hass)
    hall = lights["hall"]
    await call(hass, "switch", "turn_off", entity_id="switch.hcl_kitchen")
    hall.calls.clear()
    await advance(hass, freezer, 3600)
    assert hall.calls == []
    await call(hass, "switch", "turn_on", entity_id="switch.hcl_kitchen")
    assert hall.calls[-1]["brightness"] == 230  # 13:00: 90 %


async def test_override_range(hass: HomeAssistant, lights: Lights, freezer: Any) -> None:
    """The kitchen island boost: a higher brightness range while cooking."""
    await setup_hcl(hass, kitchen={"brightness": {"curve": "day", "range": [10, 30]}})
    hall = lights["hall"]
    assert hall.calls[-1]["brightness"] == 76  # 30 %
    await call(
        hass, DOMAIN, "set_override", entity_id="switch.hcl_kitchen", brightness_range=[10, 60]
    )
    assert hall.calls[-1]["brightness"] == 153  # 60 %
    assert state(hass, "sensor.hcl_kitchen_brightness") == "60.0"
    override = hass.states.get("switch.hcl_kitchen").attributes["override"]
    assert override == {"values": {}, "ranges": {"brightness": [10.0, 60.0]}, "expires": None}

    await call(hass, DOMAIN, "clear_override", entity_id="switch.hcl_kitchen")
    assert hall.calls[-1]["brightness"] == 76
    assert hass.states.get("switch.hcl_kitchen").attributes["override"] is None


async def test_override_values_and_duration(
    hass: HomeAssistant, lights: Lights, freezer: Any
) -> None:
    """Fixed values, extra channels and a duration."""
    await setup_hcl(hass)
    await call(
        hass,
        DOMAIN,
        "set_override",
        entity_id="switch.hcl_dining",
        brightness=20,
        kelvin=3000,
        extra={"ratio": 30},
        duration={"minutes": 10},
    )
    await call(hass, "light", "turn_on", entity_id="light.lamp")
    assert lights["lamp"].calls == [{"brightness": 51, "color_temp_kelvin": 3000}]
    assert state(hass, "input_number.ratio") == "30.0"

    await advance(hass, freezer, 11 * 60)
    assert hass.states.get("switch.hcl_dining").attributes["override"] is None
    assert lights["lamp"].calls[-1]["brightness"] == 150  # back on the curve at 12:11 (58.8 %)
    assert state(hass, "input_number.ratio") == "98.0"


async def test_override_validation(hass: HomeAssistant, lights: Lights) -> None:
    """Unknown channels, empty overrides and the night switch are refused."""
    await setup_hcl(hass)
    with pytest.raises(ServiceValidationError, match="no extra channel 'ratio'"):
        await call(hass, DOMAIN, "set_override", entity_id="switch.hcl_kitchen", extra={"ratio": 5})
    with pytest.raises(vol.Invalid, match="at least one"):
        await call(hass, DOMAIN, "set_override", entity_id="switch.hcl_kitchen")
    with pytest.raises(HomeAssistantError):
        await call(hass, DOMAIN, "set_override", entity_id="switch.hcl_night_mode", brightness=5)


async def test_reset_manual_service(hass: HomeAssistant, lights: Lights, freezer: Any) -> None:
    """hcl.reset_manual takes a manual light back."""
    controller = await setup_hcl(hass)
    await call(hass, "light", "turn_on", entity_id="light.lamp", brightness=10)
    assert hass.states.get("switch.hcl_dining").attributes["manual"] == ["light.lamp"]
    await call(hass, DOMAIN, "reset_manual", entity_id="switch.hcl_dining")
    assert lights["lamp"].calls[-1]["brightness"] == 153
    await advance(hass, freezer, 10)
    assert controller.lights["light.lamp"].mode == Mode.ADAPTIVE


async def test_override_reset_manual(hass: HomeAssistant, lights: Lights, freezer: Any) -> None:
    """set_override with reset_manual also takes manual lights back."""
    await setup_hcl(hass)
    await call(hass, "light", "turn_on", entity_id="light.lamp", brightness=10)
    await call(
        hass,
        DOMAIN,
        "set_override",
        entity_id="switch.hcl_dining",
        brightness=40,
        reset_manual=True,
    )
    assert lights["lamp"].calls[-1]["brightness"] == 102
    assert hass.states.get("switch.hcl_dining").attributes["manual"] == []


async def test_night_mode(hass: HomeAssistant, lights: Lights, freezer: Any) -> None:
    """Night mode changes the zones that define it, on top the override wins."""
    await setup_hcl(hass, **NIGHT)
    await call(hass, "switch", "turn_on", entity_id="switch.hcl_night_mode")
    assert state(hass, "sensor.hcl_dining_brightness") == "5.0"
    assert state(hass, "sensor.hcl_dining_kelvin") == "2200.0"
    assert state(hass, "sensor.hcl_kitchen_brightness") == "100.0"
    assert hass.states.get("switch.hcl_dining").attributes["night"] is True
    assert hass.states.get("switch.hcl_kitchen").attributes["night"] is False

    await call(hass, "light", "turn_on", entity_id="light.lamp")
    # 5 % and 2200 K, which the lamp limits to 2700 K
    assert lights["lamp"].calls == [{"brightness": 13, "color_temp_kelvin": 2700}]

    await call(hass, DOMAIN, "set_override", entity_id="switch.hcl_dining", brightness=30)
    assert state(hass, "sensor.hcl_dining_brightness") == "30.0"
    assert state(hass, "sensor.hcl_dining_kelvin") == "2200.0"

    await call(hass, DOMAIN, "clear_override", entity_id="switch.hcl_dining")
    await call(hass, "switch", "turn_off", entity_id="switch.hcl_night_mode")
    assert state(hass, "sensor.hcl_dining_brightness") == "60.0"
    await advance(hass, freezer, 10)
    assert lights["lamp"].calls[-1]["brightness"] == 153


async def test_state_is_saved(
    hass: HomeAssistant, lights: Lights, freezer: Any, hass_storage: dict[str, Any]
) -> None:
    """Zone switches, overrides and night mode are saved."""
    await setup_hcl(hass, **NIGHT)
    await call(hass, "switch", "turn_off", entity_id="switch.hcl_kitchen")
    await call(hass, "switch", "turn_on", entity_id="switch.hcl_night_mode")
    await call(
        hass,
        DOMAIN,
        "set_override",
        entity_id="switch.hcl_dining",
        brightness=40,
        duration={"hours": 1},
    )
    await advance(hass, freezer, 10)
    data = hass_storage[DOMAIN]["data"]
    assert data["night"] is True
    assert data["zones"]["kitchen"] == {"enabled": False}
    assert data["zones"]["dining"]["override"]["values"] == {"brightness": 40.0}
    assert data["zones"]["dining"]["override"]["expires"].startswith("2026-06-21T11:00")


async def test_state_is_restored(
    hass: HomeAssistant, lights: Lights, freezer: Any, hass_storage: dict[str, Any]
) -> None:
    """Saved state comes back; expired overrides do not."""
    hass_storage[DOMAIN] = {
        "version": 1,
        "key": DOMAIN,
        "data": {
            "floors": {"light.kitchen": 5.0, "light.gone": 5.0},
            "keeps": {"light.kitchen": ["brightness"], "light.gone": ["kelvin"]},
            "night": True,
            "zones": {
                "kitchen": {
                    "enabled": True,
                    "override": {
                        "values": {},
                        "ranges": {"brightness": [10, 50]},
                        "expires": "2026-06-21T10:30:00+00:00",
                    },
                },
                "dining": {
                    "enabled": False,
                    "override": {
                        "values": {"brightness": 40},
                        "ranges": {},
                        "expires": "2026-06-21T09:00:00+00:00",
                    },
                },
                "gone": {"enabled": False},
            },
        },
    }
    controller = await setup_hcl(hass, **NIGHT)
    assert controller.lights["light.kitchen"].floor == 5.0
    assert controller.lights["light.kitchen"].keeps == {"brightness"}
    assert state(hass, "switch.hcl_night_mode") == "on"
    assert state(hass, "switch.hcl_dining") == "off"
    assert hass.states.get("switch.hcl_dining").attributes["override"] is None
    assert state(hass, "sensor.hcl_kitchen_brightness") == "50.0"
    assert lights["hall"].calls[-1]["brightness"] == 128
    await advance(hass, freezer, 31 * 60)
    assert state(hass, "sensor.hcl_kitchen_brightness") != "50.0"


async def test_service_descriptions(hass: HomeAssistant, lights: Lights) -> None:
    """services.yaml and the translations describe exactly the registered services."""
    import json  # noqa: PLC0415
    from pathlib import Path  # noqa: PLC0415

    from homeassistant.util.yaml import load_yaml  # noqa: PLC0415

    await setup_hcl(hass)
    root = Path(__file__).parents[2] / "custom_components" / DOMAIN
    registered = set(hass.services.async_services_for_domain(DOMAIN))
    # Home Assistant loads all descriptions at once: a mistake in ours would
    # keep its whole user interface from starting
    _SERVICES_SCHEMA(load_yaml(root / "services.yaml"))
    described = load_yaml(root / "services.yaml")
    for language in ("en", "de"):
        text = (root / "translations" / f"{language}.json").read_text(encoding="utf-8")
        translated = json.loads(text)["services"]
        assert set(described) == set(translated) == registered
        for name, service in described.items():
            fields = set((service or {}).get("fields", {}))
            assert fields == set(translated[name].get("fields", {}))
