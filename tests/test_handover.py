"""The user picks up the PS5's own controller: the console ends the session and the user keeps it."""

import asyncio
from contextlib import asynccontextmanager
from dataclasses import replace

import httpx
import pytest
from aiohttp import web
from mcp import Client
from mcp.types import TextContent

from ps5_remoteplay_mcp import access
from ps5_remoteplay_mcp.backend import Button
from ps5_remoteplay_mcp.client import DaemonClient, DaemonError
from ps5_remoteplay_mcp.daemon import Daemon, build_app, make_runner
from ps5_remoteplay_mcp.mcp_server import build_server

from .conftest import PATIENT_S, wait_until

USERS_WORD = "Tell the user"
RETRY_S = 1.6  # longer than the first pause before a reconnect (1 s)


@pytest.fixture
async def client(cfg, daemon):
    await wait_until(lambda: daemon.state == "up")
    c = DaemonClient(cfg, autostart=False)
    yield c
    await c.aclose()


@pytest.fixture
async def taken(client, daemon, fake):
    """The user has just taken the console."""
    fake.take_over()
    await wait_until(lambda: daemon.state == "handed_over")
    return fake.connects


@asynccontextmanager
async def running(cfg, fake, connect=True):
    d = Daemon(cfg, fake)
    runner = make_runner(build_app(d))
    await runner.setup()
    await web.TCPSite(runner, cfg.daemon_host, cfg.daemon_port).start()
    await d.start()
    if connect:
        d.permit()
    try:
        yield d
    finally:
        await d.stop()
        await runner.cleanup()


def _text(result) -> str:
    return "\n".join(c.text for c in result.content if isinstance(c, TextContent))


async def test_the_daemon_does_not_take_the_console_back(taken, daemon, fake):
    await asyncio.sleep(RETRY_S)
    assert fake.connects == taken and not fake.connected
    assert daemon.state == "handed_over" and fake.idle


ORDINARY = {
    "status": lambda c: c.status(),
    "wait_ready": lambda c: c.wait_ready(1),
    "snapshot": lambda c: c.snapshot(),
    "wait_stable": lambda c: c.wait_stable(timeout_ms=500),
    "press": lambda c: c.act("press", button="cross"),
    "checked": lambda c: c.act("checked_sequence", steps=[{"op": "press", "button": "cross"}]),
    "latency": lambda c: c.latency(1),
    "standby": lambda c: c.standby(),
    "wake": lambda c: c.wake(),
    "release_all": lambda c: c.release_all(),
    "viewer": lambda c: c.viewer(False),
}
REFUSED = {"snapshot", "wait_stable", "press", "checked", "latency", "standby"}


@pytest.mark.parametrize("name", ORDINARY)
async def test_no_ordinary_request_takes_the_console_back(name, client, taken, daemon, fake):
    if name in REFUSED:
        with pytest.raises(DaemonError, match=USERS_WORD) as info:
            await ORDINARY[name](client)
        assert name not in ("press", "checked", "standby") or info.value.outcome == "not_sent"
    else:
        await ORDINARY[name](client)
    await asyncio.sleep(0.3)
    assert fake.connects == taken and not fake.connected and fake.awake
    assert daemon.state == "handed_over" and fake.idle


async def test_waiting_and_queued_input_dies_with_the_session(client, daemon, fake):
    """One input is running, one waits for its turn, one sequence is half done: none may go on."""
    running_ = asyncio.create_task(client.act("hold", button="r2", duration_ms=1_500))
    await wait_until(lambda: not fake.idle)
    queued = [asyncio.create_task(client.act("press", button="right")) for _ in range(3)]
    await wait_until(lambda: daemon.inputs == 4)
    connects = fake.connects
    fake.take_over()
    results = await asyncio.gather(running_, *queued, return_exceptions=True)
    assert all(isinstance(r, DaemonError) or r.outcome == "unknown" for r in results), results
    await asyncio.sleep(RETRY_S)
    assert fake.connects == connects and fake.index == 0 and fake.idle
    # and not later either, when the console comes back to the agent
    assert (await client.resume())["ready"]
    await asyncio.sleep(0.2)
    assert fake.index == 0 and fake.idle


async def test_input_waiting_for_the_stream_is_refused_when_the_user_takes_over(client, daemon, fake):
    fake.stall_s = 5.0
    await wait_until(lambda: daemon.state == "stalled")
    waiting = [
        asyncio.create_task(client.act("press", button="right")),
        asyncio.create_task(client.snapshot()),
        asyncio.create_task(client.resume()),  # asked before the user took the controller
    ]
    await wait_until(lambda: daemon.requests == 3)
    connects = fake.connects
    fake.take_over()
    press, snapshot, resume = await asyncio.gather(*waiting, return_exceptions=True)
    assert isinstance(press, DaemonError) and press.outcome == "not_sent"
    assert isinstance(snapshot, DaemonError)
    assert resume["ready"] is False
    await asyncio.sleep(RETRY_S)
    assert fake.connects == connects and fake.index == 0


