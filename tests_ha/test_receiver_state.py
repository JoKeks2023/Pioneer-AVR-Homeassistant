"""Tests for availability, repair issue, model, dB, inputs and diagnostics."""

from __future__ import annotations

import asyncio

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import issue_registry as ir

from custom_components.pioneer_avr.const import (
    CONF_ASSUME_OFF_WHEN_UNAVAILABLE,
    CONF_HIDDEN_INPUTS,
    CONF_INPUT_NAMES,
    DOMAIN,
)
from custom_components.pioneer_avr.diagnostics import (
    async_get_config_entry_diagnostics,
)

MP = "media_player.pioneer_vsx_827"
SWITCH = "switch.pioneer_vsx_827_control_connection"


def _issue(hass: HomeAssistant, entry) -> ir.IssueEntry | None:
    return ir.async_get(hass).async_get_issue(
        DOMAIN, f"control_port_occupied_{entry.entry_id}"
    )


async def _refresh(hass: HomeAssistant, entry) -> None:
    await entry.runtime_data.coordinator.async_refresh()
    await hass.async_block_till_done()


async def _stop(receiver, entry) -> None:
    """Take the receiver down and wait until the client has noticed."""
    await receiver.stop()
    async with asyncio.timeout(2):
        while entry.runtime_data.client.connected:  # noqa: ASYNC110
            await asyncio.sleep(0.01)


async def _call(hass: HomeAssistant, service: str, **data) -> None:
    await hass.services.async_call(
        "media_player", service, {"entity_id": MP, **data}, blocking=True
    )


async def test_vanished_receiver_is_unavailable_but_off_receiver_stays_off(
    hass: HomeAssistant, receiver, make_entry, setup_entry
) -> None:
    entry = make_entry()
    await setup_entry(entry)
    await _stop(receiver, entry)
    await _refresh(hass, entry)
    assert hass.states.get(MP).state == STATE_UNAVAILABLE

    await receiver.start()
    await _refresh(hass, entry)
    assert hass.states.get(MP).state == STATE_ON

    await _call(hass, "turn_off")
    await _stop(receiver, entry)
    await _refresh(hass, entry)
    state = hass.states.get(MP)
    assert state.state == STATE_OFF
    assert state.attributes["assumed_state"] is True


async def test_setup_with_unreachable_receiver_assumes_off(
    hass: HomeAssistant, receiver, make_entry, setup_entry
) -> None:
    await receiver.stop()
    entry = make_entry()
    assert await setup_entry(entry)
    assert hass.states.get(MP).state == STATE_OFF


async def test_setup_with_unreachable_receiver_retries_without_assume_off(
    hass: HomeAssistant, receiver, make_entry, setup_entry
) -> None:
    await receiver.stop()
    entry = make_entry(**{CONF_ASSUME_OFF_WHEN_UNAVAILABLE: False})
    assert not await setup_entry(entry)
    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert _issue(hass, entry) is not None

    await hass.config_entries.async_remove(entry.entry_id)
    assert _issue(hass, entry) is None


async def test_repair_issue_while_port_is_occupied(
    hass: HomeAssistant, receiver, make_entry, setup_entry
) -> None:
    entry = make_entry()
    await setup_entry(entry)
    assert _issue(hass, entry) is None

    await _stop(receiver, entry)
    await _refresh(hass, entry)
    issue = _issue(hass, entry)
    assert issue is not None
    assert issue.translation_placeholders == {"name": "Pioneer VSX-827"}

    await receiver.start()
    await _refresh(hass, entry)
    assert _issue(hass, entry) is None


async def test_pausing_clears_repair_issue(
    hass: HomeAssistant, receiver, make_entry, setup_entry
) -> None:
    entry = make_entry()
    await setup_entry(entry)
    await _stop(receiver, entry)
    await _refresh(hass, entry)
    assert _issue(hass, entry) is not None
    await hass.services.async_call(
        "switch", "turn_off", {"entity_id": SWITCH}, blocking=True
    )
    assert _issue(hass, entry) is None


async def test_failed_command_raises_translated_error(
    hass: HomeAssistant, receiver, make_entry, setup_entry
) -> None:
    entry = make_entry()
    await setup_entry(entry)
    await _stop(receiver, entry)
    with pytest.raises(HomeAssistantError) as err:
        await _call(hass, "volume_up")
    assert err.value.translation_key == "cannot_connect"


async def test_pushed_volume_updates_db_attribute(
    hass: HomeAssistant, receiver, make_entry, setup_entry
) -> None:
    entry = make_entry()
    await setup_entry(entry)
    assert hass.states.get(MP).attributes["volume_db"] == -38

    changed = hass.loop.create_future()
    remove = entry.runtime_data.client.add_state_listener(
        lambda _: changed.done() or changed.set_result(None)
    )
    await receiver.push("VOL090")
    await changed
    remove()
    await hass.async_block_till_done()
    assert hass.states.get(MP).attributes["volume_db"] == -35.5

    await _call(hass, "turn_off")
    assert hass.states.get(MP).attributes["volume_db"] is None


