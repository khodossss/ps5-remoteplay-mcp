"""Field-session failures: long sequences, dead streams, stale snapshots, handing the console back."""

import asyncio
import threading
import time
from dataclasses import replace

import pytest
from mcp import Client
from mcp.types import TextContent

from ps5_remoteplay_mcp.client import DaemonClient, DaemonError
from ps5_remoteplay_mcp.config import from_env
from ps5_remoteplay_mcp.daemon import Daemon, exit_when_idle
from ps5_remoteplay_mcp.engine import InputAbortedError, InputEngine, Step
from ps5_remoteplay_mcp.mcp_server import build_server
from ps5_remoteplay_mcp.vendor.pyremoteplay.stream import RPStream

from .conftest import free_port
from .conftest import wait_until as _until


@pytest.fixture
async def client(cfg, daemon):
    c = DaemonClient(cfg, autostart=False)
    yield c
    await c.aclose()


def _text(result) -> str:
    return "\n".join(c.text for c in result.content if isinstance(c, TextContent))


# --- engine --------------------------------------------------------------
async def test_long_sequence_does_not_trip_watchdog(fake):
    await fake.connect()
    engine = InputEngine(fake, max_hold_ms=300)
    engine.start()
    steps = [
        Step.parse({"op": "press", "button": "right"}),
        Step.parse({"op": "wait", "duration_ms": 1_200}),
    ] * 2
    await engine.run(steps)
    await engine.stop()
    assert engine.watchdog_trips == 0
    assert fake.index == 2 and fake.idle


async def test_failed_step_reports_progress_and_drops_the_rest(fake):
    await fake.connect()
    engine = InputEngine(fake, max_hold_ms=1_000)
    press = Step.parse({"op": "press", "button": "right", "duration_ms": 10})
    await engine.run([press])
    fake.fail_next = RuntimeError("stream closed")
    with pytest.raises(InputAbortedError, match=r"after 0 of 3 steps \(stream closed\)") as info:
        await engine.run([press] * 3)
    assert info.value.done == 0 and info.value.total == 3
    assert fake.index == 1  # nothing after the failure was sent
    assert fake.idle


def test_menu_buttons_get_a_longer_default_press():
    assert Step.parse({"op": "press", "button": "options"}).duration_ms == 250
    assert Step.parse({"op": "press", "button": "cross"}).duration_ms == 80
    assert Step.parse({"op": "press", "button": "options", "duration_ms": 40}).duration_ms == 40


# --- daemon --------------------------------------------------------------
async def test_stalled_stream_is_reported_and_input_refused(daemon, client, fake):
    daemon.ready_timeout_s = 0.3
    fake.stall_s = 5.0  # past STALE_FRAME_S, short of STALL_RECONNECT_S
    await _until(lambda: daemon.state == "stalled")
    assert (await client.status())["daemon"] == "stalled"
    sent = len(fake.log)
    with pytest.raises(DaemonError, match="not live"):
        await client.input("press", button="cross")
    assert len(fake.log) == sent  # refused, not queued for later
    fake.stall_s = 0.0
    assert (await client.wait_ready(5))["ready"] is True
    asked = time.monotonic()
    assert (await client.status())["daemon"] == "up"
    assert daemon.last_call >= asked  # every request counts against the idle exit


async def test_long_stall_forces_a_reconnect(daemon, fake):
    fake.stall_s = 60.0
    await _until(lambda: daemon.session_epoch >= 1)
    fake.stall_s = 0.0
    await _until(lambda: daemon.state == "up" and fake.connected)


async def test_input_does_not_continue_into_a_new_session(daemon, client, fake):
    steps = [
        {"op": "press", "button": "right", "duration_ms": 10},
        {"op": "wait", "duration_ms": 1_500},
        {"op": "press", "button": "right", "duration_ms": 10},
    ]
    task = asyncio.create_task(client.input("sequence", steps=steps))
    await _until(lambda: fake.index == 1 and fake.idle)
    fake.connected = False  # stream dies; the supervisor notices and reconnects during the wait
    await _until(lambda: daemon.session_epoch == 1 and fake.connected)
    with pytest.raises(DaemonError, match=r"after 2 of 3 steps \(the Remote Play session was lost"):
        await task
    assert fake.index == 1 and fake.idle


async def test_unexpected_daemon_error_is_readable(daemon, client, monkeypatch):
    async def broken():
        raise RuntimeError("boom")

    monkeypatch.setattr(daemon, "status_dict", broken)
    with pytest.raises(DaemonError, match="RuntimeError: boom"):
        await client.status()


