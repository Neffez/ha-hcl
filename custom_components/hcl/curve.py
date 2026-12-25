"""Day curves for human centric lighting.

A curve is a list of keyframes. Each keyframe pins one or more channels
(``kelvin``, ``brightness`` or any extra channel such as ``down_ratio``) to a
value at a point in time. Between keyframes the value follows a smooth curve
(monotone cubic: it eases in and out at turning points, never overshoots a
keyframe and does not pause at keyframes on a steady rise) or straight lines. The day wraps
around: the last keyframe of a day blends into the first one of the next day.

A keyframe's time is either a clock time (``"07:30"``) or an event (sunrise,
noon, sunset, or the house's ``wake`` and ``bed``) with an optional offset
(``"sunset+1:00"``), optionally limited by ``earliest`` and ``latest`` clock
times. ``frontend/model.js`` is the same model in JavaScript.

This module is pure Python and has no Home Assistant imports, so it can be
unit tested and used by tools outside Home Assistant.
"""

from __future__ import annotations

import bisect
import datetime as dt
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Literal, Protocol

UTC = dt.UTC

# Sun events, and the house's own: when people get up and go to bed.
EventName = Literal["sunrise", "sunset", "noon", "wake", "bed"]
SUN_EVENTS: tuple[EventName, ...] = ("sunrise", "sunset", "noon")

Interpolation = Literal["smooth", "linear"]

# The channel of a curve that has only one (see config.py).
VALUE = "value"

_DAY = 24 * 3600
# Two keyframes must stay at least this many seconds apart.
MIN_GAP = 60

KEYFRAME_TIME_KEYS = frozenset({"at", "earliest", "latest"})

_CLOCK_RE = re.compile(r"^(?P<h>\d{1,2}):(?P<m>\d{2})$")
_AT_RE = re.compile(
    r"^(?P<event>sunrise|sunset|noon|wake|bed)\s*"
    r"(?:(?P<sign>[+-])\s*(?P<h>\d{1,2}):(?P<m>\d{2}))?$"
)


class CurveError(ValueError):
    """Raised for an invalid curve definition."""


class EventProvider(Protocol):
    """Gives the time of an event on a local calendar day."""

    def event(self, name: EventName, day: dt.date) -> dt.datetime:
        """Return the aware datetime of ``name`` on local ``day``."""


def parse_clock(text: str) -> dt.time:
    """Parse ``"HH:MM"`` into a time."""
    match = _CLOCK_RE.match(str(text).strip())
    if not match:
        msg = f"invalid time {text!r}, expected HH:MM"
        raise CurveError(msg)
    hour, minute = int(match["h"]), int(match["m"])
    if hour > 23 or minute > 59:  # noqa: PLR2004
        msg = f"invalid time {text!r}"
        raise CurveError(msg)
    return dt.time(hour, minute)


def format_clock(value: dt.time) -> str:
    """Format a time as ``"HH:MM"``."""
    return f"{value.hour:02d}:{value.minute:02d}"


def format_offset(value: dt.timedelta) -> str:
    """Format an offset as ``"+H:MM"`` or ``"-H:MM"``."""
    minutes = round(value.total_seconds() / 60)
    sign = "-" if minutes < 0 else "+"
    minutes = abs(minutes)
    return f"{sign}{minutes // 60}:{minutes % 60:02d}"


def local_datetime(day: dt.date, clock: dt.time, tz: dt.tzinfo) -> dt.datetime:
    """Return ``clock`` on local ``day`` as an aware UTC datetime."""
    return dt.datetime.combine(day, clock, tzinfo=tz).astimezone(UTC)


def nearest_occurrence(
    clock: dt.time,
    around: dt.datetime,
    tz: dt.tzinfo,
) -> dt.datetime:
    """Return the occurrence of local ``clock`` closest to ``around``.

    ``latest: "01:00"`` on a keyframe that resolves to 23:30 thereby means
    01:00 of the following night, not 01:00 of the same calendar day.
    """
    local_day = around.astimezone(tz).date()
    candidates = (
        local_datetime(local_day + dt.timedelta(days=shift), clock, tz) for shift in (-1, 0, 1)
    )
    return min(candidates, key=lambda cand: abs(cand - around))


