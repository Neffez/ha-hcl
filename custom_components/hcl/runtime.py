"""Everything that belongs to the running integration."""

from __future__ import annotations

import datetime as dt
import logging
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util

from .config import Zone, build_zones
from .const import CONFIG_FILE
from .controller import HclController
from .curve import CurveError
from .intercept import TurnOnInterceptor
from .preview import Preview
from .store import ConfigFile, ConfigFileError, check
from .sun import AstralSun

_LOGGER = logging.getLogger(__name__)

type HclConfigEntry = ConfigEntry[HclRuntime]


class ConfigConflictError(HomeAssistantError):
    """The file changed since the editor read it."""


class HclRuntime:
    """The configuration file and what runs because of it."""

    def __init__(self, hass: HomeAssistant) -> None:
        """Create it; ``async_load`` reads the file."""
        self.hass = hass
        self.tz = dt_util.get_default_time_zone()
        self.sun = AstralSun(
            hass.config.latitude, hass.config.longitude, self.tz, hass.config.elevation or 0
        )
        self.file = ConfigFile(hass.config.path(CONFIG_FILE))
        self.config: dict[str, Any] = check({})
        self.revision = ""
        # Why the file could not be used; nothing is written while this is set.
        self.error: str | None = None
        self.controller = HclController(hass, {})
        self.interceptor = TurnOnInterceptor(hass, self.controller)
        self.preview = Preview(hass, self.controller)

    async def async_load(self) -> None:
        """Read the file and the saved switch states; a broken file means no zones."""
        try:
            config, revision, zones = await self._async_read()
        except ConfigFileError as err:
            self.error = str(err)
            _LOGGER.error("Cannot use %s: %s", self.file.path, err)
        else:
            self.config, self.revision = config, revision
            self.controller.set_zones(zones)
        await self.controller.async_load()

    async def async_start(self) -> None:
        """Begin controlling lights."""
        self.interceptor.install()
        await self.controller.async_start()

    async def async_stop(self) -> None:
        """Leave all lights alone from now on."""
        await self.preview.async_stop()
        self.controller.async_stop()
        self.interceptor.remove()

    async def async_reload(self) -> None:
        """Read the file again, for example after it was edited by hand."""
        try:
            config, revision, zones = await self._async_read()
        except ConfigFileError as err:
            # keep running with what we have, but do not overwrite the file
            self.error = str(err)
            raise HomeAssistantError(f"Cannot use {self.file.path}: {err}") from err
        self.error = None
        await self._async_apply(config, revision, zones)

    async def async_save(self, raw: Any, revision: str) -> None:
        """Check, write and apply a configuration from the editor."""
        if self.error is not None:
            raise ConfigConflictError(f"{self.file.path} has an error: {self.error}")
        config = check(raw)
        zones = await self.async_build(config)
        found = await self.hass.async_add_executor_job(self.file.revision)
        if revision != self.revision or found != self.revision:
            raise ConfigConflictError("The configuration was changed elsewhere in the meantime")
        new_revision = await self.hass.async_add_executor_job(self.file.save, config)
        await self._async_apply(config, new_revision, zones)

    async def async_build(self, config: dict[str, Any]) -> dict[str, Zone]:
        """Return the zones of a checked configuration or raise ConfigFileError."""
        try:
            return await self.hass.async_add_executor_job(
                build_zones, config, self.sun, self.tz, dt_util.now().date()
            )
        except vol.Invalid as err:
            raise ConfigFileError(str(err)) from err

    async def _async_read(self) -> tuple[dict[str, Any], str, dict[str, Zone]]:
        config, revision = await self.hass.async_add_executor_job(self.file.load)
        return config, revision, await self.async_build(config)

    async def _async_apply(
        self, config: dict[str, Any], revision: str, zones: dict[str, Zone]
    ) -> None:
        await self.preview.async_stop()
        self.config, self.revision = config, revision
        await self.controller.async_replace_zones(zones)

    def sun_table(self, year: int) -> dict[str, list[float | None]]:
        """Return sunrise, noon and sunset of every day in ``year`` in local hours.

        The editor draws curves with it, so it needs neither the location nor
        time zone rules. ``None``: the event does not happen that day.
        """
        first = dt.date(year, 1, 1)
        days = (dt.date(year + 1, 1, 1) - first).days
        table: dict[str, list[float | None]] = {"sunrise": [], "noon": [], "sunset": []}
        for name, hours in table.items():
            for shift in range(days):
                day = first + dt.timedelta(days=shift)
                try:
                    when = self.sun.event(name, day).astimezone(self.tz)  # type: ignore[arg-type]
                except CurveError:
                    hours.append(None)
                    continue
                late = 24 * (when.date() - day).days
                value = late + when.hour + when.minute / 60 + when.second / 3600
                hours.append(round(value, 4))
        return table
