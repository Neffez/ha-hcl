"""The editor's page in Home Assistant's sidebar."""

from __future__ import annotations

import hashlib
from pathlib import Path

from homeassistant.components import frontend
from homeassistant.components.http import StaticPathConfig
from homeassistant.components.panel_custom import async_register_panel
from homeassistant.core import HomeAssistant, callback
from homeassistant.util.hass_dict import HassKey

from .const import DOMAIN

FOLDER = Path(__file__).parent / "frontend"
_BASE_URL: HassKey[str] = HassKey(f"{DOMAIN}_panel_url")


def _content_hash() -> str:
    digest = hashlib.sha256()
    for path in sorted(FOLDER.glob("*.js")):
        digest.update(path.read_bytes())
    return digest.hexdigest()[:12]


async def async_register(hass: HomeAssistant) -> None:
    """Serve the editor and show it in the sidebar."""
    if _BASE_URL not in hass.data:
        # The files' hash is part of the path, so browsers never mix versions.
        # Static paths cannot be removed again; one per start is enough.
        url = f"/{DOMAIN}_static/{await hass.async_add_executor_job(_content_hash)}"
        await hass.http.async_register_static_paths([StaticPathConfig(url, str(FOLDER), True)])
        hass.data[_BASE_URL] = url
    await async_register_panel(
        hass,
        frontend_url_path=DOMAIN,
        webcomponent_name="hcl-panel",
        sidebar_title="HCL",
        sidebar_icon="mdi:sun-clock",
        module_url=f"{hass.data[_BASE_URL]}/panel.js",
        require_admin=True,
    )


@callback
def async_unregister(hass: HomeAssistant) -> None:
    """Remove the editor from the sidebar."""
    frontend.async_remove_panel(hass, DOMAIN, warn_if_unknown=False)
