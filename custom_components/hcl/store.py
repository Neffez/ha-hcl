"""The configuration file: ``hcl.yaml`` in Home Assistant's config folder.

HCL writes this file when curves or zones are saved in the editor. It can also
be edited by hand (then call ``hcl.reload``) and kept in version control, so it
is written in a stable, readable form; comments are lost on the next save.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import voluptuous as vol
import yaml
from homeassistant.util.file import write_utf8_file_atomic
from voluptuous.humanize import humanize_error

from .config import HCL_SCHEMA
from .const import (
    CONF_BRIGHTNESS,
    CONF_CURVE,
    CONF_CURVES,
    CONF_ENTITIES,
    CONF_EXTRA,
    CONF_KELVIN,
    CONF_LIGHTS,
    CONF_NAME,
    CONF_ZONES,
    DOMAIN,
)

HEADER = """\
# Human Centric Lighting. Written by the HCL editor; comments are not kept.
# Curve points go from 0 (dark, warm) to 100 (bright, cool). After editing this
# file by hand, call the action hcl.reload.
"""

# The file's order of keys; names of curves, zones and channels keep theirs.
_ORDER = (
    *("rhythm", "curves", "zones", "wake", "bed"),
    *("name", "group", "interpolation", "points", "at", "earliest", "latest", "value"),
    *("lights", "brightness", "brightness_range", "kelvin", "kelvin_range", "extra"),
    *("extra_when_off", "output", "prewrite", "night", "curve", "range", "entities"),
)
_NAMED = frozenset({"curves", "zones", "extra"})

# Short enough for one line each.
_FLOW_KEYS = frozenset({"rhythm", "brightness", "kelvin", "night"})


class ConfigFileError(Exception):
    """The file cannot be read as an HCL configuration."""


class _Flow(dict[str, Any]):
    """A mapping written on one line."""


class _FlowList(list[Any]):
    """A list written on one line."""


class _Dumper(yaml.SafeDumper):
    """Writes ``_Flow`` and ``_FlowList`` on one line."""

    def increase_indent(self, flow: bool = False, indentless: bool = False) -> None:
        """Indent lists inside mappings."""
        return super().increase_indent(flow, False)

    def ignore_aliases(self, data: Any) -> bool:
        """Write equal values out instead of referring to the first one."""
        return True


_Dumper.add_representer(
    _Flow, lambda d, data: d.represent_mapping("tag:yaml.org,2002:map", data, flow_style=True)
)
_Dumper.add_representer(
    _FlowList, lambda d, data: d.represent_sequence("tag:yaml.org,2002:seq", data, flow_style=True)
)


def parse(text: str) -> dict[str, Any]:
    """Parse and check YAML text; also accepts it below an ``hcl:`` key."""
    try:
        raw = yaml.safe_load(text)
    except yaml.YAMLError as err:
        raise ConfigFileError(str(err)) from err
    if isinstance(raw, dict) and set(raw) == {DOMAIN}:
        raw = raw[DOMAIN]
    return check(raw or {})


def check(raw: Any) -> dict[str, Any]:
    """Return ``raw`` in its canonical form or raise ConfigFileError."""
    try:
        return HCL_SCHEMA(raw)
    except vol.Invalid as err:
        raise ConfigFileError(humanize_error(raw, err)) from err


def _entities(zone: dict[str, Any]) -> set[str]:
    """Everything a zone controls."""
    extra = zone.get(CONF_EXTRA, {}).values()
    return {*zone[CONF_LIGHTS], *(e for channel in extra for e in channel[CONF_ENTITIES])}


def _channels(zone: dict[str, Any]) -> list[dict[str, Any]]:
    main = [zone[key] for key in (CONF_BRIGHTNESS, CONF_KELVIN) if key in zone]
    return [*main, *zone.get(CONF_EXTRA, {}).values()]


def _free(name: str, taken: dict[str, Any]) -> str:
    number, found = 2, name
    while found in taken:
        found = f"{name}_{number}"
        number += 1
    return found


def add(base: dict[str, Any], new: dict[str, Any]) -> tuple[dict[str, Any], list[str], list[str]]:
    """Add what ``base`` does not have yet; return the result and zone names.

    Everything in ``base`` stays as it is. A zone with a light that ``base``
    controls already is left out. A curve ``base`` has already is used as it is
    there, so a room that is added follows the curves that were adjusted since.
    Both arguments are checked configurations. The names are those of the zones
    that were added, and of those that were left out.
    """
    curves, zones = dict(base[CONF_CURVES]), dict(base[CONF_ZONES])
    used = {entity for zone in zones.values() for entity in _entities(zone)}
    added, skipped = [], []
    for key, zone in new[CONF_ZONES].items():
        name = zone.get(CONF_NAME, key)
        if used & _entities(zone):
            skipped.append(name)
            continue
        used |= _entities(zone)
        zones[_free(key, zones)] = zone
        added.append(name)
        for channel in _channels(zone):
            curve = channel[CONF_CURVE]
            if curve not in curves and curve in new[CONF_CURVES]:
                curves[curve] = new[CONF_CURVES][curve]
    return {**base, CONF_CURVES: curves, CONF_ZONES: zones}, added, skipped


def render(config: dict[str, Any]) -> str:
    """Return the file's text for ``config``."""

    def tidy(value: Any, key: str = "", parent: str = "") -> Any:
        if isinstance(value, float) and value.is_integer():
            return int(value)
        if isinstance(value, dict):
            order = {name: pos for pos, name in enumerate(_ORDER)}
            keys = value if key in _NAMED else sorted(value, key=lambda k: order.get(k, 99))
            items = {k: tidy(value[k], k, key) for k in keys}
            return _Flow(items) if key in _FLOW_KEYS and parent != "extra" else items
        if isinstance(value, list | tuple):
            if key == "points":
                return [_Flow(tidy(point)) for point in value]
            items = [tidy(v) for v in value]
            return _FlowList(items) if key == "range" or key.endswith("_range") else items
        return value

    body = yaml.dump(tidy(config), Dumper=_Dumper, allow_unicode=True, sort_keys=False, width=1000)
    return HEADER + body


class ConfigFile:
    """Reads and writes the file; both block, so run them in an executor."""

    def __init__(self, path: str) -> None:
        """Use the file at ``path``."""
        self.path = Path(path)

    def load(self) -> tuple[dict[str, Any], str]:
        """Return the configuration (empty if there is no file) and its revision."""
        try:
            text = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            text = ""
        except (OSError, UnicodeDecodeError) as err:
            raise ConfigFileError(str(err)) from err
        return parse(text), _revision(text)

    def revision(self) -> str:
        """Return the revision of the file as it is now."""
        try:
            return _revision(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return _revision("")

    def save(self, config: dict[str, Any]) -> str:
        """Write ``config`` and return the new revision."""
        text = render(config)
        write_utf8_file_atomic(str(self.path), text)
        return _revision(text)


def _revision(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:16]
