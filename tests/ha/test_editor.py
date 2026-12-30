"""The editor's side: page, WebSocket commands, saving while running, preview."""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import pytest
from homeassistant.config_entries import SOURCE_USER, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError

from custom_components.hcl.const import DOMAIN
from custom_components.hcl.controller import Mode
from custom_components.hcl.store import check

from .conftest import Lights, advance, hcl_config, setup_entry, setup_hcl


class Editor:
    """Sends the editor's commands."""

    def __init__(self, client: Any) -> None:
        """Use a WebSocket client."""
        self.client = client
        self.revision = ""

    async def send(self, command: str, **data: Any) -> dict[str, Any]:
        """Send a command and return the whole answer."""
        await self.client.send_json_auto_id({"type": f"hcl/{command}", **data})
        return await self.client.receive_json()

    async def get(self) -> dict[str, Any]:
        """Read the configuration."""
        answer = await self.send("config/get")
        assert answer["success"]
        self.revision = answer["result"]["revision"]
        return answer["result"]

    async def save(self, config: dict[str, Any]) -> dict[str, Any]:
        """Save a configuration."""
        answer = await self.send("config/save", config=config, revision=self.revision)
        if answer["success"]:
            self.revision = answer["result"]["revision"]
        return answer


@pytest.fixture
async def editor(hass: HomeAssistant, lights: Lights, hass_ws_client: Any) -> Editor:
    """Set up HCL and connect an administrator."""
    await setup_hcl(hass)
    found = Editor(await hass_ws_client(hass))
    await found.get()
    return found


def controller(hass: HomeAssistant) -> Any:
    """Return the running controller."""
    return hass.config_entries.async_entries(DOMAIN)[0].runtime_data.controller


# --- set-up and page ---------------------------------------------------------------


async def test_config_flow(hass: HomeAssistant, lights: Lights) -> None:
    """HCL is added from the integrations page, once, and starts empty."""
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert controller(hass).zones == {}
    again = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert again["type"] is FlowResultType.ABORT


async def test_page(hass: HomeAssistant, lights: Lights, hass_client: Any) -> None:
    """The page is in the sidebar for administrators and its files are served."""
    entry = await setup_entry(hass)
    page = hass.data["frontend_panels"][DOMAIN]
    assert page.require_admin
    url = page.config["_panel_custom"]["module_url"]
    client = await hass_client()
    assert (await client.get(url)).status == 200
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert entry.state is ConfigEntryState.NOT_LOADED
    assert DOMAIN not in hass.data["frontend_panels"]
    # the light services are the original ones again
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert DOMAIN in hass.data["frontend_panels"]


async def test_admin_only(
    hass: HomeAssistant, lights: Lights, hass_ws_client: Any, hass_read_only_access_token: str
) -> None:
    """Others can neither read nor change anything."""
    await setup_hcl(hass)
    other = Editor(await hass_ws_client(hass, hass_read_only_access_token))
    for command, data in (
        ("config/get", {}),
        ("config/save", {"config": {}, "revision": ""}),
        ("config/parse", {"text": ""}),
        ("preview", {"lights": ["light.lamp"], "values": {}}),
        ("preview/stop", {}),
    ):
        answer = await other.send(command, **data)
        assert answer["error"]["code"] == "unauthorized", command


# --- reading and saving ----------------------------------------------------------------


async def test_get(editor: Editor) -> None:
    """The editor gets the configuration and the year's sun times."""
    result = await editor.get()
    assert result["config"] == check(hcl_config())
    assert result["error"] is None
    assert result["today"] == "2026-06-21"
    assert [len(days) for days in result["sun"].values()] == [365] * 3
    midsummer = {name: days[171] for name, days in result["sun"].items()}
    assert midsummer["sunrise"] == pytest.approx(4.7, abs=0.1)
    assert midsummer["sunset"] == pytest.approx(21.55, abs=0.1)


async def test_save_moves_lights(
    hass: HomeAssistant, lights: Lights, freezer: Any, editor: Editor, config_file: Path
) -> None:
    """Saving writes the file and moves lights at once, but not the manual ones."""
    for name in ("kitchen", "hall"):
        lights[name].physical(on=True)
    await hass.async_block_till_done()
    await advance(hass, freezer, 10)
    lights["hall"].physical(brightness=30)
    await hass.async_block_till_done()
    await advance(hass, freezer, 10)
    for light in ("kitchen", "hall", "lamp"):
        lights[light].calls.clear()

    config = hcl_config(kitchen={"brightness": {"curve": "day", "range": [20, 60]}})
    assert (await editor.save(config))["success"]
    await hass.async_block_till_done()
    (sent,) = lights["kitchen"].calls
    assert sent["brightness"] == 153
    assert lights["hall"].calls == []
    assert lights["lamp"].calls == []
    assert controller(hass).lights["light.hall"].mode == Mode.MANUAL
    assert "range: [20, 60]" in config_file.read_text(encoding="utf-8")
    assert hass.states.get("sensor.hcl_kitchen_brightness").state == "60.0"
    # the light reports the new value: that is not a change by hand
    await advance(hass, freezer, 10)
    assert controller(hass).lights["light.kitchen"].mode == Mode.ADAPTIVE


