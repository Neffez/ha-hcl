"""Time entities: when people get up and go to bed."""

from __future__ import annotations

import datetime as dt

from homeassistant.components.time import TimeEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import CONF_BED, CONF_WAKE, DOMAIN
from .curve import parse_clock
from .entity import HclEntity
from .runtime import HclConfigEntry, HclRuntime

_NAMES = {CONF_WAKE: "Wake time", CONF_BED: "Bed time"}
_ICONS = {CONF_WAKE: "mdi:weather-sunset-up", CONF_BED: "mdi:bed-clock"}


async def async_setup_entry(
    _hass: HomeAssistant,
    entry: HclConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create both entities."""
    async_add_entities(RhythmTime(entry.runtime_data, key) for key in _NAMES)


class RhythmTime(HclEntity, TimeEntity):
    """A time that points of curves can depend on."""

    def __init__(self, runtime: HclRuntime, key: str) -> None:
        """Create the entity for ``wake`` or ``bed``."""
        super().__init__(runtime.controller, f"{DOMAIN}_{key}_time")
        self.entity_id = f"time.{DOMAIN}_{key}_time"
        self.runtime = runtime
        self.key = key
        self._attr_name = f"HCL {_NAMES[key]}"
        self._attr_icon = _ICONS[key]

    @property
    def native_value(self) -> dt.time:
        """The time that applies now."""
        return parse_clock(self.runtime.rhythm[self.key])

    async def async_set_value(self, value: dt.time) -> None:
        """Change the time; every curve follows."""
        await self.runtime.async_set_time(self.key, value)
        self.async_write_ha_state()
