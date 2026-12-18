"""Constants for the HCL integration."""

from __future__ import annotations

from datetime import timedelta
from typing import Final

DOMAIN: Final = "hcl"

CONF_CURVES: Final = "curves"
CONF_ZONES: Final = "zones"
CONF_KEYFRAMES: Final = "keyframes"
CONF_INTERPOLATION: Final = "interpolation"
CONF_CURVE: Final = "curve"
CONF_LIGHTS: Final = "lights"
CONF_BRIGHTNESS_RANGE: Final = "brightness_range"
CONF_KELVIN_RANGE: Final = "kelvin_range"
CONF_EXTRA: Final = "extra"
CONF_EXTRA_WHEN_OFF: Final = "extra_when_off"
CONF_OUTPUT: Final = "output"
CONF_NIGHT: Final = "night"
CONF_BRIGHTNESS: Final = "brightness"
CONF_KELVIN: Final = "kelvin"
CONF_DURATION: Final = "duration"
CONF_RESET_MANUAL: Final = "reset_manual"

SERVICE_SET_OVERRIDE: Final = "set_override"
SERVICE_CLEAR_OVERRIDE: Final = "clear_override"
SERVICE_RESET_MANUAL: Final = "reset_manual"

STORAGE_KEY: Final = DOMAIN
STORAGE_VERSION: Final = 1
STORAGE_SAVE_DELAY: Final = 5

OUTPUT_AUTO: Final = "auto"
OUTPUT_BUFFER: Final = "buffer"
OUTPUT_INTERCEPT: Final = "intercept"
OUTPUTS: Final = (OUTPUT_AUTO, OUTPUT_BUFFER, OUTPUT_INTERCEPT)

# Light platforms whose devices keep values sent while the light is off and
# switch on with them (a KNX/DALI gateway with "switch-on value = last value").
BUFFER_PLATFORMS: Final = frozenset({"knx"})

BRIGHTNESS: Final = "brightness"
KELVIN: Final = "kelvin"

# How often the curve is evaluated.
UPDATE_INTERVAL: Final = timedelta(seconds=60)
# Smallest change worth sending, per channel (brightness in %).
MIN_CHANGE: Final = {BRIGHTNESS: 1.0, KELVIN: 30.0}
MIN_CHANGE_EXTRA: Final = 1.0
# Largest difference between what was sent and what a light reports that still
# counts as "as sent" (rounding in KNX, DALI and Hue).
TOLERANCE: Final = {BRIGHTNESS: 2.5, KELVIN: 75.0}
TOLERANCE_EXTRA: Final = 2.0
# After a light changes, wait this long for it to settle before judging
# whether someone else changed it; no adaptation is sent meanwhile.
SETTLE_TIME: Final = timedelta(seconds=8)
# Delay between a buffered light turning off and pre-writing its next values,
# so a fade-out in the gateway is not disturbed.
PREWRITE_DELAY: Final = timedelta(seconds=2)
# Transition for adapting lights that are on and support transitions.
ADAPT_TRANSITION: Final = 5
# Transition when correcting a light that was switched on outside Home Assistant.
EXTERNAL_ON_TRANSITION: Final = 1
# How long an intercepted turn-on waits for the light to report "on".
INTERCEPT_WINDOW: Final = timedelta(seconds=15)

# light.turn_on data that sets brightness or colour explicitly.
EXPLICIT_LIGHT_KEYS: Final = frozenset(
    {
        "brightness",
        "brightness_pct",
        "brightness_step",
        "brightness_step_pct",
        "color_temp_kelvin",
        "color_temp",
        "kelvin",
        "hs_color",
        "rgb_color",
        "rgbw_color",
        "rgbww_color",
        "xy_color",
        "color_name",
        "white",
        "profile",
        "effect",
        "flash",
    }
)