async def test_save_adds_and_removes_zones(
    hass: HomeAssistant, lights: Lights, freezer: Any, editor: Editor
) -> None:
    """A new zone gets its entities and works; a removed one leaves nothing behind."""
    await hass.services.async_call(
        "switch", "turn_off", {"entity_id": "switch.hcl_dining"}, blocking=True
    )
    config = hcl_config(
        stairs={
            "name": "Treppe",
            "lights": ["light.stairs"],
            "brightness": {"curve": "day", "range": [1, 40]},
            "output": "buffer",
        }
    )
    del config["zones"]["kitchen"]
    lights["kitchen"].calls.clear()
    assert (await editor.save(config))["success"]
    await hass.async_block_till_done()
    assert lights["stairs"].calls == [{"brightness": 102}]
    state = hass.states.get("switch.hcl_stairs")
    assert (state.state, state.name) == ("on", "HCL Treppe")
    assert hass.states.get("sensor.hcl_stairs_brightness").state == "40.0"
    assert hass.states.get("sensor.hcl_stairs_kelvin") is None
    assert hass.states.get("switch.hcl_kitchen") is None
    assert hass.states.get("sensor.hcl_kitchen_kelvin") is None
    assert hass.states.get("switch.hcl_dining").state == "off"  # kept

    # the removed zone's lights are free
    lights["kitchen"].physical(on=True)
    await hass.async_block_till_done()
    await advance(hass, freezer, 3600)
    assert lights["kitchen"].calls == []

    # and back again
    assert (await editor.save(hcl_config()))["success"]
    await hass.async_block_till_done()
    assert hass.states.get("switch.hcl_kitchen").state == "on"
    assert hass.states.get("switch.hcl_stairs") is None
    assert lights["kitchen"].calls[-1]["color_temp_kelvin"] < 5000  # follows right away


async def test_save_refuses_mistakes(
    hass: HomeAssistant, lights: Lights, editor: Editor, config_file: Path
) -> None:
    """An invalid configuration changes nothing."""
    before = config_file.read_text(encoding="utf-8")
    config = hcl_config(second={"lights": ["light.lamp"], "brightness": {"curve": "day"}})
    answer = await editor.save(config)
    assert answer["error"]["code"] == "invalid_config"
    assert "light.lamp is in zone dining" in answer["error"]["message"]
    assert config_file.read_text(encoding="utf-8") == before
    assert set(controller(hass).zones) == {"kitchen", "dining"}


async def test_save_conflict(
    hass: HomeAssistant, lights: Lights, editor: Editor, config_file: Path
) -> None:
    """Neither another browser's changes nor hand edits are overwritten."""
    stale = editor.revision
    assert (await editor.save(hcl_config(kitchen={"name": "Eins"})))["success"]
    editor.revision, current = stale, editor.revision
    assert (await editor.save(hcl_config()))["error"]["code"] == "conflict"

    text = config_file.read_text(encoding="utf-8").replace("Eins", "Zwei")
    config_file.write_text(text, encoding="utf-8")
    editor.revision = current
    assert (await editor.save(hcl_config()))["error"]["code"] == "conflict"
    await hass.services.async_call(DOMAIN, "reload", blocking=True)
    assert (await editor.get())["config"]["zones"]["kitchen"]["name"] == "Zwei"
    assert (await editor.save(hcl_config()))["success"]


async def test_broken_file(
    hass: HomeAssistant, lights: Lights, hass_ws_client: Any, config_file: Path
) -> None:
    """A broken file is reported and never overwritten."""
    config_file.write_text("zones: [", encoding="utf-8")
    await setup_entry(hass)
    editor = Editor(await hass_ws_client(hass))
    assert (await editor.get())["error"]
    assert (await editor.save(hcl_config()))["error"]["code"] == "conflict"
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(DOMAIN, "reload", blocking=True)
    assert config_file.read_text(encoding="utf-8") == "zones: ["
    config_file.unlink()
    await hass.services.async_call(DOMAIN, "reload", blocking=True)
    assert (await editor.get())["error"] is None


