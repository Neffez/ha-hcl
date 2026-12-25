"""Translate an Adaptive Lighting YAML config into HCL curves and zones.

Adaptive Lighting (AL) entries that share the same timing (sunrise, sunset
limits, brightness ramp) become one HCL curve; each AL entry becomes a zone
that uses the curve and, where its ranges differ, remaps brightness and
colour temperature onto its own range.

With ``--al-source`` pointing at AL's ``custom_components/adaptive_lighting``
folder the tool also compares AL and HCL over a year and writes a report.

Example::

    python tools/al_to_hcl.py adaptive_lighting.yaml --lat 51.0 --lon 10.0 \
        --tz Europe/Berlin --al-source ../adaptive-lighting/custom_components/adaptive_lighting \
        --out hcl.yaml --report report.md --json report.json
"""

from __future__ import annotations

import argparse
import datetime as dt
import importlib.util
import json
import math
import re
import sys
import types
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from zoneinfo import ZoneInfo

import astral
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def _namespace(name: str, path: Path) -> None:
    """Make a package importable without running its __init__ (which needs HA)."""
    if name not in sys.modules:
        module = types.ModuleType(name)
        module.__path__ = [str(path)]
        sys.modules[name] = module


_namespace("custom_components", ROOT / "custom_components")
_namespace("custom_components.hcl", ROOT / "custom_components" / "hcl")

from custom_components.hcl.curve import (  # noqa: E402
    Anchor,
    Curve,
    CurveError,
    format_clock,
    format_offset,
    parse_clock,
    remap,
)
from custom_components.hcl.sun import AstralSun  # noqa: E402

# Two smoothstep keyframes at center -/+ K * half_width follow AL's tanh ramp
# (5 % at x1, 95 % at x2) within 3 % of the range.
TANH_K = 1.23
STEP = dt.timedelta(minutes=15)

AL_DEFAULTS = {
    "min_brightness": 1,
    "max_brightness": 100,
    "min_color_temp": 2000,
    "max_color_temp": 5500,
    "sunrise_time": None,
    "min_sunset_time": None,
    "max_sunset_time": None,
    "sunset_time": None,
    "brightness_mode": "default",
    "brightness_mode_time_dark": 900,
    "brightness_mode_time_light": 3600,
}


def slug(text: str) -> str:
    text = re.sub(r"^HCL\s+", "", text.strip())
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")


def round_delta(delta: dt.timedelta) -> dt.timedelta:
    return STEP * round(delta / STEP)


def add_clock(clock: dt.time, delta: dt.timedelta) -> dt.time:
    base = dt.datetime.combine(dt.date(2000, 1, 2), clock) + delta
    return base.time()


@dataclass
class Zone:
    name: str
    al_name: str
    lights: list[str]
    brightness: tuple[float, float]
    kelvin: tuple[float, float] | None
    settings: dict


@dataclass
class CurveDraft:
    name: str
    interpolation: str
    keyframes: list[dict]
    zones: list[Zone] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def group_key(cfg: dict) -> tuple:
    return (
        cfg["sunrise_time"],
        cfg["min_sunset_time"],
        cfg["max_sunset_time"],
        cfg["sunset_time"],
        cfg["brightness_mode"],
        int(cfg["brightness_mode_time_dark"]),
        int(cfg["brightness_mode_time_light"]),
    )


# --- keyframe construction -----------------------------------------------------


def sunset_kf(offset: dt.timedelta, cfg: dict, **values) -> dict:
    kf: dict = {"at": "sunset" + (format_offset(offset) if offset else "")}
    if cfg["min_sunset_time"]:
        kf["earliest"] = format_clock(add_clock(parse_clock(cfg["min_sunset_time"][:5]), offset))
    if cfg["max_sunset_time"]:
        kf["latest"] = format_clock(add_clock(parse_clock(cfg["max_sunset_time"][:5]), offset))
    kf.update(values)
    return kf


