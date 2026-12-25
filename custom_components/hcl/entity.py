"""Base entity: a view on the controller, refreshed whenever it changes."""

from __future__ import annotations

from collections.abc import Callable, Mapping

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .controller import HclController
from .runtime import HclConfigEntry


class HclEntity(Entity):
    """An HCL entity; its state is read from the controller."""

    _attr_should_poll = False

    def __init__(self, controller: HclController, unique_id: str) -> None:
        """Create the entity."""
        self.controller = controller
        self._attr_unique_id = unique_id

    async def async_added_to_hass(self) -> None:
        """Follow the controller."""
        self.async_on_remove(self.controller.async_add_listener(self.async_write_ha_state))


@callback
def async_sync_entities(
    hass: HomeAssistant,
    entry: HclConfigEntry,
    domain: str,
    add_entities: AddConfigEntryEntitiesCallback,
    wanted: Callable[[], Mapping[str, Callable[[], HclEntity]]],
) -> None:
    """Keep a platform's entities in line with the zones.

    ``wanted`` returns a factory per unique id. It is asked again whenever the
    zones change; entities that are no longer wanted are removed for good.
    """
    present: set[str] = set()

    @callback
    def sync() -> None:
        factories = wanted()
        registry = er.async_get(hass)
        for known in er.async_entries_for_config_entry(registry, entry.entry_id):
            if known.domain == domain and known.unique_id not in factories:
                registry.async_remove(known.entity_id)
        present.intersection_update(factories)
        new = [unique_id for unique_id in factories if unique_id not in present]
        present.update(new)
        add_entities([factories[unique_id]() for unique_id in new])

    sync()
    entry.async_on_unload(entry.runtime_data.controller.async_add_zones_listener(sync))
