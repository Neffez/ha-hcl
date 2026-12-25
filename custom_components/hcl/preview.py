"""Show values from the editor on real lights, and put everything back after.

While a light is previewed the controller ignores it. The preview ends when the
editor says so, or by itself when the editor stops asking for it (closed page,
lost connection).
"""

from __future__ import annotations

import asyncio
import datetime as dt
import logging
from dataclasses import dataclass
from typing import Any

from homeassistant.const import ATTR_ENTITY_ID, STATE_OFF, STATE_ON
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import async_call_later

from .const import PREVIEW_TIMEOUT
from .controller import HclController, light_payload

_LOGGER = logging.getLogger(__name__)

_COLOUR_KEYS = {"color_temp": "color_temp_kelvin"}


@dataclass
class _Before:
    on: bool
    data: dict[str, Any]


class Preview:
    """At most one preview runs at a time."""

    def __init__(self, hass: HomeAssistant, controller: HclController) -> None:
        """Create it, idle."""
        self.hass = hass
        self.controller = controller
        self._before: dict[str, _Before] = {}
        self._lock = asyncio.Lock()
        self._timeout_unsub: CALLBACK_TYPE | None = None

    async def async_show(self, lights: list[str], values: dict[str, float]) -> None:
        """Show ``values`` on ``lights``; other lights are put back."""
        async with self._lock:
            self._restart_timeout()
            await self._async_restore([light for light in self._before if light not in lights])
            await asyncio.gather(*(self._async_show_light(light, values) for light in lights))

    async def async_stop(self) -> None:
        """Put all previewed lights back."""
        async with self._lock:
            if self._timeout_unsub:
                self._timeout_unsub()
                self._timeout_unsub = None
            await self._async_restore(list(self._before))

    @callback
    def _restart_timeout(self) -> None:
        if self._timeout_unsub:
            self._timeout_unsub()

        async def expire(_now: dt.datetime) -> None:
            self._timeout_unsub = None
            _LOGGER.debug("Preview timed out")
            await self.async_stop()

        self._timeout_unsub = async_call_later(self.hass, PREVIEW_TIMEOUT, expire)

    async def _async_show_light(self, light: str, values: dict[str, float]) -> None:
        state = self.hass.states.get(light)
        if state is None or state.state not in (STATE_ON, STATE_OFF):
            return
        if light in self._before and light not in self.controller.previewing:
            return  # someone switched it off meanwhile: respect that
        if light not in self._before:
            attrs = state.attributes
            data: dict[str, Any] = {}
            if (brightness := attrs.get("brightness")) is not None:
                data["brightness"] = brightness
            mode = attrs.get("color_mode")
            key = _COLOUR_KEYS.get(str(mode), f"{mode}_color")
            if attrs.get(key) is not None:
                data[key] = attrs[key]
            self._before[light] = _Before(state.state == STATE_ON, data)
            self.controller.begin_preview(light)
            if state.state == STATE_OFF:
                # a buffering gateway does not switch on with values
                await self._async_call("turn_on", light, {})
        await self._async_call("turn_on", light, dict(light_payload(state, values)))

    async def _async_restore(self, lights: list[str]) -> None:
        async def restore(light: str) -> None:
            before = self._before.pop(light)
            if light not in self.controller.previewing:
                return
            if not before.on:
                self.controller.end_preview(light)
                await self._async_call("turn_off", light, {})
            elif not await self.controller.async_resume(light):
                await self._async_call("turn_on", light, before.data)
                self.controller.end_preview(light)

        await asyncio.gather(*(restore(light) for light in lights))

    async def _async_call(self, service: str, light: str, data: dict[str, Any]) -> None:
        try:
            await self.hass.services.async_call(
                "light",
                service,
                {ATTR_ENTITY_ID: light, **data},
                blocking=True,
                context=self.controller.new_context(),
            )
        except HomeAssistantError as err:
            _LOGGER.warning("Preview: %s failed: %s", light, err)
