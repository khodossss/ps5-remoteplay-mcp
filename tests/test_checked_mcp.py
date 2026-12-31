"""Checked sequences on the shared input engine, the daemon and the MCP tool."""

import asyncio

import pytest

from ps5_remoteplay_mcp.backend import Button
from ps5_remoteplay_mcp.client import DaemonClient, DaemonError

from .conftest import wait_until
from .screens import MENU, MenuBackend
from .test_checked import press
from .test_daemon_mcp import _image, _text, mcp_session

pytestmark = pytest.mark.usefixtures("patient")


@pytest.fixture
def fake(request) -> MenuBackend:
    return MenuBackend(**getattr(request, "param", {}))


@pytest.fixture
async def client(cfg, daemon):
    c = DaemonClient(cfg, autostart=False)
    yield c
    await c.aclose()


async def test_mcp_checked_sequence(cfg, daemon, fake):
    async with mcp_session(cfg) as mcp:
        done = await mcp.call_tool("checked_sequence", {"steps": press("down", "cross"), "watch": MENU})
        _image(done)
        assert "sent 2 of 2 steps, 2 as expected" in _text(done)
        assert "outcome=sent" in _text(done)
        fake.lost = (4,)
        args = {"steps": press("down", "down", "cross"), "watch": MENU, "step_timeout_ms": 800}
        lost = await mcp.call_tool("checked_sequence", args)
        _image(lost)
        assert "stopped=no_change" in _text(lost) and "3..3: not sent" in _text(lost)
    assert fake.level == 1 and fake.focus == 1 and fake.idle


async def test_other_input_waits_for_the_whole_sequence(client, fake):
    checked = asyncio.create_task(client.act("checked_sequence", steps=press("down", "down"), watch=MENU))
    await wait_until(lambda: fake.presses >= 1)
    await client.input("press", button="circle")
    done = await checked
    assert "2 as expected" in done.report
    assert [arg for _, op, arg in fake.log if op == "buttons" and arg] == [["down"], ["down"], ["circle"]]


async def test_human_takes_over_during_a_check(client, daemon, fake):
    fake.lost = (1,)
    steps = press("down", "cross")
    checked = asyncio.create_task(
        client.act("checked_sequence", steps=steps, watch=MENU, step_timeout_ms=10_000)
    )
    await wait_until(lambda: fake.presses >= 1 and not fake.pressed)
    await asyncio.wait_for(daemon.engine.preempt(), 3)
    done = await asyncio.wait_for(checked, 6)
    assert done.outcome == "cancelled"
    assert "stopped=interrupted" in done.report and "1. press down: interrupted" in done.report
    assert fake.presses == 1 and fake.idle


async def test_client_gone_during_a_check(client, fake):
    checked = asyncio.create_task(client.act("checked_sequence", steps=press(*["down"] * 5), watch=MENU))
    await wait_until(lambda: fake.presses >= 1)
    checked.cancel()
    await asyncio.sleep(2.5)  # long enough for several more steps if nobody stopped them
    assert fake.presses == 1 and fake.idle
    await client.input("press", button=Button.UP.value)  # the engine is free again


async def test_queued_behind_another_client_it_is_not_confirmed_by_their_effect(client, fake):
    fake.lost = (2,)
    theirs = [{"op": "wait", "duration_ms": 800}, *press("down")]
    other = asyncio.create_task(client.input("sequence", steps=theirs))
    await asyncio.sleep(0.3)
    steps = press("down", "cross")
    done = await client.act("checked_sequence", steps=steps, watch=MENU, step_timeout_ms=900)
    await other
    assert "stopped=no_change" in done.report and fake.level == 0


async def test_too_long_a_hold_is_refused_before_the_first_input(client, fake):
    steps = [*press("down"), {"op": "hold", "button": "r2", "duration_ms": 3_000}]
    with pytest.raises(DaemonError, match="duration_ms"):
        await client.act("checked_sequence", steps=steps, watch=MENU)
    assert fake.presses == 0


async def test_impossible_area_is_refused_before_the_input(client, fake):
    with pytest.raises(DaemonError, match="smallest is"):
        await client.act("checked_sequence", steps=press("down"), watch=[0, 0, 0.001, 1])
    assert fake.presses == 0
