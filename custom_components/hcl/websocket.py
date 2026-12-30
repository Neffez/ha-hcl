"""WebSocket commands for the editor; administrators only."""

from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import config_validation as cv
from homeassistant.util import dt as dt_util

from .const import BRIGHTNESS, CONF_NAME, CONF_ZONES, DOMAIN, KELVIN
from .runtime import ConfigConflictError, HclRuntime
from .store import ConfigFileError, add, check, parse, render

ERR_INVALID = "invalid_config"
ERR_CONFLICT = "conflict"


@callback
def async_register(hass: HomeAssistant) -> None:
    """Register all commands."""
    for command in (ws_get, ws_save, ws_parse, ws_preview, ws_preview_stop):
        websocket_api.async_register_command(hass, command)


@callback
def _runtime(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> HclRuntime | None:
    entries = hass.config_entries.async_loaded_entries(DOMAIN)
    if not entries:
        connection.send_error(msg["id"], websocket_api.ERR_NOT_FOUND, "HCL is not set up")
        return None
    return entries[0].runtime_data


@websocket_api.websocket_command({vol.Required("type"): "hcl/config/get"})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_get(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Return the configuration and what the editor needs to draw it."""
    if (runtime := _runtime(hass, connection, msg)) is None:
        return
    now = dt_util.now()
    connection.send_result(
        msg["id"],
        {
            "config": runtime.current_config,
            "revision": runtime.revision,
            "error": runtime.error,
            "path": str(runtime.file.path),
            "latitude": hass.config.latitude,
            "today": now.date().isoformat(),
            "sun": await hass.async_add_executor_job(runtime.sun_table, now.year),
        },
    )


@websocket_api.websocket_command(
    {
        vol.Required("type"): "hcl/config/save",
        vol.Required("config"): dict,
        vol.Required("revision"): str,
        # the times to get up and go to bed were not edited
        vol.Optional("keep_rhythm", default=False): bool,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_save(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Write and apply a configuration."""
    if (runtime := _runtime(hass, connection, msg)) is None:
        return
    try:
        await runtime.async_save(msg["config"], msg["revision"], keep_rhythm=msg["keep_rhythm"])
    except ConfigFileError as err:
        connection.send_error(msg["id"], ERR_INVALID, str(err))
    except ConfigConflictError as err:
        connection.send_error(msg["id"], ERR_CONFLICT, str(err))
    else:
        connection.send_result(
            msg["id"], {"config": runtime.current_config, "revision": runtime.revision}
        )


@websocket_api.websocket_command(
    {
        vol.Required("type"): "hcl/config/parse",
        vol.Required("text"): str,
        # add the text's zones to this configuration instead of replacing it
        vol.Optional("add_to"): dict,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_parse(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Check pasted YAML and return it as a configuration; nothing is saved."""
    if (runtime := _runtime(hass, connection, msg)) is None:
        return
    try:
        config = await hass.async_add_executor_job(parse, msg["text"])
        added = [zone.get(CONF_NAME, key) for key, zone in config[CONF_ZONES].items()]
        skipped: list[str] = []
        if "add_to" in msg:
            config, added, skipped = add(check(msg["add_to"]), config)
        await runtime.async_build(config)
    except ConfigFileError as err:
        connection.send_error(msg["id"], ERR_INVALID, str(err))
        return
    connection.send_result(
        msg["id"],
        {"config": config, "text": render(config), "added": added, "skipped": skipped},
    )


@websocket_api.websocket_command(
    {
        vol.Required("type"): "hcl/preview",
        vol.Required("lights"): vol.All(
            cv.entity_ids, [cv.entity_domain("light")], vol.Length(min=1)
        ),
        vol.Required("values"): {
            vol.Optional(BRIGHTNESS): vol.All(vol.Coerce(float), vol.Range(0, 100)),
            vol.Optional(KELVIN): vol.All(vol.Coerce(float), vol.Range(1000, 12000)),
        },
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_preview(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Show values on real lights; repeat this to keep the preview alive."""
    if (runtime := _runtime(hass, connection, msg)) is None:
        return
    await runtime.preview.async_show(msg["lights"], msg["values"])
    connection.send_result(msg["id"])


@websocket_api.websocket_command({vol.Required("type"): "hcl/preview/stop"})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_preview_stop(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Put previewed lights back."""
    if (runtime := _runtime(hass, connection, msg)) is None:
        return
    await runtime.preview.async_stop()
    connection.send_result(msg["id"])
