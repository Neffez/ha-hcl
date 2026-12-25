"""Configuration schema and the zone model.

The configuration is a file HCL writes itself (see store.py): curves of points
from 0 to 100, and zones that say which curve each channel of their lights
follows and which range 0 to 100 stands for.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

import voluptuous as vol
from homeassistant.helpers import config_validation as cv

from .const import (
    BRIGHTNESS,
    CONF_BED,
    CONF_BRIGHTNESS,
    CONF_BRIGHTNESS_RANGE,
    CONF_CURVE,
    CONF_CURVES,
    CONF_ENTITIES,
    CONF_EXTRA,
    CONF_EXTRA_WHEN_OFF,
    CONF_GROUP,
    CONF_INTERPOLATION,
    CONF_KELVIN,
    CONF_KELVIN_RANGE,
    CONF_LIGHTS,
    CONF_NAME,
    CONF_NIGHT,
    CONF_OUTPUT,
    CONF_POINTS,
    CONF_PREWRITE,
    CONF_RANGE,
    CONF_RHYTHM,
    CONF_WAKE,
    CONF_ZONES,
    KELVIN,
    OUTPUT_BUFFER,
    OUTPUT_INTERCEPT,
    OUTPUTS,
    RESERVED_ZONE_NAMES,
)
from .curve import VALUE, Curve, CurveError, EventProvider, parse_clock, remap
from .sun import HouseClock

# Curves run from 0 to 100; a zone's range says what that means for its lights.
CURVE_RANGE = (0.0, 100.0)
DEFAULT_WAKE = "06:30"
DEFAULT_BED = "23:00"


def _range(low: float, high: float):
    def validate(value: Any) -> list[float]:
        limit = vol.All(vol.Coerce(float), vol.Range(low, high))
        pair = vol.Schema(vol.ExactSequence([limit, limit]))(value)
        if pair[0] > pair[1]:
            msg = f"range {value} must be [low, high]"
            raise vol.Invalid(msg)
        return list(pair)

    return validate


def _clock(value: Any) -> str:
    try:
        return parse_clock(value).strftime("%H:%M")
    except CurveError as err:
        raise vol.Invalid(str(err)) from err


# Changes a zone's curves: fixed values or other ranges, per channel.
ADJUSTMENT_FIELDS = {
    vol.Optional(CONF_BRIGHTNESS): vol.All(vol.Coerce(float), vol.Range(0, 100)),
    vol.Optional(CONF_KELVIN): vol.All(vol.Coerce(float), vol.Range(1000, 12000)),
    vol.Optional(CONF_BRIGHTNESS_RANGE): _range(0, 100),
    vol.Optional(CONF_KELVIN_RANGE): _range(1000, 12000),
    vol.Optional(CONF_EXTRA): {cv.slug: vol.Coerce(float)},
}

_NAME = vol.All(str, vol.Strip, vol.Length(min=1, max=60))

POINT_SCHEMA = vol.Schema(
    {
        vol.Required("at"): str,
        vol.Optional("earliest"): _clock,
        vol.Optional("latest"): _clock,
        vol.Required(VALUE): vol.All(vol.Coerce(float), vol.Range(*CURVE_RANGE)),
    }
)

CURVE_SCHEMA = vol.Schema(
    {
        vol.Optional(CONF_NAME): _NAME,
        vol.Optional(CONF_INTERPOLATION): vol.In(("smooth", "linear")),
        vol.Required(CONF_POINTS): vol.All([POINT_SCHEMA], vol.Length(min=1)),
    }
)


def _check_zone(zone: dict[str, Any]) -> dict[str, Any]:
    if CONF_PREWRITE in zone and zone.get(CONF_OUTPUT) != OUTPUT_BUFFER:
        msg = f"{CONF_PREWRITE} only applies to '{CONF_OUTPUT}: {OUTPUT_BUFFER}'"
        raise vol.Invalid(msg)
    if CONF_BRIGHTNESS not in zone and CONF_KELVIN not in zone:
        msg = f"a zone needs '{CONF_BRIGHTNESS}' or '{CONF_KELVIN}'"
        raise vol.Invalid(msg)
    return zone


ZONE_SCHEMA = vol.All(
    vol.Schema(
        {
            vol.Optional(CONF_NAME): _NAME,
            vol.Optional(CONF_GROUP): _NAME,
            vol.Required(CONF_LIGHTS): vol.All(
                cv.entity_ids, [cv.entity_domain("light")], vol.Length(min=1)
            ),
            vol.Optional(CONF_BRIGHTNESS): vol.Schema(
                {
                    vol.Required(CONF_CURVE): cv.slug,
                    vol.Optional(CONF_RANGE, default=[1, 100]): _range(0, 100),
                }
            ),
            vol.Optional(CONF_KELVIN): vol.Schema(
                {
                    vol.Required(CONF_CURVE): cv.slug,
                    vol.Required(CONF_RANGE): _range(1000, 12000),
                }
            ),
            vol.Optional(CONF_EXTRA): {
                cv.slug: vol.Schema(
                    {
                        vol.Required(CONF_CURVE): cv.slug,
                        vol.Optional(CONF_RANGE, default=[0, 100]): _range(-1e6, 1e6),
                        vol.Required(CONF_ENTITIES): vol.All(
                            cv.entity_ids,
                            [cv.entity_domain(("number", "input_number"))],
                            vol.Length(min=1),
                        ),
                    }
                )
            },
            vol.Optional(CONF_EXTRA_WHEN_OFF): cv.boolean,
            vol.Optional(CONF_OUTPUT): vol.In(OUTPUTS),
            vol.Optional(CONF_PREWRITE): vol.All(
                cv.ensure_list, [vol.In((BRIGHTNESS, KELVIN))], vol.Length(min=1)
            ),
            vol.Optional(CONF_NIGHT): vol.All(vol.Schema(ADJUSTMENT_FIELDS), vol.Length(min=1)),
        }
    ),
    _check_zone,
)

HCL_SCHEMA = vol.Schema(
    {
        vol.Optional(CONF_RHYTHM, default=dict): vol.Schema(
            {
                vol.Optional(CONF_WAKE, default=DEFAULT_WAKE): _clock,
                vol.Optional(CONF_BED, default=DEFAULT_BED): _clock,
            }
        ),
        vol.Optional(CONF_CURVES, default=dict): {cv.slug: CURVE_SCHEMA},
        vol.Optional(CONF_ZONES, default=dict): {cv.slug: ZONE_SCHEMA},
    }
)


@dataclass(frozen=True)
class Adjustment:
    """Fixed values or other ranges for some channels of a zone."""

    values: Mapping[str, float] = field(default_factory=dict)
    ranges: Mapping[str, tuple[float, float]] = field(default_factory=dict)

    @classmethod
    def from_config(cls, conf: Mapping[str, Any]) -> Adjustment:
        """Create from ADJUSTMENT_FIELDS data."""
        values = dict(conf.get(CONF_EXTRA, {}))
        ranges = {}
        for key, channel in ((CONF_BRIGHTNESS, BRIGHTNESS), (CONF_KELVIN, KELVIN)):
            if key in conf:
                values[channel] = float(conf[key])
        for key, channel in ((CONF_BRIGHTNESS_RANGE, BRIGHTNESS), (CONF_KELVIN_RANGE, KELVIN)):
            if key in conf:
                ranges[channel] = (float(conf[key][0]), float(conf[key][1]))
        return cls(values, ranges)

    def as_dict(self) -> dict[str, Any]:
        """Return a JSON-friendly form (for storage and attributes)."""
        return {
            "values": dict(self.values),
            "ranges": {channel: list(pair) for channel, pair in self.ranges.items()},
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Adjustment:
        """Inverse of ``as_dict``."""
        return cls(
            {channel: float(value) for channel, value in data.get("values", {}).items()},
            {channel: (float(p[0]), float(p[1])) for channel, p in data.get("ranges", {}).items()},
        )

    @property
    def channels(self) -> set[str]:
        """The channels this adjustment changes."""
        return set(self.values) | set(self.ranges)

    def then(self, other: Adjustment | None) -> Adjustment:
        """Apply ``other`` on top: each channel it changes is taken from it."""
        if other is None:
            return self
        changed = other.channels
        return Adjustment(
            {**{c: v for c, v in self.values.items() if c not in changed}, **other.values},
            {**{c: r for c, r in self.ranges.items() if c not in changed}, **other.ranges},
        )


@dataclass(frozen=True)
class Channel:
    """What one channel of a zone follows: a curve, and its range."""

    curve: Curve
    range: tuple[float, float]

    def value(self, when: dt.datetime, target_range: tuple[float, float] | None = None) -> float:
        """Return the value at ``when``, in this or another range."""
        return remap(self.curve.value(VALUE, when), CURVE_RANGE, target_range or self.range)


@dataclass
class Zone:
    """A group of lights that follow the same curves."""

    name: str
    lights: tuple[str, ...]
    channels: Mapping[str, Channel]
    title: str = ""
    extra: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    extra_when_off: bool = False
    output: str = OUTPUT_INTERCEPT
    # Channels written while the lights are off (output buffer only).
    prewrite: frozenset[str] = frozenset()
    night: Adjustment | None = None

    def target(self, when: dt.datetime, adjustment: Adjustment | None = None) -> dict[str, float]:
        """Return every channel's value at ``when``."""
        ranges = adjustment.ranges if adjustment is not None else {}
        values = {
            name: channel.value(when, ranges.get(name)) for name, channel in self.channels.items()
        }
        if adjustment is not None:
            values.update(adjustment.values)
        return values

    def check(self, adjustment: Adjustment) -> None:
        """Raise vol.Invalid if ``adjustment`` does not fit this zone."""
        for channel in adjustment.ranges:
            if channel not in self.channels:
                msg = f"zone {self.name} has no {channel} curve whose range could change"
                raise vol.Invalid(msg)
        for channel in adjustment.values:
            if channel not in (BRIGHTNESS, KELVIN) and channel not in self.extra:
                msg = f"zone {self.name} has no extra channel '{channel}'"
                raise vol.Invalid(msg)


