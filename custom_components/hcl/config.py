"""Configuration schema and the zone model."""

from __future__ import annotations

import datetime as dt
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

import voluptuous as vol
from homeassistant.helpers import config_validation as cv

from .const import (
    BRIGHTNESS,
    CONF_BRIGHTNESS,
    CONF_BRIGHTNESS_RANGE,
    CONF_CURVE,
    CONF_CURVES,
    CONF_EXTRA,
    CONF_EXTRA_WHEN_OFF,
    CONF_INTERPOLATION,
    CONF_KELVIN,
    CONF_KELVIN_RANGE,
    CONF_KEYFRAMES,
    CONF_LIGHTS,
    CONF_NIGHT,
    CONF_OUTPUT,
    CONF_PREWRITE,
    CONF_ZONES,
    DOMAIN,
    KELVIN,
    OUTPUT_BUFFER,
    OUTPUT_INTERCEPT,
    OUTPUTS,
    RESERVED_ZONE_NAMES,
)
from .curve import Curve, CurveError, SunProvider, remap


def _range(low: float, high: float):
    def validate(value: Any) -> tuple[float, float]:
        pair = vol.Schema(
            vol.All(
                vol.ExactSequence(
                    [
                        vol.All(vol.Coerce(float), vol.Range(low, high)),
                        vol.All(vol.Coerce(float), vol.Range(low, high)),
                    ]
                )
            )
        )(value)
        if pair[0] > pair[1]:
            msg = f"range {value} must be [low, high]"
            raise vol.Invalid(msg)
        return (pair[0], pair[1])

    return validate


def _curve(value: Any) -> dict[str, Any]:
    """Accept a plain keyframe list or a mapping with keyframes."""
    if isinstance(value, list):
        value = {CONF_KEYFRAMES: value}
    return vol.Schema(
        {
            vol.Optional(CONF_INTERPOLATION, default="smooth"): vol.In(("smooth", "linear")),
            vol.Required(CONF_KEYFRAMES): vol.All(cv.ensure_list, [dict], vol.Length(min=1)),
        }
    )(value)


# Changes a zone's curve: fixed values or other ranges, per channel.
ADJUSTMENT_FIELDS = {
    vol.Optional(CONF_BRIGHTNESS): vol.All(vol.Coerce(float), vol.Range(0, 100)),
    vol.Optional(CONF_KELVIN): vol.All(vol.Coerce(float), vol.Range(1000, 12000)),
    vol.Optional(CONF_BRIGHTNESS_RANGE): _range(0, 100),
    vol.Optional(CONF_KELVIN_RANGE): _range(1000, 12000),
    vol.Optional(CONF_EXTRA): {cv.slug: vol.Coerce(float)},
}


def _prewrite_needs_buffer(zone: dict[str, Any]) -> dict[str, Any]:
    if CONF_PREWRITE in zone and zone[CONF_OUTPUT] != OUTPUT_BUFFER:
        msg = f"{CONF_PREWRITE} only applies to '{CONF_OUTPUT}: {OUTPUT_BUFFER}'"
        raise vol.Invalid(msg)
    return zone


ZONE_SCHEMA = vol.All(
    vol.Schema(
        {
            vol.Required(CONF_CURVE): cv.slug,
            vol.Required(CONF_LIGHTS): vol.All(cv.entity_ids, [cv.entity_domain("light")]),
            vol.Optional(CONF_BRIGHTNESS_RANGE): _range(0, 100),
            vol.Optional(CONF_KELVIN_RANGE): _range(1000, 12000),
            vol.Optional(CONF_EXTRA, default={}): {cv.slug: cv.entity_ids},
            vol.Optional(CONF_EXTRA_WHEN_OFF, default=False): cv.boolean,
            vol.Optional(CONF_OUTPUT, default=OUTPUT_INTERCEPT): vol.In(OUTPUTS),
            vol.Optional(CONF_PREWRITE): vol.All(
                cv.ensure_list, [vol.In((BRIGHTNESS, KELVIN))], vol.Length(min=1)
            ),
            vol.Optional(CONF_NIGHT): vol.All(vol.Schema(ADJUSTMENT_FIELDS), vol.Length(min=1)),
        }
    ),
    _prewrite_needs_buffer,
)

