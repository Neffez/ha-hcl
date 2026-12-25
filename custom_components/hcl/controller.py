"""Keeps the lights of every zone on their curve.

Each light is in one of four modes:

* ``off``: a buffered light (KNX/DALI) gets its next values written while it
  is off, so it switches on with them; other lights get them in the call that
  switches them on (see intercept.py).
* ``adaptive``: the light is on and follows the curve.
* ``manual``: someone changed the light; it is left alone until it is off.
* ``unavailable``: nothing is sent.

Manual changes are recognised by value, not by context: after every change of
a light, HCL waits ``SETTLE_TIME`` and compares what the light reports with
what HCL sent last. KNX state telegrams never carry Home Assistant's context,
so this is the only reliable way, and it needs no polling.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import logging
from collections import deque
from collections.abc import Callable, Coroutine
from dataclasses import dataclass, field
from enum import StrEnum
from functools import partial
from typing import Any

import voluptuous as vol
from homeassistant.const import (
    ATTR_ENTITY_ID,
    ATTR_SUPPORTED_FEATURES,
    STATE_OFF,
    STATE_ON,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
)
from homeassistant.core import (
    CALLBACK_TYPE,
    Context,
    Event,
    EventStateChangedData,
    HomeAssistant,
    State,
    callback,
)
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import (
    async_call_later,
    async_track_point_in_utc_time,
    async_track_state_change_event,
    async_track_time_interval,
)
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .config import Adjustment, Zone
from .const import (
    ADAPT_TRANSITION,
    ADOPT_STEP,
    ADOPT_WINDOW,
    BRIGHTNESS,
    EXTERNAL_ON_TRANSITION,
    FLOOR_MATCH,
    FLOOR_MAX,
    KELVIN,
    MIN_CHANGE,
    MIN_CHANGE_EXTRA,
    PREWRITE_DELAY,
    RECALL_CHECK_DELAY,
    RECALL_MATCH,
    SETTLE_TIME,
    STORAGE_KEY,
    STORAGE_SAVE_DELAY,
    STORAGE_VERSION,
    TOLERANCE,
    TOLERANCE_EXTRA,
    UPDATE_INTERVAL,
)

_LOGGER = logging.getLogger(__name__)

_COLOR_MODES = frozenset({"color_temp", "hs", "xy", "rgb", "rgbw", "rgbww"})
_TRANSITION_FEATURE = 32  # LightEntityFeature.TRANSITION
_GONE = (STATE_UNAVAILABLE, STATE_UNKNOWN)


class Mode(StrEnum):
    """What HCL does with a light."""

    OFF = "off"
    ADAPTIVE = "adaptive"
    MANUAL = "manual"
    UNAVAILABLE = "unavailable"


@dataclass
class LightTracker:
    """HCL's view of one light."""

    entity_id: str
    zone: Zone
    # Channels written while the light is off; empty: the light gets its values
    # when it is switched on.
    prewrite: frozenset[str] = frozenset()
    mode: Mode = Mode.UNAVAILABLE
    # What the light got last from HCL, in its own units (brightness %, kelvin).
    expected: dict[str, float] | None = None
    # Where the light was when HCL sent that, or since then got to. A light that
    # stops between here and ``expected`` met its own limit, nobody changed it.
    reached: dict[str, float] = field(default_factory=dict)
    # Lowest brightness (%) the light can show, if it does not reach 1 %, and
    # the value that would be it if the next switch-on shows it again.
    floor: float | None = None
    floor_seen: float | None = None
    # Darkest settled brightness (%) seen: the minimum cannot be above it.
    darkest: float = 100.0
    settle_until: dt.datetime | None = None
    verify_unsub: CALLBACK_TYPE | None = None
    prewrite_unsub: CALLBACK_TYPE | None = None
    # What the light showed when it was switched off, until it has settled after
    # the next switch-on.
    before_off: dict[str, float] = field(default_factory=dict)
    # Channels the light has come on with as written while it was off.
    keeps: set[str] = field(default_factory=set)
    recall_unsub: CALLBACK_TYPE | None = None
    recall_warned: bool = False
    # A bare turn-on that HCL filled with values is under way.
    intercepted_until: dt.datetime | None = None
    # A turn-on with values someone chose is under way.
    explicit_until: dt.datetime | None = None


@dataclass
class ZoneState:
    """Runtime state of a zone."""

    zone: Zone
    enabled: bool = True
    extra_manual: bool = False
    # Curve value last written per channel, and the value each entity got.
    extra_sent: dict[str, float] = field(default_factory=dict)
    extra_expected: dict[str, float] = field(default_factory=dict)
    extra_settle_until: dt.datetime | None = None
    extra_verify_unsub: CALLBACK_TYPE | None = None
    override: Adjustment | None = None
    override_expires: dt.datetime | None = None
    override_unsub: CALLBACK_TYPE | None = None


