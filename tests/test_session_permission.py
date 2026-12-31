"""A new session needs the user's permission: `resume` in a terminal, or linking with a PIN for the first."""

import asyncio
import os
import time
from contextlib import asynccontextmanager
from dataclasses import replace

import pytest
from mcp import Client

from ps5_remoteplay_mcp import daemon as daemon_module
from ps5_remoteplay_mcp import viewer
from ps5_remoteplay_mcp.backend import ConsoleState
from ps5_remoteplay_mcp.client import DaemonClient, DaemonError
from ps5_remoteplay_mcp.mcp_server import build_server

from .conftest import wait_until
from .test_handover import ORDINARY, _text, running

COMMAND = "uvx ps5-remoteplay-mcp resume"


@pytest.fixture
async def quiet(cfg, fake):
    """A daemon that has just started, and its client."""
    async with running(cfg, fake, connect=False) as d:
        c = DaemonClient(cfg, autostart=False)
        yield d, c
        await c.aclose()


async def look(d, state):
    d.kick()
    await wait_until(lambda: d.state == state)


async def ask_everything(c):
    """What an agent may call. Returns the calls that were refused."""
    refused = {}
    for name, call in ORDINARY.items():
        try:
            await call(c)
        except DaemonError as err:
            refused[name] = err
    return refused


NEED_A_SESSION = {"snapshot", "wait_stable", "press", "checked", "latency", "standby"}


async def test_no_request_opens_a_session(quiet, fake):
    _, c = quiet
    refused = await ask_everything(c)  # the first of them while the daemon is still starting
    assert set(refused) == NEED_A_SESSION
    for name, err in refused.items():
        assert COMMAND in str(err), name
        assert name not in ("press", "checked", "standby") or err.outcome == "not_sent"
    await c.viewer(False)
    status = await c.status()
    assert status["daemon"] == "not_connected" and status["console"] == "awake"
    assert COMMAND in status["last_error"]
    await asyncio.sleep(0.3)
    assert fake.connects == 0 and fake.awake and fake.idle


async def test_one_permission_is_good_for_one_session(quiet, fake):
    d, c = quiet
    assert (await c.resume())["ready"] is True
    for _ in range(3):  # nothing more is asked while the session lasts
        assert (await c.act("press", button="right")).outcome == "sent"
        await c.snapshot()
    assert (await c.resume())["ready"] is True  # not kept for later: there is a session already
    fake.take_over()
    await look(d, "handed_over")
    assert set(await ask_everything(c)) == NEED_A_SESSION
    assert fake.connects == 1


@pytest.mark.parametrize("end", ["stop", "killed"])
async def test_a_restarted_daemon_has_no_permission(cfg, fake, end):
    c = DaemonClient(cfg, autostart=False)
    async with running(cfg, fake) as d:
        await wait_until(lambda: d.state == "up")
        if end == "killed":  # nothing is tidied up
            d._supervisor.cancel()
            fake.connected = False
    async with running(cfg, fake, connect=False) as d:
        assert set(await ask_everything(c)) == NEED_A_SESSION
        assert d.state == "not_connected" and fake.connects == 1
        assert (await c.resume())["ready"] is True
    await c.aclose()


@pytest.mark.parametrize("end", ["disconnect", "idle"])
async def test_a_daemon_that_left_took_the_permission_along(cfg, fake, monkeypatch, end):
    monkeypatch.setattr(daemon_module.signal, "signal", lambda *_: None)  # pytest keeps its own
    cfg = replace(cfg, idle_exit_s=2 if end == "idle" else 0)
    c = DaemonClient(cfg, autostart=False)

    @asynccontextmanager
    async def served():
        job = asyncio.create_task(daemon_module.serve(cfg, fake))
        await asyncio.sleep(0.3)
        try:
            yield job
        finally:
            job.cancel()
            await asyncio.gather(job, return_exceptions=True)

    async with served() as job:
        assert (await c.resume())["ready"] is True
        if end == "disconnect":
            assert await c.shutdown() is True
        await asyncio.wait_for(job, 15)
    assert not fake.connected
    async with served():
        assert set(await ask_everything(c)) == NEED_A_SESSION
    assert fake.connects == 1
    await c.aclose()


async def test_a_short_network_failure_belongs_to_the_session(quiet, fake, monkeypatch):
    d, c = quiet
    await c.resume()
    status = fake.status

    async def gone():
        return replace(await status(), console=ConsoleState.UNREACHABLE)

    monkeypatch.setattr(fake, "status", gone)
    fake.connected = False
    await look(d, "unreachable")
    monkeypatch.setattr(fake, "status", status)
    await look(d, "up")
    assert fake.connects == 2