def sunrise_kf(offset: dt.timedelta, cfg: dict, **values) -> dict:
    if not cfg["sunrise_time"]:
        msg = "only a fixed sunrise_time is supported"
        raise SystemExit(msg)
    kf: dict = {"at": format_clock(add_clock(parse_clock(cfg["sunrise_time"][:5]), offset))}
    kf.update(values)
    return kf


def brightness_keyframes(cfg: dict, low: float, high: float) -> list[dict]:
    """Brightness ramps around sunrise and sunset."""
    dark = dt.timedelta(seconds=int(cfg["brightness_mode_time_dark"]))
    light = dt.timedelta(seconds=int(cfg["brightness_mode_time_light"]))
    if cfg["brightness_mode"] == "linear":
        rise = (-dark, light)
        fall = (-light, dark)
    else:
        center = (light - dark) / 2
        half = (light + dark) / 2 * TANH_K
        rise = (center - half, center + half)
        fall = (-center - half, -center + half)
    rise = tuple(round_delta(x) for x in rise)
    fall = tuple(round_delta(x) for x in fall)
    return [
        sunrise_kf(rise[0], cfg, brightness=low),
        sunrise_kf(rise[1], cfg, brightness=high),
        sunset_kf(fall[0], cfg, brightness=high),
        sunset_kf(fall[1], cfg, brightness=low),
    ]


def kelvin_keyframes(cfg: dict, params: dict, low: float, high: float) -> list[dict]:
    """AL's default colour curve: a parabola from sunrise over noon to sunset."""

    def k(norm: float) -> int:
        return int(round((low + (high - low) * norm) / 50) * 50)

    return [
        sunrise_kf(dt.timedelta(), cfg, kelvin=k(0)),
        sunrise_kf(params["p1"], cfg, kelvin=k(params["v1"])),
        {"at": "noon" + format_offset(params["p2"]), "kelvin": k(params["v2"])},
        sunset_kf(-params["p3"], cfg, kelvin=k(params["v3"])),
        sunset_kf(dt.timedelta(), cfg, kelvin=k(0)),
    ]


def sort_keyframes(keyframes: list[dict], sun, tz) -> list[dict]:
    """Order keyframes as they happen on an equinox day (for readability)."""
    probe = dt.date(2026, 3, 20)

    def when(kf: dict) -> float:
        # the real timestamp, so "sunset+5:30" after midnight still sorts last
        return Curve.parse([kf], sun, tz).resolve_day(probe)[0].timestamp()

    return sorted(keyframes, key=when)


def halfway(first: dict, second: dict) -> dict:
    """Return the sunset keyframe in the middle of a ramp between two others."""
    anchors = [Anchor.parse(kf["at"]) for kf in (first, second)]
    offset = (anchors[0].offset + anchors[1].offset) / 2
    middle = {"at": "sunset" + (format_offset(offset) if offset else "")}
    for limit in ("earliest", "latest"):
        if limit in first:
            shift = offset - anchors[0].offset
            middle[limit] = format_clock(add_clock(parse_clock(first[limit]), shift))
    middle["brightness"] = round((first["brightness"] + second["brightness"]) / 2)
    return middle


