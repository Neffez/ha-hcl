"""Sun events for curves, computed with astral (a Home Assistant dependency)."""

from __future__ import annotations

import datetime as dt

import astral
import astral.sun

from .curve import CurveError, SunEventName


class AstralSun:
    """Sunrise, sunset and solar noon for a fixed location."""

    def __init__(
        self,
        latitude: float,
        longitude: float,
        tz: dt.tzinfo,
        elevation: float = 0.0,
    ) -> None:
        """Create a provider for the given location and local time zone."""
        self.observer = astral.Observer(latitude, longitude, elevation)
        self.tz = tz
        self._cache: dict[tuple[str, dt.date], dt.datetime] = {}

    def event(self, name: SunEventName, day: dt.date) -> dt.datetime:
        """Return the aware UTC datetime of ``name`` on local ``day``."""
        key = (name, day)
        cached = self._cache.get(key)
        if cached is not None:
            return cached
        if len(self._cache) > 2048:  # noqa: PLR2004  # a year of all events
            self._cache.clear()
        func = {
            "sunrise": astral.sun.sunrise,
            "sunset": astral.sun.sunset,
            "noon": astral.sun.noon,
        }[name]
        try:
            when = func(self.observer, date=day, tzinfo=self.tz)
        except ValueError as err:  # polar day or night
            msg = f"no {name} on {day} at this location"
            raise CurveError(msg) from err
        when = when.astimezone(dt.UTC)
        self._cache[key] = when
        return when
