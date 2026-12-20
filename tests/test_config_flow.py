"""Tests for the config flow (add a TV, reconfigure) and the options flow.

These run on a real Home Assistant through pytest-homeassistant-custom-component,
and are skipped when it is not installed (it needs Python 3.14).
"""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import patch

import pytest

pytest.importorskip("pytest_homeassistant_custom_component")

ROOT = Path(__file__).parent.parent
if str(ROOT) not in sys.path:  # so `custom_components.fake_apple_tv` imports however pytest is started
    sys.path.insert(0, str(ROOT))

from homeassistant import config_entries  # noqa: E402
from homeassistant.core import HomeAssistant  # noqa: E402
from homeassistant.data_entry_flow import FlowResultType  # noqa: E402
from pytest_homeassistant_custom_component.common import MockConfigEntry  # noqa: E402

DOMAIN = "fake_apple_tv"
TV = "media_player.living_room_tv"
OTHER_TV = "media_player.bedroom_tv"

OPTIONS_INPUT = {
    "power_button": "toggle",
    "wake_method": "wol_and_service",
    "wake_on_any_button": True,
    "wol_mac": "",
    "wol_broadcast": "",
    "verbose": False,
}


@pytest.fixture(autouse=True)
def _setup(hass: HomeAssistant, enable_custom_integrations):
    """Let the flows load without starting the real dependencies or the remote server."""
    # The manifest depends on zeroconf and network; marking them loaded keeps the test off real sockets.
    hass.config.components.add("zeroconf")
    hass.config.components.add("network")
    with patch("custom_components.fake_apple_tv.async_setup_entry", return_value=True) as setup_entry:
        yield setup_entry


def _entry(hass: HomeAssistant, options: dict | None = None) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=TV, title="TV Remote",
        data={"entity_id": TV, "name": "TV Remote", "pin": "1234"},
        options=options or {},
    )
    entry.add_to_hass(hass)
    return entry


def _fields(result) -> set[str]:
    return {str(key) for key in result["data_schema"].schema}


# --- add a TV --------------------------------------------------------------------------------------


async def test_user_step_creates_entry(hass: HomeAssistant) -> None:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    assert result["errors"] == {}

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"entity_id": TV, "name": "Lounge", "pin": "0420"})
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Lounge"
    assert result["data"] == {"entity_id": TV, "name": "Lounge", "pin": "0420"}
    assert result["result"].unique_id == TV


async def test_user_step_suggests_a_four_digit_pin(hass: HomeAssistant) -> None:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    pin_key = next(key for key in result["data_schema"].schema if str(key) == "pin")
    pin = pin_key.default()
    assert len(pin) == 4 and pin.isdigit()


@pytest.mark.parametrize("pin", ["123", "12345", "12a4", "", " 1234"])
async def test_user_step_rejects_invalid_pin(hass: HomeAssistant, pin: str) -> None:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"entity_id": TV, "name": "Lounge", "pin": pin})

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"pin": "invalid_pin"}
    assert not hass.config_entries.async_entries(DOMAIN)


async def test_user_step_aborts_for_a_media_player_already_added(hass: HomeAssistant) -> None:
    _entry(hass)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"entity_id": TV, "name": "Second", "pin": "5678"})

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert len(hass.config_entries.async_entries(DOMAIN)) == 1


# --- reconfigure -----------------------------------------------------------------------------------


async def test_reconfigure_switches_media_player_and_keeps_pairing(hass: HomeAssistant) -> None:
    entry = _entry(hass, options={"inputs": ["HDMI 1"]})
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_RECONFIGURE, "entry_id": entry.entry_id})
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reconfigure"

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"entity_id": OTHER_TV})
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert entry.unique_id == OTHER_TV
    assert entry.data["entity_id"] == OTHER_TV
    # The phone paired with this name and PIN: they and the entry itself stay the same.
    assert entry.data["name"] == "TV Remote"
    assert entry.data["pin"] == "1234"
    assert entry.options == {"inputs": ["HDMI 1"]}
    assert hass.config_entries.async_entries(DOMAIN) == [entry]


# --- options ---------------------------------------------------------------------------------------


async def test_options_form_lists_the_tvs_inputs(hass: HomeAssistant) -> None:
    hass.states.async_set(TV, "on", {"source_list": ["HDMI 1", "HDMI 2"]})
    entry = _entry(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)

    assert result["type"] is FlowResultType.FORM
    assert "inputs" in _fields(result)
    assert result["description_placeholders"]["pin"] == "1234"
    assert result["description_placeholders"]["inputs_note"] == ""


@pytest.mark.parametrize("attributes", [None, {}, {"source_list": None}])
async def test_options_form_opens_when_tv_is_off(hass: HomeAssistant, attributes) -> None:
    if attributes is not None:
        hass.states.async_set(TV, "off", attributes)
    entry = _entry(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)

    assert result["type"] is FlowResultType.FORM
    assert "inputs" not in _fields(result)
    assert "power_button" in _fields(result)
    assert result["description_placeholders"]["inputs_note"]


async def test_options_form_keeps_earlier_inputs_while_tv_is_off(hass: HomeAssistant) -> None:
    hass.states.async_set(TV, "off", {})
    entry = _entry(hass, options={"inputs": ["HDMI 3"]})
    result = await hass.config_entries.options.async_init(entry.entry_id)

    assert "inputs" in _fields(result)
    assert result["description_placeholders"]["inputs_note"] == ""


@pytest.mark.parametrize("mac", ["not-a-mac", "AA:BB:CC:DD:EE", "AA:BB:CC:DD:EE:FF, GG:BB:CC:DD:EE:FF"])
async def test_options_reject_invalid_mac(hass: HomeAssistant, mac: str) -> None:
    entry = _entry(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**OPTIONS_INPUT, "wol_mac": mac})

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"wol_mac": "invalid_mac"}
    assert entry.options == {}


@pytest.mark.parametrize("broadcast", ["300.1.1.1", "192.168.1", "broadcast", "::1"])
async def test_options_reject_invalid_broadcast(hass: HomeAssistant, broadcast: str) -> None:
    entry = _entry(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**OPTIONS_INPUT, "wol_broadcast": broadcast})

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"wol_broadcast": "invalid_broadcast"}
    assert entry.options == {}


async def test_options_save_normalised_wake_settings(hass: HomeAssistant) -> None:
    hass.states.async_set(TV, "on", {"source_list": ["HDMI 1", "HDMI 2"]})
    entry = _entry(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {
        **OPTIONS_INPUT,
        "inputs": ["HDMI 2"],
        "power_button": "off_only",
        "wol_mac": " aa:bb:cc:dd:ee:ff,AA-BB-CC-DD-EE-00 ",
        "wol_broadcast": " 192.168.1.255 ",
    })
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options["inputs"] == ["HDMI 2"]
    assert entry.options["power_button"] == "off_only"
    assert entry.options["wol_mac"] == "aa:bb:cc:dd:ee:ff, AA-BB-CC-DD-EE-00"
    assert entry.options["wol_broadcast"] == "192.168.1.255"