CONFIG_SCHEMA = vol.Schema(
    {
        DOMAIN: vol.Schema(
            {
                vol.Required(CONF_CURVES): {cv.slug: _curve},
                vol.Required(CONF_ZONES): {cv.slug: ZONE_SCHEMA},
            }
        )
    },
    extra=vol.ALLOW_EXTRA,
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


@dataclass
class Zone:
    """A group of lights that follow one curve."""

    name: str
    curve: Curve
    lights: tuple[str, ...]
    ranges: Mapping[str, tuple[float, float]] = field(default_factory=dict)
    extra: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    extra_when_off: bool = False
    output: str = OUTPUT_INTERCEPT
    # Channels written while the lights are off (output buffer only).
    prewrite: frozenset[str] = frozenset()
    night: Adjustment | None = None

    def target(self, when: dt.datetime, adjustment: Adjustment | None = None) -> dict[str, float]:
        """Return every channel's value at ``when``, remapped to this zone."""
        values = self.curve.evaluate(when)
        ranges = dict(self.ranges)
        if adjustment is not None:
            for channel in adjustment.values:
                ranges.pop(channel, None)
            ranges.update(adjustment.ranges)
        for channel, target_range in ranges.items():
            if channel in values:
                values[channel] = remap(
                    values[channel], self.curve.channel_range(channel), target_range
                )
        if adjustment is not None:
            values.update(adjustment.values)
        return values

    def check(self, adjustment: Adjustment) -> None:
        """Raise vol.Invalid if ``adjustment`` does not fit this zone."""
        for channel in adjustment.ranges:
            if channel not in self.curve.channels:
                msg = f"zone {self.name}: curve '{self.curve.name}' has no {channel} to remap"
                raise vol.Invalid(msg)
        for channel in adjustment.values:
            if channel not in (BRIGHTNESS, KELVIN) and channel not in self.extra:
                msg = f"zone {self.name} has no extra channel '{channel}'"
                raise vol.Invalid(msg)


def _check_extra(
    name: str,
    extra: Mapping[str, list[str]],
    curve: Curve,
    owner: dict[str, str],
) -> None:
    """Extra channels must be on the curve; each entity belongs to one channel."""
    for channel, entities in extra.items():
        if channel not in curve.channels:
            msg = f"zone {name}: curve '{curve.name}' has no channel '{channel}'"
            raise vol.Invalid(msg)
        for entity in entities:
            where = f"zone {name} {channel}"
            if entity in owner:
                msg = f"{entity} is in {owner[entity]} and {where}"
                raise vol.Invalid(msg)
            owner[entity] = where


def build_zones(
    conf: Mapping[str, Any],
    sun: SunProvider,
    tz: dt.tzinfo,
    today: dt.date,
) -> dict[str, Zone]:
    """Turn the validated config into zones; raise vol.Invalid on errors."""
    curves: dict[str, Curve] = {}
    for name, raw in conf[CONF_CURVES].items():
        try:
            curve = Curve.parse(
                raw[CONF_KEYFRAMES], sun, tz, interpolation=raw[CONF_INTERPOLATION], name=name
            )
            curve.validate(today)
        except CurveError as err:
            raise vol.Invalid(f"curve {err}") from err
        curves[name] = curve

    zones: dict[str, Zone] = {}
    owner: dict[str, str] = {}
    extra_owner: dict[str, str] = {}
    for name, raw in conf[CONF_ZONES].items():
        if name in RESERVED_ZONE_NAMES:
            msg = f"'{name}' cannot be a zone name, HCL uses it itself"
            raise vol.Invalid(msg)
        curve = curves.get(raw[CONF_CURVE])
        if curve is None:
            msg = f"zone {name}: unknown curve '{raw[CONF_CURVE]}'"
            raise vol.Invalid(msg)
        for light in raw[CONF_LIGHTS]:
            if light in owner:
                msg = f"{light} is in zone {owner[light]} and zone {name}"
                raise vol.Invalid(msg)
            owner[light] = name
        ranges = {}
        for key, channel in ((CONF_BRIGHTNESS_RANGE, BRIGHTNESS), (CONF_KELVIN_RANGE, KELVIN)):
            if key in raw:
                if channel not in curve.channels:
                    msg = f"zone {name}: {key} given, but curve '{curve.name}' has no {channel}"
                    raise vol.Invalid(msg)
                ranges[channel] = raw[key]
        _check_extra(name, raw[CONF_EXTRA], curve, extra_owner)
        zone = Zone(
            name=name,
            curve=curve,
            lights=tuple(raw[CONF_LIGHTS]),
            ranges=ranges,
            extra={ch: tuple(ids) for ch, ids in raw[CONF_EXTRA].items()},
            extra_when_off=raw[CONF_EXTRA_WHEN_OFF],
            output=raw[CONF_OUTPUT],
            prewrite=(
                frozenset(raw.get(CONF_PREWRITE, (BRIGHTNESS, KELVIN)))
                if raw[CONF_OUTPUT] == OUTPUT_BUFFER
                else frozenset()
            ),
        )
        if CONF_NIGHT in raw:
            zone.night = Adjustment.from_config(raw[CONF_NIGHT])
            zone.check(zone.night)
        zones[name] = zone
    return zones