def light_values(state: State | None) -> dict[str, float]:
    """Return brightness (%) and colour temperature a light reports."""
    if state is None or state.state != STATE_ON:
        return {}
    values: dict[str, float] = {}
    if (brightness := state.attributes.get("brightness")) is not None:
        values[BRIGHTNESS] = brightness * 100 / 255
    if (kelvin := state.attributes.get("color_temp_kelvin")) is not None:
        values[KELVIN] = float(kelvin)
    return values


def light_payload(
    state: State | None,
    values: dict[str, float],
    channels: frozenset[str] | None = None,
) -> dict[str, int]:
    """Return light.turn_on data for ``values`` that the light supports.

    ``channels`` limits the data to these channels.
    """
    if channels is not None:
        values = {channel: value for channel, value in values.items() if channel in channels}
    attrs = state.attributes if state is not None else {}
    modes = set(attrs.get("supported_color_modes") or ())
    data: dict[str, int] = {}
    if BRIGHTNESS in values and modes - {"onoff"}:
        data["brightness"] = min(255, max(1, round(values[BRIGHTNESS] * 255 / 100)))
    if KELVIN in values and modes & _COLOR_MODES:
        kelvin = values[KELVIN]
        if (low := attrs.get("min_color_temp_kelvin")) is not None:
            kelvin = max(kelvin, low)
        if (high := attrs.get("max_color_temp_kelvin")) is not None:
            kelvin = min(kelvin, high)
        data["color_temp_kelvin"] = round(kelvin)
    return data


def payload_values(payload: dict[str, int]) -> dict[str, float]:
    """Return the values a payload sets, in the units of ``light_values``."""
    values: dict[str, float] = {}
    if "brightness" in payload:
        values[BRIGHTNESS] = payload["brightness"] * 100 / 255
    if "color_temp_kelvin" in payload:
        values[KELVIN] = float(payload["color_temp_kelvin"])
    return values


def deviation(
    expected: dict[str, float],
    actual: dict[str, float],
    reached: dict[str, float] | None = None,
) -> tuple[str, float | None, float] | None:
    """Return the first channel where a light is not as expected, or None.

    Values on the way from ``reached`` to ``expected`` are fine. A colour
    temperature the light no longer reports (it was set to a colour) is a
    deviation too.
    """
    for channel, value in expected.items():
        if channel not in actual:
            if channel == KELVIN:
                return channel, None, value
            continue
        start = (reached or {}).get(channel, value)
        tolerance = TOLERANCE[channel]
        if not min(start, value) - tolerance <= actual[channel] <= max(start, value) + tolerance:
            return channel, actual[channel], value
    return None


def differs(
    old: dict[str, float] | None,
    new: dict[str, float],
    limits: dict[str, float],
) -> bool:
    """Whether any channel of ``new`` is at least ``limits`` away from ``old``."""
    if old is None:
        return True
    return any(
        channel not in old or abs(old[channel] - value) >= limits.get(channel, 0)
        for channel, value in new.items()
    )


