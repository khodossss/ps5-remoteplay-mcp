"""Read-only mode in the daemon: no caller can send input, whatever client it uses."""

import dataclasses
import time

import httpx
import pytest

from ps5_remoteplay_mcp import access, gamepad, readonly
from ps5_remoteplay_mcp.backend import Button, ConsoleError
from ps5_remoteplay_mcp.client import DaemonClient, DaemonError
from ps5_remoteplay_mcp.engine import Step

from .conftest import PATIENT_S, wait_until
from .test_daemon_mcp import TOOLS, _image, _text, mcp_session

OPS = ("hold", "stick", "trigger", "sequence", "combo", "checked_sequence", "release_all", "next_year")


@pytest.fixture
def cfg(cfg):
    return dataclasses.replace(cfg, read_only=True)


@pytest.mark.parametrize("path", ["/input", "/wake", "/standby", "/latency", "/added_next_year"])
async def test_raw_http_is_refused(cfg, daemon, fake, path):
    body = {"op": "press", "button": "cross", "steps": [{"op": "press", "button": "cross"}]}
    async with httpx.AsyncClient(
        timeout=PATIENT_S, base_url=access.api_url(cfg), headers=access.request_headers(cfg)
    ) as http:
        for payload in (body, *({**body, "op": op} for op in OPS)):
            response = await http.post(path, json=payload)
            assert response.status_code == 403 and "read-only" in response.json()["error"]
            assert response.json()["outcome"] == "not_sent"
    assert fake.log == [] and fake.awake


async def test_an_ordinary_client_cannot_press(cfg, daemon, fake):
    client = DaemonClient(dataclasses.replace(cfg, read_only=False), autostart=False)
    try:
        with pytest.raises(DaemonError, match="read-only"):
            await client.input("press", button="cross")
        assert (await client.status())["read_only"] is True and (await client.snapshot()).jpeg
    finally:
        await client.aclose()
    assert fake.log == []


async def test_the_engine_refuses_even_without_the_http_layer(daemon, fake):
    with pytest.raises(ConsoleError, match="read-only"):
        await daemon.engine.run([Step.parse({"op": "press", "button": "cross"})])
    assert fake.idle and not any(op == "buttons" for _, op, _ in fake.log)


async def test_the_user_still_plays_with_the_gamepad(daemon, fake):
    await wait_until(lambda: daemon.state == "up")
    daemon.pad.submit(dataclasses.replace(gamepad.IDLE, buttons=frozenset({Button.CROSS})), time.monotonic())
    await wait_until(lambda: Button.CROSS in fake.pressed)
    daemon.pad.submit(gamepad.IDLE, time.monotonic())
    await wait_until(lambda: fake.idle)


async def test_mcp_offers_only_viewing(cfg, daemon, fake):
    async with mcp_session(cfg) as mcp:
        assert {t.name for t in (await mcp.list_tools()).tools} == readonly.TOOLS
        for tool in sorted(TOOLS - readonly.TOOLS):
            result = await mcp.call_tool(tool, {"button": "cross"})
            assert result.is_error, _text(result)
    assert fake.log == []


async def test_mcp_viewing_works(cfg, daemon, fake):
    async with mcp_session(cfg) as mcp:
        _image(await mcp.call_tool("snapshot", {"region": [0, 0, 0.5, 0.5]}))
        assert "stability=stable" in _text(await mcp.call_tool("wait_stable", {}))
    assert fake.log == []


async def test_the_mode_reaches_an_autostarted_daemon(cfg):
    """A real separate process: nothing but the environment carries the mode there."""
    client = DaemonClient(cfg)
    ordinary = DaemonClient(dataclasses.replace(cfg, read_only=False), autostart=False)
    try:
        assert (await client.status())["read_only"] is True
        with pytest.raises(DaemonError, match="read-only") as refused:
            await ordinary.act("combo", poses=[{"duration_ms": 50, "buttons": ["cross"]}])
        assert refused.value.outcome == "not_sent"
    finally:
        assert await client.shutdown()
        await client.aclose()
        await ordinary.aclose()


async def test_an_ordinary_daemon_can_still_be_stopped(cfg, monkeypatch):
    """The refusal of an ordinary daemon tells the user to stop it, so stopping must work in this mode."""
    ordinary = DaemonClient(dataclasses.replace(cfg, read_only=False))
    client = DaemonClient(cfg)
    try:
        await ordinary.status()
        with pytest.raises(DaemonError, match="ps5-remoteplay-mcp stop"):
            await client.status()
        assert await client.shutdown()
        assert (await client.status())["read_only"] is True
    finally:
        await client.shutdown()
        await client.aclose()
        await ordinary.aclose()


async def test_every_tool_that_changes_something_is_closed(cfg, daemon):
    """Whoever adds an input tool must not have to remember this mode."""
    async with mcp_session(dataclasses.replace(cfg, read_only=False)) as mcp:
        tools = (await mcp.list_tools()).tools
    # `connect` presses nothing, but takes the console: the client asks the user, see test_connect
    harmless = {t.name for t in tools if t.annotations.read_only_hint} | {"viewer", "connect"}
    assert harmless == readonly.TOOLS
