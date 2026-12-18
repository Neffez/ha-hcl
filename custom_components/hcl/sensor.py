"""Sensors with each zone's current target values."""

from __future__ import annotations

from homeassistant.components.sensor import SensorEntity
from homeassistant.const import PERCENTAGE, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.typing import ConfigType, DiscoveryInfoType

from .const import BRIGHTNESS, DOMAIN, KELVIN
from .controller import HclController
from .entity import HclEntity, title

_KELVIN_UNIT = UnitOfTemperature.KELVIN
_ICONS = {BRIGHTNESS: "mdi:brightness-6", KELVIN: "mdi:thermometer"}
_NAMES = {BRIGHTNESS: "brightness", KELVIN: "color temperature"}


async def async_setup_platform(
    hass: HomeAssistant,
    _config: ConfigType,
    async_add_entities: AddEntitiesCallback,
    discovery_info: DiscoveryInfoType | None = None,
) -> None:
    """Create a sensor per zone and channel."""
    if discovery_info is None:
        return
    controller: HclController = hass.data[DOMAIN]
    entities = []
    for name, zone_state in controller.zones.items():
        channels = set(zone_state.zone.curve.channels)
        channels &= {BRIGHTNESS, KELVIN} | set(zone_state.zone.extra)
        if zone_state.zone.night is not None:
            channels |= set(zone_state.zone.night.values) & {BRIGHTNESS, KELVIN}
        entities.extend(TargetSensor(controller, name, channel) for channel in sorted(channels))
    async_add_entities(entities)


class TargetSensor(HclEntity, SensorEntity):
    """What a zone's lights should be like now."""

    def __init__(self, controller: HclController, zone_name: str, channel: str) -> None:
        """Create the sensor for ``channel`` of ``zone_name``."""
        label = _NAMES.get(channel, channel.replace("_", " "))
        super().__init__(
            controller,
            f"{DOMAIN}_{zone_name}_{channel}",
            f"HCL {title(zone_name)} {label}",
        )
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
    def native_value(self) -> float | None:
        """The current target value."""
        value = self.controller.target(self.zone_name).get(self.channel)
        return None if value is None else round(value, 1)
