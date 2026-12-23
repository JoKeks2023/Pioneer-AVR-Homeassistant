"""Config flow tests: manual setup, SSDP discovery and reconfiguration."""

from __future__ import annotations

import pytest
from homeassistant.config_entries import SOURCE_SSDP, SOURCE_USER
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.service_info.ssdp import SsdpServiceInfo

from custom_components.pioneer_avr.client import PioneerAVRProtocolError
from custom_components.pioneer_avr.const import DOMAIN

VALIDATE = "custom_components.pioneer_avr.config_flow._async_validate"


@pytest.fixture(autouse=True)
def no_ssdp(hass: HomeAssistant) -> None:
    hass.config.components.add("ssdp")


def _discovery(port: int, **upnp: str) -> SsdpServiceInfo:
    return SsdpServiceInfo(
        ssdp_usn="uuid:test::urn:schemas-upnp-org:device:MediaRenderer:1",
        ssdp_st="urn:schemas-upnp-org:device:MediaRenderer:1",
        ssdp_udn="uuid:test",
        ssdp_location="http://127.0.0.1:8080/description.xml",
        upnp={
            "manufacturer": "PIONEER CORPORATION",
            "modelName": "VSX-827/SYXE8",
            "friendlyName": "Living room",
            "X_ipRemoteTcpPort": str(port),
            **upnp,
        },
    )


async def test_user_flow_creates_entry(hass: HomeAssistant, receiver) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"host": " 127.0.0.1 ", "port": receiver.port}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {"host": "127.0.0.1", "port": receiver.port}


async def test_user_flow_recovers_from_refused_connection(
    hass: HomeAssistant, receiver
) -> None:
    await receiver.stop()
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_USER},
        data={"host": "127.0.0.1", "port": receiver.port},
    )
    assert result["errors"] == {"base": "cannot_connect"}

    await receiver.start()
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"host": "127.0.0.1", "port": receiver.port}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY


@pytest.mark.parametrize(
    ("error", "expected"),
    [(PioneerAVRProtocolError, "invalid_receiver"), (RuntimeError, "unknown")],
)
async def test_user_flow_reports_errors(
    hass: HomeAssistant, monkeypatch, error, expected
) -> None:
    async def fail(host: str, port: int) -> None:
        raise error

    monkeypatch.setattr(VALIDATE, fail)
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_USER},
        data={"host": "127.0.0.1", "port": 8102},
    )
    assert result["errors"] == {"base": expected}


async def test_user_flow_rejects_configured_endpoint(
    hass: HomeAssistant, receiver, make_entry
) -> None:
    make_entry().add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_USER},
        data={"host": "127.0.0.1", "port": receiver.port},
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_ssdp_flow_creates_entry(hass: HomeAssistant, receiver) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_SSDP}, data=_discovery(receiver.port)
    )
    assert result["step_id"] == "ssdp_confirm"
    assert result["description_placeholders"] == {"name": "Living room"}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Living room"
    assert result["result"].unique_id == "uuid:test"
    assert result["data"] == {"host": "127.0.0.1", "port": receiver.port}


async def test_ssdp_updates_address_of_known_receiver(
    hass: HomeAssistant, receiver, make_entry
) -> None:
    entry = make_entry()
    entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(entry, data={"host": "old", "port": 1})
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_SSDP}, data=_discovery(receiver.port)
    )
    assert result["reason"] == "already_configured"
    assert entry.data == {"host": "127.0.0.1", "port": receiver.port}


@pytest.mark.parametrize(
    "upnp", [{"modelName": "Other"}, {"manufacturer": "Someone else"}]
)
async def test_ssdp_rejects_other_devices(hass: HomeAssistant, upnp) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_SSDP}, data=_discovery(8102, **upnp)
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "invalid_discovery"


async def test_reconfigure_updates_address(
    hass: HomeAssistant, receiver, make_entry
) -> None:
    entry = make_entry()
    entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(entry, data={"host": "old", "port": 1})
    result = await entry.start_reconfigure_flow(hass)
    assert result["step_id"] == "reconfigure"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"host": "127.0.0.1", "port": receiver.port}
    )
    assert result["reason"] == "reconfigure_successful"
    assert entry.data == {"host": "127.0.0.1", "port": receiver.port}
    await hass.async_block_till_done()
