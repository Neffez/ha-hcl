"""Base entity: a view on the controller, refreshed whenever it changes."""

from __future__ import annotations

from homeassistant.helpers.entity import Entity

from .controller import HclController


class HclEntity(Entity):
    """An HCL entity; its state is read from the controller."""

    _attr_should_poll = False

    def __init__(self, controller: HclController, unique_id: str, name: str) -> None:
        """Create the entity."""
        self.controller = controller
        self._attr_unique_id = unique_id
        self._attr_name = name

    async def async_added_to_hass(self) -> None:
        """Follow the controller."""
        self.async_on_remove(self.controller.async_add_listener(self.async_write_ha_state))


def title(slug: str) -> str:
    """Turn a zone slug into a display name."""
    return slug.replace("_", " ").title()
