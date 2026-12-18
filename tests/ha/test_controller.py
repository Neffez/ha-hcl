"""Controller and interceptor against simulated KNX and Hue lights."""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant

from custom_components.hcl.controller import Mode

from .conftest import Lights, advance, setup_hcl

FULL = {"brightness": 255, "color_temp_kelvin": 5000}
DINING = {"brightness": 153, "color_temp_kelvin": 5000}  # 60 % (range 10-60)


def is_on(hass: HomeAssistant, entity_id: str) -> bool:
    """Whether a light reports on."""
    return hass.states.get(entity_id).state == "on"


async def turn_on(hass: HomeAssistant, entity_id: str | list[str], **data: Any) -> None:
    """Call light.turn_on as a user or automation would."""
    await hass.services.async_call(
        "light", "turn_on", {"entity_id": entity_id, **data}, blocking=True
    )
    await hass.async_block_till_done()


# --- KNX: values are written while the light is off -------------------------


async def test_knx_light_gets_values_while_off(hass: HomeAssistant, lights: Lights) -> None:
    """At start-up the off KNX lights get the curve values and stay off."""
    controller = await setup_hcl(hass)
    kitchen = lights["kitchen"]
    assert kitchen.calls == [FULL]
    assert not is_on(hass, "light.kitchen")
    assert controller.lights["light.kitchen"].mode == Mode.OFF


async def test_knx_switch_on_is_not_touched(
    hass: HomeAssistant, lights: Lights, freezer: Any
) -> None:
    """Switching on at the wall uses the stored values; HCL sends nothing."""
    controller = await setup_hcl(hass)
    kitchen = lights["kitchen"]
    kitchen.calls.clear()
    kitchen.physical(on=True)
    await hass.async_block_till_done()
    await advance(hass, freezer, 10)
    assert kitchen.calls == []
    assert hass.states.get("light.kitchen").attributes["brightness"] == 255
    assert controller.lights["light.kitchen"].mode == Mode.ADAPTIVE


async def test_knx_dim_up_after_switch_on_is_kept(
    hass: HomeAssistant, lights: Lights, freezer: Any
) -> None:
    """The Adaptive Lighting race: switch on, dim, and HCL must not dim back."""
    controller = await setup_hcl(hass)
    kitchen = lights["kitchen"]
    kitchen.physical(on=True)
    await hass.async_block_till_done()
    await advance(hass, freezer, 2)
    kitchen.physical(brightness=80)
    await hass.async_block_till_done()
    kitchen.calls.clear()

    await advance(hass, freezer, 10)
    assert controller.lights["light.kitchen"].mode == Mode.MANUAL
    for _ in range(30):  # an hour of updates
        await advance(hass, freezer, 120)
    assert kitchen.calls == []
    assert hass.states.get("light.kitchen").attributes["brightness"] == 80

    # off resets it, and the next values are written after a moment
    kitchen.physical(on=False)
    await hass.async_block_till_done()
    assert controller.lights["light.kitchen"].mode == Mode.OFF
    await advance(hass, freezer, 3)
    assert len(kitchen.calls) == 1
    assert kitchen.calls[0]["brightness"] < 255  # 13:00 is past the peak
    assert not is_on(hass, "light.kitchen")


async def test_knx_follows_curve_while_on(
    hass: HomeAssistant, lights: Lights, freezer: Any
) -> None:
    """An adaptive light is moved along the curve."""
    controller = await setup_hcl(hass)
    kitchen = lights["kitchen"]
    kitchen.physical(on=True)
    await hass.async_block_till_done()
    await advance(hass, freezer, 10)
    kitchen.calls.clear()

    await advance(hass, freezer, 4 * 3600)  # 16:00: halfway down
    assert kitchen.calls[-1]["brightness"] == 153
    assert abs(kitchen.calls[-1]["color_temp_kelvin"] - 3850) <= 2
    assert "transition" not in kitchen.calls[-1]  # KNX has no transition
    await advance(hass, freezer, 10)
    assert controller.lights["light.kitchen"].mode == Mode.ADAPTIVE


async def test_turn_on_from_home_assistant_uses_values(
    hass: HomeAssistant, lights: Lights, freezer: Any
) -> None:
    """A bare light.turn_on of a KNX light is passed on unchanged."""
    controller = await setup_hcl(hass)
    kitchen = lights["kitchen"]
    kitchen.calls.clear()
    await turn_on(hass, "light.kitchen")
    assert kitchen.calls == [{}]
    assert hass.states.get("light.kitchen").attributes["brightness"] == 255
    await advance(hass, freezer, 10)
    assert controller.lights["light.kitchen"].mode == Mode.ADAPTIVE


async def test_knx_changed_from_home_assistant_is_manual(
    hass: HomeAssistant, lights: Lights, freezer: Any
) -> None:
    """A light dimmed by an automation is respected until off."""
    controller = await setup_hcl(hass)
    await turn_on(hass, "light.kitchen")
    await advance(hass, freezer, 10)
    await turn_on(hass, "light.kitchen", brightness_pct=30)
    await advance(hass, freezer, 10)
    assert controller.lights["light.kitchen"].mode == Mode.MANUAL
    lights["kitchen"].calls.clear()
    await advance(hass, freezer, 3600)
    assert lights["kitchen"].calls == []


# --- Hue: values are added to the call that switches the light on -----------