@pytest.mark.parametrize("how", ["unreachable", "refused"])
async def test_a_long_network_failure_ends_it(quiet, fake, monkeypatch, how):
    d, c = quiet
    await c.resume()
    status, connect, attempts = fake.status, fake.connect, []

    async def gone():
        attempts.append(1)
        return replace(await status(), console=ConsoleState.UNREACHABLE)

    async def refuse():
        attempts.append(1)
        raise RuntimeError("session refused")

    if how == "unreachable":
        monkeypatch.setattr(fake, "status", gone)
    else:
        monkeypatch.setattr(fake, "connect", refuse)
    fake.connected = False
    d.kick()
    await wait_until(lambda: bool(attempts))
    assert 60 < d._permitted_until - time.monotonic() <= daemon_module.RECONNECT_S
    d._permitted_until = time.monotonic()  # as if that time had passed
    monkeypatch.setattr(fake, "status", status)
    await look(d, "not_connected")
    monkeypatch.setattr(fake, "connect", connect)
    assert how == "unreachable" or "session refused" in d.last_error
    assert set(await ask_everything(c)) == NEED_A_SESSION
    assert fake.connects == 1


@pytest.mark.parametrize("goodbye", [True, False])
async def test_after_rest_mode_nothing_connects(quiet, fake, monkeypatch, goodbye):
    """Neither while the console is still answering "on", nor when it is woken or turned on."""
    d, c = quiet
    await c.resume()

    async def slow():
        fake.connected, fake.ended_by_console = False, goodbye

    monkeypatch.setattr(fake, "standby", slow)
    await c.standby()
    await look(d, "handed_over" if goodbye else "not_connected")
    fake.awake = False
    await look(d, "standby")
    refused = await ask_everything(c)  # `wake` is among them
    assert COMMAND in str(refused["snapshot"]) and fake.awake
    await look(d, "handed_over" if goodbye else "not_connected")
    await asyncio.sleep(0.2)
    assert fake.connects == 1
    assert (await c.resume())["ready"] is True


async def test_the_console_falls_asleep_by_itself(quiet, fake):
    """Without a goodbye, and with the reconnect of a lost link still allowed."""
    d, c = quiet
    await c.resume()
    fake.connected = fake.awake = False
    await look(d, "standby")
    fake.awake = True  # the user turns it on
    await look(d, "not_connected")
    assert fake.connects == 1


async def test_failed_rest_mode_keeps_the_session(quiet, fake, monkeypatch):
    d, c = quiet
    await c.resume()

    async def busy():
        raise RuntimeError("busy")

    monkeypatch.setattr(fake, "standby", busy)
    with pytest.raises(DaemonError):
        await c.standby()
    d.kick()
    await wait_until(lambda: d._permitted_until > 0)
    fake.connected = False
    d.kick()
    await wait_until(lambda: fake.connects == 2)  # an ordinary loss


@pytest.mark.parametrize("why", ["asleep", "asleep during", "refused", "gone", "not linked"])
async def test_an_unused_permission_does_not_come_true_later(quiet, fake, monkeypatch, why):
    d, c = quiet
    await wait_until(lambda: d.state == "not_connected")
    monkeypatch.setattr(daemon_module, "PERMIT_S", 1.0)
    connect, status = fake.connect, fake.status

    async def fails():
        if why == "asleep during":
            fake.awake = False
        raise RuntimeError("session refused")

    async def other():
        state = ConsoleState.UNREACHABLE if why == "gone" else ConsoleState.NOT_SET_UP
        return replace(await status(), console=state)

    if why == "asleep":
        fake.awake = False
    elif why in ("gone", "not linked"):
        monkeypatch.setattr(fake, "status", other)
    else:
        monkeypatch.setattr(fake, "connect", fails)
    assert (await c.resume())["ready"] is False
    fake.awake = True
    monkeypatch.setattr(fake, "connect", connect)
    monkeypatch.setattr(fake, "status", status)
    await look(d, "not_connected")
    await asyncio.sleep(0.2)
    assert fake.connects == 0


async def test_an_interrupted_resume_takes_its_permission_back(quiet, fake, monkeypatch):
    d, c = quiet
    connect, begun, go = fake.connect, asyncio.Event(), asyncio.Event()

    async def slow():
        begun.set()
        await go.wait()
        await connect()

    monkeypatch.setattr(fake, "connect", slow)
    job = asyncio.create_task(c.resume())
    await begun.wait()
    job.cancel()  # Ctrl+C
    await asyncio.gather(job, return_exceptions=True)
    await wait_until(lambda: d._permitted_until == 0.0)
    go.set()
    await wait_until(lambda: d.state == "not_connected")
    assert not fake.connected


