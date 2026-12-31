"""release_all really stops input, and every answer says what is known about the action."""

import asyncio
import base64
import time
from dataclasses import replace

import httpx
import pytest
from aiohttp import web
from mcp import Client
from mcp.types import ImageContent, TextContent

from ps5_remoteplay_mcp import access
from ps5_remoteplay_mcp import daemon as daemon_module
from ps5_remoteplay_mcp.backend import Button, ConsoleError, UnconfirmedError
from ps5_remoteplay_mcp.client import DaemonClient, DaemonError
from ps5_remoteplay_mcp.daemon import SHUTDOWN, Daemon, build_app
from ps5_remoteplay_mcp.engine import InputAbortedError, InputEngine, Step
from ps5_remoteplay_mcp.gamepad import IDLE, PadState
from ps5_remoteplay_mcp.mcp_server import build_server

from .conftest import free_port
from .conftest import wait_until as until


@pytest.fixture
def cfg(cfg):
    return replace(cfg, max_hold_ms=10_000)


@pytest.fixture
async def client(cfg, daemon):
    c = DaemonClient(cfg, autostart=False)
    yield c
    await c.aclose()


@pytest.fixture
async def second(cfg, daemon):
    c = DaemonClient(cfg, autostart=False)
    yield c
    await c.aclose()


PAUSE_MS = 2_500  # a stop that a busy computer delivers late still falls into the first pause


def rights(count, pause_ms=PAUSE_MS):
    """`count` presses of `right`: fake.index counts those that got through."""
    press, wait = (
        {"op": "press", "button": "right", "duration_ms": 5},
        {"op": "wait", "duration_ms": pause_ms},
    )
    return [step for _ in range(count) for step in (press, wait)]


def text(result) -> str:
    return "\n".join(c.text for c in result.content if isinstance(c, TextContent))


# --- stopping -------------------------------------------------------------------
async def test_release_all_stops_a_sequence_of_another_client(client, second, fake):
    task = asyncio.create_task(client.input("sequence", steps=rights(4)))
    await until(lambda: fake.index == 1 and fake.idle)
    t0 = time.monotonic()
    assert (await second.release_all()).cancelled is True
    assert time.monotonic() - t0 < 5.0  # the whole sequence takes 10 s
    with pytest.raises(DaemonError, match="stopped by release_all") as info:
        await task
    assert info.value.outcome == "cancelled"
    await asyncio.sleep(PAUSE_MS / 1000 + 0.2)  # past the pause: the next press would have come
    assert fake.index == 1 and fake.idle


async def test_release_all_drops_queued_input_and_only_that(client, second, fake):
    running = asyncio.create_task(client.input("hold", button="cross", duration_ms=9_000))
    await until(lambda: Button.CROSS in fake.pressed)
    queued = [asyncio.create_task(second.input("press", button="right")) for _ in range(3)]
    await asyncio.sleep(0.2)
    await client.release_all()
    assert fake.idle
    with pytest.raises(DaemonError) as info:
        await running
    assert info.value.outcome == "cancelled" and "step 1 had started" in str(info.value)
    for task in queued:
        with pytest.raises(DaemonError) as info:
            await task
        assert info.value.outcome == "not_sent"
    assert fake.index == 0
    await client.input("press", button="right", duration_ms=5)  # nothing stays locked
    assert fake.index == 1


async def test_release_all_drops_input_that_waits_for_the_stream(daemon, client, second, fake):
    fake.stall_s = 5.0
    await until(lambda: daemon.state == "stalled")
    waiting = asyncio.create_task(client.input("press", button="right"))
    await until(lambda: daemon.inputs == 1)  # the daemon has it, however busy the computer is
    await second.release_all()
    fake.stall_s = 0.0
    with pytest.raises(DaemonError, match="release_all") as info:
        await waiting
    assert info.value.outcome == "not_sent" and fake.index == 0


