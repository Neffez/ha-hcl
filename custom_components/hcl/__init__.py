"""Human Centric Lighting: brightness and colour temperature along a daily curve."""

from __future__ import annotations

import logging

import voluptuous as vol
from homeassistant.const import EVENT_HOMEASSISTANT_STARTED, EVENT_HOMEASSISTANT_STOP, Platform
from homeassistant.core import CoreState, Event, HomeAssistant, callback
from homeassistant.helpers.discovery import async_load_platform
from homeassistant.helpers.typing import ConfigType
from homeassistant.util import dt as dt_util

from .config import CONFIG_SCHEMA, build_zones
from .const import DOMAIN
from .controller import HclController
from .intercept import TurnOnInterceptor
from .sun import AstralSun

_LOGGER = logging.getLogger(__name__)

__all__ = ["CONFIG_SCHEMA", "DOMAIN", "async_setup"]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Set up HCL from configuration.yaml."""
    if DOMAIN not in config:
        return True
    tz = dt_util.get_default_time_zone()
    sun = AstralSun(hass.config.latitude, hass.config.longitude, tz, hass.config.elevation or 0)
    try:
        zones = await hass.async_add_executor_job(
            build_zones, config[DOMAIN], sun, tz, dt_util.now().date()
        )
    except vol.Invalid as err:
        _LOGGER.error("Invalid HCL configuration: %s", err)
        return False

    controller = HclController(hass, zones)
    await controller.async_load()
    interceptor = TurnOnInterceptor(hass, controller)
    hass.data[DOMAIN] = controller
    for platform in (Platform.SWITCH, Platform.SENSOR):
        hass.async_create_task(async_load_platform(hass, platform, DOMAIN, {}, config))

    async def start(_event: Event | None = None) -> None:
        interceptor.install()
        await controller.async_start()

    @callback
    def stop(_event: Event) -> None:
        controller.async_stop()
        interceptor.remove()

    if hass.state is CoreState.running:
        await start()
    else:
        hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STARTED, start)
    hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, stop)
    return True