def _claim(owner: dict[str, str], entities: list[str], where: str) -> None:
    """Every light and number belongs to one place only."""
    for entity in entities:
        if entity in owner:
            msg = f"{entity} is in {owner[entity]} and {where}"
            raise vol.Invalid(msg)
        owner[entity] = where


def _build_zone(name: str, raw: Mapping[str, Any], curves: Mapping[str, Curve]) -> Zone:
    wanted = {key: raw[key] for key in (CONF_BRIGHTNESS, CONF_KELVIN) if key in raw}
    extra = raw.get(CONF_EXTRA, {})
    if taken := wanted.keys() & extra.keys():
        msg = f"zone {name}: an extra channel cannot be called {', '.join(sorted(taken))}"
        raise vol.Invalid(msg)
    channels = {}
    for channel, conf in (wanted | extra).items():
        curve = curves.get(conf[CONF_CURVE])
        if curve is None:
            msg = f"zone {name}: unknown curve '{conf[CONF_CURVE]}'"
            raise vol.Invalid(msg)
        low, high = conf[CONF_RANGE]
        channels[channel] = Channel(curve, (low, high))
    output = raw.get(CONF_OUTPUT, OUTPUT_INTERCEPT)
    zone = Zone(
        name=name,
        title=raw.get(CONF_NAME) or name.replace("_", " ").title(),
        lights=tuple(raw[CONF_LIGHTS]),
        channels=channels,
        extra={channel: tuple(conf[CONF_ENTITIES]) for channel, conf in extra.items()},
        extra_when_off=raw.get(CONF_EXTRA_WHEN_OFF, False),
        output=output,
        prewrite=(
            frozenset(raw.get(CONF_PREWRITE, (BRIGHTNESS, KELVIN)))
            if output == OUTPUT_BUFFER
            else frozenset()
        ),
    )
    if CONF_NIGHT in raw:
        zone.night = Adjustment.from_config(raw[CONF_NIGHT])
        zone.check(zone.night)
    return zone


