"""Give lights without a buffer their values in the call that switches them on.

Hue or WiZ lights (and KNX actuators that switch on with a brightness value)
cannot take values while they are off. So HCL wraps the
``light.turn_on`` and ``light.toggle`` services: when a call would switch on
such a light without saying how, HCL adds the zone's current brightness and
colour temperature (and sets its extra channels first). A call that sets
brightness or colour itself is left as it is, and the light counts as changed
by hand until it is off.

Home Assistant has no public API for this; like Adaptive Lighting, HCL
replaces the registered service handler and calls the original one.
"""

from __future__ import annotations

import asyncio
import copy
import inspect
import logging
from collections.abc import Callable, Coroutine
from typing import Any

from homeassistant.const import ATTR_ENTITY_ID, STATE_OFF
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import Unauthorized
from homeassistant.helpers.target import TargetSelection, async_extract_referenced_entity_ids
from homeassistant.util import dt as dt_util
from homeassistant.util.read_only_dict import ReadOnlyDict

from .const import EXPLICIT_LIGHT_KEYS, INTERCEPT_WINDOW
from .controller import HclController, light_payload, payload_values

_LOGGER = logging.getLogger(__name__)

LIGHT = "light"
SERVICES = ("turn_on", "toggle")
_PARAMS = "params"  # where light's schema puts everything but the target
_TARGET_KEYS = frozenset({ATTR_ENTITY_ID, "device_id", "area_id", "floor_id", "label_id"})


class TurnOnInterceptor:
    """Wraps light.turn_on and light.toggle."""

    def __init__(self, hass: HomeAssistant, controller: HclController) -> None:
        """Create the interceptor; ``install`` activates it."""
        self.hass = hass
        self.controller = controller
        self._originals: dict[str, Any] = {}

    def install(self) -> None:
        """Replace the light services with HCL's proxies."""
        registered = self.hass.services._services
        for service in SERVICES:
            original = registered.get(LIGHT, {}).get(service)
            if original is None:
                _LOGGER.warning("light.%s is not registered; Hue/WiZ lights get no values", service)
                continue
            self._originals[service] = original
            self.hass.services.async_register(
                LIGHT, service, self._make_proxy(service), original.schema
            )

    def remove(self) -> None:
        """Put the original services back."""
        for service, original in self._originals.items():
            self.hass.services.async_register(LIGHT, service, original.job.target, original.schema)
        self._originals.clear()

    def _make_proxy(self, service: str) -> Callable[[ServiceCall], Coroutine[Any, Any, None]]:
        async def proxy(call: ServiceCall) -> None:
            dispatches: list[Coroutine[Any, Any, None]] | None = None
            if not self.controller.is_own(call.context):
                try:
                    dispatches = self._plan(service, call)
                except Unauthorized:
                    raise
                except Exception:
                    _LOGGER.exception("HCL could not handle light.%s %s", service, call.data)
            if not dispatches:
                await self._dispatch(service, call)
                return
            results = await asyncio.gather(*dispatches, return_exceptions=True)
            for result in results:
                if isinstance(result, BaseException):
                    raise result

        return proxy

    async def _dispatch(self, service: str, call: ServiceCall) -> None:
        result = self._originals[service].job.target(call)
        if inspect.isawaitable(result):
            await result

    def _plan(self, service: str, call: ServiceCall) -> list[Coroutine[Any, Any, None]] | None:
        """Return the calls to make instead of ``call``, or None to pass it on."""
        selected = async_extract_referenced_entity_ids(self.hass, TargetSelection(call.data))
        targets = {
            entity_id
            for entity_id in selected.referenced | selected.indirectly_referenced
            if entity_id.startswith(f"{LIGHT}.")
        }
        trackers = {
            entity_id: tracker
            for entity_id in targets
            if (tracker := self.controller.lights.get(entity_id)) is not None
        }
        if not trackers:
            return None

        def is_off(entity_id: str) -> bool:
            state = self.hass.states.get(entity_id)
            return state is not None and state.state == STATE_OFF

        now = dt_util.utcnow()
        if EXPLICIT_LIGHT_KEYS & _params(call).keys():
            # someone chose the values: respect them until the light is off
            for entity_id, tracker in trackers.items():
                if is_off(entity_id):
                    tracker.explicit_until = now + INTERCEPT_WINDOW
            return None

        managed = [
            entity_id
            for entity_id, tracker in trackers.items()
            if not tracker.prewrite  # buffered lights switch on with their own values
            and self.controller.zones[tracker.zone.name].enabled
            and is_off(entity_id)
        ]
        if not managed:
            return None

        base = {key: value for key, value in call.data.items() if key not in _TARGET_KEYS}
        nested = _PARAMS in base
        groups: dict[tuple[str, tuple[tuple[str, int], ...]], list[str]] = {}
        before: dict[str, dict[str, float] | None] = {}
        for entity_id in sorted(managed):
            tracker = trackers[entity_id]
            values = self.controller.target(tracker.zone.name)
            payload = light_payload(self.hass.states.get(entity_id), values)
            before[entity_id] = tracker.expected
            tracker.expected = payload_values(payload) or None
            tracker.intercepted_until = now + INTERCEPT_WINDOW
            key = (tracker.zone.name, tuple(sorted(payload.items())))
            groups.setdefault(key, []).append(entity_id)

        dispatches: list[Coroutine[Any, Any, None]] = []
        for (zone_name, payload), entity_ids in groups.items():
            if nested:
                data = {**base, _PARAMS: {**base[_PARAMS], **dict(payload)}}
            else:
                data = {**base, **dict(payload)}
            data[ATTR_ENTITY_ID] = entity_ids
            rollback = {entity_id: before[entity_id] for entity_id in entity_ids}
            dispatches.append(self._turn_on_zone(zone_name, self._copy(call, data), rollback))

        rest = sorted(targets - set(managed))
        if rest:
            rest_call = self._copy(call, {**base, ATTR_ENTITY_ID: rest})
            dispatches.append(self._dispatch(service, rest_call))
        _LOGGER.debug(
            "light.%s %s -> %s zone call(s), rest %s", service, targets, len(groups), rest
        )
        return dispatches

    async def _turn_on_zone(
        self,
        zone_name: str,
        call: ServiceCall,
        rollback: dict[str, dict[str, float] | None],
    ) -> None:
        await self.controller.async_apply_extras(zone_name, force=True)
        try:
            await self._dispatch("turn_on", call)
        except Exception:
            # the lights did not get the values
            for entity_id, expected in rollback.items():
                tracker = self.controller.lights[entity_id]
                tracker.expected = expected
                tracker.intercepted_until = None
            raise

    @staticmethod
    def _copy(call: ServiceCall, data: dict[str, Any]) -> ServiceCall:
        new = copy.copy(call)
        new.data = ReadOnlyDict(data)
        return new


def _params(call: ServiceCall) -> dict[str, Any]:
    """Return the light parameters of a call, wherever the schema put them."""
    params = call.data.get(_PARAMS)
    return params if isinstance(params, dict) else dict(call.data)
