"""The editor's curve model (frontend/model.js) must agree with curve.py."""

from __future__ import annotations

import datetime as dt
import json
import random
import shutil
import subprocess
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from custom_components.hcl.config import build_zones
from custom_components.hcl.store import check
from custom_components.hcl.sun import AstralSun

TZ = ZoneInfo("Europe/Berlin")
SUN = AstralSun(51.0, 10.0, TZ)
SCRIPT = Path(__file__).with_name("frontend_compare.mjs")
DAYS = [dt.date(2026, month, 21) for month in range(1, 13)]
HOURS = [quarter / 4 for quarter in range(96)]

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="needs Node.js")


def sun_table():
    first = dt.date(2026, 1, 1)
    table = {}
    for name in ("sunrise", "noon", "sunset"):
        whens = [SUN.event(name, first + dt.timedelta(days=d)).astimezone(TZ) for d in range(365)]
        table[name] = [w.hour + w.minute / 60 + w.second / 3600 for w in whens]
    return table


def random_curve(rng):
    """Points on every kind of anchor, far enough apart to be valid all year."""
    level = lambda: rng.randrange(0, 101)  # noqa: E731
    curve = {
        "points": [
            {"at": f"bed-{rng.randrange(1, 3)}:{rng.randrange(10, 60)}", "value": level()},
            {"at": f"wake+0:{rng.randrange(10, 60)}", "value": level()},
            {"at": f"noon+{rng.randrange(0, 2)}:30", "value": level()},
            {"at": f"0{rng.randrange(1, 5)}:15", "value": level()},
            {
                "at": f"sunset-0:{rng.randrange(10, 60)}",
                "earliest": f"15:{rng.randrange(10, 60)}",
                "latest": f"19:{rng.randrange(10, 60)}",
                "value": level(),
            },
        ]
    }
    if rng.random() < 0.3:
        curve["interpolation"] = "linear"
    rng.shuffle(curve["points"])
    return curve


def run(config):
    result = subprocess.run(
        ["node", str(SCRIPT)],
        input=json.dumps(
            {
                "sun": sun_table(),
                "latitude": 51.0,
                "config": config,
                "days": [day.isoformat() for day in DAYS],
                "hours": HOURS,
            }
        ),
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(result.stdout)


def test_same_values_as_python():
    rng = random.Random(1)
    config = check(
        {
            "rhythm": {"wake": "06:45", "bed": "00:15"},
            "curves": {f"c{i}": {"name": f"C {i}", **random_curve(rng)} for i in range(12)},
            "zones": {
                f"z{i}": {
                    "name": f"Z {i}",
                    "lights": [f"light.l{i}"],
                    "brightness": {"curve": f"c{i}", "range": [0, 100]},
                }
                for i in range(12)
            },
        }
    )
    zones = build_zones(config, SUN, TZ, dt.date(2026, 1, 1))
    answer = run(config)
    assert set(answer["conflicts"].values()) == {None}
    worst = 0.0
    for i in range(12):
        for day, values in zip(DAYS, answer["values"][f"c{i}"], strict=True):
            midnight = dt.datetime.combine(day, dt.time(), TZ)
            for hour, value in zip(HOURS, values, strict=True):
                target = zones[f"z{i}"].target(midnight + dt.timedelta(hours=hour))
                worst = max(worst, abs(target["brightness"] - value))
    assert worst < 0.1


def test_config_round_trip():
    """What the editor writes is what it read; fields it does not show survive."""
    config = check(
        {
            "curves": {
                "a": {
                    "name": "A",
                    "interpolation": "linear",
                    "points": [
                        {"at": "07:05", "value": 12.5},
                        {"at": "sunset-1:30", "earliest": "15:00", "latest": "00:10", "value": 3},
                        {"at": "noon", "value": 100},
                    ],
                }
            },
            "zones": {
                "z": {
                    "name": "Z",
                    "group": "Upstairs",
                    "lights": ["light.a", "light.b"],
                    "brightness": {"curve": "a", "range": [5, 60]},
                    "kelvin": {"curve": "a", "range": [2700, 4000]},
                    "extra": {"ratio": {"curve": "a", "entities": ["number.x"]}},
                    "extra_when_off": True,
                    "output": "buffer",
                    "prewrite": ["kelvin"],
                    "night": {"brightness": 3},
                }
            },
        }
    )
    assert check(run(config)["written"]) == config


def test_conflict_is_found():
    points = [
        {"at": "20:00", "value": 5},
        {"at": "sunset", "value": 80},
        {"at": "03:00", "value": 0},
    ]
    config = check({"curves": {"a": {"name": "A", "points": points}}})
    assert run(config)["conflicts"]["a"] is not None


def test_texts_are_complete():
    """Every language has the same texts, and all that the code asks for."""
    script = Path(__file__).with_name("frontend_strings.mjs")
    result = subprocess.run(["node", str(script)], capture_output=True, text=True, check=True)
    answer = json.loads(result.stdout)
    english, german = answer["languages"]["en"], answer["languages"]["de"]
    assert english == german
    known = {text.split()[0] for text in english}
    assert set(answer["used"]) <= known