async def test_standby_right_after_the_take_over_opens_no_session(client, daemon, fake, monkeypatch):
    """Before the daemon has noticed: rest mode without a session would open one and end the user's game."""
    connects = fake.connects
    fake.take_over()
    assert daemon.state == "up"
    with pytest.raises(DaemonError, match=USERS_WORD):
        await client.standby()
    assert fake.awake and fake.connects == connects


async def test_only_resume_gives_the_console_back(client, taken, daemon, fake):
    data = await client.resume()
    assert data["ready"] is True and data["daemon"] == "up" and fake.connects == taken + 1
    assert (await client.act("press", button="right")).outcome == "sent"
    assert fake.index == 1 and fake.idle
    fake.take_over()  # and the user can take it again
    await wait_until(lambda: daemon.state == "handed_over")
    await asyncio.sleep(RETRY_S)
    assert fake.connects == taken + 1


async def test_the_user_taking_over_during_a_connect_wins(client, taken, daemon, fake, monkeypatch):
    async def interrupted():
        fake.connects += 1
        fake.take_over()
        raise RuntimeError("no video frames received")

    monkeypatch.setattr(fake, "connect", interrupted)
    assert (await client.resume())["ready"] is False
    assert daemon.state == "handed_over" and fake.connects == taken + 1


async def test_a_lost_connection_still_reconnects(client, daemon, fake):
    connects = fake.connects
    fake.connected = False
    await wait_until(lambda: fake.connects == connects + 1 and daemon.state == "up")
    assert (await client.act("press", button="right")).outcome == "sent"


async def test_held_input_is_released_when_the_user_takes_over(client, daemon, fake):
    await fake.set_buttons({Button.R2})
    fake.take_over()
    await wait_until(lambda: daemon.state == "handed_over")
    assert fake.idle


async def test_resume_needs_the_key_and_no_web_page(cfg, taken, fake):
    async with httpx.AsyncClient(timeout=PATIENT_S, base_url=access.api_url(cfg), trust_env=False) as http:
        assert (await http.post("/resume")).status_code == 401
        headers = {**access.request_headers(cfg), "Origin": "http://evil.example"}
        assert (await http.post("/resume", headers=headers)).status_code == 403
    assert fake.connects == taken


@pytest.mark.parametrize("read_only", [False, True])
async def test_mcp_tells_the_agent_and_offers_no_way_back(cfg, fake, read_only):
    cfg = replace(cfg, read_only=read_only)
    dc = DaemonClient(cfg, autostart=False)
    try:
        async with running(cfg, fake) as d, Client(build_server(cfg, dc)) as mcp_client:
            await wait_until(lambda: d.state == "up")
            fake.take_over()
            await wait_until(lambda: d.state == "handed_over")
            connects = fake.connects
            status = _text(await mcp_client.call_tool("status", {}))
            assert "daemon: handed_over" in status and USERS_WORD in status
            waited = _text(await mcp_client.call_tool("wait_ready", {"timeout_s": 5}))
            assert "not live" in waited and "after 5 s" not in waited and USERS_WORD in waited
            look = await mcp_client.call_tool("snapshot", {})
            assert look.is_error and USERS_WORD in _text(look)
            assert "resume" not in {t.name for t in (await mcp_client.list_tools()).tools}
            assert fake.connects == connects
            assert (await dc.resume())["ready"]  # what the user's command does
            assert not (await mcp_client.call_tool("snapshot", {})).is_error
            assert fake.idle
    finally:
        await dc.aclose()


async def test_resume_goes_on_after_a_refused_attempt(client, taken, daemon, fake, monkeypatch):
    """The console refuses for some seconds after a session: "Another Remote Play session"."""
    connect, refused = fake.connect, []

    async def refuse_once():
        if not refused:
            refused.append(1)
            fake.ended_by_console = False
            raise RuntimeError("session refused")
        await connect()

    monkeypatch.setattr(fake, "connect", refuse_once)
    assert (await client.resume())["ready"] is True
    assert refused and not daemon.handed_over


async def test_the_user_takes_the_console_during_resume(client, taken, daemon, fake, monkeypatch):
    connect, attempts = fake.connect, []

    async def taken_again():
        attempts.append(1)
        await connect()
        fake.take_over()
        raise RuntimeError("no video frames received")

    monkeypatch.setattr(fake, "connect", taken_again)
    assert (await client.resume())["ready"] is False
    await asyncio.sleep(RETRY_S)
    assert daemon.state == "handed_over" and attempts == [1]