async def test_parse(editor: Editor) -> None:
    """Pasted YAML is checked and returned, not saved."""
    config = copy.deepcopy(hcl_config())
    answer = await editor.send(
        "config/parse",
        text=(await editor.send("config/parse", text="hcl: {zones: {}}"))["result"]["text"],
    )
    assert answer["result"]["config"]["zones"] == {}
    answer = await editor.send("config/parse", text="zones: {a: {lights: light.x}}")
    assert answer["error"]["code"] == "invalid_config"
    assert (await editor.get())["config"] == check(config)


async def test_parse_and_add(editor: Editor) -> None:
    """Pasted zones are added to what the editor has, saved or not."""
    draft = hcl_config(kitchen={"name": "Ungespeichert"})
    text = "zones: {s: {name: Treppe, lights: light.stairs, brightness: {curve: CURVE}}}"
    answer = await editor.send("config/parse", text=text.replace("CURVE", "day"), add_to=draft)
    result = answer["result"]
    assert (result["added"], result["skipped"]) == (["Treppe"], [])
    assert list(result["config"]["zones"]) == ["kitchen", "dining", "s"]
    assert result["config"]["zones"]["kitchen"]["name"] == "Ungespeichert"
    answer = await editor.send("config/parse", text=text.replace("CURVE", "nope"), add_to=draft)
    assert "unknown curve 'nope'" in answer["error"]["message"]


# --- preview -----------------------------------------------------------------------------


EVENING = {"brightness": 20, "kelvin": 3000}
EVENING_DATA = {"brightness": 51, "color_temp_kelvin": 3000}


async def test_preview_on_lights_that_are_off(
    hass: HomeAssistant, lights: Lights, freezer: Any, editor: Editor
) -> None:
    """They come on with the values, and are off with their stored values after."""
    kitchen = lights["kitchen"]
    kitchen.calls.clear()
    answer = await editor.send("preview", lights=["light.kitchen"], values=EVENING)
    assert answer["success"]
    await hass.async_block_till_done()
    assert kitchen.is_on
    assert kitchen.calls == [{}, EVENING_DATA]
    # neither the minute's update nor the check for manual changes interferes
    for _ in range(2):
        await advance(hass, freezer, 20)
        await editor.send("preview", lights=["light.kitchen"], values=EVENING)
    assert kitchen.calls[-1] == EVENING_DATA
    await editor.send("preview/stop")
    await hass.async_block_till_done()
    assert not kitchen.is_on
    await advance(hass, freezer, 3)
    assert kitchen.calls[-1]["brightness"] >= 250  # written while off again
    assert controller(hass).lights["light.kitchen"].mode == Mode.OFF


async def test_preview_on_lights_that_are_on(
    hass: HomeAssistant, lights: Lights, freezer: Any, editor: Editor
) -> None:
    """Adaptive lights return to the curve, manual ones to what they were."""
    for name in ("kitchen", "hall"):
        lights[name].physical(on=True)
    await hass.async_block_till_done()
    await advance(hass, freezer, 10)
    lights["hall"].physical(brightness=30)
    await hass.async_block_till_done()
    await advance(hass, freezer, 10)

    await editor.send("preview", lights=["light.kitchen", "light.hall"], values=EVENING)
    await hass.async_block_till_done()
    assert lights["hall"].brightness == lights["kitchen"].brightness == 51
    await editor.send("preview/stop")
    await hass.async_block_till_done()
    await advance(hass, freezer, 10)
    assert lights["kitchen"].brightness >= 250
    assert lights["hall"].brightness == 30
    modes = {name: controller(hass).lights[f"light.{name}"].mode for name in ("kitchen", "hall")}
    assert modes == {"kitchen": Mode.ADAPTIVE, "hall": Mode.MANUAL}


async def test_preview_ends_by_itself(
    hass: HomeAssistant, lights: Lights, freezer: Any, editor: Editor
) -> None:
    """If the page is closed, the light goes back."""
    await editor.send("preview", lights=["light.lamp"], values=EVENING)
    await hass.async_block_till_done()
    assert lights["lamp"].is_on
    await advance(hass, freezer, 31)
    assert not lights["lamp"].is_on
    assert controller(hass).previewing == set()


async def test_preview_moves_to_another_light(
    hass: HomeAssistant, lights: Lights, editor: Editor
) -> None:
    """Choosing another zone puts the first one back; free lights work too."""
    await editor.send("preview", lights=["light.lamp"], values=EVENING)
    await editor.send("preview", lights=["light.stairs"], values={"brightness": 20})
    await hass.async_block_till_done()
    assert not lights["lamp"].is_on
    assert lights["stairs"].is_on
    await editor.send("preview/stop")
    await hass.async_block_till_done()
    assert not lights["stairs"].is_on