@pytest.mark.parametrize("hangs", ["set_buttons", "release_all"])
async def test_stop_answers_in_bounded_time_when_the_backend_hangs(fake, hangs):
    await fake.connect()
    engine = InputEngine(fake)
    task = asyncio.create_task(engine.hold(Button.CROSS, 5_000))
    await until(lambda: bool(fake.pressed))

    async def hang(*args):
        await asyncio.sleep(3600)

    setattr(fake, hangs, hang)
    t0 = time.monotonic()
    released = await engine.abort("test")
    assert time.monotonic() - t0 < 3.0
    assert released is (hangs == "set_buttons")
    task.cancel()
    await asyncio.wait({task}, timeout=10)
    assert task.done()


async def test_a_hanging_release_does_not_keep_the_controller_of_a_cancelled_request(fake, monkeypatch):
    await fake.connect()
    engine = InputEngine(fake)
    task = asyncio.create_task(engine.hold(Button.CROSS, 5_000))
    await until(lambda: bool(fake.pressed))

    async def hang():
        await asyncio.sleep(3600)

    with monkeypatch.context() as patch:
        patch.setattr(fake, "release_all", hang)
        task.cancel()
        await asyncio.wait({task}, timeout=10)
        assert task.done() and task.cancelled()
    await asyncio.wait_for(engine.press(Button.CIRCLE, 20), 10)
    assert fake.idle


async def test_release_that_could_not_be_sent_is_not_reported_as_done(client, fake, monkeypatch):
    async def broken():
        raise ConsoleError("stream closed")

    monkeypatch.setattr(fake, "release_all", broken)
    with pytest.raises(DaemonError, match="could not be sent") as info:
        await client.release_all()
    assert info.value.outcome == "unknown"


async def test_release_all_without_a_daemon_does_not_start_one(cfg, monkeypatch):
    from ps5_remoteplay_mcp import client as module

    monkeypatch.setattr(module, "spawn_daemon", lambda *args: pytest.fail("started a daemon"))
    c = DaemonClient(cfg)
    try:
        assert (await c.release_all()).outcome == "not_sent"
    finally:
        await c.aclose()


async def test_release_all_without_a_daemon_or_session_claims_no_release(cfg, client, daemon, fake):
    """A daemon that was killed let go of nothing: the console may still hold what it pressed."""
    async with Client(build_server(cfg, client)) as mcp:
        await fake.standby()  # the daemon does not reconnect by itself
        await until(lambda: daemon.state == "standby")
        lost = text(await mcp.call_tool("release_all", {}))
    nobody = DaemonClient(replace(cfg, daemon_port=free_port()), autostart=False)
    async with Client(build_server(cfg, nobody)) as mcp:
        gone = text(await mcp.call_tool("release_all", {}))
    await nobody.aclose()
    for answer in (lost, gone):
        assert answer.startswith("nothing was sent") and "wait_ready" in answer
        assert "input released" not in answer and "nothing is held" not in answer


async def test_release_all_also_lets_go_of_the_gamepad(daemon, client, fake, patient):
    daemon.pad.submit(PadState(frozenset({Button.CIRCLE})))
    await until(lambda: fake.pressed == {Button.CIRCLE})
    await client.release_all()
    assert fake.idle
    daemon.pad.submit(IDLE)


async def test_daemon_stop_drops_running_and_waiting_input(daemon, client, second, fake):
    running = asyncio.create_task(client.input("sequence", steps=rights(4)))
    await until(lambda: fake.index == 1 and fake.idle)
    waiting = asyncio.create_task(second.input("press", button="right"))
    await asyncio.sleep(0.1)
    await daemon.stop()
    results = await asyncio.gather(running, waiting, return_exceptions=True)
    assert [r.outcome for r in results] == ["cancelled", "not_sent"]
    with pytest.raises(ConsoleError, match="stopping"):
        await daemon.engine.press(Button.RIGHT)
    assert fake.index == 1 and fake.idle