async def test_resume_outlives_one_lost_answer_and_a_refusal(quiet, fake, monkeypatch):
    d, c = quiet
    await wait_until(lambda: d.state == "not_connected")
    connect, status, looks, attempts = fake.connect, fake.status, [], []

    async def lost_once():
        looks.append(1)
        now = await status()
        return replace(now, console=ConsoleState.UNREACHABLE) if len(looks) == 1 else now

    async def refuse_once():
        attempts.append(1)
        if len(attempts) == 1:
            raise RuntimeError("Another Remote Play session is connected to host")
        await connect()

    monkeypatch.setattr(fake, "status", lost_once)
    monkeypatch.setattr(fake, "connect", refuse_once)
    assert (await c.resume())["ready"] is True and len(attempts) == 2


async def test_linking_permits_the_first_session_only(cfg, fake):
    cfg.first_session_path.touch()
    c = DaemonClient(cfg, autostart=False)
    async with running(cfg, fake, connect=False) as d:
        await wait_until(lambda: d.state == "not_connected")
        assert "linked a moment ago" in (await c.status())["last_error"] and fake.connects == 0
        await c.snapshot()
        assert fake.connects == 1 and not cfg.first_session_path.exists()
        fake.take_over()
        await look(d, "handed_over")
        assert set(await ask_everything(c)) == NEED_A_SESSION
    async with running(cfg, fake, connect=False):
        assert set(await ask_everything(c)) == NEED_A_SESSION
    await c.aclose()
    assert fake.connects == 1


@pytest.mark.parametrize("why", ["taken", "asleep"])
async def test_a_first_session_that_the_user_prevented(cfg, fake, monkeypatch, why):
    """They take the controller, or turn the console off, while the first session is being opened."""
    cfg.first_session_path.touch()
    connect = fake.connect

    async def prevented():
        fake.ended_by_console, fake.awake = why == "taken", why != "asleep"
        raise RuntimeError("the console refused")

    monkeypatch.setattr(fake, "connect", prevented)
    c = DaemonClient(cfg, autostart=False)
    async with running(cfg, fake, connect=False) as d:
        with pytest.raises(DaemonError, match="ps5-remoteplay-mcp resume"):
            await c.snapshot()
        monkeypatch.setattr(fake, "connect", connect)
        fake.awake = True
        await look(d, "handed_over" if why == "taken" else "not_connected")
        assert set(await ask_everything(c)) == NEED_A_SESSION
    await c.aclose()
    assert fake.connects == 0


async def test_linking_again_during_a_session_permits_no_second_one(quiet, fake, cfg):
    d, c = quiet
    await c.resume()
    cfg.first_session_path.touch()
    d.kick()
    await wait_until(lambda: not cfg.first_session_path.exists())
    fake.take_over()
    await look(d, "handed_over")
    assert set(await ask_everything(c)) == NEED_A_SESSION


async def test_a_used_link_whose_mark_cannot_be_removed(cfg, fake, monkeypatch):
    cfg.first_session_path.touch()
    unlink = type(cfg.first_session_path).unlink

    def locked(self, *args, **kwargs):
        if self == cfg.first_session_path:
            raise PermissionError("in use")
        return unlink(self, *args, **kwargs)

    monkeypatch.setattr(type(cfg.first_session_path), "unlink", locked)
    c = DaemonClient(cfg, autostart=False)
    async with running(cfg, fake, connect=False) as d:
        await c.snapshot()
        fake.take_over()
        await look(d, "handed_over")
        assert set(await ask_everything(c)) == NEED_A_SESSION
    await c.aclose()
    assert fake.connects == 1


async def test_an_unreadable_mark_does_not_end_the_supervision(quiet, fake, cfg, monkeypatch):
    d, c = quiet
    await c.resume()
    stat, asked = type(cfg.first_session_path).stat, []

    def denied(self, *args, **kwargs):
        if self == cfg.first_session_path:
            asked.append(1)
            raise PermissionError("in use")
        return stat(self, *args, **kwargs)

    monkeypatch.setattr(type(cfg.first_session_path), "stat", denied)
    await wait_until(lambda: bool(asked))
    fake.take_over()
    await look(d, "handed_over")


async def test_a_mark_that_cannot_be_removed_is_reported_once(quiet, cfg, monkeypatch, caplog):
    d, c = quiet
    await c.resume()

    def denied(self, *args, **kwargs):
        raise PermissionError("in use")

    monkeypatch.setattr(type(cfg.first_session_path), "unlink", denied)
    cfg.first_session_path.touch()
    for _ in range(4):
        d.kick()
        await asyncio.sleep(0.05)
    assert caplog.text.count("cannot remove console.first_session") == 1