def fix_overlaps(keyframes: list[dict], sun, tz) -> list[str]:
    """Keep AL's morning and evening brightness ramps from crossing.

    AL switches from the morning to the evening ramp at noon and back at
    midnight, so its ramps may overlap on short days or short nights. HCL
    keyframes must stay in order, so the evening ramp is held back with
    'earliest' (day) or 'latest' (night).
    """
    rise_low, rise_high, fall_high, fall_low = keyframes
    # Holding back one end alone would squeeze the whole evening ramp together;
    # a keyframe halfway keeps the rest of it where AL has it.
    middle = halfway(fall_high, fall_low)
    notes = []

    def resolve(kf: dict, day: dt.date) -> dt.datetime:
        return Curve.parse([kf], sun, tz).resolve_day(day)[0]

    days = [dt.date(2026, 1, 1) + dt.timedelta(days=d) for d in range(366)]
    if any(resolve(fall_high, d) <= resolve(rise_high, d) for d in days):
        earliest = add_clock(parse_clock(rise_high["at"]), STEP)
        fall_high["earliest"] = format_clock(earliest)
        notes.append(
            "On short winter days AL's morning ramp runs into its evening ramp and never "
            f"reaches the maximum; the evening ramp now starts at {format_clock(earliest)} "
            "at the earliest."
        )
    if any(resolve(fall_low, d) >= resolve(rise_low, d + dt.timedelta(days=1)) for d in days):
        latest = add_clock(parse_clock(rise_low["at"]), -STEP)
        fall_low["latest"] = format_clock(latest)
        notes.append(
            "In short summer nights AL's evening ramp runs into its morning ramp; the "
            f"evening ramp now ends at {format_clock(latest)} at the latest."
        )
    if notes:
        keyframes.insert(3, middle)
    return notes


# --- AL reference ---------------------------------------------------------------


def load_al(al_source: Path):
    """Import AL's color_and_brightness module with a minimal HA stub."""
    if "homeassistant.util.color" not in sys.modules:
        stub = types.ModuleType("homeassistant.util.color")
        stub.color_RGB_to_xy = lambda *a, **k: (0.0, 0.0)
        stub.color_temperature_to_rgb = lambda *a, **k: (255.0, 255.0, 255.0)
        stub.color_xy_to_hs = lambda *a, **k: (0.0, 0.0)
        stub.color_xy_to_RGB = lambda *a, **k: (255, 255, 255)
        for name in ("homeassistant", "homeassistant.util"):
            sys.modules.setdefault(name, types.ModuleType(name))
        sys.modules["homeassistant.util.color"] = stub
    spec = importlib.util.spec_from_file_location(
        "al_color_and_brightness", al_source / "color_and_brightness.py"
    )
    module = importlib.util.module_from_spec(spec)
    assert spec.loader
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def al_settings(module, cfg: dict, observer, tz):
    def t(value):
        return dt.time.fromisoformat(value) if value else None

    return module.SunLightSettings(
        name="al",
        astral_observer=observer,
        adapt_until_sleep=False,
        max_brightness=cfg["max_brightness"],
        max_color_temp=cfg["max_color_temp"],
        min_brightness=cfg["min_brightness"],
        min_color_temp=cfg["min_color_temp"],
        sleep_brightness=1,
        sleep_rgb_or_color_temp="color_temp",
        sleep_color_temp=1000,
        sleep_rgb_color=(255, 56, 0),
        sunrise_time=t(cfg["sunrise_time"]),
        min_sunrise_time=None,
        max_sunrise_time=None,
        sunset_time=t(cfg["sunset_time"]),
        min_sunset_time=t(cfg["min_sunset_time"]),
        max_sunset_time=t(cfg["max_sunset_time"]),
        brightness_mode_time_dark=dt.timedelta(seconds=int(cfg["brightness_mode_time_dark"])),
        brightness_mode_time_light=dt.timedelta(seconds=int(cfg["brightness_mode_time_light"])),
        brightness_mode=cfg["brightness_mode"],
        timezone=tz,
    )


def sample_times(days: list[dt.date], tz, minutes: int = 10) -> list[dt.datetime]:
    return [
        dt.datetime.combine(day, dt.time(0), tzinfo=tz) + dt.timedelta(minutes=m)
        for day in days
        for m in range(0, 24 * 60, minutes)
    ]