async def test_client_that_dies_mid_sequence_leaves_nothing_behind(client, fake):
    task = asyncio.create_task(client.input("sequence", steps=rights(4)))
    await until(lambda: fake.index == 1)
    task.cancel()
    await asyncio.sleep(PAUSE_MS / 1000 + 0.3)
    assert fake.index == 1 and fake.idle


async def test_rest_mode_cancels_a_running_sequence(client, second, fake):
    task = asyncio.create_task(client.input("sequence", steps=rights(4)))
    await until(lambda: fake.index == 1 and fake.idle)
    await second.standby()
    with pytest.raises(DaemonError, match="rest mode") as info:
        await task
    assert info.value.outcome == "cancelled" and fake.index == 1


async def test_gamepad_takeover_is_a_cancellation(daemon, client, fake, patient):
    task = asyncio.create_task(client.input("sequence", steps=rights(4)))
    await until(lambda: fake.index == 1 and fake.idle)
    daemon.pad.submit(PadState(frozenset({Button.CIRCLE})))
    with pytest.raises(DaemonError) as info:
        await task
    assert info.value.outcome == "cancelled"
    with pytest.raises(DaemonError, match="computer gamepad") as info:
        await client.input("press", button="right")
    assert info.value.outcome == "not_sent" and fake.index == 1


async def test_watchdog_ends_the_sequence_too(fake):
    await fake.connect()
    engine = InputEngine(fake, max_hold_ms=100)
    engine.start()
    task = asyncio.create_task(engine.run([Step.parse(s) for s in rights(2, pause_ms=10_000)]))
    await until(lambda: fake.index == 1 and fake.idle)
    await asyncio.sleep(0.05)
    engine._active_since = time.monotonic() - 10  # a hold that got stuck
    with pytest.raises(InputAbortedError, match="longer than the limit"):
        await asyncio.wait_for(task, 6)
    await engine.stop()
    assert fake.index == 1 and fake.idle


# --- what is known afterwards ------------------------------------------------------
async def test_sent_means_sent_and_no_more(client):
    done = await client.act("press", button="right", duration_ms=5)
    assert (done.outcome, done.snapshot, done.snapshot_error) == ("sent", None, None)
    done = await client.act("press", button="right", duration_ms=5, snapshot_after_ms=10)
    assert done.outcome == "sent" and done.snapshot.screen_changed is True  # evidence, not confirmation


async def test_input_without_a_picture_is_not_an_error(cfg, daemon, client, fake, monkeypatch):
    async def no_picture(*args, **kwargs):
        raise ConsoleError("no frame available")

    monkeypatch.setattr(daemon, "snapshot", no_picture)
    done = await client.act("press", button="right", duration_ms=5, snapshot_after_ms=10)
    assert (done.outcome, done.snapshot_error) == ("sent", "no frame available")
    async with Client(build_server(cfg, client)) as mcp:
        result = await mcp.call_tool("press", {"button": "right", "snapshot_after_ms": 10})
    assert not result.is_error
    assert "pressed right" in text(result) and "outcome=sent" in text(result)
    assert "no frame available" in text(result) and "Do not repeat" in text(result)
    assert fake.index == 2


async def test_bad_snapshot_options_are_found_before_the_press(client, fake):
    with pytest.raises(DaemonError, match="bad request") as info:
        await client.input("press", button="right", snapshot_after_ms="soon")
    assert info.value.outcome == "not_sent" and fake.log == []


async def test_failure_part_way_is_unknown(client, fake):
    task = asyncio.create_task(client.input("sequence", steps=rights(3)))
    await until(lambda: fake.index == 1 and fake.idle)
    fake.fail_next = RuntimeError("stream closed")
    with pytest.raises(DaemonError, match="step 3 may or may not have reached") as info:
        await task
    assert info.value.outcome == "unknown"


async def test_session_lost_right_after_the_input_is_unknown(daemon, client, fake):
    task = asyncio.create_task(client.act("press", button="right", duration_ms=5, snapshot_after_ms=5_000))
    await until(lambda: fake.index == 1 and fake.idle)
    fake.connected = False
    done = await task
    assert done.outcome == "unknown" and "may not have reached" in done.detail