async def test_the_session_ends_before_the_rest_command_returns(quiet, fake, monkeypatch):
    """Without a goodbye, and the console still answers "on"."""
    d, c = quiet
    await c.resume()

    async def slow():
        fake.connected = False
        for _ in range(4):
            d.kick()
            await asyncio.sleep(0.05)

    monkeypatch.setattr(fake, "standby", slow)
    await c.standby()
    await look(d, "not_connected")
    assert fake.connects == 1


async def test_no_attempt_begins_after_the_first_request_has_ended(cfg, fake, monkeypatch):
    cfg.first_session_path.touch()
    attempts = []

    async def refuse():
        attempts.append(1)
        raise RuntimeError("Another Remote Play session is connected to host")

    monkeypatch.setattr(fake, "connect", refuse)
    c = DaemonClient(cfg, autostart=False)
    async with running(cfg, fake, connect=False) as d:
        assert (await c.wait_ready(1))["ready"] is False
        await look(d, "not_connected")
        seen = len(attempts)
        await asyncio.sleep(2.5)  # longer than the next pause between attempts
        assert seen and len(attempts) == seen
    await c.aclose()


async def test_the_first_request_waits_until_the_daemon_knows_the_new_link(cfg, fake, monkeypatch):
    status, linked = fake.status, []

    async def not_yet():
        now = await status()
        return now if linked else replace(now, console=ConsoleState.NOT_SET_UP)

    monkeypatch.setattr(fake, "status", not_yet)
    c = DaemonClient(cfg, autostart=False)
    async with running(cfg, fake, connect=False) as d:
        await wait_until(lambda: d.state == "not_set_up")
        cfg.first_session_path.touch()
        request = asyncio.create_task(c.snapshot())
        await asyncio.sleep(0.3)
        linked.append(1)
        d.kick()
        assert (await request).jpeg
    await c.aclose()


async def test_resume_keeps_trying_until_a_killed_daemons_session_is_gone(quiet, fake, monkeypatch):
    d, c = quiet
    await wait_until(lambda: d.state == "not_connected")
    pauses = []

    async def refuse():
        raise RuntimeError("Another Remote Play session is connected to host")

    async def pause(seconds):
        pauses.append(seconds)
        await asyncio.sleep(0.01)

    monkeypatch.setattr(fake, "connect", refuse)
    monkeypatch.setattr(d, "_sleep", pause)
    job = asyncio.create_task(c.resume())
    await wait_until(lambda: len(pauses) > 12)
    assert max(pauses) <= 5  # the console is free after 30-40 s: an attempt must come before PERMIT_S ends
    job.cancel()
    await asyncio.gather(job, return_exceptions=True)


async def test_a_link_from_long_ago_permits_nothing(cfg, fake):
    cfg.first_session_path.touch()
    old = time.time() - daemon_module.LINK_PERMIT_S - 1
    os.utime(cfg.first_session_path, (old, old))
    c = DaemonClient(cfg, autostart=False)
    async with running(cfg, fake, connect=False):
        assert set(await ask_everything(c)) == NEED_A_SESSION
    await c.aclose()
    assert fake.connects == 0


@pytest.mark.parametrize("read_only", [False, True])
async def test_the_agent_gets_an_instruction_for_the_user(cfg, fake, read_only):
    cfg = replace(cfg, read_only=read_only)
    dc = DaemonClient(cfg, autostart=False)
    async with running(cfg, fake, connect=False), Client(build_server(cfg, dc)) as agent:
        for tool in ("snapshot", "wait_ready", "status"):
            text = _text(await agent.call_tool(tool, {}))
            assert COMMAND in text and "Never run that command yourself" in text, tool
        assert COMMAND in agent.instructions
        assert fake.connects == 0
        await dc.resume()  # what the user's command does
        assert not (await agent.call_tool("snapshot", {})).is_error
    await dc.aclose()


async def test_the_picture_window_of_a_starting_daemon_opens_no_session(cfg, fake, monkeypatch):
    started = []
    monkeypatch.setattr(viewer.subprocess, "Popen", lambda cmd, **_: started.append(cmd))
    async with running(cfg, fake, connect=False) as d:
        d.spawn_viewer = lambda: viewer.spawn_viewer(cfg)
        d.set_viewer(True)
        await look(d, "not_connected")
        d._viewer = None
    assert started[0][-1] == "view" and fake.connects == 0


def test_the_times_promised_in_the_reference():
    assert (daemon_module.RECONNECT_S, daemon_module.LINK_PERMIT_S) == (120.0, 600.0)
