"""Combos on the engine: validation, what reaches the backend, and that nothing stays held."""

import asyncio
import math

import pytest

from ps5_remoteplay_mcp import combo as combo_module
from ps5_remoteplay_mcp.backend import Button, ConsoleError, Side
from ps5_remoteplay_mcp.combo import play
from ps5_remoteplay_mcp.engine import InputEngine, Step
from ps5_remoteplay_mcp.poses import MAX_POSES, parse_poses

from .conftest import wait_until

UP = {"direction": "up"}
LONG = 1_500


@pytest.fixture
async def engine(fake):
    await fake.connect()
    e = InputEngine(fake, max_hold_ms=2_000)
    e.start()
    yield e
    await e.stop()


def run(engine, *poses):
    return engine.run([Step.combo(list(poses))])


def ops(fake):
    return [(op, arg) for _, op, arg in fake.log]


# --- validation ------------------------------------------------------------
@pytest.mark.parametrize(
    ("poses", "message"),
    [
        (None, "poses"),
        ([], "at least 1"),
        ([{"duration_ms": 20}] * (MAX_POSES + 1), "at most 20"),
        ([{}], "duration_ms"),
        ([{"duration_ms": 19}], "greater than or equal to 20"),
        ([{"duration_ms": -100}], "duration_ms"),
        ([{"duration_ms": "100"}], "valid integer"),
        ([{"duration_ms": True}], "valid integer"),
        ([{"duration_ms": 10_001}], "duration_ms"),
        ([{"duration_ms": 6_000}, {"duration_ms": 6_000}], "12000 ms"),
        ([{"duration_ms": 100, "buttons": ["start"]}], "buttons"),
        ([{"duration_ms": 100, "buttons": ["ps"]}], "use press"),
        ([{"duration_ms": 100, "buttons": ["up", "down"]}], "opposite"),
        ([{"duration_ms": 100, "buttons": ["left", "a", "right"]}], "buttons"),
        ([{"duration_ms": 100, "glide_ms": 101}], "glide_ms"),
        ([{"duration_ms": 100, "l2": 0.5}], "l2"),  # an unknown field is an error, never ignored
        ([{"duration_ms": 100, "left_stick": {}}], "either direction"),
        ([{"duration_ms": 100, "left_stick": {"x": 1}}], "either direction"),
        ([{"duration_ms": 100, "left_stick": {"x": 1.01, "y": 0}}], r"left_stick\.x"),
        ([{"duration_ms": 100, "left_stick": {"x": 0, "y": -1.01}}], r"left_stick\.y"),
        ([{"duration_ms": 100, "left_stick": {"x": math.nan, "y": 0}}], r"left_stick\.x"),
        ([{"duration_ms": 100, "left_stick": {"x": 0, "y": math.inf}}], r"left_stick\.y"),
        ([{"duration_ms": 100, "left_stick": {"direction": "north"}}], "direction"),
        ([{"duration_ms": 100, "left_stick": {"direction": "up", "strength": 1.1}}], "strength"),
        ([{"duration_ms": 100, "left_stick": {"direction": "up", "x": 0, "y": 0}}], "either direction"),
        ([{"duration_ms": 100, "left_stick": {"x": 0, "y": 0, "strength": 1}}], "either direction"),
    ],
)
def test_invalid_combo_is_refused(poses, message):
    with pytest.raises(ValueError, match=message):
        parse_poses(poses)


def test_boundary_values_are_accepted():
    corners = [{"x": -1, "y": -1}, {"x": 1, "y": 1.0}, {"x": 0, "y": 0}]
    poses = parse_poses([{"duration_ms": 20, "glide_ms": 20, "left_stick": c} for c in corners])
    assert [p.stick(Side.LEFT) for p in poses] == [(-1, -1), (1, 1), (0, 0)]
    assert parse_poses([{"duration_ms": 10_000}])


@pytest.mark.parametrize(
    ("direction", "signs"),
    [
        ("up", (0, -1)),
        ("down", (0, 1)),
        ("left", (-1, 0)),
        ("right", (1, 0)),
        ("up_right", (1, -1)),
        ("up_left", (-1, -1)),
        ("down_right", (1, 1)),
        ("down_left", (-1, 1)),
    ],
)
def test_direction_keeps_its_strength_on_diagonals(direction, signs):
    stick = {"direction": direction, "strength": 0.6}
    x, y = parse_poses([{"duration_ms": 20, "left_stick": stick}])[0].stick(Side.LEFT)
    assert math.hypot(x, y) == pytest.approx(0.6)
    assert (math.copysign(1, x) if x else 0, math.copysign(1, y) if y else 0) == signs


