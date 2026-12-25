"""Sensors with each zone's current target values."""

from __future__ import annotations

from collections.abc import Callable
from functools import partial

from homeassistant.components.sensor import DOMAIN as SENSOR_DOMAIN
from homeassistant.components.sensor import SensorEntity
from homeassistant.const import PERCENTAGE, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .config import Zone
from .const import BRIGHTNESS, DOMAIN, KELVIN
from .controller import HclController
from .entity import HclEntity, async_sync_entities
from .runtime import HclConfigEntry

_KELVIN_UNIT = UnitOfTemperature.KELVIN
_ICONS = {BRIGHTNESS: "mdi:brightness-6", KELVIN: "mdi:thermometer"}
_NAMES = {BRIGHTNESS: "brightness", KELVIN: "color temperature"}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HclConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create a sensor per zone and channel."""
    controller = entry.runtime_data.controller

    def wanted() -> dict[str, Callable[[], HclEntity]]:
        return {
            f"{DOMAIN}_{name}_{channel}": partial(TargetSensor, controller, name, channel)
            for name, zone_state in controller.zones.items()
            for channel in _channels(zone_state.zone)
        }

    async_sync_entities(hass, entry, SENSOR_DOMAIN, async_add_entities, wanted)


def _channels(zone: Zone) -> list[str]:
    channels = set(zone.channels)
    if zone.night is not None:
        channels |= set(zone.night.values)
    return sorted(channels)


class TargetSensor(HclEntity, SensorEntity):
    """What a zone's lights should be like now."""

    def __init__(self, controller: HclController, zone_name: str, channel: str) -> None:
        """Create the sensor for ``channel`` of ``zone_name``."""
        super().__init__(controller, f"{DOMAIN}_{zone_name}_{channel}")
        self.entity_id = f"sensor.{DOMAIN}_{zone_name}_{channel}"
        self.zone_name = zone_name
        self.channel = channel
        self._attr_icon = _ICONS.get(channel, "mdi:tune-variant")
        if channel == BRIGHTNESS:
            self._attr_native_unit_of_measurement = PERCENTAGE
            self._attr_suggested_display_precision = 0
        elif channel == KELVIN:
            self._attr_native_unit_of_measurement = _KELVIN_UNIT
            self._attr_suggested_display_precision = 0
        else:
            self._attr_suggested_display_precision = 0

    @property
    def available(self) -> bool:
        """Whether the zone still exists."""
        return self.zone_name in self.controller.zones

    @property
    def name(self) -> str:
        """The zone's name and the channel."""
        label = _NAMES.get(self.channel, self.channel.replace("_", " "))
        return f"HCL {self.controller.zones[self.zone_name].zone.title} {label}"

    @property
    def native_value(self) -> float | None:
        """The current target value."""
        value = self.controller.target(self.zone_name).get(self.channel)
        return None if value is None else round(value, 1)
