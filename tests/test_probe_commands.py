"""Tests for the interactive command probe of the debug tool."""

from __future__ import annotations

import pytest

from custom_components.pioneer_avr.client import PioneerAVRClient, PioneerAVRError
from scripts import debug_receiver
from tests.test_reliability import SteppingReceiver, _start


async def _probe(monkeypatch, volume: int, answers: list[str]):  # noqa: ANN001, ANN202
    real_sleep = debug_receiver.asyncio.sleep
    monkeypatch.setattr(
        debug_receiver.asyncio, "sleep", lambda delay: real_sleep(min(delay, 0.02))
    )
    receiver = SteppingReceiver(volume=volume)
    server, port = await _start(receiver.handle)
    client = PioneerAVRClient("127.0.0.1", port, 0.5)
    replies = iter(answers)

    async def ask(prompt: str) -> str:
        return next(replies)

    try:
        results = await debug_receiver._probe_commands(client, ask)
        await client.query_state()  # everything sent before has been received
    finally:
        await client.disconnect()
        server.close()
    return results, [c for c in receiver.commands if c and not c.startswith("?")]


@pytest.mark.asyncio
async def test_probe_records_answers_and_restores_when_quitting(monkeypatch) -> None:
    # Skip speakers, test tone: bass works, quit at treble.
    results, sent = await _probe(monkeypatch, 85, ["n", "y", "x", "y", "q"])
    assert [(row[0], row[2], row[3]) for row in results] == [
        ("1TO", "R", "unsure"),
        ("09BA", "R", "yes"),
    ]
    assert sent == ["1TO", "09BA", "09TR", "06BA", "06TR"]


@pytest.mark.asyncio
async def test_probe_refuses_loud_volume(monkeypatch) -> None:
    with pytest.raises(PioneerAVRError, match="volume"):
        await _probe(monkeypatch, 121, [])