@dataclass(frozen=True)
class Anchor:
    """When a keyframe happens on a given day."""

    clock: dt.time | None = None
    event: EventName | None = None
    offset: dt.timedelta = dt.timedelta()
    earliest: dt.time | None = None
    latest: dt.time | None = None

    @classmethod
    def parse(
        cls,
        at: str,
        earliest: str | None = None,
        latest: str | None = None,
    ) -> Anchor:
        """Parse ``at`` (``"07:30"`` or ``"sunset-0:30"``) and the limits."""
        text = str(at).strip()
        lower = parse_clock(earliest) if earliest is not None else None
        upper = parse_clock(latest) if latest is not None else None
        if _CLOCK_RE.match(text):
            if lower is not None or upper is not None:
                msg = f"'earliest'/'latest' need an event such as sunset, not {text!r}"
                raise CurveError(msg)
            return cls(clock=parse_clock(text))
        match = _AT_RE.match(text)
        if not match:
            msg = (
                f"invalid time {text!r}, expected HH:MM or "
                "sunrise/sunset/noon/wake/bed with an optional offset like sunset+1:00"
            )
            raise CurveError(msg)
        offset = dt.timedelta()
        if match["sign"]:
            offset = dt.timedelta(hours=int(match["h"]), minutes=int(match["m"]))
            if match["sign"] == "-":
                offset = -offset
        return cls(event=match["event"], offset=offset, earliest=lower, latest=upper)  # type: ignore[arg-type]

    def describe(self) -> str:
        """Return the anchor in config syntax."""
        if self.clock is not None:
            return format_clock(self.clock)
        text = str(self.event)
        if self.offset:
            text += format_offset(self.offset)
        if self.earliest is not None:
            text += f" (earliest {format_clock(self.earliest)})"
        if self.latest is not None:
            text += f" (latest {format_clock(self.latest)})"
        return text

    def resolve(self, day: dt.date, sun: EventProvider, tz: dt.tzinfo) -> dt.datetime:
        """Return the aware UTC datetime of this anchor on local ``day``."""
        if self.clock is not None:
            return local_datetime(day, self.clock, tz)
        assert self.event is not None
        when = sun.event(self.event, day).astimezone(UTC) + self.offset
        if self.earliest is not None:
            when = max(when, nearest_occurrence(self.earliest, when, tz))
        if self.latest is not None:
            when = min(when, nearest_occurrence(self.latest, when, tz))
        return when


@dataclass(frozen=True)
class Keyframe:
    """Channel values at one anchor."""

    anchor: Anchor
    values: Mapping[str, float]

    @classmethod
    def parse(cls, raw: Mapping[str, object]) -> Keyframe:
        """Parse one keyframe from its config mapping."""
        if "at" not in raw:
            msg = f"keyframe {dict(raw)!r} has no 'at'"
            raise CurveError(msg)
        anchor = Anchor.parse(
            str(raw["at"]),
            earliest=_opt_str(raw.get("earliest")),
            latest=_opt_str(raw.get("latest")),
        )
        values: dict[str, float] = {}
        for key, value in raw.items():
            if key in KEYFRAME_TIME_KEYS:
                continue
            if isinstance(value, bool) or not isinstance(value, int | float):
                msg = f"keyframe at {raw['at']!r}: {key} must be a number, got {value!r}"
                raise CurveError(msg)
            values[str(key)] = float(value)
        if not values:
            msg = f"keyframe at {raw['at']!r} sets no value"
            raise CurveError(msg)
        return cls(anchor=anchor, values=values)


def _opt_str(value: object) -> str | None:
    return None if value is None else str(value)


def smoothstep(fraction: float) -> float:
    """S-shaped blend: flat at both ends, steepest in the middle."""
    return fraction * fraction * (3.0 - 2.0 * fraction)