async def test_until_change_returns_once_the_screen_changes(client, fake):
    t0 = time.monotonic()
    snap = await client.input("press", button="right", snapshot_after_ms=5_000, until_change=True)
    assert time.monotonic() - t0 < 4.0
    assert snap.screen_changed is True and "screen_changed=true" in snap.describe()
    snap = await client.input("press", button="cross", snapshot_after_ms=50)
    assert snap.screen_changed is False


async def test_idle_daemon_exits(cfg, fake):
    d = Daemon(replace(cfg, idle_exit_s=1), fake)
    stop = asyncio.Event()
    await asyncio.wait_for(exit_when_idle(d, stop), timeout=15)
    assert stop.is_set()


async def test_idle_daemon_waits_for_the_request_it_is_answering(cfg, daemon, fake):
    """The idle time is set, not waited for: a slow computer must not make the daemon idle by itself."""
    daemon.cfg = replace(cfg, idle_exit_s=600)
    client, stop = DaemonClient(cfg, autostart=False), asyncio.Event()
    hold = asyncio.create_task(client.act("hold", button="r2", duration_ms=1_000))
    try:
        await _until(lambda: not fake.idle)
        daemon.last_call -= 1_000
        idle = asyncio.create_task(exit_when_idle(daemon, stop))
        assert (await hold).outcome == "sent"
        assert not stop.is_set() and fake.idle
        idle.cancel()
        daemon.last_call -= 1_000
        await asyncio.wait_for(exit_when_idle(daemon, stop), 15)
        assert stop.is_set()
    finally:
        hold.cancel()
        await client.aclose()


# --- MCP: wait_ready in-process, disconnect against a real daemon process ---
async def test_mcp_wait_ready(cfg, daemon):
    dc = DaemonClient(cfg, autostart=False)
    try:
        async with Client(build_server(cfg, dc)) as mcp_client:
            assert "stream is live" in _text(await mcp_client.call_tool("wait_ready", {"timeout_s": 2}))
    finally:
        await dc.aclose()


async def test_mcp_disconnect_stops_daemon_and_next_call_restarts_it(tmp_path, monkeypatch):
    monkeypatch.setenv("PS5_BACKEND", "fake")
    monkeypatch.setenv("PS5_DAEMON_ADDR", f"127.0.0.1:{free_port()}")
    monkeypatch.setenv("PS5_CONFIG_DIR", str(tmp_path))
    cfg = from_env()
    dc = DaemonClient(cfg)
    try:
        async with Client(build_server(cfg, dc)) as mcp_client:
            assert "session_up" in _text(await mcp_client.call_tool("status", {}))
            assert "disconnected" in _text(await mcp_client.call_tool("disconnect", {}))
            assert "not connected" in _text(await mcp_client.call_tool("disconnect", {}))
            assert "session_up" in _text(await mcp_client.call_tool("status", {}))  # autostarted again
            assert "disconnected" in _text(await mcp_client.call_tool("disconnect", {}))
    finally:
        await dc.shutdown()  # never leave a detached daemon behind a failed assertion
        await dc.aclose()


# --- vendored pyremoteplay ----------------------------------------------
async def test_stream_sends_from_other_threads_run_on_the_loop():
    class Transport:
        def __init__(self) -> None:
            self.threads: list[int] = []

        def is_closing(self) -> bool:
            return False

        def sendto(self, data, addr) -> None:
            self.threads.append(threading.get_ident())

    protocol = RPStream.Protocol(stream=None)
    transport = Transport()
    protocol.connection_made(transport)
    worker = threading.Thread(target=protocol.sendto, args=(b"x", ("127.0.0.1", 9)))
    worker.start()
    worker.join()
    protocol.sendto(b"y", ("127.0.0.1", 9))
    await _until(lambda: len(transport.threads) == 2)
    assert set(transport.threads) == {threading.get_ident()}


async def test_stream_close_from_a_thread_runs_after_queued_sends():
    class Transport:
        def __init__(self) -> None:
            self.events: list[str] = []

        def is_closing(self) -> bool:
            return "close" in self.events

        def sendto(self, data, addr) -> None:
            self.events.append("send")

        def close(self) -> None:
            self.events.append("close")

    protocol = RPStream.Protocol(stream=None)
    transport = Transport()
    protocol.connection_made(transport)

    def disconnect_from_worker() -> None:  # what Session.stop does from an executor thread
        protocol.sendto(b"bye", ("127.0.0.1", 9))
        protocol.close()
        protocol.sendto(b"late", ("127.0.0.1", 9))

    worker = threading.Thread(target=disconnect_from_worker)
    worker.start()
    worker.join()
    await _until(lambda: "close" in transport.events)
    await asyncio.sleep(0.05)
    assert transport.events == ["send", "close"]  # final message out, nothing after the close