async def test_without_a_new_frame_the_screen_is_not_called_unchanged(client, fake, monkeypatch):
    monkeypatch.setattr("ps5_remoteplay_mcp.daemon.FRESH_FRAME_WAIT_S", 0.1)
    fake.stall_s = 1.0  # live enough to accept input, but every frame is older than the press
    done = await client.act("press", button="cross", duration_ms=5, snapshot_after_ms=10)
    assert done.snapshot.screen_changed is None
    assert any("may predate" in w for w in done.snapshot.warnings)


async def test_refused_input_says_it_was_not_sent(cfg, daemon, client, fake):
    fake.stall_s = 5.0
    daemon.ready_timeout_s = 0.2
    await until(lambda: daemon.state == "stalled")
    async with Client(build_server(cfg, client)) as mcp:
        result = await mcp.call_tool("press", {"button": "cross"})
    assert result.is_error and "outcome=not_sent" in text(result) and "Do not repeat" not in text(result)


async def test_agent_is_told_to_look_before_repeating(cfg, client, second, fake):
    async with Client(build_server(cfg, client)) as mcp:
        task = asyncio.create_task(mcp.call_tool("sequence", {"steps": rights(4)}))
        await until(lambda: fake.index == 1 and fake.idle)
        await second.release_all()
        result = await task
        assert result.is_error
        assert "outcome=cancelled" in text(result) and "Do not repeat" in text(result)


async def test_console_acknowledgement_is_confirmed(client):
    assert (await client._call("POST", "/standby"))["outcome"] == "confirmed"
    assert (await client._call("POST", "/wake"))["outcome"] == "confirmed"


@pytest.mark.parametrize("action", ["wake", "standby"])
async def test_unacknowledged_power_command_is_unknown(client, fake, monkeypatch, action):
    async def silence():
        raise UnconfirmedError("no answer from the console")

    monkeypatch.setattr(fake, action, silence)
    with pytest.raises(DaemonError, match="no answer") as info:
        await getattr(client, action)()
    assert info.value.outcome == "unknown"


async def test_refused_power_command_is_not_sent(client, fake, monkeypatch):
    async def refuse():
        raise ConsoleError("console is unreachable")

    monkeypatch.setattr(fake, "wake", refuse)
    with pytest.raises(DaemonError, match="unreachable") as info:
        await client.wake()
    assert info.value.outcome == "not_sent"


async def test_a_stop_on_a_computer_that_hangs_still_stops(client, second, fake):
    task = asyncio.create_task(client.input("hold", button="r2", duration_ms=9_000))
    await until(lambda: bool(fake.pressed))
    asyncio.get_running_loop().call_later(0, time.sleep, 2.5)  # while the client connects
    assert (await second.release_all()).cancelled is True
    assert fake.idle
    with pytest.raises(DaemonError):
        await task


async def test_a_daemon_that_does_not_answer_in_time_is_not_taken_for_none(client, monkeypatch):
    """Only a refused connection proves that nothing runs and nothing is held."""

    async def busy(*args, **kwargs):
        raise httpx.ConnectTimeout("busy")

    monkeypatch.setattr(client._http, "get", busy)
    for call in (client.release_all, client.shutdown, client.running):
        with pytest.raises(DaemonError, match="no usable answer"):
            await call()


async def test_shutdown_is_not_reported_before_the_daemon_is_gone(client, monkeypatch):
    real, asked = client._http.get, 0

    async def busy_later(*args, **kwargs):
        nonlocal asked
        asked += 1
        if asked == 2:
            raise httpx.ConnectTimeout("busy")
        if asked > 2:
            raise httpx.ConnectError("refused")
        return await real(*args, **kwargs)

    monkeypatch.setattr(client._http, "get", busy_later)
    assert await client.shutdown() is True and asked == 3


