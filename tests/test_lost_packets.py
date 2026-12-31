"""One lost packet must not leave the console holding anything: our backend and the real protocol library
against a model of the console that applies the packets which arrive."""

import asyncio
from types import SimpleNamespace

import pytest

from ps5_remoteplay_mcp.backend import Button, Side
from ps5_remoteplay_mcp.backend.remoteplay import RemotePlayBackend
from ps5_remoteplay_mcp.config import Config
from ps5_remoteplay_mcp.engine import InputEngine, InputStoppedError, Step
from ps5_remoteplay_mcp.vendor.pyremoteplay.controller import Controller
from ps5_remoteplay_mcp.vendor.pyremoteplay.stream_packets import FeedbackHeader

pytestmark = pytest.mark.usefixtures("virtual_time")
CENTER = (0, 0)


class Console:
    """Knows how many events there have been by the packet number, as the real one must: a packet brings one
    new event and up to four older ones. Those it has missed are applied, those it knows are not."""

    def __init__(self) -> None:
        self.level: dict[int, int] = {}
        self.sticks = (CENTER, CENTER)
        self.packets = 0
        self.lose: set[int] = set()
        self.presses = 0
        self._next_event = 0

    def send_feedback(self, kind, sequence, data=b"", state=None) -> None:
        self.packets += 1
        if self.packets in self.lose:
            return
        if kind == FeedbackHeader.Type.STATE:
            self.sticks = ((state.left.x, state.left.y), (state.right.x, state.right.y))
            return
        events = [bytes(data[i : i + 3]) for i in range(0, len(data), 3)]
        missed = sequence - self._next_event + 1
        for _, code, level in reversed(events[:missed]):
            button = code - 32 if code >= 0xAC else code  # some buttons have another code while pressed
            self.presses += bool(level) and not self.level.get(button)
            self.level[button] = level
        self._next_event = sequence + 1

    @property
    def idle(self) -> bool:
        """Centered within one unit of 32767: that is what stays when the very last packet is lost."""
        return not any(self.level.values()) and all(abs(v) <= 1 for stick in self.sticks for v in stick)


@pytest.fixture
def rig(tmp_path):
    def build(lose: int | None = None):
        console, controller = Console(), Controller()
        console.lose = {lose} if lose else set()
        console._protocol = SimpleNamespace(transport=SimpleNamespace(is_closing=lambda: False))
        session = SimpleNamespace(is_ready=True, is_stopped=False, is_running=False, stream=console)
        controller._session = session
        device = SimpleNamespace(session=session, controller=controller, host="model")
        device.disconnect = lambda: setattr(device, "session", None)
        backend = RemotePlayBackend(Config(config_dir=tmp_path))
        backend.device = device
        return InputEngine(backend), console

    return build


PRESS = {"op": "press", "button": "cross"}
STICK = {"op": "stick", "side": "left", "x": 0, "y": -1, "duration_ms": 100}
INPUTS = {
    "press": [PRESS],
    "stick": [STICK],
    "trigger": [{"op": "trigger", "side": "right", "value": 0.6, "duration_ms": 100}],
    "sequence": [PRESS, STICK, {"op": "wait", "duration_ms": 200}, PRESS],
}
POSES = [
    {"duration_ms": 60, "left_stick": {"direction": "up"}, "buttons": ["r2", "cross"]},
    {"duration_ms": 60, "right_stick": {"direction": "left"}},
]


def steps(name: str) -> list[Step]:
    return [Step.combo(POSES)] if name == "combo" else [Step.parse(s) for s in INPUTS[name]]


@pytest.mark.parametrize("name", [*INPUTS, "combo"])
async def test_any_one_packet_may_be_lost(rig, name):
    engine, console = rig()
    await engine.run(steps(name))
    total, presses = console.packets, console.presses
    assert console.idle and total > 2
    for number in range(1, total + 1):
        engine, console = rig(lose=number)
        await engine.run(steps(name))
        assert console.idle, f"packet {number} of {total}"
        assert console.presses <= presses  # nothing is pressed twice because of the repetition


async def test_release_all_brings_the_stick_back(rig):
    """Even when the centering and its repetition were both lost."""
    engine, console = rig()
    await engine.stick(Side.LEFT, 0, -1, 50)
    console.sticks = ((0, -32767), CENTER)
    assert await engine.abort("stopped by release_all")
    assert console.idle


@pytest.mark.parametrize("how", ["cancel", "stop", "human", "watchdog"])
@pytest.mark.parametrize("lost", range(25))  # every packet these ends send, 0: none
async def test_early_ends_survive_a_lost_packet(rig, how, lost):
    engine, console = rig()
    engine.max_hold_ms = 500 if how == "watchdog" else 5_000
    step = Step.combo([{**POSES[0], "duration_ms": 400}])
    task = asyncio.create_task(engine.run([step, Step.parse({"op": "wait", "duration_ms": 900})]))
    await asyncio.sleep(0.05)
    assert not console.idle
    console.lose = {console.packets + lost}
    if how == "cancel":
        task.cancel()
    elif how == "stop":
        await engine.abort("stopped by release_all")
    elif how == "human":
        await engine.preempt()
    else:
        engine._active_since -= 5
        engine.start()
    result = (await asyncio.gather(task, return_exceptions=True))[0]
    assert isinstance(result, BaseException)
    assert console.idle  # before the engine stops: that releases everything again
    await engine.stop()
    assert console.idle


async def test_repetition_never_lets_go_of_what_the_user_holds(rig):
    """The agent's cleanup, its repetition included, ends before the gamepad gets the controller."""
    engine, console = rig()
    task = asyncio.create_task(engine.hold(Button.CROSS, 2_000))
    await asyncio.sleep(0.05)
    await engine.preempt()
    async with engine.manual():
        await engine.backend.set_trigger(Side.LEFT, 1.0)
        await engine.backend.set_stick(Side.LEFT, 1.0, 0.0)
        await asyncio.sleep(1)
        assert console.sticks[0] == (32767, 0) and sum(map(bool, console.level.values())) == 1
        await engine.release_all(repeat=True)
    with pytest.raises(Exception) as ended:
        await task
    assert isinstance(ended.value.__cause__, InputStoppedError) and console.idle


@pytest.mark.parametrize("first", ["preempt", "cancel", "abort"])
async def test_a_client_that_leaves_during_the_repetition_does_not_free_the_controller_early(rig, first):
    engine, console = rig()
    task = asyncio.create_task(engine.hold(Button.CROSS, 2_000))
    await asyncio.sleep(0.05)
    stopping = None
    if first == "cancel":
        task.cancel()
    else:
        stopping = asyncio.create_task(engine.preempt() if first == "preempt" else engine.abort("stopped"))
    await asyncio.sleep(0.01)  # released once, the repetition is still to come
    task.cancel()
    async with engine.manual():
        await engine.backend.set_trigger(Side.LEFT, 1.0)
        await engine.backend.set_stick(Side.LEFT, 1.0, 0.0)
        await asyncio.sleep(1)
        assert console.sticks[0] == (32767, 0) and any(console.level.values())
        await engine.release_all(repeat=True)
    with pytest.raises(asyncio.CancelledError):
        await task
    if stopping:
        await stopping
    assert console.idle


async def test_repetition_after_a_lost_session_does_nothing(rig):
    engine, console = rig()
    await engine.press(Button.CROSS)
    sent = console.packets
    engine.backend.device.disconnect()
    await engine.backend.repeat_neutral()
    assert console.packets == sent