def fit_kelvin(cfg: dict, module, observer, sun, tz, *, interpolation: str) -> tuple[dict, float]:
    """Fit the kelvin keyframe template to AL's normalised colour curve."""
    settings = al_settings(module, cfg, observer, tz)
    days = [dt.date(2026, 1, 1) + dt.timedelta(days=d) for d in range(0, 365, 14)]
    times = [t for t in sample_times(days, tz, 15) if 5 <= t.hour <= 23]
    target = [max(settings.sun.sun_position(t), 0.0) for t in times]

    def error(params: dict) -> float:
        kfs = kelvin_keyframes(cfg, params, 0, 10000)
        try:
            curve = Curve.parse(kfs, sun, tz, interpolation=interpolation)
            curve.validate(dt.date(2026, 1, 1), days=365)
        except CurveError:
            return math.inf
        errors = [
            abs(curve.value("kelvin", t) / 10000 - y) for t, y in zip(times, target, strict=True)
        ]
        return max(errors) + 2 * sum(errors) / len(errors)

    hour = dt.timedelta(hours=1)
    steps = {"p1": STEP, "p2": STEP, "p3": STEP, "v1": 0.025, "v2": 0.025, "v3": 0.025}

    def descend(params: dict) -> tuple[dict, float]:
        best = error(params)
        improved = True
        while improved:
            improved = False
            for key, step in steps.items():
                for direction in (1, -1):
                    while True:
                        trial = dict(params)
                        trial[key] = params[key] + direction * step
                        if key.startswith("v") and not 0 <= trial[key] <= 1:
                            break
                        err = error(trial)
                        if err + 1e-9 >= best:
                            break
                        params, best = trial, err
                        improved = True
        return params, best

    starts = [
        {"p1": p1 * hour, "v1": 0.5, "p2": p2 * hour, "v2": 1.0, "p3": p3 * hour, "v3": 0.5}
        for p1, p2, p3 in ((1.0, 0.0, 1.5), (2.0, 1.0, 2.5))
    ]
    # AL's parabola sets off at full speed while a smooth curve eases in, so there
    # a point right after sunrise (and right before sunset) fits best. Straight
    # lines do best with a point about halfway up in time.
    starts += [
        {"p1": p, "v1": v, "p2": hour / 4, "v2": 1.0, "p3": p, "v3": v}
        for p, v in ((STEP, 0.1), (2.5 * hour, 0.675))
    ]
    params, best = min((descend(start) for start in starts), key=lambda r: r[1])
    return params, best


# --- main -------------------------------------------------------------------------


def translate(al_entries: list[dict], sun, tz, module=None, observer=None) -> list[CurveDraft]:
    groups: dict[tuple, CurveDraft] = {}
    kelvin_fits: dict[tuple, dict] = {}
    for raw in al_entries:
        cfg = {**AL_DEFAULTS, **raw}
        has_kelvin = "min_color_temp" in raw or "max_color_temp" in raw
        zone = Zone(
            name=slug(raw["name"]),
            al_name=raw["name"],
            lights=list(raw["lights"]),
            brightness=(cfg["min_brightness"], cfg["max_brightness"]),
            kelvin=(cfg["min_color_temp"], cfg["max_color_temp"]) if has_kelvin else None,
            settings=cfg,
        )
        key = group_key(cfg)
        draft = groups.get(key)
        if draft is None:
            interpolation = "linear" if cfg["brightness_mode"] == "linear" else "smooth"
            low, high = zone.brightness
            keyframes = brightness_keyframes(cfg, low, high)
            notes = fix_overlaps(keyframes, sun, tz)
            draft = CurveDraft(zone.name, interpolation, keyframes, notes=notes)
            groups[key] = draft
        draft.zones.append(zone)

    for draft in groups.values():
        kelvin_zone = next((z for z in draft.zones if z.kelvin), None)
        if kelvin_zone is None:
            continue
        cfg = kelvin_zone.settings
        fit_key = (cfg["sunrise_time"], cfg["min_sunset_time"], cfg["max_sunset_time"])
        fit_key += (draft.interpolation,)
        if fit_key not in kelvin_fits:
            if module is None:
                msg = "--al-source is needed to fit the colour curve"
                raise SystemExit(msg)
            params, err = fit_kelvin(
                cfg, module, observer, sun, tz, interpolation=draft.interpolation
            )
            kelvin_fits[fit_key] = params
            print(f"kelvin fit {fit_key}: error score {err:.1%} of the range", file=sys.stderr)
        draft.keyframes += kelvin_keyframes(cfg, kelvin_fits[fit_key], *kelvin_zone.kelvin)
        draft.keyframes = sort_keyframes(draft.keyframes, sun, tz)
    return list(groups.values())


