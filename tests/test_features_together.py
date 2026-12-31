"""Input tools, stopping and looking at the screen, developed apart: every way to stop ends every kind of
input, old and new, and nothing is sent afterwards."""

import asyncio
import contextlib
from dataclasses import replace

import pytest

from ps5_remoteplay_mcp.client import DaemonClient, DaemonError
from ps5_remoteplay_mcp.gamepad import IDLE, PadState

from .conftest import wait_until
from .screens import MENU, MenuBackend
from .test_checked import press
from .test_daemon_mcp import _image, _text, mcp_session

pytestmark = pytest.mark.usefixtures("patient")

ENDS_BY_ITSELF = 3_000
# Longer than `outcome` waits, however late a busy computer delivers the stop: an answer before that proves
# that the input was stopped and did not just end.
LONG = 8_000
UP = {"direction": "up"}
LATER = {"op": "press", "button": "cross"}  # must never be reached


# op -> (body, does the call hold more than one input)
def inputs(ms: int) -> dict[str, dict]:
    return {
        "press": {"button": "down", "duration_ms": ms},
        "hold": {"button": "r2", "duration_ms": ms},
        "stick": {"side": "left", "x": 1, "y": 0, "duration_ms": ms},
        "trigger": {"side": "right", "value": 0.5, "duration_ms": ms},
        "sequence": {"steps": [{"op": "hold", "button": "l1", "duration_ms": ms}, LATER]},
        "combo": {
            "poses": [
                {"duration_ms": ms, "glide_ms": ms, "buttons": ["r2"], "left_stick": UP},
                {"duration_ms": 100, "buttons": ["cross"]},
            ]
        },
        "checked_sequence": {
            "steps": [{"op": "hold", "button": "down", "duration_ms": ms}, LATER],
            "watch": MENU,
        },
    }


INPUTS = inputs(LONG)


@pytest.fixture
def cfg(cfg):
    return replace(cfg, max_hold_ms=10_000)


@pytest.fixture
def fake(request) -> MenuBackend:
    return MenuBackend(**getattr(request, "param", {}))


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


async def outcome(task) -> str:
    """A checked sequence answers with a report, the others with an error."""
    try:
        return (await asyncio.wait_for(task, 6)).outcome
    except DaemonError as err:
        return err.outcome


async def silent(fake, daemon) -> None:
    """Nothing is held, and nothing is sent later either."""
    assert fake.idle
    sent = [entry for entry in fake.log if entry[1] != "release_all"]
    await asyncio.sleep(0.5)
    assert [entry for entry in fake.log if entry[1] != "release_all"] == sent
    assert not any("cross" in arg for _, op, arg in sent if op == "buttons")
    assert fake.idle and not daemon.engine.busy and daemon.engine.watchdog_trips == 0


async def release_all(daemon, second, fake, task):
    assert (await second.release_all()).cancelled
    return "cancelled"


async def gamepad(daemon, second, fake, task):
    daemon.pad.submit(PadState(sticks={**IDLE.sticks}, buttons=frozenset({"circle"})))
    await wait_until(lambda: "circle" in fake.pressed)
    daemon.pad.submit(IDLE)
    await wait_until(lambda: fake.idle)
    return "cancelled"


async def client_gone(daemon, second, fake, task):
    task.cancel()
    await wait_until(lambda: fake.idle and not daemon.engine.busy, 5)  # sooner than LONG


async def rest_mode(daemon, second, fake, task):
    await second.standby()
    return "cancelled"


async def backend_error(daemon, second, fake, task):
    fake.fail_next = RuntimeError("lost packet")  # met when the input lets go or moves on
    return "unknown"


async def daemon_stops(daemon, second, fake, task):
    await daemon.engine.stop()
    return "cancelled"