@pytest.mark.parametrize(
    ("failure", "outcome"),
    [
        (httpx.ReadTimeout("late"), "unknown"),
        (httpx.RemoteProtocolError("closed"), "unknown"),
        (httpx.ConnectError("refused"), "not_sent"),
        (httpx.ConnectTimeout("busy"), "not_sent"),
    ],
)
async def test_lost_answer(client, monkeypatch, failure, outcome):
    real = client._http.request

    async def request(method, path, **kwargs):
        if path == "/input":
            raise failure
        return await real(method, path, **kwargs)

    monkeypatch.setattr(client._http, "request", request)
    with pytest.raises(DaemonError) as info:
        await client.input("press", button="cross")
    assert info.value.outcome == outcome


async def test_daemon_killed_during_input_is_unknown(cfg):
    """The process dies after it took the command and before it answered."""

    async def hello(request):
        return web.json_response({"app": access.APP, "protocol": access.PROTOCOL, "backend": "fake"})

    async def die(request):
        await request.read()
        request.transport.abort()
        return web.Response()

    app = web.Application()
    app.router.add_get("/v2/hello", hello)
    app.router.add_post("/v2/input", die)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, cfg.daemon_host, cfg.daemon_port).start()
    client = DaemonClient(cfg, autostart=False)
    try:
        with pytest.raises(DaemonError, match="partly done") as info:
            await client.input("press", button="cross")
        assert info.value.outcome == "unknown"
    finally:
        await client.aclose()
        await runner.cleanup()


async def test_picture_and_outcome_come_together(cfg, client):
    async with Client(build_server(cfg, client)) as mcp:
        result = await mcp.call_tool("press", {"button": "right", "snapshot_after_ms": 10})
    assert [type(c) for c in result.content] == [ImageContent, TextContent]
    assert base64.b64decode(result.content[0].data)[:2] == b"\xff\xd8"
    assert "outcome=sent" in text(result) and "screen_changed=true" in text(result)


@pytest.mark.parametrize(
    "body",
    [
        {
            "steps": [
                {"op": "press", "button": "right"},
                {"op": "press", "button": "right", "duration_ms": None},
            ]
        },
        {"steps": [{"op": "stick", "side": "left", "x": None}]},
        {"steps": ["press right"]},
        {"steps": 5},
        {"steps": [{"op": "press", "button": "right"}], "snapshot_after_ms": [1]},
    ],
)
async def test_wrong_values_are_refused_before_anything_is_sent(client, fake, body):
    with pytest.raises(DaemonError, match="bad request") as info:
        await client.act("sequence", **body)
    assert info.value.outcome == "not_sent" and fake.index == 0


async def test_daemon_stops_in_bounded_time_when_the_backend_hangs(cfg, fake, monkeypatch):
    async def hang():
        await asyncio.sleep(3600)

    monkeypatch.setattr(daemon_module, "DISCONNECT_WAIT_S", 0.2)
    d = Daemon(cfg, fake)
    await d.start()
    d.permit()
    await until(lambda: fake.connected)
    monkeypatch.setattr(fake, "release_all", hang)
    monkeypatch.setattr(fake, "disconnect", hang)
    async with asyncio.timeout(15):  # about 3 s: two stages of the engine, one of the gamepad
        await d.stop()


async def test_shutdown_goes_on_when_its_caller_is_gone(daemon, fake, monkeypatch):
    async def interrupted():
        raise asyncio.CancelledError

    app = build_app(daemon)
    route = next(r for r in app.router.routes() if getattr(r.resource, "canonical", "") == "/v2/shutdown")
    with monkeypatch.context() as patch, pytest.raises(asyncio.CancelledError):
        patch.setattr(daemon.engine, "stop", interrupted)
        await route.handler(None)
    await until(app[SHUTDOWN].is_set)


@pytest.mark.parametrize("steps", [[], [{"op": "wait", "ms": 1}]])
async def test_a_sequence_without_input_is_not_called_sent(client, fake, steps):
    assert (await client.act("sequence", steps=steps)).outcome == "not_sent"
    assert fake.index == 0