def zone_ranges(draft: CurveDraft, zone: Zone, curve: Curve) -> dict:
    out = {}
    if tuple(curve.channel_range("brightness")) != tuple(map(float, zone.brightness)):
        out["brightness_range"] = list(zone.brightness)
    if (
        zone.kelvin
        and "kelvin" in curve.channels
        and tuple(curve.channel_range("kelvin")) != tuple(map(float, zone.kelvin))
    ):
        out["kelvin_range"] = list(zone.kelvin)
    return out


def hcl_value(curve: Curve, ranges: dict, channel: str, when: dt.datetime) -> float:
    value = curve.value(channel, when)
    key = f"{channel}_range"
    if key in ranges:
        value = remap(value, curve.channel_range(channel), tuple(ranges[key]))
    return value


def positions(draft: CurveDraft, curve: Curve, channel: str) -> list[dict]:
    """Return a channel's keyframes as points from 0 to 100."""
    points = []
    for kf in draft.keyframes:
        if channel in kf:
            value = remap(kf[channel], curve.channel_range(channel), (0, 100))
            times = {key: kf[key] for key in ("at", "earliest", "latest") if key in kf}
            points.append({**times, "value": round(value, 1)})
    return points


def to_config(drafts: list[CurveDraft], curves: dict[str, Curve]) -> dict:
    """Return the configuration as hcl.yaml holds it: one curve per channel."""
    config: dict = {"curves": {}, "zones": {}}
    for draft in drafts:
        curve = curves[draft.name]
        title = draft.zones[0].al_name.removeprefix("HCL ")
        for channel in curve.channels:
            config["curves"][f"{draft.name}_{channel}"] = {
                "name": title if channel == "brightness" else f"{title} ({channel})",
                "interpolation": draft.interpolation,
                "points": positions(draft, curve, channel),
            }
        for zone in draft.zones:
            conf: dict = {
                "name": zone.al_name.removeprefix("HCL "),
                "lights": zone.lights,
                "brightness": {"curve": f"{draft.name}_brightness", "range": list(zone.brightness)},
            }
            if zone.kelvin and "kelvin" in curve.channels:
                conf["kelvin"] = {"curve": f"{draft.name}_kelvin", "range": list(zone.kelvin)}
            if zone.settings.get("intercept") is False:
                # AL left these lights to a buffering gateway (KNX/DALI)
                conf["output"] = "buffer"
            config["zones"][zone.name] = conf
    return config


def render_yaml(drafts: list[CurveDraft], curves: dict[str, Curve]) -> str:
    """Return the text of hcl.yaml; it can also be pasted into the editor."""
    config = yaml.safe_dump(
        to_config(drafts, curves), allow_unicode=True, sort_keys=False, default_flow_style=None
    )
    return "# Generated by tools/al_to_hcl.py from the Adaptive Lighting config.\n" + config


def compare(drafts, curves, module, observer, tz, days):  # noqa: PLR0917
    """Return per zone and day AL/HCL samples and maximum deviations."""
    result = {}
    for draft in drafts:
        curve = curves[draft.name]
        for zone in draft.zones:
            settings = al_settings(module, zone.settings, observer, tz)
            ranges = zone_ranges(draft, zone, curve)
            per_day = {}
            for day in days:
                rows = []
                for when in sample_times([day], tz, 10):
                    al = settings.brightness_and_color(when, False)
                    row = {
                        "t": when.strftime("%H:%M"),
                        "al_b": round(al["brightness_pct"], 1),
                        "hcl_b": round(hcl_value(curve, ranges, "brightness", when), 1),
                    }
                    if zone.kelvin:
                        row["al_k"] = al["color_temp_kelvin"]
                        row["hcl_k"] = round(hcl_value(curve, ranges, "kelvin", when))
                    rows.append(row)
                per_day[day.isoformat()] = rows
            result[zone.name] = {"al_name": zone.al_name, "curve": draft.name, "days": per_day}
    return result


