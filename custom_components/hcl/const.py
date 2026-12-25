"""Constants for the HCL integration."""

from __future__ import annotations

from datetime import timedelta
from typing import Final

DOMAIN: Final = "hcl"

# The file in Home Assistant's config folder that HCL reads and writes.
CONFIG_FILE: Final = "hcl.yaml"

CONF_RHYTHM: Final = "rhythm"
CONF_WAKE: Final = "wake"
CONF_BED: Final = "bed"
CONF_CURVES: Final = "curves"
CONF_ZONES: Final = "zones"
CONF_NAME: Final = "name"
CONF_GROUP: Final = "group"
CONF_POINTS: Final = "points"
CONF_RANGE: Final = "range"
CONF_ENTITIES: Final = "entities"
CONF_INTERPOLATION: Final = "interpolation"
CONF_CURVE: Final = "curve"
CONF_LIGHTS: Final = "lights"
CONF_BRIGHTNESS_RANGE: Final = "brightness_range"
CONF_KELVIN_RANGE: Final = "kelvin_range"
CONF_EXTRA: Final = "extra"
CONF_EXTRA_WHEN_OFF: Final = "extra_when_off"
CONF_OUTPUT: Final = "output"
CONF_PREWRITE: Final = "prewrite"
CONF_NIGHT: Final = "night"
CONF_BRIGHTNESS: Final = "brightness"
CONF_KELVIN: Final = "kelvin"
CONF_DURATION: Final = "duration"
CONF_RESET_MANUAL: Final = "reset_manual"

SERVICE_SET_OVERRIDE: Final = "set_override"
SERVICE_CLEAR_OVERRIDE: Final = "clear_override"
SERVICE_RESET_MANUAL: Final = "reset_manual"
SERVICE_RELOAD: Final = "reload"

STORAGE_KEY: Final = DOMAIN
STORAGE_VERSION: Final = 1
STORAGE_SAVE_DELAY: Final = 5
# The times to get up and go to bed as the time entities have them.
RHYTHM_STORAGE_KEY: Final = f"{DOMAIN}.rhythm"

# How a zone's lights get their values (see README):
# buffer: written while the light is off; the device (e.g. a KNX/DALI gateway set
#   to "Einschalten mit Dimmobjekt") keeps them and switches on with them.
# intercept: added to the light.turn_on/toggle call that switches the light on.
OUTPUT_BUFFER: Final = "buffer"
OUTPUT_INTERCEPT: Final = "intercept"
OUTPUTS: Final = (OUTPUT_BUFFER, OUTPUT_INTERCEPT)

# Names a zone cannot have because HCL uses them for its own entities.
RESERVED_ZONE_NAMES: Final = frozenset({"night_mode"})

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
# A light's own minimum brightness (see LightTracker.floor) is at most this, and
# two reports of it differ by at most that.
FLOOR_MAX: Final = 10.0
FLOOR_MATCH: Final = 0.5
# After a light changes, wait this long for it to settle before judging
# whether someone else changed it; no adaptation is sent meanwhile.
SETTLE_TIME: Final = timedelta(seconds=8)
# Delay between a buffered light turning off and pre-writing its next values,
# so a fade-out in the gateway is not disturbed.
PREWRITE_DELAY: Final = timedelta(seconds=2)
# A buffered light that came on should show the values written while it was off.
# If it shows the ones from before instead, it is corrected after this time.
RECALL_CHECK_DELAY: Final = timedelta(seconds=1)
RECALL_MATCH: Final = {BRIGHTNESS: 0.5, KELVIN: 25.0}
# After a restart, a light that is on still counts as following the curve if it
# is where the curve was at some point during this window.
ADOPT_WINDOW: Final = timedelta(minutes=30)
ADOPT_STEP: Final = timedelta(minutes=5)
# Transition for adapting lights that are on and support transitions.
ADAPT_TRANSITION: Final = 5
# Transition when correcting a light that was switched on outside Home Assistant.
EXTERNAL_ON_TRANSITION: Final = 1
# How long an intercepted turn-on waits for the light to report "on".
INTERCEPT_WINDOW: Final = timedelta(seconds=15)

# A preview from the editor ends by itself if the page stops asking for it.
PREVIEW_TIMEOUT: Final = timedelta(seconds=30)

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
