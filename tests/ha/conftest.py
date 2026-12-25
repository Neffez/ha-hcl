"""Home Assistant fixtures: simulated KNX/DALI and Hue lights."""

from __future__ import annotations

import datetime as dt
from collections.abc import Generator
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    ATTR_COLOR_TEMP_KELVIN,
    ATTR_HS_COLOR,
    ColorMode,
    LightEntity,
    LightEntityFeature,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    MockModule,
    MockPlatform,
    async_fire_time_changed,
    mock_integration,
    mock_platform,
)

from custom_components.hcl.const import CONFIG_FILE, DOMAIN
from custom_components.hcl.store import render

# 12:00 in Berlin on midsummer
NOON = dt.datetime(2026, 6, 21, 10, 0, tzinfo=dt.UTC)

# 0 at 06:00, 100 at 12:00, 0 at 20:00
POINTS = [
    {"at": "06:00", "value": 0},
    {"at": "12:00", "value": 100},
    {"at": "20:00", "value": 0},
]


class FakeLight(LightEntity):
    """A colour temperature light.

    ``buffered`` behaves like a KNX/DALI gateway set to "Einschalten mit
    Dimmobjekt": values sent while it is off are stored and used at the next
    switch-on, without switching it on. With ``keeps_brightness=False`` it is
    set to "Nein" and drops a brightness sent while off (colour temperature is
    kept: "Behalte letzten Objektwert").
    Otherwise it behaves like Hue: any turn_on switches it on, and it can show
    colours.
    """

    _attr_should_poll = False
    _attr_color_mode = ColorMode.COLOR_TEMP
    _attr_min_color_temp_kelvin = 2700
    _attr_max_color_temp_kelvin = 6500

    def __init__(self, name: str, *, buffered: bool, keeps_brightness: bool = True) -> None:
        """Create the light, off, at 50 % and 3000 K."""
        self._attr_name = name
        self._attr_unique_id = name
        self._attr_is_on = False
        self._attr_brightness = 128
        self._attr_color_temp_kelvin = 3000
        self.buffered = buffered
        self.keeps_brightness = keeps_brightness
        self.fail = False
        self.minimum = 0  # lowest brightness (0-255) the ballast can show
        self.calls: list[dict[str, Any]] = []
        if buffered:
            self._attr_supported_color_modes = {ColorMode.COLOR_TEMP}
        else:
            self._attr_supported_color_modes = {ColorMode.COLOR_TEMP, ColorMode.HS}
            self._attr_supported_features = LightEntityFeature.TRANSITION

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Handle a turn_on from Home Assistant."""
        if self.fail:
            msg = f"{self.name} does not answer"
            raise HomeAssistantError(msg)
        # Home Assistant still adds mireds for old integrations
        self.calls.append({k: v for k, v in kwargs.items() if k != "color_temp"})
        has_values = ATTR_BRIGHTNESS in kwargs or ATTR_COLOR_TEMP_KELVIN in kwargs
        if self.buffered and not self._attr_is_on and has_values:
            if not self.keeps_brightness:
                kwargs = {k: v for k, v in kwargs.items() if k != ATTR_BRIGHTNESS}
            self._store(kwargs)  # stays off
        else:
            self._store(kwargs)
            self._attr_is_on = True
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Handle a turn_off from Home Assistant."""
        self._attr_is_on = False
        self.async_write_ha_state()

    def _store(self, values: dict[str, Any]) -> None:
        if ATTR_BRIGHTNESS in values:
            self._attr_brightness = max(values[ATTR_BRIGHTNESS], self.minimum)
        if ATTR_COLOR_TEMP_KELVIN in values:
            self._attr_color_temp_kelvin = values[ATTR_COLOR_TEMP_KELVIN]
            self._attr_color_mode = ColorMode.COLOR_TEMP
            self._attr_hs_color = None
        if ATTR_HS_COLOR in values:
            self._attr_hs_color = values[ATTR_HS_COLOR]
            self._attr_color_mode = ColorMode.HS
            self._attr_color_temp_kelvin = None

    def physical(self, *, on: bool | None = None, **values: Any) -> None:
        """Simulate a wall switch or dimmer (no Home Assistant context)."""
        self._store(values)
        if on is not None:
            self._attr_is_on = on
        self.async_write_ha_state()