def report_markdown(comparison: dict, drafts: list[CurveDraft], hours: list[int]) -> str:
    out = ["# Adaptive Lighting → HCL: Vergleich", ""]
    notes = [(d.name, n) for d in drafts for n in d.notes]
    if notes:
        out += ["## Hinweise", ""] + [f"- **{c}**: {n}" for c, n in notes] + [""]
    out += [
        "## Größte Abweichung pro Zone (über den ganzen Tag, alle 10 min)",
        "",
        "| Zone | Tag | Helligkeit max Δ | um | Farbe max Δ | um |",
        "|---|---|---|---|---|---|",
    ]
    for name, data in comparison.items():
        for day, rows in data["days"].items():
            db = max(rows, key=lambda r: abs(r["hcl_b"] - r["al_b"]))
            cells = [name, day, f"{db['hcl_b'] - db['al_b']:+.0f} %-Pkt", db["t"]]
            if "al_k" in rows[0]:
                dk = max(rows, key=lambda r: abs(r["hcl_k"] - r["al_k"]))
                cells += [f"{dk['hcl_k'] - dk['al_k']:+.0f} K", dk["t"]]
            else:
                cells += ["-", ""]
            out.append("| " + " | ".join(cells) + " |")
    out += ["", "## Stichproben (AL → HCL)", ""]
    for name, data in comparison.items():
        out += [f"### {data['al_name']} (`{name}`, Kurve `{data['curve']}`)", ""]
        header = "| Tag | " + " | ".join(f"{h:02d}h" for h in hours) + " |"
        out += [header, "|---" * (len(hours) + 1) + "|"]
        for day, rows in data["days"].items():
            by_time = {r["t"]: r for r in rows}
            cells = []
            for h in hours:
                r = by_time[f"{h:02d}:00"]
                cell = f"{r['al_b']:.0f}→{r['hcl_b']:.0f}%"
                if "al_k" in r:
                    cell += f"<br>{r['al_k']}→{r['hcl_k']}K"
                cells.append(cell)
            out.append(f"| {day} | " + " | ".join(cells) + " |")
        out.append("")
    return "\n".join(out)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("al_yaml", type=Path)
    parser.add_argument("--lat", type=float, required=True)
    parser.add_argument("--lon", type=float, required=True)
    parser.add_argument("--tz", default="Europe/Berlin")
    parser.add_argument("--al-source", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()

    tz = ZoneInfo(args.tz)
    sun = AstralSun(args.lat, args.lon, tz)
    entries = yaml.safe_load(args.al_yaml.read_text(encoding="utf-8"))
    module = observer = None
    if args.al_source:
        module = load_al(args.al_source)
        observer = astral.Observer(args.lat, args.lon)

    drafts = translate(entries, sun, tz, module, observer)
    curves = {}
    for draft in drafts:
        curve = Curve.parse(
            draft.keyframes, sun, tz, interpolation=draft.interpolation, name=draft.name
        )
        curve.validate(dt.date(2026, 1, 1))
        curves[draft.name] = curve

    text = render_yaml(drafts, curves)
    if args.out:
        args.out.write_text(text, encoding="utf-8")
    else:
        print(text)

    if module and (args.report or args.json):
        days = [dt.date(2026, 12, 18), dt.date(2026, 3, 20), dt.date(2026, 6, 21)]
        comparison = compare(drafts, curves, module, observer, tz, days)
        if args.json:
            payload = {"curves": text, "zones": comparison}
            args.json.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        if args.report:
            hours = [0, 6, 7, 8, 9, 12, 15, 17, 18, 19, 20, 21, 22, 23]
            args.report.write_text(report_markdown(comparison, drafts, hours), encoding="utf-8")


if __name__ == "__main__":
    main()