class HclController:
    """Runs all zones."""

    def __init__(self, hass: HomeAssistant, zones: dict[str, Zone]) -> None:
        """Create the controller; ``async_start`` begins the work."""
        self.hass = hass
        self.zones: dict[str, ZoneState] = {}
        self.lights: dict[str, LightTracker] = {}
        self._extra_owner: dict[str, tuple[str, str]] = {}
        # Lights the editor shows values on right now (see preview.py).
        self.previewing: set[str] = set()
        self._own_contexts: deque[str] = deque(maxlen=256)
        self._unsubs: list[CALLBACK_TYPE] = []
        self._state_unsubs: list[CALLBACK_TYPE] = []
        self._listeners: list[Callable[[], None]] = []
        self._zones_listeners: list[Callable[[], None]] = []
        self._started = False
        self.night = False
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, STORAGE_KEY)
        self.set_zones(zones)

    # --- zones ----------------------------------------------------------------

    @callback
    def set_zones(self, zones: dict[str, Zone]) -> list[LightTracker]:
        """Use these zones; keep the state of zones and lights that stay.

        Returns the trackers of lights that were not controlled before.
        """
        for name, zone_state in self.zones.items():
            if name not in zones:
                self._cancel_zone(zone_state)
        states: dict[str, ZoneState] = {}
        for name, zone in zones.items():
            zone_state = self.zones.get(name)
            if zone_state is None:
                zone_state = ZoneState(zone)
            else:
                zone_state.zone = zone
                zone_state.extra_sent.clear()
                if zone_state.override is not None:
                    try:
                        zone.check(zone_state.override)
                    except vol.Invalid as err:
                        _LOGGER.warning("Dropping override of %s: %s", name, err)
                        self._set_override(zone_state, None, None)
            states[name] = zone_state

        owner = {light: zone for zone in zones.values() for light in zone.lights}
        for light, tracker in self.lights.items():
            if light not in owner:
                self._cancel(tracker)
        added = []
        lights: dict[str, LightTracker] = {}
        for light, zone in owner.items():
            tracker = self.lights.get(light)
            if tracker is None:
                tracker = LightTracker(light, zone)
                added.append(tracker)
            tracker.zone = zone
            tracker.prewrite = zone.prewrite
            lights[light] = tracker

        self.zones, self.lights = states, lights
        self._extra_owner = {
            entity: (zone.name, channel)
            for zone in zones.values()
            for channel, entities in zone.extra.items()
            for entity in entities
        }
        return added

    async def async_replace_zones(self, zones: dict[str, Zone]) -> None:
        """Switch to changed zones while running, without disturbing the lights.

        Lights changed by hand stay as they are; the others move to where their
        curves are now.
        """
        added = self.set_zones(zones)
        self._save()
        if self._started:
            self._track_states()
            for tracker in added:
                state = self.hass.states.get(tracker.entity_id)
                if state is not None and state.state not in _GONE:
                    # added on purpose, so it follows its curve right away
                    tracker.mode = Mode.OFF if state.state == STATE_OFF else Mode.ADAPTIVE
        for listener in list(self._zones_listeners):
            listener()
        if self._started:
            await self.async_update()

    @callback
    def async_add_zones_listener(self, listener: Callable[[], None]) -> CALLBACK_TYPE:
        """Call ``listener`` when zones were added, removed or changed."""
        self._zones_listeners.append(listener)
        return lambda: self._zones_listeners.remove(listener)

    @callback
    def _cancel_zone(self, zone_state: ZoneState) -> None:
        if zone_state.extra_verify_unsub:
            zone_state.extra_verify_unsub()
            zone_state.extra_verify_unsub = None
        if zone_state.override_unsub:
            zone_state.override_unsub()
            zone_state.override_unsub = None

    # --- lifecycle ------------------------------------------------------------

    async def async_load(self) -> None:
        """Restore zone switches, overrides and night mode from the last run."""
        data = await self._store.async_load() or {}
        self.night = bool(data.get("night", False))
        for light, floor in data.get("floors", {}).items():
            if light in self.lights:
                self.lights[light].floor = float(floor)
        for light, channels in data.get("keeps", {}).items():
            if light in self.lights:
                self.lights[light].keeps = set(channels)
        now = dt_util.utcnow()
        for name, saved in data.get("zones", {}).items():
            zone_state = self.zones.get(name)
            if zone_state is None:
                continue
            zone_state.enabled = bool(saved.get("enabled", True))
            override = saved.get("override")
            if not override:
                continue
            expires = override.get("expires")
            expires_at = dt_util.parse_datetime(expires) if expires else None
            if expires_at is not None and expires_at <= now:
                continue
            adjustment = Adjustment.from_dict(override)
            try:
                zone_state.zone.check(adjustment)
            except vol.Invalid as err:
                _LOGGER.warning("Dropping saved override of %s: %s", name, err)
                continue
            self._set_override(zone_state, adjustment, expires_at)

    @callback
    def _save(self) -> None:
        self._store.async_delay_save(self._data_to_save, STORAGE_SAVE_DELAY)

    @callback
    def _data_to_save(self) -> dict[str, Any]:
        zones: dict[str, Any] = {}
        for name, zone_state in self.zones.items():
            saved: dict[str, Any] = {"enabled": zone_state.enabled}
            if zone_state.override is not None:
                saved["override"] = {
                    **zone_state.override.as_dict(),
                    "expires": (
                        zone_state.override_expires.isoformat()
                        if zone_state.override_expires
                        else None
                    ),
                }
            zones[name] = saved
        floors = {light: t.floor for light, t in self.lights.items() if t.floor is not None}
        keeps = {light: sorted(t.keeps) for light, t in self.lights.items() if t.keeps}
        return {"night": self.night, "zones": zones, "floors": floors, "keeps": keeps}

    async def async_start(self) -> None:
        """Subscribe to changes and bring every light in line."""
        self._track_states()
        self._unsubs.append(
            async_track_time_interval(
                self.hass, self._async_interval, UPDATE_INTERVAL, name="hcl update"
            )
        )
        self._started = True
        await self._async_initial_sync()

    @callback
    def _track_states(self) -> None:
        for unsub in self._state_unsubs:
            unsub()
        self._state_unsubs = [
            async_track_state_change_event(self.hass, list(entities), action)
            for entities, action in (
                (self.lights, self._on_light_state),
                (self._extra_owner, self._on_extra_state),
            )
            if entities
        ]

    @callback
    def async_stop(self) -> None:
        """Stop all timers and listeners."""
        for unsub in [*self._unsubs, *self._state_unsubs]:
            unsub()
        self._unsubs.clear()
        self._state_unsubs.clear()
        for tracker in self.lights.values():
            self._cancel(tracker)
        for zone_state in self.zones.values():
            self._cancel_zone(zone_state)
        self._started = False

    async def async_save_now(self) -> None:
        """Write pending changes of switches and overrides to disk."""
        await self._store.async_save(self._data_to_save())

    @callback
    def async_add_listener(self, listener: Callable[[], None]) -> CALLBACK_TYPE:
        """Call ``listener`` whenever a mode or a zone changes."""
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener)

    @callback
    def _notify(self) -> None:
        for listener in list(self._listeners):
            listener()

    # --- contexts -----------------------------------------------------------------

    def new_context(self) -> Context:
        """Return a context for a call HCL makes."""
        context = Context()
        self._own_contexts.append(context.id)
        return context

    def is_own(self, context: Context | None) -> bool:
        """Whether ``context`` belongs to a call HCL made."""
        return context is not None and context.id in self._own_contexts

    # --- zone control (used by entities and services) -------------------------

    def adjustment(self, zone_name: str) -> Adjustment | None:
        """Return what changes a zone's curve now: night mode, then override."""
        zone_state = self.zones[zone_name]
        adjustment = zone_state.zone.night if self.night else None
        if zone_state.override is not None:
            adjustment = (adjustment or Adjustment()).then(zone_state.override)
        return adjustment

    def night_active(self, zone_name: str) -> bool:
        """Whether night mode changes this zone now."""
        return self.night and self.zones[zone_name].zone.night is not None

    def target(self, zone_name: str, when: dt.datetime | None = None) -> dict[str, float]:
        """Return a zone's values now (or at ``when``), with night mode and override."""
        zone_state = self.zones[zone_name]
        return zone_state.zone.target(when or dt_util.now(), self.adjustment(zone_name))

    async def async_set_enabled(self, zone_name: str, enabled: bool) -> None:
        """Switch HCL for a zone on or off."""
        zone_state = self.zones[zone_name]
        if zone_state.enabled == enabled:
            return
        zone_state.enabled = enabled
        self._save()
        self._notify()
        if enabled:
            await self._async_update_zone(zone_name, force=True)

    async def async_set_night(self, night: bool) -> None:
        """Switch night mode on or off for all zones that define it."""
        if self.night == night:
            return
        self.night = night
        self._save()
        self._notify()
        jobs = []
        for name, zone_state in self.zones.items():
            if zone_state.zone.night is not None:
                jobs.extend(self._zone_jobs(name, force=True))
        if jobs:
            await asyncio.gather(*jobs)

    async def async_set_override(
        self,
        zone_name: str,
        adjustment: Adjustment,
        *,
        duration: dt.timedelta | None = None,
        reset_manual: bool = False,
    ) -> None:
        """Change a zone's values until cleared or ``duration`` is over."""
        zone_state = self.zones[zone_name]
        zone_state.zone.check(adjustment)
        expires = dt_util.utcnow() + duration if duration else None
        self._set_override(zone_state, adjustment, expires)
        self._save()
        if reset_manual:
            self._reset_manual(zone_state)
        self._notify()
        await self._async_update_zone(zone_name, force=True)

    async def async_clear_override(self, zone_name: str) -> None:
        """Let a zone follow its curve again."""
        zone_state = self.zones[zone_name]
        if zone_state.override is None:
            return
        self._set_override(zone_state, None, None)
        self._save()
        self._notify()
        await self._async_update_zone(zone_name, force=True)

    @callback
    def _set_override(
        self,
        zone_state: ZoneState,
        adjustment: Adjustment | None,
        expires: dt.datetime | None,
    ) -> None:
        if zone_state.override_unsub:
            zone_state.override_unsub()
            zone_state.override_unsub = None
        zone_state.override = adjustment
        zone_state.override_expires = expires if adjustment is not None else None
        if adjustment is not None and expires is not None:
            name = zone_state.zone.name

            async def expire(_now: dt.datetime) -> None:
                zone_state.override_unsub = None
                _LOGGER.debug("%s: override expired", name)
                await self.async_clear_override(name)

            zone_state.override_unsub = async_track_point_in_utc_time(self.hass, expire, expires)

    async def async_reset_manual(self, zone_name: str) -> None:
        """Let a zone's manually changed lights follow the curve again."""
        self._reset_manual(self.zones[zone_name])
        self._notify()
        await self._async_update_zone(zone_name, force=True)

    @callback
    def _reset_manual(self, zone_state: ZoneState) -> None:
        zone_state.extra_manual = False
        for tracker in self._zone_trackers(zone_state.zone.name):
            if tracker.mode == Mode.MANUAL:
                tracker.mode = Mode.ADAPTIVE
                tracker.expected = None

    # --- updates --------------------------------------------------------------------

    async def _async_interval(self, _now: dt.datetime) -> None:
        await self.async_update()

    async def async_update(self) -> None:
        """Send the current curve values wherever they changed enough."""
        jobs: list[Coroutine[Any, Any, None]] = []
        for name in self.zones:
            jobs.extend(self._zone_jobs(name, force=False))
        if jobs:
            await asyncio.gather(*jobs)
        self._notify()  # targets moved

    async def _async_update_zone(self, zone_name: str, *, force: bool) -> None:
        jobs = self._zone_jobs(zone_name, force=force)
        if jobs:
            await asyncio.gather(*jobs)

    def _zone_trackers(self, zone_name: str) -> list[LightTracker]:
        return [t for t in self.lights.values() if t.zone.name == zone_name]

    def _zone_jobs(self, zone_name: str, *, force: bool) -> list[Coroutine[Any, Any, None]]:
        zone_state = self.zones[zone_name]
        if not zone_state.enabled:
            return []
        now_utc = dt_util.utcnow()
        values = self.target(zone_name)
        jobs: list[Coroutine[Any, Any, None]] = []
        for tracker in self._zone_trackers(zone_name):
            if tracker.mode in (Mode.MANUAL, Mode.UNAVAILABLE):
                continue
            if tracker.entity_id in self.previewing:
                continue
            if not force and tracker.settle_until is not None and now_utc < tracker.settle_until:
                continue
            channels = tracker.prewrite if tracker.mode == Mode.OFF else None
            if channels is not None and not channels:
                continue
            state = self.hass.states.get(tracker.entity_id)
            new_expected = payload_values(light_payload(state, values, channels))
            if not new_expected:
                continue
            if not force and not differs(tracker.expected, new_expected, MIN_CHANGE):
                continue
            transition = ADAPT_TRANSITION if tracker.mode == Mode.ADAPTIVE else None
            jobs.append(self._async_send(tracker, values, transition=transition, channels=channels))
        if zone_state.zone.extra:
            jobs.append(self.async_apply_extras(zone_name, force=force))
        return jobs

    async def _async_send(
        self,
        tracker: LightTracker,
        values: dict[str, float],
        *,
        transition: float | None = None,
        channels: frozenset[str] | None = None,
    ) -> None:
        state = self.hass.states.get(tracker.entity_id)
        payload = light_payload(state, values, channels)
        if not payload:
            return
        data: dict[str, Any] = {ATTR_ENTITY_ID: tracker.entity_id, **payload}
        features = state.attributes.get(ATTR_SUPPORTED_FEATURES, 0) if state else 0
        if transition and features & _TRANSITION_FEATURE:
            data["transition"] = transition
        _LOGGER.debug("%s: %s %s", tracker.entity_id, tracker.mode, data)
        try:
            await self.hass.services.async_call(
                "light", "turn_on", data, blocking=True, context=self.new_context()
            )
        except HomeAssistantError as err:
            # expected stays as it was, so the next update tries again
            _LOGGER.warning("Could not update %s: %s", tracker.entity_id, err)
        else:
            tracker.expected = payload_values(payload)
            tracker.reached = light_values(state)
            self._note_reached(tracker)

    @callback
    def _note_reached(self, tracker: LightTracker) -> None:
        """Remember that the light got to where HCL sent it."""
        actual = light_values(self.hass.states.get(tracker.entity_id))
        for channel, value in (tracker.expected or {}).items():
            if channel in actual and abs(actual[channel] - value) <= TOLERANCE[channel]:
                tracker.reached[channel] = actual[channel]

    # --- extra channels -------------------------------------------------------------

    async def async_apply_extras(self, zone_name: str, *, force: bool = False) -> None:
        """Write the zone's extra channels (such as a dual-head ratio)."""
        zone_state = self.zones[zone_name]
        zone = zone_state.zone
        if not zone.extra or not zone_state.enabled or zone_state.extra_manual:
            return
        if (
            not force
            and zone_state.extra_settle_until is not None
            and dt_util.utcnow() < zone_state.extra_settle_until
        ):
            return
        any_on = any(
            (state := self.hass.states.get(light)) is not None and state.state == STATE_ON
            for light in zone.lights
        )
        if not (any_on or zone.extra_when_off or force):
            return
        values = self.target(zone_name)
        for channel, entities in zone.extra.items():
            value = float(values[channel])
            old = zone_state.extra_sent.get(channel)
            if not force and old is not None and abs(old - value) < MIN_CHANGE_EXTRA:
                continue
            results = await asyncio.gather(
                *(self._async_set_number(zone_state, entity_id, value) for entity_id in entities)
            )
            if all(results):
                zone_state.extra_sent[channel] = value

    async def _async_set_number(self, zone_state: ZoneState, entity_id: str, value: float) -> bool:
        """Write ``value`` (rounded and clamped) to a number; return whether it worked."""
        state = self.hass.states.get(entity_id)
        if state is None or state.state in _GONE:
            return False
        step = state.attributes.get("step") or 1
        value = round(value / step) * step
        if (low := state.attributes.get("min")) is not None:
            value = max(value, low)
        if (high := state.attributes.get("max")) is not None:
            value = min(value, high)
        domain = entity_id.split(".", 1)[0]
        try:
            await self.hass.services.async_call(
                domain,
                "set_value",
                {ATTR_ENTITY_ID: entity_id, "value": value},
                blocking=True,
                context=self.new_context(),
            )
        except HomeAssistantError as err:
            _LOGGER.warning("Could not set %s: %s", entity_id, err)
            return False
        zone_state.extra_expected[entity_id] = value
        return True

    @callback
    def _on_extra_state(self, event: Event[EventStateChangedData]) -> None:
        zone_name, _channel = self._extra_owner[event.data["entity_id"]]
        zone_state = self.zones[zone_name]
        if zone_state.extra_manual or not zone_state.extra_expected:
            return
        if zone_state.extra_verify_unsub:
            zone_state.extra_verify_unsub()
        zone_state.extra_settle_until = dt_util.utcnow() + SETTLE_TIME
        zone_state.extra_verify_unsub = async_call_later(
            self.hass, SETTLE_TIME, callback(lambda _now: self._verify_extras(zone_name))
        )

    @callback
    def _verify_extras(self, zone_name: str) -> None:
        zone_state = self.zones[zone_name]
        zone_state.extra_verify_unsub = None
        zone_state.extra_settle_until = None
        for channel, entities in zone_state.zone.extra.items():
            for entity_id in entities:
                expected = zone_state.extra_expected.get(entity_id)
                if expected is None:
                    continue
                state = self.hass.states.get(entity_id)
                if state is None or state.state in _GONE:
                    continue
                try:
                    actual = float(state.state)
                except ValueError:
                    continue
                if abs(actual - expected) > TOLERANCE_EXTRA:
                    _LOGGER.info(
                        "%s: %s changed by hand, leaving %s alone until the lights are off",
                        zone_name,
                        entity_id,
                        channel,
                    )
                    zone_state.extra_manual = True
                    self._notify()
                    return

    # --- preview ----------------------------------------------------------------

    @callback
    def begin_preview(self, entity_id: str) -> None:
        """Leave a light to the editor's preview."""
        self.previewing.add(entity_id)
        if (tracker := self.lights.get(entity_id)) is not None:
            self._cancel(tracker)

    @callback
    def end_preview(self, entity_id: str) -> None:
        """Take a light back that the preview put back itself."""
        self.previewing.discard(entity_id)

    async def async_resume(self, entity_id: str) -> bool:
        """Put a light that is on back on its curve; False if HCL does not control it now."""
        tracker = self.lights.get(entity_id)
        if (
            tracker is None
            or tracker.mode != Mode.ADAPTIVE
            or not self.zones[tracker.zone.name].enabled
        ):
            return False
        self.previewing.discard(entity_id)
        await self._async_send(tracker, self.target(tracker.zone.name))
        self._schedule_verify(tracker)
        return True

    # --- light state ------------------------------------------------------------

    @callback
    def _cancel(self, tracker: LightTracker) -> None:
        if tracker.verify_unsub:
            tracker.verify_unsub()
            tracker.verify_unsub = None
        if tracker.prewrite_unsub:
            tracker.prewrite_unsub()
            tracker.prewrite_unsub = None
        if tracker.recall_unsub:
            tracker.recall_unsub()
            tracker.recall_unsub = None
        tracker.settle_until = None

    @callback
    def _schedule_verify(self, tracker: LightTracker) -> None:
        if tracker.verify_unsub:
            tracker.verify_unsub()
        tracker.settle_until = dt_util.utcnow() + SETTLE_TIME
        tracker.verify_unsub = async_call_later(
            self.hass, SETTLE_TIME, callback(lambda _now: self._verify(tracker))
        )

    @callback
    def _verify(self, tracker: LightTracker) -> None:
        """Compare a settled light with what HCL sent last."""
        tracker.verify_unsub = None
        tracker.settle_until = None
        if tracker.mode != Mode.ADAPTIVE or tracker.expected is None:
            return
        if not self.zones[tracker.zone.name].enabled:
            return
        state = self.hass.states.get(tracker.entity_id)
        if state is None or state.state != STATE_ON:
            return
        actual_values = light_values(state)
        before_off, tracker.before_off = tracker.before_off, {}
        self._note_kept(tracker, before_off, actual_values)
        reached = tracker.reached
        found = deviation(tracker.expected, actual_values, tracker.reached)
        if found is not None and self._stopped_at_floor(tracker, actual_values):
            limited = {**tracker.expected, BRIGHTNESS: actual_values[BRIGHTNESS]}
            found = deviation(limited, actual_values, tracker.reached)
        if found is None:
            tracker.reached = actual_values
            brightness = actual_values.get(BRIGHTNESS)
            if (
                brightness is not None
                and brightness > tracker.expected.get(BRIGHTNESS, 100) + TOLERANCE[BRIGHTNESS]
                and brightness <= FLOOR_MAX
                and abs(brightness - reached.get(BRIGHTNESS, 100)) <= FLOOR_MATCH
                and tracker.floor is None
            ):
                self._learn_floor(tracker, brightness)  # sent lower, did not move
            if brightness is not None:
                tracker.darkest = min(tracker.darkest, brightness)
            if tracker.floor is not None and tracker.darkest < tracker.floor - FLOOR_MATCH:
                tracker.floor = None  # it does go lower
                self._save()
        else:
            channel, actual, expected = found
            _LOGGER.info(
                "%s changed by hand (%s %s instead of %.0f), leaving it alone until it is off",
                tracker.entity_id,
                channel,
                "not set" if actual is None else f"{actual:.0f}",
                expected,
            )
            tracker.mode = Mode.MANUAL
            self._notify()

    @callback
    def _stopped_at_floor(self, tracker: LightTracker, actual: dict[str, float]) -> bool:
        """Whether a light that came on too bright just cannot go lower.

        A gateway or driver with a minimum shows that instead of the 1 % it was
        given. Someone dimming right after switching on looks the same, so the
        same low value must show at two switch-ons before it counts.
        """
        expected = (tracker.expected or {}).get(BRIGHTNESS)
        brightness = actual.get(BRIGHTNESS)
        if (
            expected is None
            or brightness is None
            or BRIGHTNESS in tracker.reached  # it has been on for a while
            or not expected < brightness <= FLOOR_MAX
            or brightness > tracker.darkest + FLOOR_MATCH  # it can be darker
        ):
            return False
        if tracker.floor is not None and abs(brightness - tracker.floor) <= FLOOR_MATCH:
            return True
        if tracker.floor_seen is None or abs(brightness - tracker.floor_seen) > FLOOR_MATCH:
            tracker.floor_seen = brightness
            return False
        self._learn_floor(tracker, brightness)
        return True

    @callback
    def _learn_floor(self, tracker: LightTracker, brightness: float) -> None:
        tracker.floor = brightness
        _LOGGER.info(
            "%s does not get darker than %.0f %%; set that as its lowest brightness",
            tracker.entity_id,
            brightness,
        )
        self._save()

    @callback
    def _note_kept(
        self, tracker: LightTracker, before_off: dict[str, float], actual: dict[str, float]
    ) -> None:
        """Remember which values a light keeps that are written while it is off."""
        for channel, value in (tracker.expected or {}).items():
            if (
                channel not in tracker.keeps
                and channel in before_off
                and channel in actual
                and abs(before_off[channel] - value) > TOLERANCE[channel]
                and abs(actual[channel] - value) <= TOLERANCE[channel]
            ):
                tracker.keeps.add(channel)
                self._save()

    @callback
    def _adopt(self, tracker: LightTracker, state: State) -> None:
        """Take over a light whose history is unknown (start-up, reconnect)."""
        if state.state == STATE_OFF:
            tracker.mode = Mode.OFF
            if tracker.prewrite:
                self._schedule_prewrite(tracker, delay=None)
            return
        # The curve went on while Home Assistant was down: the light follows it
        # if it is where the curve was at some point in the last ADOPT_WINDOW.
        now = dt_util.now()
        steps = int(ADOPT_WINDOW / ADOPT_STEP)
        samples = [
            payload_values(
                light_payload(state, self.target(tracker.zone.name, now - k * ADOPT_STEP))
            )
            for k in range(steps + 1)
        ]
        actual = light_values(state)
        close = True
        for channel in samples[0]:
            if channel not in actual:
                close = channel != KELVIN  # set to a colour
            else:
                low = min(sample[channel] for sample in samples) - TOLERANCE[channel]
                high = max(sample[channel] for sample in samples) + TOLERANCE[channel]
                if channel == BRIGHTNESS and tracker.floor is not None:
                    high = max(high, tracker.floor + FLOOR_MATCH)
                close = low <= actual[channel] <= high
            if not close:
                break
        tracker.mode = Mode.ADAPTIVE if close else Mode.MANUAL
        # unknown what it got: the next update sends the current values
        tracker.expected = None

    @callback
    def _schedule_prewrite(self, tracker: LightTracker, delay: dt.timedelta | None) -> None:
        if not self.zones[tracker.zone.name].enabled:
            return

        async def prewrite(_now: dt.datetime | None = None) -> None:
            tracker.prewrite_unsub = None
            if tracker.mode != Mode.OFF or not self.zones[tracker.zone.name].enabled:
                return
            values = self.target(tracker.zone.name)
            await self._async_send(tracker, values, channels=tracker.prewrite)

        if tracker.prewrite_unsub:
            tracker.prewrite_unsub()
            tracker.prewrite_unsub = None
        if delay is None:
            self.hass.async_create_task(prewrite(), eager_start=True)
        else:
            tracker.prewrite_unsub = async_call_later(self.hass, delay, prewrite)

    @callback
    def _on_light_state(self, event: Event[EventStateChangedData]) -> None:
        tracker = self.lights.get(event.data["entity_id"])
        if tracker is None:
            return
        old, new = event.data["old_state"], event.data["new_state"]
        if tracker.entity_id in self.previewing:
            was_on = old is not None and old.state == STATE_ON
            if new is not None and (new.state == STATE_ON or not was_on):
                return
            # switched off by someone, or gone: that ends its preview
            self.previewing.discard(tracker.entity_id)

        if new is None or new.state in _GONE:
            self._cancel(tracker)
            if tracker.mode != Mode.UNAVAILABLE:
                tracker.mode = Mode.UNAVAILABLE
                self._notify()
            return

        if old is None or old.state in _GONE:
            self._cancel(tracker)
            self._adopt(tracker, new)
            self._notify()
            return

        if new.state == STATE_OFF:
            if old.state != STATE_OFF:
                tracker.before_off = light_values(old)
                self._switched_off(tracker)
        elif new.state == STATE_ON:
            if old.state != STATE_ON:
                self._switched_on(tracker)
            elif tracker.mode == Mode.ADAPTIVE:
                # an attribute changed
                self._note_reached(tracker)
                self._schedule_verify(tracker)

    @callback
    def _switched_off(self, tracker: LightTracker) -> None:
        zone_state = self.zones[tracker.zone.name]
        self._cancel(tracker)
        tracker.mode = Mode.OFF
        tracker.intercepted_until = None
        tracker.explicit_until = None
        if all(
            (s := self.hass.states.get(light)) is None or s.state != STATE_ON
            for light in zone_state.zone.lights
        ):
            zone_state.extra_manual = False
        if tracker.prewrite:
            self._schedule_prewrite(tracker, PREWRITE_DELAY)
        self._notify()

    @callback
    def _switched_on(self, tracker: LightTracker) -> None:
        zone_state = self.zones[tracker.zone.name]
        now = dt_util.utcnow()
        # back on before the next values were written: it has its old ones
        unwritten = tracker.prewrite_unsub is not None
        self._cancel(tracker)
        explicit = tracker.explicit_until is not None and now < tracker.explicit_until
        intercepted = tracker.intercepted_until is not None and now < tracker.intercepted_until
        tracker.explicit_until = None
        tracker.intercepted_until = None
        tracker.reached = {}
        if explicit:
            tracker.mode = Mode.MANUAL
            self._notify()
            return
        tracker.mode = Mode.ADAPTIVE
        values = self.target(tracker.zone.name)
        needed = set(payload_values(light_payload(self.hass.states.get(tracker.entity_id), values)))
        if intercepted or (needed <= tracker.prewrite and not unwritten):
            # switched on with HCL's values
            self._schedule_verify(tracker)
            if not intercepted and tracker.before_off:
                tracker.recall_unsub = async_call_later(
                    self.hass, RECALL_CHECK_DELAY, partial(self._correct_recalled, tracker)
                )
        elif zone_state.enabled:
            # switched on with values HCL could not set beforehand: correct it now
            tracker.expected = None
            tracker.before_off = {}
            tracker.settle_until = now + SETTLE_TIME
            self.hass.async_create_task(
                self._async_send(tracker, values, transition=EXTERNAL_ON_TRANSITION),
                eager_start=True,
            )
        self._notify()

    async def _correct_recalled(self, tracker: LightTracker, _now: dt.datetime) -> None:
        """Correct a light that came on with its old values.

        Some gateways return to what the light showed before it was switched
        off, whatever they got while it was off. Any other value may be from
        someone dimming right now and is left alone. So is a light that is known
        to keep what it gets while off: then a scene has set the same as before.
        """
        tracker.recall_unsub = None
        state = self.hass.states.get(tracker.entity_id)
        expected = tracker.expected
        if (
            tracker.mode != Mode.ADAPTIVE
            or tracker.entity_id in self.previewing
            or not self.zones[tracker.zone.name].enabled
            or not expected
        ):
            return
        actual = light_values(state)
        wrong = {
            channel: value
            for channel, value in actual.items()
            if channel in expected and abs(value - expected[channel]) > TOLERANCE[channel]
        }
        if not wrong or any(
            channel not in tracker.before_off
            or channel in tracker.keeps
            or abs(value - tracker.before_off[channel]) > RECALL_MATCH[channel]
            for channel, value in wrong.items()
        ):
            return
        # as dark as before may just be the light's minimum
        minimum = (
            set(wrong) == {BRIGHTNESS} and expected[BRIGHTNESS] < wrong[BRIGHTNESS] <= FLOOR_MAX
        )
        if not tracker.recall_warned and not minimum:
            tracker.recall_warned = True
            _LOGGER.warning(
                "%s came on with its values from before it was switched off (%s) instead of those "
                "written while it was off; correcting it. Check the switch-on settings of its "
                "gateway",
                tracker.entity_id,
                ", ".join(sorted(wrong)),
            )
        tracker.before_off = {}
        await self._async_send(tracker, self.target(tracker.zone.name))
        self._schedule_verify(tracker)

    async def _async_initial_sync(self) -> None:
        for tracker in self.lights.values():
            state = self.hass.states.get(tracker.entity_id)
            if state is None or state.state in _GONE:
                tracker.mode = Mode.UNAVAILABLE
                continue
            self._adopt(tracker, state)
        self._notify()
        jobs = [self.async_apply_extras(name) for name, zs in self.zones.items() if zs.zone.extra]
        if jobs:
            await asyncio.gather(*jobs)