async def test_preview_switched_off_at_the_wall(
    hass: HomeAssistant, lights: Lights, freezer: Any, editor: Editor
) -> None:
    """The switch wins: the preview does not switch the light on again."""
    kitchen = lights["kitchen"]
    kitchen.physical(on=True)
    await hass.async_block_till_done()
    await editor.send("preview", lights=["light.kitchen"], values=EVENING)
    kitchen.physical(on=False)
    await hass.async_block_till_done()
    await editor.send("preview", lights=["light.kitchen"], values=EVENING)
    await editor.send("preview/stop")
    await hass.async_block_till_done()
    assert not kitchen.is_on
    assert controller(hass).lights["light.kitchen"].mode == Mode.OFF


# --- getting up and going to bed ----------------------------------------------------------

WAKE, BED = "time.hcl_wake_time", "time.hcl_bed_time"


def rhythm_config() -> dict[str, Any]:
    """Return a config whose curve depends on both times."""
    config = hcl_config()
    config["rhythm"] = {"wake": "06:30", "bed": "23:00"}
    config["curves"]["day"]["points"] = [
        {"at": "wake", "value": 0},
        {"at": "wake+8:00", "value": 100},
        {"at": "bed", "value": 0},
    ]
    return config


async def set_time(hass: HomeAssistant, entity_id: str, value: str) -> None:
    """Change a time as an automation would."""
    await hass.services.async_call(
        "time", "set_value", {"entity_id": entity_id, "time": value}, blocking=True
    )
    await hass.async_block_till_done()


async def test_time_entities_move_the_curve(
    hass: HomeAssistant, lights: Lights, editor: Editor, config_file: Path
) -> None:
    """Lights follow a new time at once; the file stays as it is."""
    assert (await editor.save(rhythm_config()))["success"]
    await hass.async_block_till_done()
    assert hass.states.get(WAKE).state == "06:30:00"
    assert hass.states.get(BED).state == "23:00:00"
    # 12:00 is 5.5 of 8 hours after getting up
    assert float(hass.states.get("sensor.hcl_kitchen_brightness").state) == 75.0
    before = config_file.read_text(encoding="utf-8")
    lights["kitchen"].calls.clear()

    await set_time(hass, WAKE, "08:00:00")
    assert hass.states.get(WAKE).state == "08:00:00"
    assert float(hass.states.get("sensor.hcl_kitchen_brightness").state) == 60.0
    assert lights["kitchen"].calls[-1]["brightness"] == 153
    assert config_file.read_text(encoding="utf-8") == before
    assert (await editor.get())["config"]["rhythm"] == {"wake": "08:00", "bed": "23:00"}


async def test_time_that_does_not_fit_is_refused(
    hass: HomeAssistant, lights: Lights, editor: Editor
) -> None:
    """Points would swap places: the old time stays."""
    config = rhythm_config()
    config["curves"]["day"]["points"][1] = {"at": "noon", "value": 100}
    assert (await editor.save(config))["success"]
    await hass.async_block_till_done()
    with pytest.raises(HomeAssistantError, match="swap places"):
        await set_time(hass, WAKE, "13:30:00")
    assert hass.states.get(WAKE).state == "06:30:00"


async def test_times_and_the_editor(
    hass: HomeAssistant, lights: Lights, editor: Editor, config_file: Path
) -> None:
    """Saving something else keeps an automation's time; editing the time wins."""
    assert (await editor.save(rhythm_config()))["success"]
    await set_time(hass, WAKE, "08:00:00")
    config = rhythm_config()  # the editor still has the old time
    config["zones"]["kitchen"]["name"] = "Neu"
    answer = await editor.send(
        "config/save", config=config, revision=editor.revision, keep_rhythm=True
    )
    assert answer["result"]["config"]["rhythm"]["wake"] == "08:00"
    editor.revision = answer["result"]["revision"]
    assert hass.states.get(WAKE).state == "08:00:00"
    assert "wake: '06:30'" in config_file.read_text(encoding="utf-8")

    config["rhythm"]["wake"] = "07:00"
    assert (await editor.save(config))["success"]
    await hass.async_block_till_done()
    assert hass.states.get(WAKE).state == "07:00:00"
    assert "wake: '07:00'" in config_file.read_text(encoding="utf-8")


async def test_times_survive_a_restart(
    hass: HomeAssistant, lights: Lights, editor: Editor, config_file: Path
) -> None:
    """Unless the file got other times by hand."""
    assert (await editor.save(rhythm_config()))["success"]
    await set_time(hass, WAKE, "08:00:00")
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(WAKE).state == "08:00:00"
    assert float(hass.states.get("sensor.hcl_kitchen_brightness").state) == 60.0

    text = config_file.read_text(encoding="utf-8").replace("wake: '06:30'", "wake: '07:00'")
    config_file.write_text(text, encoding="utf-8")
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(WAKE).state == "07:00:00"
