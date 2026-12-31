import asyncio
import time

import pytest

from ps5_remoteplay_mcp.backend import Button
from ps5_remoteplay_mcp.gamepad import IDLE, PadState

from .conftest import wait_until as until

pytestmark = pytest.mark.usefixtures("virtual_time")


async def test_stale_reader_callback_never_replays_input(daemon, fake):
    state = PadState(frozenset({Button.CIRCLE}))
    daemon.pad.submit(state, time.monotonic() - 2)
    await asyncio.sleep(0.02)
    assert fake.idle and not daemon.pad.active


async def test_pad_sample_expiring_while_waiting_for_cleanup_is_dropped(daemon, fake):
    async with daemon.engine.manual():
        daemon.pad.submit(PadState(frozenset({Button.CIRCLE})))
        await asyncio.sleep(0.6)
    await until(lambda: not daemon.pad.active)
    assert fake.idle
    assert not any(op == "buttons" and arg for _, op, arg in fake.log)


async def test_a_second_failure_does_not_let_a_held_button_come_back(daemon, fake):
    """A computer that hangs silences the gamepad reader and then loses the session, one after the other."""
    held = PadState(frozenset({Button.CIRCLE}))
    daemon.pad.submit(held)
    await until(lambda: fake.pressed == {Button.CIRCLE})
    await until(lambda: fake.idle)  # the reader fell silent
    fake.connected = False
    await until(lambda: daemon.session_epoch == 1 and fake.connected and daemon.state == "up")
    daemon.pad.submit(held)
    await asyncio.sleep(0.2)
    assert fake.idle
    daemon.pad.submit(IDLE)
    daemon.pad.submit(held)
    await until(lambda: fake.pressed == {Button.CIRCLE})
    await daemon.pad.reset()
    assert fake.idle
