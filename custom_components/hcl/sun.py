"""Sun events for curves, computed with astral (a Home Assistant dependency)."""

from __future__ import annotations

import datetime as dt

import astral
import astral.sun

from .curve import CurveError, EventName, EventProvider, local_datetime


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

    def event(self, name: EventName, day: dt.date) -> dt.datetime:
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


class HouseClock:
    """Sun events plus the house's own: ``wake`` and ``bed``."""

    # A bedtime before this hour is after midnight.
    _BED_NEXT_DAY = 12

    def __init__(self, sun: EventProvider, tz: dt.tzinfo, wake: dt.time, bed: dt.time) -> None:
        """Wrap ``sun``; ``wake`` and ``bed`` are local clock times."""
        self.sun = sun
        self.tz = tz
        self.wake = wake
        self.bed = bed

    def event(self, name: EventName, day: dt.date) -> dt.datetime:
        """Return the aware UTC datetime of ``name`` on local ``day``."""
        if name == "wake":
            return local_datetime(day, self.wake, self.tz)
        if name == "bed":
            late = dt.timedelta(days=1 if self.bed.hour < self._BED_NEXT_DAY else 0)
            return local_datetime(day + late, self.bed, self.tz)
        return self.sun.event(name, day)
