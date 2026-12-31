"""The `combo` tool end to end: MCP client, daemon HTTP API, engine, and the vendored controller."""

import asyncio
from types import SimpleNamespace

import pytest

from ps5_remoteplay_mcp.backend import Button
from ps5_remoteplay_mcp.backend.remoteplay import RemotePlayBackend
from ps5_remoteplay_mcp.client import DaemonClient, DaemonError
from ps5_remoteplay_mcp.config import Config
from ps5_remoteplay_mcp.engine import InputEngine, Step
from ps5_remoteplay_mcp.gamepad import PadState
from ps5_remoteplay_mcp.vendor.pyremoteplay.controller import Controller
from ps5_remoteplay_mcp.vendor.pyremoteplay.stream_packets import FeedbackEvent, FeedbackHeader

from .conftest import wait_until
from .test_daemon_mcp import _image, _text, mcp_session

RUN_AND_JUMP = [
    {"duration_ms": 40, "left_stick": {"direction": "up"}, "buttons": ["r2"]},
    {"duration_ms": 40, "left_stick": {"direction": "up"}, "buttons": ["r2", "cross"]},
]
LONG_HOLD = [{"duration_ms": 1_500, "buttons": ["l1"], "right_stick": {"x": 1, "y": 0}}]


async def test_combo_tool(cfg, daemon, fake):
    async with mcp_session(cfg) as mcp:
        result = await mcp.call_tool("combo", {"poses": RUN_AND_JUMP, "snapshot_after_ms": 10})
        assert "played 2 poses in 80 ms" in _text(result)
        _image(result)
        assert ("buttons", ["cross", "r2"]) in [(op, arg) for _, op, arg in fake.log]
        assert fake.idle


async def test_combo_tool_refuses_bad_input_before_sending(cfg, daemon, fake):
    async with mcp_session(cfg) as mcp:
        for poses in ([], [{"duration_ms": 100, "l2": 0.5}], [RUN_AND_JUMP[0], {"duration_ms": 5}]):
            result = await mcp.call_tool("combo", {"poses": poses})
            assert result.is_error and "poses" in _text(result)
        too_long = await mcp.call_tool("combo", {"poses": [{"duration_ms": 9_000}] * 2})
        assert too_long.is_error and "18000 ms" in _text(too_long)
    assert fake.log == []


@pytest.fixture
async def client(cfg, daemon):
    c = DaemonClient(cfg, autostart=False)
    yield c
    await c.aclose()


async def test_client_gone_mid_combo_releases(client, fake):
    task = asyncio.create_task(client.input("combo", poses=LONG_HOLD))
    await wait_until(lambda: bool(fake.pressed))
    task.cancel()
    await wait_until(lambda: fake.idle, 1.0)


async def test_daemon_stop_mid_combo_releases(daemon, client, fake):
    task = asyncio.create_task(client.input("combo", poses=LONG_HOLD))
    await wait_until(lambda: bool(fake.pressed))
    await daemon.stop()
    assert fake.idle
    task.cancel()


async def test_human_gamepad_takes_over_a_combo(daemon, client, fake):
    task = asyncio.create_task(client.input("combo", poses=LONG_HOLD))
    await wait_until(lambda: bool(fake.pressed))
    daemon.pad.submit(PadState(frozenset({Button.CIRCLE})))
    with pytest.raises(DaemonError, match="preempted"):
        await task
    await wait_until(lambda: fake.pressed == {Button.CIRCLE})
    assert not any(any(v) for v in fake.sticks.values())
    daemon.pad.submit(PadState())
    await wait_until(lambda: fake.idle)


# Sent once more after every input, see `repeat_neutral`: a released L2, which changes nothing by itself, and
# for each stick that was used the smallest step away from the center and back.
REPEATED_RELEASE = (0x86, 0x00)


@pytest.fixture
def library(tmp_path):
    """No console: the vendored Controller runs unchanged on a session stub that records its packets."""
    sent = []
    transport = SimpleNamespace(is_closing=lambda: False)
    stream = SimpleNamespace(
        _protocol=SimpleNamespace(transport=transport),
        send_feedback=lambda kind, seq, data=b"", state=None: sent.append(
            (state.left.x, state.left.y, state.right.x, state.right.y)
            if kind == FeedbackHeader.Type.STATE
            else (data[1], data[2])  # newest event first: button id, level
        ),
    )
    controller = Controller()
    controller._session = SimpleNamespace(is_ready=True, is_stopped=False, stream=stream)
    backend = RemotePlayBackend(Config(config_dir=tmp_path))
    backend.device = SimpleNamespace(session=controller.session, controller=controller)
    return InputEngine(backend), sent


async def test_combo_through_the_real_library_controller(library):
    engine, sent = library
    pose = {
        "duration_ms": 20,
        "buttons": ["l2"],
        "left_stick": {"x": 1, "y": -1},
        "right_stick": {"x": -0.5, "y": 0},
    }
    await engine.run([Step.combo([pose])])
    top, half = 0x7FFF, int(-0.5 * 0x7FFF)
    assert sent == [
        (top, -top, 0, 0),
        (top, -top, half, 0),
        (0x86, 0xFF),  # L2 as the library's documented button: always a full press
        (0x86, 0x00),
        (0, 0, half, 0),
        (0, 0, 0, 0),
        *[(1, 0, 0, 0), (0, 0, 0, 0), (0, 0, 1, 0), (0, 0, 0, 0)],
        REPEATED_RELEASE,
    ]


@pytest.mark.parametrize("button", Button)
async def test_every_button_reaches_the_library(library, fake, button):
    engine, sent = library
    await engine.press(button, 0)
    code = FeedbackEvent.Type["SHARE" if button is Button.CREATE else button.name]
    pressed_code = code + 32 if code >= FeedbackEvent.Type.OPTIONS else code  # the library's own rule
    assert sent == [(pressed_code, 0xFF), (code, 0x00), REPEATED_RELEASE]
    await InputEngine(fake).press(button, 0)
    assert [arg for _, _, arg in fake.log] == [[button.value], []] and fake.idle