@pytest.mark.parametrize("stop", [release_all, gamepad, client_gone, rest_mode, backend_error, daemon_stops])
@pytest.mark.parametrize("op", INPUTS)
async def test_every_stop_ends_every_input(client, second, daemon, fake, op, stop):
    body = inputs(ENDS_BY_ITSELF if stop is backend_error else LONG)[op]
    task = asyncio.create_task(client.act(op, **body))
    await wait_until(lambda: not fake.idle)
    expected = await stop(daemon, second, fake, task)
    if expected is None:
        with contextlib.suppress(asyncio.CancelledError):
            await task
    else:
        assert await outcome(task) == expected
    await silent(fake, daemon)


@pytest.mark.parametrize("op", INPUTS)
async def test_release_all_drops_every_queued_input(client, second, daemon, fake, op):
    first = asyncio.create_task(client.act("hold", button="l1", duration_ms=LONG))
    await wait_until(lambda: not fake.idle)
    queued = asyncio.create_task(client.act(op, **INPUTS[op]))
    await asyncio.sleep(0.2)
    await second.release_all()
    assert await outcome(first) == "cancelled" and await outcome(queued) == "not_sent"
    await silent(fake, daemon)


@pytest.mark.parametrize("fake", [{"lost": (1,)}], indirect=True)
async def test_release_all_ends_a_check_that_waits_for_the_screen(client, second, daemon, fake):
    steps = press("down", "cross")
    checked = asyncio.create_task(
        client.act("checked_sequence", steps=steps, watch=MENU, step_timeout_ms=10_000)
    )
    await wait_until(lambda: fake.presses == 1 and not fake.pressed)
    assert (await second.release_all()).cancelled
    done = await asyncio.wait_for(checked, 6)
    assert done.outcome == "cancelled" and "stopped by release_all" in done.report
    assert "2..2: not sent" in done.report
    await silent(fake, daemon)


async def test_release_all_ends_a_sequence_that_waits_for_a_still_picture(client, second, daemon, fake):
    fake.backdrop = True
    checked = asyncio.create_task(client.act("checked_sequence", steps=press("cross")))
    await wait_until(lambda: daemon.engine.busy)
    await second.release_all()
    done = await asyncio.wait_for(checked, 6)
    assert done.outcome == "not_sent" and fake.presses == 0


async def test_session_lost_during_a_checked_sequence_is_unknown(client, daemon, fake, monkeypatch):
    fake.lost = (1,)
    steps = press("down", "cross")
    checked = asyncio.create_task(
        client.act("checked_sequence", steps=steps, watch=MENU, step_timeout_ms=5_000)
    )
    await wait_until(lambda: fake.presses == 1 and not fake.pressed)
    await fake.disconnect()  # the supervisor connects again: the rest must not run in the new session
    done = await asyncio.wait_for(checked, 8)
    assert done.outcome == "unknown" and fake.presses == 1
    await silent(fake, daemon)


async def test_session_lost_during_a_combo_does_not_go_on_in_the_next_one(client, daemon, fake):
    task = asyncio.create_task(client.act("combo", **INPUTS["combo"]))
    await wait_until(lambda: not fake.idle)
    await fake.disconnect()
    assert await outcome(task) == "unknown"
    await wait_until(lambda: fake.connected)
    await silent(fake, daemon)


async def test_combo_is_judged_by_the_watched_area(cfg, daemon, fake):
    fake.backdrop = True
    look = {"snapshot_after_ms": 2_500, "until_stable": True, "watch": MENU}
    async with mcp_session(cfg) as mcp:
        moved = await mcp.call_tool("combo", {"poses": [{"duration_ms": 60, "buttons": ["down"]}], **look})
        idle = await mcp.call_tool("combo", {"poses": [{"duration_ms": 60, "buttons": ["l1"]}], **look})
        refused = await mcp.call_tool("combo", {"poses": [{"duration_ms": 60}], "watch": MENU})
    _image(moved), _image(idle)
    assert "screen_changed=true" in _text(moved) and "stability=stable" in _text(moved)
    assert "outcome=sent" in _text(idle) and "screen_changed=false" in _text(idle)
    assert refused.is_error and "outcome=not_sent" in _text(refused)


