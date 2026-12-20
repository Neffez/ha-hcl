"""Controller and interceptor against simulated KNX and Hue lights."""

from __future__ import annotations

import datetime as dt
from typing import Any

from homeassistant.core import HomeAssistant

from custom_components.hcl.controller import Mode

from .conftest import NOON, Lights, advance, setup_hcl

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


# --- output modes ---------------------------------------------------------------


async def test_without_buffer_nothing_is_written_while_off(
    hass: HomeAssistant, lights: Lights, freezer: Any
) -> None:
    """A KNX light is only written while off if its zone says output: buffer."""
    controller = await setup_hcl(hass, kitchen={"output": "intercept"})
    await advance(hass, freezer, 3600)
    assert lights["kitchen"].calls == []
    assert controller.lights["light.kitchen"].mode == Mode.OFF


async def test_prewrite_kelvin_only(hass: HomeAssistant, lights: Lights, freezer: Any) -> None:
    """A gateway that drops brightness while off gets only the colour temperature.

    The brightness is corrected right after the light is switched on.
    """
    controller = await setup_hcl(
        hass,
        stairs={
            "curve": "day",
            "lights": ["light.stairs"],
            "output": "buffer",
            "prewrite": "kelvin",
        },
    )
    stairs = lights["stairs"]
    assert stairs.calls == [{"color_temp_kelvin": 5000}]
    stairs.calls.clear()
    stairs.physical(on=True)  # wall switch: last brightness (50 %), new colour temperature
    await hass.async_block_till_done()
    assert hass.states.get("light.stairs").attributes["color_temp_kelvin"] == 5000
    assert stairs.calls == [FULL]
    await advance(hass, freezer, 10)
    assert controller.lights["light.stairs"].mode == Mode.ADAPTIVE


async def test_prewrite_needs_buffer(hass: HomeAssistant, lights: Lights) -> None:
    """prewrite without output: buffer is a config error."""
    from homeassistant.setup import async_setup_component  # noqa: PLC0415

    from .conftest import hcl_config  # noqa: PLC0415

    config = hcl_config(dining={"prewrite": ["kelvin"]})
    assert not await async_setup_component(hass, "hcl", config)


# --- review fixes -----------------------------------------------------------------


async def test_colour_set_on_adaptive_light_is_manual(
    hass: HomeAssistant, lights: Lights, freezer: Any
) -> None:
    """Setting a colour leaves the light alone instead of turning it white again."""
    controller = await setup_hcl(hass)
    await turn_on(hass, "light.lamp")
    await advance(hass, freezer, 10)
    await turn_on(hass, "light.lamp", hs_color=[0, 100])  # the light is on: passed through
    await advance(hass, freezer, 10)
    assert controller.lights["light.lamp"].mode == Mode.MANUAL
    lights["lamp"].calls.clear()
    await advance(hass, freezer, 3600)
    assert lights["lamp"].calls == []


async def test_restart_while_curve_moves(hass: HomeAssistant, lights: Lights, freezer: Any) -> None:
    """After a restart a light where the curve was 10 minutes ago still follows it."""
    lamp = lights["lamp"]
    freezer.move_to(NOON + dt.timedelta(hours=6))  # 18:00, falling 10 %/h
    # what the lamp got at 17:50 before Home Assistant went down (23.5 %, 3323 K)
    lamp.physical(on=True, brightness=60, color_temp_kelvin=3323)
    await hass.async_block_till_done()
    controller = await setup_hcl(hass)
    assert controller.lights["light.lamp"].mode == Mode.ADAPTIVE
    await advance(hass, freezer, 60)
    assert lamp.calls[-1]["brightness"] == 57  # 22.5 % at 18:01

    # a light dimmed far from the curve stays manual
    dining = lights["dining"]
    assert controller.lights["light.dining"].mode == Mode.OFF
    dining.physical(on=True)  # corrected to the curve right away
    await hass.async_block_till_done()
    await advance(hass, freezer, 10)
    dining.physical(brightness=255, color_temp_kelvin=6500)  # then the bridge drops out
    hass.states.async_set("light.dining", "unavailable")
    await hass.async_block_till_done()
    dining.async_write_ha_state()  # back, still at 100 %
    await hass.async_block_till_done()
    assert controller.lights["light.dining"].mode == Mode.MANUAL


async def test_failed_send_is_retried(hass: HomeAssistant, lights: Lights, freezer: Any) -> None:
    """A value that did not reach the light is sent again at the next update."""
    hall = lights["hall"]
    hall.fail = True
    controller = await setup_hcl(hass)
    assert hall.calls == []
    assert controller.lights["light.hall"].expected is None
    hall.fail = False
    await advance(hass, freezer, 60)
    assert hall.calls[-1]["brightness"] >= 254


async def test_failed_intercept_rolls_back(
    hass: HomeAssistant, lights: Lights, freezer: Any
) -> None:
    """A turn-on that failed does not count as the light having the values."""
    import pytest  # noqa: PLC0415
    from homeassistant.exceptions import HomeAssistantError  # noqa: PLC0415

    controller = await setup_hcl(hass)
    lights["lamp"].fail = True
    with pytest.raises(HomeAssistantError):
        await turn_on(hass, "light.lamp")
    tracker = controller.lights["light.lamp"]
    assert tracker.expected is None
    assert tracker.intercepted_until is None


async def test_extra_entities_with_other_limits(
    hass: HomeAssistant, lights: Lights, freezer: Any
) -> None:
    """Each extra entity is checked against what it got, after its own limits."""
    controller = await setup_hcl(
        hass, dining={"extra": {"ratio": ["input_number.ratio", "input_number.ratio_b"]}}
    )
    await turn_on(hass, "light.lamp")
    assert hass.states.get("input_number.ratio").state == "100.0"
    assert hass.states.get("input_number.ratio_b").state == "50.0"
    await advance(hass, freezer, 10)
    assert not controller.zones["dining"].extra_manual


async def test_extra_entity_in_two_zones(hass: HomeAssistant, lights: Lights) -> None:
    """An extra entity can belong to one zone only."""
    from homeassistant.setup import async_setup_component  # noqa: PLC0415

    from .conftest import hcl_config  # noqa: PLC0415

    config = hcl_config(
        second={
            "curve": "day",
            "lights": ["light.stairs"],
            "extra": {"ratio": "input_number.ratio"},
        }
    )
    assert not await async_setup_component(hass, "hcl", config)


async def test_reserved_zone_name(hass: HomeAssistant, lights: Lights) -> None:
    """A zone cannot be called night_mode."""
    from homeassistant.setup import async_setup_component  # noqa: PLC0415

    from .conftest import hcl_config  # noqa: PLC0415

    config = hcl_config(night_mode={"curve": "day", "lights": ["light.stairs"]})
    assert not await async_setup_component(hass, "hcl", config)
