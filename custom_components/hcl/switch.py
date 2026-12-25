"""Zone switches (HCL on/off per zone) and the night mode switch.

The zone switches also carry the services ``hcl.set_override``,
``hcl.clear_override`` and ``hcl.reset_manual``.
"""

from __future__ import annotations

from collections.abc import Callable
from functools import partial
from typing import Any

import voluptuous as vol
from homeassistant.components.switch import DOMAIN as SWITCH_DOMAIN
from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import entity_platform
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .config import ADJUSTMENT_FIELDS, Adjustment
from .const import (
    CONF_DURATION,
    CONF_RESET_MANUAL,
    DOMAIN,
    SERVICE_CLEAR_OVERRIDE,
    SERVICE_RESET_MANUAL,
    SERVICE_SET_OVERRIDE,
)
from .controller import HclController, Mode
from .entity import HclEntity, async_sync_entities
from .runtime import HclConfigEntry

# Only zone switches support the services (the night switch does not).
ZONE_FEATURE = 1


ADJUSTMENT_KEYS = frozenset(str(key) for key in ADJUSTMENT_FIELDS)


def _not_empty(data: dict[str, Any]) -> dict[str, Any]:
    if not ADJUSTMENT_KEYS & data.keys():
        msg = "give at least one of " + ", ".join(sorted(ADJUSTMENT_KEYS))
        raise vol.Invalid(msg)
    return data


SET_OVERRIDE_SCHEMA = vol.All(
    cv.make_entity_service_schema(
        {
            **ADJUSTMENT_FIELDS,
            vol.Optional(CONF_DURATION): cv.positive_time_period,
            vol.Optional(CONF_RESET_MANUAL, default=False): cv.boolean,
        }
    ),
    _not_empty,
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HclConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create a switch per zone and the night mode switch."""
    controller = entry.runtime_data.controller

    def wanted() -> dict[str, Callable[[], HclEntity]]:
        switches: dict[str, Callable[[], HclEntity]] = {
            f"{DOMAIN}_{name}": partial(ZoneSwitch, controller, name) for name in controller.zones
        }
        switches[f"{DOMAIN}_night_mode"] = partial(NightSwitch, controller)
        return switches

    async_sync_entities(hass, entry, SWITCH_DOMAIN, async_add_entities, wanted)

    platform = entity_platform.async_get_current_platform()
    platform.async_register_entity_service(
        SERVICE_SET_OVERRIDE,
        SET_OVERRIDE_SCHEMA,
        "async_set_override",
        required_features=[ZONE_FEATURE],
    )
    platform.async_register_entity_service(
        SERVICE_CLEAR_OVERRIDE, None, "async_clear_override", required_features=[ZONE_FEATURE]
    )
    platform.async_register_entity_service(
        SERVICE_RESET_MANUAL, None, "async_reset_manual", required_features=[ZONE_FEATURE]
    )


class ZoneSwitch(HclEntity, SwitchEntity):
    """HCL on or off for one zone."""

    _attr_icon = "mdi:theme-light-dark"
    _attr_supported_features = ZONE_FEATURE

    def __init__(self, controller: HclController, zone_name: str) -> None:
        """Create the switch of ``zone_name``."""
        super().__init__(controller, f"{DOMAIN}_{zone_name}")
        self.entity_id = f"switch.{DOMAIN}_{zone_name}"
        self.zone_name = zone_name

    @property
    def available(self) -> bool:
        """Whether the zone still exists."""
        return self.zone_name in self.controller.zones

    @property
    def name(self) -> str:
        """The zone's name."""
        return f"HCL {self.controller.zones[self.zone_name].zone.title}"

    @property
    def is_on(self) -> bool:
        """Whether HCL controls the zone."""
        return self.controller.zones[self.zone_name].enabled

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Lights by mode, override and night mode."""
        zone_state = self.controller.zones[self.zone_name]
        modes = {
            tracker.entity_id: str(tracker.mode)
            for tracker in self.controller.lights.values()
            if tracker.zone.name == self.zone_name
        }
        attributes: dict[str, Any] = {
            "curves": {c: channel.curve.name for c, channel in zone_state.zone.channels.items()},
            "lights": modes,
            "manual": sorted(e for e, mode in modes.items() if mode == Mode.MANUAL),
            "extra_manual": zone_state.extra_manual,
            "night": self.controller.night_active(self.zone_name),
            "override": None,
        }
        if zone_state.override is not None:
            attributes["override"] = {
                **zone_state.override.as_dict(),
                "expires": zone_state.override_expires,
            }
        return attributes

    async def async_turn_on(self, **_kwargs: Any) -> None:
        """Let HCL control the zone."""
        await self.controller.async_set_enabled(self.zone_name, True)

    async def async_turn_off(self, **_kwargs: Any) -> None:
        """Leave the zone's lights alone."""
        await self.controller.async_set_enabled(self.zone_name, False)

    async def async_set_override(self, **data: Any) -> None:
        """Handle hcl.set_override."""
        adjustment = Adjustment.from_config(data)
        try:
            await self.controller.async_set_override(
                self.zone_name,
                adjustment,
                duration=data.get(CONF_DURATION),
                reset_manual=data[CONF_RESET_MANUAL],
            )
        except vol.Invalid as err:
            raise ServiceValidationError(str(err)) from err

    async def async_clear_override(self) -> None:
        """Handle hcl.clear_override."""
        await self.controller.async_clear_override(self.zone_name)

    async def async_reset_manual(self) -> None:
        """Handle hcl.reset_manual."""
        await self.controller.async_reset_manual(self.zone_name)


class NightSwitch(HclEntity, SwitchEntity):
    """Night mode for all zones that define ``night``."""

    _attr_icon = "mdi:weather-night"
    _attr_name = "HCL Night mode"

    def __init__(self, controller: HclController) -> None:
        """Create the switch."""
        super().__init__(controller, f"{DOMAIN}_night_mode")
        self.entity_id = f"switch.{DOMAIN}_night_mode"

    @property
    def is_on(self) -> bool:
        """Whether night mode is on."""
        return self.controller.night

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """The zones night mode changes."""
        return {"zones": sorted(n for n, zs in self.controller.zones.items() if zs.zone.night)}

    async def async_turn_on(self, **_kwargs: Any) -> None:
        """Switch night mode on."""
        await self.controller.async_set_night(True)

    async def async_turn_off(self, **_kwargs: Any) -> None:
        """Switch night mode off."""
        await self.controller.async_set_night(False)