async def test_hue_turn_on_gets_values(hass: HomeAssistant, lights: Lights, freezer: Any) -> None:
    """A bare turn_on of a Hue light carries the zone's values."""
    controller = await setup_hcl(hass)
    assert lights["lamp"].calls == []  # nothing while off
    await turn_on(hass, ["light.lamp", "light.kitchen"], transition=2)
    assert lights["lamp"].calls == [{**DINING, "transition": 2}]
    assert lights["kitchen"].calls[-1] == {}  # no transition support: dropped by HA
    await advance(hass, freezer, 10)
    assert controller.lights["light.lamp"].mode == Mode.ADAPTIVE
    assert len(lights["lamp"].calls) == 1


async def test_hue_switched_on_outside_is_corrected(
    hass: HomeAssistant, lights: Lights, freezer: Any
) -> None:
    """A Hue light switched on by its own app or dimmer is corrected quickly."""
    controller = await setup_hcl(hass)
    lamp = lights["lamp"]
    lamp.physical(on=True)
    await hass.async_block_till_done()
    assert lamp.calls == [{**DINING, "transition": 1}]
    await advance(hass, freezer, 10)
    assert controller.lights["light.lamp"].mode == Mode.ADAPTIVE


async def test_hue_turn_on_with_values_is_manual(
    hass: HomeAssistant, lights: Lights, freezer: Any
) -> None:
    """A turn_on that chooses its own values is passed on and respected."""
    controller = await setup_hcl(hass)
    await turn_on(hass, "light.lamp", brightness_pct=30)
    assert lights["lamp"].calls == [{"brightness": 76}]
    assert controller.lights["light.lamp"].mode == Mode.MANUAL
    await advance(hass, freezer, 3600)
    assert len(lights["lamp"].calls) == 1


async def test_hue_dimmed_is_manual(hass: HomeAssistant, lights: Lights, freezer: Any) -> None:
    """Dimming a Hue light by hand stops adaptation until it is off."""
    controller = await setup_hcl(hass)
    await turn_on(hass, "light.lamp")
    await advance(hass, freezer, 10)
    lights["lamp"].physical(brightness=20)
    await hass.async_block_till_done()
    await advance(hass, freezer, 10)
    assert controller.lights["light.lamp"].mode == Mode.MANUAL


async def test_toggle(hass: HomeAssistant, lights: Lights) -> None:
    """Toggle switches off what is on and fills in what it switches on."""
    await setup_hcl(hass)
    lights["kitchen"].physical(on=True)
    await hass.async_block_till_done()
    await hass.services.async_call(
        "light", "toggle", {"entity_id": ["light.kitchen", "light.dining"]}, blocking=True
    )
    await hass.async_block_till_done()
    assert not is_on(hass, "light.kitchen")
    assert is_on(hass, "light.dining")
    assert lights["dining"].calls == [DINING]


async def test_disabled_zone_is_left_alone(
    hass: HomeAssistant, lights: Lights, freezer: Any
) -> None:
    """A disabled zone gets no values, neither written nor injected."""
    controller = await setup_hcl(hass)
    await controller.async_set_enabled("dining", False)
    await turn_on(hass, "light.lamp")
    assert lights["lamp"].calls == [{}]
    await controller.async_set_enabled("dining", True)
    await hass.async_block_till_done()
    assert lights["lamp"].calls[-1] == {**DINING, "transition": 5}
    assert controller.lights["light.lamp"].mode == Mode.ADAPTIVE


async def test_reset_manual(hass: HomeAssistant, lights: Lights, freezer: Any) -> None:
    """reset_manual brings a manual light back to the curve."""
    controller = await setup_hcl(hass)
    await turn_on(hass, "light.lamp", brightness=10)
    assert controller.lights["light.lamp"].mode == Mode.MANUAL
    await controller.async_reset_manual("dining")
    await hass.async_block_till_done()
    assert lights["lamp"].calls[-1]["brightness"] == DINING["brightness"]
    await advance(hass, freezer, 10)
    assert controller.lights["light.lamp"].mode == Mode.ADAPTIVE


async def test_unavailable_and_back(hass: HomeAssistant, lights: Lights, freezer: Any) -> None:
    """A light that comes back off gets its values again."""
    controller = await setup_hcl(hass)
    hass.states.async_set("light.hall", "unavailable")
    await hass.async_block_till_done()
    assert controller.lights["light.hall"].mode == Mode.UNAVAILABLE
    lights["hall"].calls.clear()
    lights["hall"].async_write_ha_state()
    await hass.async_block_till_done()
    assert controller.lights["light.hall"].mode == Mode.OFF
    assert lights["hall"].calls == [FULL]


# --- extra channels -----------------------------------------------------------


async def test_extra_channel_set_before_light(hass: HomeAssistant, lights: Lights) -> None:
    """The ratio is written when the zone's lights switch on, not while off."""
    await setup_hcl(hass)
    assert hass.states.get("input_number.ratio").state == "50.0"
    await turn_on(hass, "light.lamp")
    assert hass.states.get("input_number.ratio").state == "100.0"


async def test_extra_channel_when_off(hass: HomeAssistant, lights: Lights) -> None:
    """With extra_when_off the ratio follows the curve while all is off."""
    await setup_hcl(hass, dining={"extra_when_off": True})
    assert hass.states.get("input_number.ratio").state == "100.0"


async def test_extra_channel_manual(hass: HomeAssistant, lights: Lights, freezer: Any) -> None:
    """A ratio changed by hand is kept until the zone is off."""
    controller = await setup_hcl(hass)
    await turn_on(hass, "light.lamp")
    await hass.services.async_call(
        "input_number", "set_value", {"entity_id": "input_number.ratio", "value": 20}, blocking=True
    )
    await advance(hass, freezer, 10)
    assert controller.zones["dining"].extra_manual
    await advance(hass, freezer, 3 * 3600)
    assert hass.states.get("input_number.ratio").state == "20.0"