async def test_a_changed_picture_never_confirms_an_input(cfg, daemon, fake):
    async with mcp_session(cfg) as mcp:
        for tool, args in (
            ("press", {"button": "down", "snapshot_after_ms": 400}),
            ("checked_sequence", {"steps": press("down"), "watch": MENU}),
            ("combo", {"poses": [{"duration_ms": 60, "buttons": ["up"]}], "snapshot_after_ms": 400}),
        ):
            text = _text(await mcp.call_tool(tool, args))
            assert "outcome=sent" in text and "confirmed" not in text


async def test_without_a_new_frame_no_area_is_called_changed(client, fake, monkeypatch):
    monkeypatch.setattr("ps5_remoteplay_mcp.daemon.FRESH_FRAME_WAIT_S", 0.1)
    fake.freeze()
    done = await client.act("press", button="down", duration_ms=5, snapshot_after_ms=10, watch=MENU)
    assert done.outcome == "sent"
    assert done.snapshot.screen_changed is None and done.snapshot.changed_area is None


async def test_combo_is_not_a_step_of_a_series(client, fake):
    combo = {"op": "combo", "poses": [{"duration_ms": 60, "buttons": ["cross"]}]}
    for op in ("sequence", "checked_sequence"):
        with pytest.raises(DaemonError, match="unknown step op") as refused:
            await client.act(op, steps=[combo])
        assert refused.value.outcome == "not_sent"
    assert fake.presses == 0


@pytest.mark.parametrize(
    "body",
    [
        {"op": "combo"},
        {"op": "combo", "poses": "x"},
        {"op": "combo", "poses": [None]},
        {"op": "checked_sequence"},
        {"op": "checked_sequence", "steps": 5},
        {"op": "checked_sequence", "steps": [None]},
        {"op": "checked_sequence", "steps": press("down"), "watch": "menu"},
        {"op": "checked_sequence", "steps": press("down"), "timeout_ms": []},
        {"op": "press", "button": "cross", "snapshot_after_ms": 100, "watch": [0, 0, 5, 5]},
    ],
)
async def test_wrong_values_are_refused_before_anything_is_sent(client, fake, body):
    with pytest.raises(DaemonError, match="bad request") as refused:
        await client.act(**body)
    assert refused.value.outcome == "not_sent" and fake.log == []


@pytest.mark.parametrize("stop", ["release_all", "shutdown"])
async def test_stop_reaches_an_input_that_waits_for_the_daemon_to_start(
    client, second, fake, monkeypatch, stop
):
    started, ensure = asyncio.Event(), client.ensure

    async def slow_start():
        await started.wait()
        await ensure()

    async def not_yet():
        return None

    monkeypatch.setattr(client, "ensure", slow_start)
    monkeypatch.setattr(second, "_hello", not_yet)
    waiting = asyncio.create_task(client.act("press", button="down"))
    await asyncio.sleep(0.05)
    await getattr(second, stop)()
    started.set()
    assert await outcome(waiting) == "not_sent"  # `cancelled` would say that a part of it went out
    assert not [entry for entry in fake.log if entry[1] == "buttons"]
    assert (await client.act("press", button="down")).outcome == "sent"  # only what waited is stopped


async def test_a_change_during_another_input_is_not_claimed_as_ones_own(client, second, fake):
    first = asyncio.create_task(
        client.act("sequence", steps=[{"op": "wait", "duration_ms": 500}, {"op": "press", "button": "down"}])
    )
    await asyncio.sleep(0.2)
    done = await second.act("press", button="l1", snapshot_after_ms=800, until_change=True)
    await first
    # its effect may arrive after ours was sent, so the answer has to say so
    assert any("another input" in w for w in done.snapshot.warnings)
    alone = await second.act("press", button="l1", snapshot_after_ms=300)
    assert not alone.snapshot.warnings and alone.snapshot.screen_changed is False
