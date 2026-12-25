"""Human Centric Lighting: brightness and colour temperature along a daily curve."""

from __future__ import annotations

from homeassistant.const import EVENT_HOMEASSISTANT_STOP, Platform
from homeassistant.core import Event, HomeAssistant, ServiceCall
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.service import async_register_admin_service
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.typing import ConfigType

from . import panel, websocket
from .const import DOMAIN, SERVICE_RELOAD
from .runtime import HclConfigEntry, HclRuntime

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)
PLATFORMS = (Platform.SENSOR, Platform.SWITCH, Platform.TIME)


async def async_setup(hass: HomeAssistant, _config: ConfigType) -> bool:
    """Register what does not depend on the config entry being loaded."""
    websocket.async_register(hass)

    async def reload(_call: ServiceCall) -> None:
        entries = hass.config_entries.async_loaded_entries(DOMAIN)
        if not entries:
            raise ServiceValidationError("HCL is not set up")
        await entries[0].runtime_data.async_reload()

    async_register_admin_service(hass, DOMAIN, SERVICE_RELOAD, reload)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: HclConfigEntry) -> bool:
    """Set up HCL."""
    runtime = HclRuntime(hass)
    await runtime.async_load()
    entry.runtime_data = runtime
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    await panel.async_register(hass)

    async def start(_hass: HomeAssistant) -> None:
        await runtime.async_start()

    async def stop(_event: Event) -> None:
        await runtime.async_stop()

    entry.async_on_unload(async_at_started(hass, start))
    entry.async_on_unload(hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, stop))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: HclConfigEntry) -> bool:
    """Stop HCL and remove its page."""
    if not await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        return False
    panel.async_unregister(hass)
    await entry.runtime_data.async_stop()
    await entry.runtime_data.controller.async_save_now()
    return True