async def test_combo_over_the_configured_cap_sends_nothing(engine, fake):
    with pytest.raises(ValueError, match="duration_ms"):
        await run(engine, {"duration_ms": 1_500}, {"duration_ms": 1_500})
    assert fake.log == []


def test_combo_is_not_a_sequence_step():
    with pytest.raises(ValueError, match="unknown step op"):
        Step.parse({"op": "combo", "poses": [{"duration_ms": 20}]})


# --- what the backend gets ---------------------------------------------------
async def test_stick_buttons_and_trigger_are_held_together(engine, fake):
    task = asyncio.create_task(
        run(
            engine,
            {
                "duration_ms": LONG,
                "buttons": ["r2", "cross"],
                "left_stick": {"direction": "up_right"},
                "right_stick": {"x": -0.5, "y": 0.25},
            },
        )
    )
    await wait_until(lambda: bool(fake.pressed))
    assert fake.pressed == {Button.R2, Button.CROSS}
    assert fake.sticks[Side.LEFT] == pytest.approx((math.sqrt(0.5), -math.sqrt(0.5)))
    assert fake.sticks[Side.RIGHT] == (-0.5, 0.25)
    await task
    assert fake.idle and ops(fake)[-1][0] != "release_all"  # a clean end needs no emergency release


async def test_held_controls_do_not_flicker_between_poses(engine, fake):
    await run(
        engine,
        {"duration_ms": 20, "left_stick": UP, "buttons": ["r2"]},
        {"duration_ms": 20, "left_stick": UP, "buttons": ["r2", "square"]},
        {"duration_ms": 20, "left_stick": UP, "buttons": ["r2"]},
    )
    assert ops(fake) == [
        ("stick", ("left", 0.0, -1.0)),
        ("buttons", ["r2"]),
        ("buttons", ["r2", "square"]),
        ("buttons", ["r2"]),
        ("buttons", []),
        ("stick", ("left", 0.0, 0.0)),
    ]
    assert fake.idle


async def test_glide_moves_smoothly_and_ends_on_target(engine, fake):
    await run(
        engine,
        {"duration_ms": 300, "glide_ms": 300, "left_stick": {"x": 1, "y": -0.5}},
        {"duration_ms": 300, "glide_ms": 300},
    )
    points = [arg[1:] for op, arg in ops(fake) if op == "stick"]
    peak = points.index((1.0, -0.5))
    xs = [x for x, _ in points]
    assert peak >= 2 and len(points) - peak > 2  # intermediate positions both ways
    assert xs[: peak + 1] == sorted(xs[: peak + 1])
    assert xs[peak:] == sorted(xs[peak:], reverse=True)
    assert all(y == pytest.approx(-0.5 * x) for x, y in points)  # a straight line
    assert points[-1] == (0.0, 0.0) and fake.idle


async def test_direction_outlives_a_released_button(engine, fake):
    await run(engine, {"duration_ms": 20, "left_stick": UP, "buttons": ["square"]}, {"duration_ms": 20})
    assert ops(fake) == [
        ("stick", ("left", 0.0, -1.0)),
        ("buttons", ["square"]),
        ("buttons", []),
        ("stick", ("left", 0.0, 0.0)),
    ]


class LateClock:
    """Time that only moves in pauses, each of them waking up late."""

    def __init__(self, monkeypatch, late_ms):
        self.now, self.late_ms = 0.0, late_ms
        monkeypatch.setattr(combo_module, "time", self)

    def monotonic(self):
        return self.now

    async def pause(self, ms):
        self.now += (ms + self.late_ms) / 1000


@pytest.mark.parametrize("glide_ms", [0, 500])
async def test_late_timers_do_not_add_up(fake, monkeypatch, glide_ms):
    clock = LateClock(monkeypatch, late_ms=16)
    poses = [
        {"duration_ms": 500, "glide_ms": glide_ms, **({"left_stick": UP} if i % 2 else {})} for i in range(20)
    ]
    await play(parse_poses(poses), fake, clock.pause, lambda: None)
    assert 10.0 <= clock.now < 10.1  # 20 poses of 500 ms; the watchdog allows 0.5 s over


