"""Fixtures for Home Assistant integration tests."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.pioneer_avr.client import PioneerAVRClient
from custom_components.pioneer_avr.const import DOMAIN


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):  # noqa: ANN001
    """Load custom_components/ in every test."""
    return


class FakeReceiver:
    """VSX-827 lookalike: one client at a time, 1 dB = 2 raw per VU/VD."""

    def __init__(self) -> None:
        self.volume = 85
        self.power = True
        self.source = "25"
        self.commands: list[str] = []
        self.connections = 0
        self.active = 0
        self.port = 0
        self.model_reply: str | None = "RGD<001><VSX-827/SYXE8  >"
        self._server: asyncio.Server | None = None
        self._writers: set[asyncio.StreamWriter] = set()

    async def start(self) -> None:
        self._server = await asyncio.start_server(self._handle, "127.0.0.1", self.port)
        self.port = self._server.sockets[0].getsockname()[1]

    async def stop(self) -> None:
        """Refuse new connections and drop existing ones."""
        assert self._server is not None
        self._server.close()
        for writer in tuple(self._writers):
            writer.close()

    async def push(self, line: str) -> None:
        """Send an unsolicited update, like a turn of the volume knob."""
        for writer in self._writers:
            writer.write(line.encode() + b"\r\n")
            await writer.drain()

    async def _handle(self, reader, writer) -> None:  # noqa: ANN001
        self.connections += 1
        self.active += 1
        self._writers.add(writer)
        try:
            while line := await reader.readuntil(b"\r"):
                command = line.decode().strip()
                self.commands.append(command)
                if command == "VU":
                    self.volume += 2
                elif command == "VD":
                    self.volume -= 2
                elif command == "PO":
                    self.power = True
                elif command == "PF":
                    self.power = False
                elif command.endswith("FN") and command[:2].isdigit():
                    self.source = command[:2]
                reply = {
                    "?PWR": f"PWR{0 if self.power else 1}",
                    "?MUT": "MUT1",
                    "?FN": f"FN{self.source}",
                    "?RGD": self.model_reply,
                }.get(command)
                if command in {"VU", "VD", "?VOL"}:
                    reply = f"VOL{self.volume:03d}"
                if reply is None:
                    reply = "R"
                writer.write(reply.encode() + b"\r\n")
                await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            self.active -= 1
            self._writers.discard(writer)
            writer.close()


@pytest.fixture
async def receiver(socket_enabled) -> AsyncIterator[FakeReceiver]:  # noqa: ANN001, ARG001
    fake = FakeReceiver()
    await fake.start()
    yield fake
    await fake.stop()


@pytest.fixture(autouse=True)
def fast_client(monkeypatch):  # noqa: ANN001, ANN201
    monkeypatch.setattr(PioneerAVRClient, "VOLUME_SETTLE", 0.05)
    monkeypatch.setattr(PioneerAVRClient, "MODEL_TIMEOUT", 0.1)


@pytest.fixture
def setup_entry(hass: HomeAssistant):  # noqa: ANN201
    async def _setup(entry: MockConfigEntry) -> bool:
        # SSDP discovery is irrelevant here; mark the dependency as loaded.
        hass.config.components.add("ssdp")
        entry.add_to_hass(hass)
        result = await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        return result

    return _setup


@pytest.fixture
def make_entry(receiver: FakeReceiver):  # noqa: ANN201
    def _make(**options):  # noqa: ANN003, ANN202
        return MockConfigEntry(
            domain=DOMAIN,
            title="Pioneer VSX-827",
            unique_id="uuid:test",
            data={"host": "127.0.0.1", "port": receiver.port},
            options=options,
        )

    return _make
