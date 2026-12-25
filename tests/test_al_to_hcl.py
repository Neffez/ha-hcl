"""Tests for the Adaptive Lighting translator (brightness part, no AL source needed)."""

from __future__ import annotations

import datetime as dt
import sys
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import al_to_hcl

from custom_components.hcl.config import build_zones
from custom_components.hcl.curve import Curve
from custom_components.hcl.store import parse
from custom_components.hcl.sun import AstralSun

TZ = ZoneInfo("Europe/Berlin")
SUN = AstralSun(51.0, 10.0, TZ)
BASE = {
    "lights": ["light.a"],
    "min_brightness": 1,
    "max_brightness": 50,
    "sunrise_time": "07:30:00",
    "min_sunset_time": "17:30:00",
    "max_sunset_time": "21:30:00",
    "brightness_mode": "tanh",
}


def at(day, hour, minute=0):
    return dt.datetime.combine(day, dt.time(hour, minute), tzinfo=TZ)


def build(**overrides):
    entries = [{"name": "HCL Test", **BASE, **overrides}]
    (draft,) = al_to_hcl.translate(entries, SUN, TZ)
    curve = Curve.parse(draft.keyframes, SUN, TZ, interpolation=draft.interpolation)
    curve.validate(dt.date(2026, 1, 1))
    return draft, curve


def test_groups_zones_with_same_timing_and_remaps_ranges():
    entries = [
        {
            "name": "HCL Wohnzimmer",
            **BASE,
            "brightness_mode_time_dark": 3500,
            "brightness_mode_time_light": 10000,
        },
        {
            "name": "HCL Schlafzimmer",
            **BASE,
            "max_brightness": 90,
            "brightness_mode_time_dark": 3500,
            "brightness_mode_time_light": 10000,
        },
        {
            "name": "HCL Flur",
            **BASE,
            "brightness_mode_time_dark": 18000,
            "brightness_mode_time_light": 1,
        },
    ]
    drafts = al_to_hcl.translate(entries, SUN, TZ)
    assert [len(d.zones) for d in drafts] == [2, 1]
    assert drafts[0].zones[1].name == "schlafzimmer"
    assert drafts[0].zones[1].brightness == (1, 90)


def test_winter_evening_matches_al_shape():
    # Wohnzimmer: dark 3500 s -> about 1 % an hour after the (clamped) 17:30 sunset
    _, curve = build(brightness_mode_time_dark=3500, brightness_mode_time_light=10000)
    day = dt.date(2026, 12, 18)
    assert curve.value("brightness", at(day, 12)) == pytest.approx(50)
    assert curve.value("brightness", at(day, 19, 30)) == pytest.approx(1, abs=1)
    # AL (see the comparison report): 18 % at 17:00, 6 % at 18:00
    assert curve.value("brightness", at(day, 17)) == pytest.approx(18, abs=3)
    assert curve.value("brightness", at(day, 18)) == pytest.approx(6, abs=3)


def test_overlapping_summer_night_is_capped():
    draft, _ = build(brightness_mode_time_dark=18000, brightness_mode_time_light=1)
    assert any("summer nights" in note for note in draft.notes)
    assert "latest" in draft.keyframes[-1]


def test_overlapping_winter_day_is_held_back():
    draft, _ = build(brightness_mode_time_dark=3500, brightness_mode_time_light=18000)
    assert any("winter days" in note for note in draft.notes)


def test_held_back_ramp_keeps_its_middle():
    # kitchen: AL is halfway down 2:30 h after sunset, also when the end is cut off
    _, curve = build(brightness_mode_time_dark=18000, brightness_mode_time_light=1)
    summer, winter = dt.date(2026, 6, 21), dt.date(2026, 12, 18)
    assert curve.value("brightness", at(summer, 0)) == pytest.approx(25.5, abs=1)
    assert curve.value("brightness", at(winter, 20)) == pytest.approx(25.5, abs=1)


@pytest.mark.parametrize(("interpolation", "limit"), [("smooth", 0.08), ("linear", 0.13)])
def test_kelvin_fit_follows_parabola(monkeypatch, interpolation, limit):
    cfg = {**al_to_hcl.AL_DEFAULTS, **BASE}

    def sun_position(when):
        """AL's parabola between the fixed sunrise and the clamped sunset."""
        day = when.date()
        rise = at(day, 7, 30)
        sunset = SUN.event("sunset", day)
        sunset = min(max(sunset, at(day, 17, 30)), at(day, 21, 30))
        middle = rise + (sunset - rise) / 2
        return 1 - ((when - middle) / (middle - rise)) ** 2

    settings = SimpleNamespace(sun=SimpleNamespace(sun_position=sun_position))
    monkeypatch.setattr(al_to_hcl, "al_settings", lambda *_: settings)
    params, _ = al_to_hcl.fit_kelvin(cfg, None, None, SUN, TZ, interpolation=interpolation)
    keyframes = al_to_hcl.kelvin_keyframes(cfg, params, 0, 10000)
    curve = Curve.parse(keyframes, SUN, TZ, interpolation=interpolation)
    days = [dt.date(2026, month, 15) for month in range(1, 13)]
    worst = max(
        abs(curve.value("kelvin", t) / 10000 - max(sun_position(t), 0))
        for t in al_to_hcl.sample_times(days, TZ)
    )
    assert worst < limit


def test_linear_mode():
    draft, curve = build(
        brightness_mode="linear", brightness_mode_time_dark=18000, brightness_mode_time_light=1
    )
    assert draft.interpolation == "linear"
    day = dt.date(2026, 12, 18)
    # linear from 1 % at 02:30 to 50 % at 07:30
    assert curve.value("brightness", at(day, 5)) == pytest.approx(25.5, abs=0.5)


def test_config():
    entries = [
        {"name": "HCL Buero", **BASE, "lights": ["light.knx"], "intercept": False},
        {"name": "HCL Hue", **BASE, "lights": ["light.hue"], "max_brightness": 90},
    ]
    drafts = al_to_hcl.translate(entries, SUN, TZ)
    curves = {
        d.name: Curve.parse(d.keyframes, SUN, TZ, interpolation=d.interpolation) for d in drafts
    }
    config = parse(al_to_hcl.render_yaml(drafts, curves))
    zones = build_zones(config, SUN, TZ, dt.date(2026, 1, 1))
    # lights AL did not intercept have a buffering gateway
    assert zones["buero"].output == "buffer"
    assert zones["hue"].output == "intercept"
    # both follow the same curve, each in its own range
    noon, evening = at(dt.date(2026, 12, 18), 13), at(dt.date(2026, 12, 18), 17, 30)
    assert zones["buero"].target(noon) == {"brightness": pytest.approx(50)}
    assert zones["hue"].target(noon) == {"brightness": pytest.approx(90)}
    expected = curves["buero"].value("brightness", evening)
    assert zones["buero"].target(evening)["brightness"] == pytest.approx(expected, abs=0.1)