class Lights:
    """The simulated lights by name."""

    def __init__(self) -> None:
        """Create the lights."""
        self.knx = {name: FakeLight(name, buffered=True) for name in ("kitchen", "hall")}
        self.knx["stairs"] = FakeLight("stairs", buffered=True, keeps_brightness=False)
        self.hue = {name: FakeLight(name, buffered=False) for name in ("lamp", "dining")}

    def __getitem__(self, name: str) -> FakeLight:
        """Return a light by name."""
        return self.knx.get(name) or self.hue[name]


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Load custom_components/hcl."""


@pytest.fixture
async def lights(hass: HomeAssistant, freezer: Any) -> Lights:
    """Set up the lights at noon in Berlin."""
    freezer.move_to(NOON)
    await hass.config.async_set_time_zone("Europe/Berlin")
    hass.config.latitude, hass.config.longitude = 52.52, 13.40
    found = Lights()

    for platform, entities in (("knx", found.knx), ("hue", found.hue)):

        async def setup(_hass, _config, add_entities, _info=None, entities=entities):
            add_entities(list(entities.values()))

        mock_integration(hass, MockModule(platform))
        mock_platform(hass, f"{platform}.light", MockPlatform(async_setup_platform=setup))

    assert await async_setup_component(
        hass, "light", {"light": [{"platform": "knx"}, {"platform": "hue"}]}
    )
    assert await async_setup_component(
        hass,
        "input_number",
        {
            "input_number": {
                "ratio": {"min": 0, "max": 100, "step": 1, "initial": 50},
                "ratio_b": {"min": 0, "max": 50, "step": 1, "initial": 50},
            }
        },
    )
    await hass.async_block_till_done()
    return found


def hcl_config(**zone_overrides: Any) -> dict[str, Any]:
    """Return a config with a KNX zone and a Hue zone (and any zones added)."""
    zones: dict[str, Any] = {
        "kitchen": {
            "lights": ["light.kitchen", "light.hall"],
            "brightness": {"curve": "day", "range": [20, 100]},
            "kelvin": {"curve": "day", "range": [2700, 5000]},
            "output": "buffer",
        },
        "dining": {
            "lights": ["light.lamp", "light.dining"],
            "brightness": {"curve": "day", "range": [10, 60]},
            "kelvin": {"curve": "day", "range": [2700, 5000]},
            "extra": {"ratio": {"curve": "day", "entities": ["input_number.ratio"]}},
        },
    }
    for zone, override in zone_overrides.items():
        zones[zone] = {**zones.get(zone, {}), **override}
    points = [dict(point) for point in POINTS]
    return {"curves": {"day": {"interpolation": "linear", "points": points}}, "zones": zones}


@pytest.fixture(autouse=True)
def config_file(hass: HomeAssistant, tmp_path: Path) -> Generator[Path]:
    """Keep hcl.yaml out of the shared test config folder."""
    path = tmp_path / CONFIG_FILE
    original = hass.config.path
    with patch.object(
        hass.config, "path", lambda *p: str(path) if p == (CONFIG_FILE,) else original(*p)
    ):
        yield path


async def setup_entry(hass: HomeAssistant) -> MockConfigEntry:
    """Set up the integration with whatever hcl.yaml holds."""
    entry = MockConfigEntry(domain=DOMAIN, title="HCL")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def setup_hcl(hass: HomeAssistant, **zone_overrides: Any) -> Any:
    """Write a config, set up HCL and return its controller."""
    config = hcl_config(**zone_overrides)
    Path(hass.config.path(CONFIG_FILE)).write_text(render(config), encoding="utf-8")
    entry = await setup_entry(hass)
    return entry.runtime_data.controller


async def advance(hass: HomeAssistant, freezer: Any, seconds: float) -> None:
    """Let time pass and run whatever is due."""
    freezer.tick(dt.timedelta(seconds=seconds))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
