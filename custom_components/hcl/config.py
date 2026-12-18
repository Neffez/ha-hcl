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
    CONF_BRIGHTNESS_RANGE,
    CONF_CURVE,
    CONF_CURVES,
    CONF_EXTRA,
    CONF_EXTRA_WHEN_OFF,
    CONF_INTERPOLATION,
    CONF_KELVIN_RANGE,
    CONF_KEYFRAMES,
    CONF_LIGHTS,
    CONF_OUTPUT,
    CONF_ZONES,
    DOMAIN,
    KELVIN,
    OUTPUT_AUTO,
    OUTPUTS,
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


ZONE_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_CURVE): cv.slug,
        vol.Required(CONF_LIGHTS): vol.All(cv.entity_ids, [cv.entity_domain("light")]),
        vol.Optional(CONF_BRIGHTNESS_RANGE): _range(0, 100),
        vol.Optional(CONF_KELVIN_RANGE): _range(1000, 12000),
        vol.Optional(CONF_EXTRA, default={}): {cv.slug: cv.entity_ids},
        vol.Optional(CONF_EXTRA_WHEN_OFF, default=False): cv.boolean,
        vol.Optional(CONF_OUTPUT, default=OUTPUT_AUTO): vol.In(OUTPUTS),
    }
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


@dataclass
class Zone:
    """A group of lights that follow one curve."""

    name: str
    curve: Curve
    lights: tuple[str, ...]
    ranges: Mapping[str, tuple[float, float]] = field(default_factory=dict)
    extra: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    extra_when_off: bool = False
    output: str = OUTPUT_AUTO

    def target(self, when: dt.datetime) -> dict[str, float]:
        """Return every channel's value at ``when``, remapped to this zone."""
        values = self.curve.evaluate(when)
        for channel, target_range in self.ranges.items():
            if channel in values:
                values[channel] = remap(
                    values[channel], self.curve.channel_range(channel), target_range
                )
        return values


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
    for name, raw in conf[CONF_ZONES].items():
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
        for channel in raw[CONF_EXTRA]:
            if channel not in curve.channels:
                msg = f"zone {name}: curve '{curve.name}' has no channel '{channel}'"
                raise vol.Invalid(msg)
        zones[name] = Zone(
            name=name,
            curve=curve,
            lights=tuple(raw[CONF_LIGHTS]),
            ranges=ranges,
            extra={ch: tuple(ids) for ch, ids in raw[CONF_EXTRA].items()},
            extra_when_off=raw[CONF_EXTRA_WHEN_OFF],
            output=raw[CONF_OUTPUT],
        )
    return zones