def _slope(
    before: tuple[float, float],
    point: tuple[float, float],
    after: tuple[float, float],
) -> float:
    """Slope at ``point`` that keeps a cubic curve monotone (Fritsch-Butland).

    At a turning point (or next to a flat stretch) the slope is zero, so the
    curve eases in and out there; through a point on a steady rise or fall it
    keeps moving instead of pausing.
    """
    h0, h1 = point[0] - before[0], after[0] - point[0]
    s0, s1 = (point[1] - before[1]) / h0, (after[1] - point[1]) / h1
    if s0 * s1 <= 0:
        return 0.0
    w0, w1 = 2 * h1 + h0, h1 + 2 * h0
    return (w0 + w1) / (w0 / s0 + w1 / s1)


def remap(
    value: float,
    source: tuple[float, float],
    target: tuple[float, float],
) -> float:
    """Map ``value`` linearly from the ``source`` range onto ``target``."""
    low, high = source
    if high == low:
        return target[1]
    return target[0] + (value - low) * (target[1] - target[0]) / (high - low)


class Curve:
    """A day curve made of keyframes."""

    _CACHE_DAYS = 8

    def __init__(
        self,
        keyframes: Sequence[Keyframe],
        sun: EventProvider,
        tz: dt.tzinfo,
        *,
        interpolation: Interpolation = "smooth",
        name: str = "curve",
    ) -> None:
        """Create a curve; call ``validate`` before relying on it."""
        if not keyframes:
            msg = f"{name}: a curve needs at least one keyframe"
            raise CurveError(msg)
        if interpolation not in ("smooth", "linear"):
            msg = f"{name}: interpolation must be 'smooth' or 'linear'"
            raise CurveError(msg)
        self.name = name
        self.keyframes = tuple(keyframes)
        self.sun = sun
        self.tz = tz
        self.interpolation = interpolation
        channels: dict[str, None] = {}
        for keyframe in self.keyframes:
            channels.update(dict.fromkeys(keyframe.values))
        self.channels: tuple[str, ...] = tuple(channels)
        self._indices = {
            ch: tuple(i for i, kf in enumerate(self.keyframes) if ch in kf.values)
            for ch in self.channels
        }
        self._day_cache: dict[dt.date, tuple[dt.datetime, ...]] = {}

    @classmethod
    def parse(
        cls,
        raw: Iterable[Mapping[str, object]],
        sun: EventProvider,
        tz: dt.tzinfo,
        *,
        interpolation: Interpolation = "smooth",
        name: str = "curve",
    ) -> Curve:
        """Parse a curve from its list of keyframe mappings."""
        keyframes = []
        for raw_kf in raw:
            try:
                keyframes.append(Keyframe.parse(raw_kf))
            except CurveError as err:
                msg = f"{name}: {err}"
                raise CurveError(msg) from err
        return cls(keyframes, sun, tz, interpolation=interpolation, name=name)

    def channel_range(self, channel: str) -> tuple[float, float]:
        """Return the lowest and highest keyframe value of ``channel``."""
        values = [self.keyframes[i].values[channel] for i in self._indices[channel]]
        return min(values), max(values)

    def resolve_day(self, day: dt.date) -> tuple[dt.datetime, ...]:
        """Return the UTC time of every keyframe on local ``day``."""
        cached = self._day_cache.get(day)
        if cached is None:
            if len(self._day_cache) >= self._CACHE_DAYS:
                self._day_cache.clear()
            cached = tuple(kf.anchor.resolve(day, self.sun, self.tz) for kf in self.keyframes)
            self._day_cache[day] = cached
        return cached

    def validate(self, first_day: dt.date, days: int = 366) -> None:
        """Check that no two keyframes of a channel meet or swap places.

        Sun-anchored keyframes move over the year, so this is checked for each
        day from ``first_day`` on. The day is a circle (the last keyframe blends
        into the first one of the next day), so where the list starts does not
        matter, only that the order around the clock stays the same.
        """
        for channel, indices in self._indices.items():
            if len(indices) < 2:  # noqa: PLR2004
                continue
            wanted: list[int] | None = None
            for shift in range(days):
                day = first_day + dt.timedelta(days=shift)
                resolved = self.resolve_day(day)
                clock = {i: self._seconds_of_day(resolved[i]) for i in indices}
                order = sorted(indices, key=lambda i, clock=clock: clock[i])
                for pos, index in enumerate(order):
                    after = order[(pos + 1) % len(order)]
                    gap = clock[after] - clock[index] + (_DAY if pos + 1 == len(order) else 0)
                    if gap < MIN_GAP:
                        raise CurveError(self._too_close(channel, day, index, after))
                order = self._from_first(order)
                if wanted is None:
                    wanted = order
                elif order != wanted:
                    pairs = zip(order, [*order[1:], order[0]], strict=True)
                    swapped = next(
                        (a, b) for a, b in pairs if wanted[(wanted.index(a) + 1) % len(wanted)] != b
                    )
                    raise CurveError(self._too_close(channel, day, *swapped))

    def order(self, channel: str, day: dt.date) -> list[int]:
        """Return the channel's keyframes in their order around the clock."""
        resolved = self.resolve_day(day)
        return self._from_first(
            sorted(self._indices[channel], key=lambda i: self._seconds_of_day(resolved[i]))
        )

    @staticmethod
    def _from_first(order: list[int]) -> list[int]:
        start = order.index(min(order))
        return order[start:] + order[:start]

    def _seconds_of_day(self, when: dt.datetime) -> float:
        local = when.astimezone(self.tz)
        return local.hour * 3600 + local.minute * 60 + local.second + local.microsecond / 1e6

    def _too_close(self, channel: str, day: dt.date, first: int, second: int) -> str:
        def show(index: int) -> str:
            when = self.resolve_day(day)[index].astimezone(self.tz)
            return f"'{self.keyframes[index].anchor.describe()}' ({when:%H:%M})"

        what = "" if channel == VALUE else f"{channel} "
        return (
            f"{self.name}: {what}points {show(first)} and {show(second)} meet or swap places "
            f"on {day}. Keep sun-based points apart with 'earliest'/'latest'."
        )

    def _points(self, channel: str, day: dt.date) -> list[tuple[float, float]]:
        indices = self._indices[channel]
        points = []
        # Two days either side: a smooth curve needs two neighbours, and the
        # last keyframe of the day before can lie after midnight.
        for shift in (-2, -1, 0, 1, 2):
            times = self.resolve_day(day + dt.timedelta(days=shift))
            points.extend(
                (times[i].timestamp(), self.keyframes[i].values[channel]) for i in indices
            )
        return sorted(points)

    def value(self, channel: str, when: dt.datetime) -> float:
        """Return the value of ``channel`` at aware datetime ``when``."""
        indices = self._indices.get(channel)
        if indices is None:
            msg = f"{self.name} has no channel {channel!r}"
            raise KeyError(msg)
        if len(indices) == 1:
            return self.keyframes[indices[0]].values[channel]
        day = when.astimezone(self.tz).date()
        points = self._points(channel, day)
        stamps = [stamp for stamp, _ in points]
        now = when.timestamp()
        pos = bisect.bisect_right(stamps, now)
        (t0, v0), (t1, v1) = points[pos - 1], points[pos]
        span = t1 - t0
        fraction = (now - t0) / span
        if self.interpolation == "linear":
            return v0 + (v1 - v0) * fraction
        # Monotone cubic Hermite (Fritsch-Carlson). Neighbours always exist
        # because the points cover two days either side.
        d0 = _slope(points[pos - 2], points[pos - 1], points[pos])
        d1 = _slope(points[pos - 1], points[pos], points[pos + 1])
        u = fraction
        u2, u3 = u * u, u * u * u
        return (
            (2 * u3 - 3 * u2 + 1) * v0
            + (u3 - 2 * u2 + u) * span * d0
            + (-2 * u3 + 3 * u2) * v1
            + (u3 - u2) * span * d1
        )

    def evaluate(self, when: dt.datetime) -> dict[str, float]:
        """Return the value of every channel at aware datetime ``when``."""
        return {channel: self.value(channel, when) for channel in self.channels}