def build_zones(
    conf: Mapping[str, Any],
    sun: EventProvider,
    tz: dt.tzinfo,
    today: dt.date,
) -> dict[str, Zone]:
    """Turn the validated config into zones; raise vol.Invalid on errors."""
    rhythm = conf[CONF_RHYTHM]
    clock = HouseClock(sun, tz, parse_clock(rhythm[CONF_WAKE]), parse_clock(rhythm[CONF_BED]))
    curves: dict[str, Curve] = {}
    for name, raw in conf[CONF_CURVES].items():
        try:
            curve = Curve.parse(
                raw[CONF_POINTS],
                clock,
                tz,
                interpolation=raw.get(CONF_INTERPOLATION, "smooth"),
                name=raw.get(CONF_NAME, name),
            )
            curve.validate(today)
        except CurveError as err:
            raise vol.Invalid(f"curve {err}") from err
        curves[name] = curve

    zones: dict[str, Zone] = {}
    owner: dict[str, str] = {}
    for name, raw in conf[CONF_ZONES].items():
        if name in RESERVED_ZONE_NAMES:
            msg = f"'{name}' cannot be a zone name, HCL uses it itself"
            raise vol.Invalid(msg)
        _claim(owner, raw[CONF_LIGHTS], f"zone {name}")
        for channel, conf_extra in raw.get(CONF_EXTRA, {}).items():
            _claim(owner, conf_extra[CONF_ENTITIES], f"zone {name} {channel}")
        zones[name] = _build_zone(name, raw, curves)
    return zones