def _device(hass: HomeAssistant) -> dr.DeviceEntry:
    device = dr.async_get(hass).async_get_device(identifiers={(DOMAIN, "uuid:test")})
    assert device is not None
    return device


async def test_model_is_read_from_receiver(
    hass: HomeAssistant, receiver, make_entry, setup_entry
) -> None:
    receiver.model_reply = "RGD<001><VSX-527/SYXE8  >"
    entry = make_entry()
    await setup_entry(entry)
    assert _device(hass).model == "VSX-527"
    assert _device(hass).model_id == "VSX-527/SYXE8"
    await _refresh(hass, entry)
    assert receiver.commands.count("?RGD") == 1


async def test_model_is_read_once_receiver_is_on(
    hass: HomeAssistant, receiver, make_entry, setup_entry
) -> None:
    receiver.model_reply = "RGD<001><VSX-527/SYXE8  >"
    receiver.power = False
    entry = make_entry()
    await setup_entry(entry)
    assert "?RGD" not in receiver.commands
    receiver.power = True
    await _refresh(hass, entry)
    assert _device(hass).model == "VSX-527"


async def test_receiver_without_model_reply_still_works(
    hass: HomeAssistant, receiver, make_entry, setup_entry
) -> None:
    receiver.model_reply = None
    entry = make_entry()
    await setup_entry(entry)
    assert hass.states.get(MP).state == STATE_ON
    assert _device(hass).model == "VSX-827"
    await _refresh(hass, entry)
    assert receiver.commands.count("?RGD") == 1


async def test_hidden_and_renamed_inputs(
    hass: HomeAssistant, receiver, make_entry, setup_entry
) -> None:
    await setup_entry(
        make_entry(
            **{CONF_HIDDEN_INPUTS: ["01"], CONF_INPUT_NAMES: {"25": "PlayStation"}}
        )
    )
    state = hass.states.get(MP)
    assert state.attributes["source"] == "PlayStation"
    assert "CD" not in state.attributes["source_list"]
    assert "BD" not in state.attributes["source_list"]

    await _call(hass, "select_source", source="Game")
    assert receiver.source == "49"
    await _call(hass, "select_source", source="PlayStation")
    assert receiver.source == "25"
    # Original names keep working, and a hidden input is shown while active.
    await _call(hass, "select_source", source="CD")
    assert hass.states.get(MP).attributes["source"] == "CD"
    await _call(hass, "select_source", source="BD")
    assert receiver.source == "25"
    with pytest.raises(HomeAssistantError):
        await _call(hass, "select_source", source="Nonsense")


async def test_input_options(
    hass: HomeAssistant, receiver, make_entry, setup_entry
) -> None:
    entry = make_entry(
        pause_minutes=30, **{CONF_INPUT_NAMES: {"01": "Old CD", "49": "Switch"}}
    )
    await setup_entry(entry)
    options = hass.config_entries.options
    result = await options.async_init(entry.entry_id)
    flow_id = result["flow_id"]
    await options.async_configure(flow_id, {"next_step_id": "inputs"})
    result = await options.async_configure(flow_id, {"visible_inputs": []})
    assert result["errors"] == {"base": "no_visible_inputs"}

    result = await options.async_configure(flow_id, {"visible_inputs": ["25", "49"]})
    assert result["step_id"] == "input_names"
    # AirPlay and DMR cannot be selected but are reported, so they have names.
    assert {str(key) for key in result["data_schema"].schema} == {
        "input_25",
        "input_46",
        "input_47",
        "input_49",
    }
    result = await options.async_configure(flow_id, {"input_25": "game "})
    assert result["errors"] == {"base": "duplicate_input_name"}

    result = await options.async_configure(flow_id, {"input_25": " PlayStation "})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert entry.options["pause_minutes"] == 30
    # The hidden input keeps its name; the cleared field drops "Switch".
    assert entry.options[CONF_INPUT_NAMES] == {"01": "Old CD", "25": "PlayStation"}
    assert hass.states.get(MP).attributes["source_list"] == ["PlayStation", "Game"]


async def test_diagnostics_redact_host(
    hass: HomeAssistant, receiver, make_entry, setup_entry
) -> None:
    entry = make_entry()
    await setup_entry(entry)
    await _stop(receiver, entry)
    await _refresh(hass, entry)
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    assert diagnostics["entry"]["host"] == "**REDACTED**"
    assert "127.0.0.1" not in str(diagnostics)
    assert diagnostics["model"] == "VSX-827/SYXE8"
    assert diagnostics["last_error"] == "PioneerAVRConnectionRefusedError"