async def test_a_stall_does_not_swallow_the_next_press(fake, monkeypatch):
    clock = LateClock(monkeypatch, late_ms=1_000)
    pressed_at = []
    set_buttons = fake.set_buttons

    async def timed(pressed):
        pressed_at.append(clock.now)
        await set_buttons(pressed)

    monkeypatch.setattr(fake, "set_buttons", timed)
    poses = parse_poses([{"duration_ms": 100}, {"duration_ms": 100, "buttons": ["cross"]}])
    await play(poses, fake, clock.pause, lambda: None)
    assert pressed_at[1] - pressed_at[0] - 1.0 == pytest.approx(0.08)  # asked for at least 80 of 100 ms


# --- release on every way out ------------------------------------------------
GLIDE = {
    "duration_ms": LONG,
    "glide_ms": LONG,
    "buttons": ["r2"],
    "left_stick": UP,
    "right_stick": {"direction": "left"},
}
HOLD = {**GLIDE, "glide_ms": 0}


def moving(fake):
    return bool(fake.pressed) and all(v != (0.0, 0.0) for v in fake.sticks.values())


@pytest.mark.parametrize("pose", [HOLD, GLIDE])
async def test_cancel_releases_everything(engine, fake, pose):
    task = asyncio.create_task(run(engine, pose))
    await wait_until(lambda: moving(fake))
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert fake.idle


@pytest.mark.parametrize("pose", [HOLD, GLIDE])
async def test_timeout_releases_everything(engine, fake, pose):
    with pytest.raises(TimeoutError):
        await asyncio.wait_for(run(engine, pose), 0.3)
    assert fake.log and fake.idle


@pytest.mark.parametrize("pose", [HOLD, GLIDE])
async def test_preempt_stops_the_combo_and_drops_later_poses(engine, fake, pose):
    task = asyncio.create_task(run(engine, pose, {"duration_ms": 20, "buttons": ["cross"]}))
    await wait_until(lambda: moving(fake))
    await engine.preempt()
    with pytest.raises(ConsoleError, match=r"after 0 of 2 poses \(preempted"):
        await task
    assert fake.idle
    assert ("buttons", ["cross"]) not in ops(fake)


async def test_backend_error_mid_combo_releases_everything(engine, fake):
    task = asyncio.create_task(run(engine, GLIDE))
    await wait_until(lambda: moving(fake))
    fake.fail_next = RuntimeError("session lost")
    with pytest.raises(ConsoleError, match="session lost"):
        await task
    assert ops(fake)[-1][0] == "release_all" and fake.idle


async def test_error_while_returning_to_neutral_still_releases(engine, fake, monkeypatch):
    set_stick = fake.set_stick

    async def fail_on_center(side, x, y):
        if (x, y) == (0.0, 0.0):
            raise RuntimeError("lost packet")
        await set_stick(side, x, y)

    monkeypatch.setattr(fake, "set_stick", fail_on_center)
    with pytest.raises(ConsoleError, match=r"after 1 of 1 poses \(lost packet"):
        await run(engine, {"duration_ms": 20, "left_stick": UP, "buttons": ["r2"]})
    assert fake.idle


async def test_release_all_during_a_glide_is_not_undone(engine, fake):
    task = asyncio.create_task(run(engine, GLIDE))
    await wait_until(lambda: moving(fake))
    await engine.release_all()
    with pytest.raises(ConsoleError, match="released from outside"):
        await task
    first_release = next(i for i, (op, _) in enumerate(ops(fake)) if op == "release_all")
    assert {op for op, _ in ops(fake)[first_release:]} == {"release_all"}
    assert fake.idle


async def test_watchdog_during_a_glide_is_not_undone(fake):
    await fake.connect()
    engine = InputEngine(fake, max_hold_ms=2_000)
    engine.start()
    task = asyncio.create_task(run(engine, GLIDE))
    await wait_until(lambda: moving(fake))
    engine._active_since -= 10  # as if the input had been stuck for 10 s
    with pytest.raises(ConsoleError, match="longer than the limit"):
        await task
    assert engine.watchdog_trips == 1 and fake.idle
    await engine.stop()


async def test_parallel_inputs_never_mix_with_a_combo(engine, fake):
    combo = {"duration_ms": 60, "buttons": ["l1", "r1"], "left_stick": UP}
    await asyncio.gather(run(engine, combo), engine.press(Button.CROSS, 20), run(engine, combo))
    pressed = [arg for op, arg in ops(fake) if op == "buttons"]
    assert pressed == [["l1", "r1"], [], ["cross"], [], ["l1", "r1"], []]
    assert fake.idle


async def test_engine_works_after_a_failed_combo(engine, fake):
    fake.fail_next = RuntimeError("boom")
    with pytest.raises(ConsoleError):
        await run(engine, HOLD)
    await engine.press(Button.RIGHT, 1)
    assert fake.index == 1 and fake.idle
