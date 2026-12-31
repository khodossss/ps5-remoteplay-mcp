"""`connect`: the user's permission for one session, given in a client that asks a person every time."""

import asyncio
import re
from contextlib import asynccontextmanager
from dataclasses import replace

import pytest
from mcp import Client
from mcp.types import Implementation

from ps5_remoteplay_mcp import consent
from ps5_remoteplay_mcp import daemon as daemon_module
from ps5_remoteplay_mcp.backend import ConsoleError
from ps5_remoteplay_mcp.client import DaemonClient
from ps5_remoteplay_mcp.mcp_server import build_server

from .conftest import wait_until
from .test_handover import _text, running

COMMAND = "uvx ps5-remoteplay-mcp resume"
CLAUDE = ("claude-code", "2.1.358")


@asynccontextmanager
async def agent_in(cfg, client=CLAUDE):
    """An agent in the given client; a call that arrives has got the user's yes there."""
    dc = DaemonClient(cfg, autostart=False)
    try:
        async with Client(
            build_server(cfg, dc), client_info=Implementation(name=client[0], version=client[1])
        ) as c:
            yield c
    finally:
        await dc.aclose()


@pytest.mark.parametrize("read_only", [False, True])
async def test_the_client_is_told_to_ask_every_time(cfg, daemon, read_only):
    async with agent_in(replace(cfg, read_only=read_only)) as agent:
        tools = {t.name: t for t in (await agent.list_tools()).tools}
        instructions = agent.instructions
    assert tools["connect"].meta["anthropic/requiresUserInteraction"] is True
    # a client may repeat a call marked with one of these by itself, and one yes is one session
    assert tools["connect"].annotations.read_only_hint is False
    assert tools["connect"].annotations.idempotent_hint is False
    assert not tools["connect"].input_schema.get(
        "properties"
    )  # nothing with which an agent could claim a yes
    assert [n for n, t in tools.items() if t.meta and n != "connect"] == []
    # the first paragraph is what the user reads before saying yes
    assert tools["connect"].description.startswith("Connect the agent to your PS5 for one session.")
    # some clients show only the tool's name, so the agent has to say what a yes does
    warning = r"(say|tell them)( in the chat)? that it disconnects the PS5's own controller"
    for text in (tools["connect"].description, instructions):
        assert re.search(warning, " ".join(text.split()))


async def test_one_yes_is_one_session(cfg, fake):
    async with running(cfg, fake, connect=False) as d, agent_in(cfg) as agent:
        assert (await agent.call_tool("snapshot", {})).is_error and fake.connects == 0
        assert "connected" in _text(await agent.call_tool("connect", {}))
        assert fake.connects == 1 and not (await agent.call_tool("snapshot", {})).is_error
        fake.take_over()
        await wait_until(lambda: d.state == "handed_over")
        for tool in ("status", "wait_ready", "snapshot", "wake"):
            await agent.call_tool(tool, {})
        d.kick()
        await asyncio.sleep(1.6)  # longer than the first pause before a reconnect
        assert fake.connects == 1 and not fake.connected
        assert not (await agent.call_tool("connect", {})).is_error  # a new yes
        assert fake.connects == 2


async def test_several_yeses_at_once_are_one_session(cfg, fake):
    async with running(cfg, fake, connect=False) as d, agent_in(cfg) as agent:
        await asyncio.gather(*(agent.call_tool("connect", {}) for _ in range(3)))
        assert fake.connects == 1
        fake.take_over()
        await wait_until(lambda: d.state == "handed_over")
        d.kick()
        await asyncio.sleep(1.6)
        assert fake.connects == 1


@pytest.mark.parametrize(
    "client",
    [
        ("claude-code", "2.1.245"),  # still offered to remember the answer
        ("claude-code", "2.1"),
        ("claude-code", "2.1.358.1"),
        ("claude-code", "dev"),
        ("claude-code", ""),
        ("codex-mcp-client", "0.180.0"),  # asks with a form, and this one has none (test_connect_form.py)
        ("Claude-Code", "2.1.358"),
        ("some client", "9.9.9"),
    ],
)
@pytest.mark.parametrize("read_only", [False, True])
async def test_other_clients_get_the_command(cfg, fake, client, read_only):
    cfg = replace(cfg, read_only=read_only)
    async with running(cfg, fake, connect=False), agent_in(cfg, client) as agent:
        result = await agent.call_tool("connect", {})
        assert result.is_error and fake.connects == 0
        text = _text(result)
        assert "not_sent" in text and COMMAND in text and "Never run that command yourself" in text
        assert "call `connect`" not in text  # or the agent would go round in circles
        for tool in ("status", "wait_ready", "snapshot"):
            text = _text(await agent.call_tool(tool, {}))
            assert COMMAND in text and "`connect`" not in text, tool


@pytest.mark.parametrize("version", ["2.1.246", "2.1.358", "2.2.0", "3.0.0", "2.1.400-beta.1"])
async def test_versions_that_ask(cfg, fake, version):
    async with running(cfg, fake, connect=False), agent_in(cfg, ("claude-code", version)) as agent:
        assert not (await agent.call_tool("connect", {})).is_error


async def test_a_session_that_did_not_open_is_not_reported_as_open(cfg, fake, monkeypatch):
    async with running(cfg, fake, connect=False), agent_in(cfg) as agent:
        fake.awake = False
        result = await agent.call_tool("connect", {})
        assert result.is_error and "standby" in _text(result) and fake.connects == 0
        assert "do not ask again until they want another try" in _text(result)

        async def just_ended(self):
            return {"ready": True, "session_up": False, "daemon": "up", "last_error": ""}

        monkeypatch.setattr(DaemonClient, "resume", just_ended)
        assert (await agent.call_tool("connect", {})).is_error


async def test_an_interrupted_connect_takes_its_permission_back(cfg, fake, monkeypatch):
    async def busy():
        raise ConsoleError("another device is connected")

    async with running(cfg, fake, connect=False) as d, agent_in(cfg) as agent:
        with monkeypatch.context() as patch:
            patch.setattr(fake, "connect", busy)
            call = asyncio.create_task(agent.call_tool("connect", {}))
            await wait_until(lambda: d._permitted_until > 0)
            call.cancel()  # Esc in the client
            await asyncio.gather(call, return_exceptions=True)
            await wait_until(lambda: d._permitted_until == 0)
        d.kick()  # now the console is free
        await asyncio.sleep(1.6)
        assert fake.connects == 0


@pytest.mark.parametrize("read_only", [False, True])
async def test_refusals_name_connect_first(cfg, fake, read_only):
    cfg = replace(cfg, read_only=read_only)
    async with running(cfg, fake, connect=False), agent_in(cfg) as agent:
        for tool in ("snapshot", "wait_ready", "status"):
            text = _text(await agent.call_tool(tool, {}))
            assert text.index("`connect`") < text.index(COMMAND), tool
        assert agent.instructions.index("`connect`") < agent.instructions.index(COMMAND)
        assert fake.connects == 0


def test_a_client_that_does_not_introduce_itself_is_refused():
    assert not consent.client_asks(None)


def test_the_daemons_hint_is_recognised():
    assert consent.IN_TERMINAL == daemon_module.HOW_TO_RESUME  # or the agent would only hear of the terminal
    for text in (daemon_module.NEEDS_RESUME, daemon_module.HANDED_OVER, daemon_module.ASLEEP):
        assert "`connect`" in consent.in_client(text)
