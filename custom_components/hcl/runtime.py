"""Everything that belongs to the running integration."""

from __future__ import annotations

import asyncio
import datetime as dt
import logging
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .config import Zone, build_zones
from .const import CONF_RHYTHM, CONFIG_FILE, RHYTHM_STORAGE_KEY, STORAGE_VERSION
from .controller import HclController
from .curve import VALUE, CurveError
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
        # When people get up and go to bed now: the file's times, until a time
        # entity changes them. They are kept apart from the file, so a weekend
        # neither changes the file nor gets in the editor's way.
        self.rhythm: dict[str, str] = self.config[CONF_RHYTHM]
        self._rhythm_store: Store[dict[str, dict[str, str]]] = Store(
            hass, STORAGE_VERSION, RHYTHM_STORAGE_KEY
        )
        self._lock = asyncio.Lock()
        self.controller = HclController(hass, {})
        self.interceptor = TurnOnInterceptor(hass, self.controller)
        self.preview = Preview(hass, self.controller)

    async def async_load(self) -> None:
        """Read the file and the saved switch states; a broken file means no zones."""
        saved = await self._rhythm_store.async_load() or {}
        try:
            config, revision, zones = await self._async_read()
        except ConfigFileError as err:
            self.error = str(err)
            _LOGGER.error("Cannot use %s: %s", self.file.path, err)
        else:
            self.config, self.revision = config, revision
            self.rhythm = config[CONF_RHYTHM]
            if saved.get("file") == self.rhythm and saved["now"] != self.rhythm:
                try:
                    zones = await self.async_build(config, saved["now"])
                    self.rhythm = saved["now"]
                except ConfigFileError as err:
                    _LOGGER.warning("Using the times of %s again: %s", self.file.path, err)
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
        await self._async_apply(config, revision, zones, config[CONF_RHYTHM])

    @property
    def current_config(self) -> dict[str, Any]:
        """The configuration with the times that apply now."""
        return {**self.config, CONF_RHYTHM: self.rhythm}

    async def async_set_time(self, name: str, value: dt.time) -> None:
        """Change ``wake`` or ``bed`` (from a time entity)."""
        async with self._lock:
            rhythm = {**self.rhythm, name: value.strftime("%H:%M")}
            try:
                zones = await self.async_build(self.config, rhythm)
                self._check_order(zones)
            except ConfigFileError as err:
                raise ServiceValidationError(f"{value:%H:%M} does not work: {err}") from err
            self.rhythm = rhythm
            await self._async_save_rhythm()
            await self.controller.async_replace_zones(zones)

    def _check_order(self, zones: dict[str, Zone]) -> None:
        """Points in another order would be a different curve, not a shifted one."""
        today = dt_util.now().date()
        for name, zone in zones.items():
            for key, channel in self.controller.zones[name].zone.channels.items():
                changed = zone.channels[key].curve
                if changed.order(VALUE, today) != channel.curve.order(VALUE, today):
                    raise ConfigFileError(f"curve {changed.name}: points would swap places")

    async def _async_save_rhythm(self) -> None:
        await self._rhythm_store.async_save({"file": self.config[CONF_RHYTHM], "now": self.rhythm})

    async def async_save(self, raw: Any, revision: str, *, keep_rhythm: bool = False) -> None:
        """Check, write and apply a configuration from the editor.

        With ``keep_rhythm`` the times were not edited: those that apply now
        stay, and so do the file's.
        """
        async with self._lock:
            await self._async_save(raw, revision, keep_rhythm=keep_rhythm)

    async def _async_save(self, raw: Any, revision: str, *, keep_rhythm: bool) -> None:
        if self.error is not None:
            raise ConfigConflictError(f"{self.file.path} has an error: {self.error}")
        config = check(raw)
        rhythm = config[CONF_RHYTHM]
        if keep_rhythm:
            config[CONF_RHYTHM] = self.config[CONF_RHYTHM]
            rhythm = self.rhythm
            await self.async_build(config)  # the file must work by itself
        zones = await self.async_build(config, rhythm)
        found = await self.hass.async_add_executor_job(self.file.revision)
        if revision != self.revision or found != self.revision:
            raise ConfigConflictError("The configuration was changed elsewhere in the meantime")
        new_revision = await self.hass.async_add_executor_job(self.file.save, config)
        await self._async_apply(config, new_revision, zones, rhythm)

    async def async_build(
        self, config: dict[str, Any], rhythm: dict[str, str] | None = None
    ) -> dict[str, Zone]:
        """Return the zones of a checked configuration or raise ConfigFileError."""
        if rhythm is not None:
            config = {**config, CONF_RHYTHM: rhythm}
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
        self,
        config: dict[str, Any],
        revision: str,
        zones: dict[str, Zone],
        rhythm: dict[str, str],
    ) -> None:
        await self.preview.async_stop()
        self.config, self.revision, self.rhythm = config, revision, rhythm
        await self._async_save_rhythm()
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
