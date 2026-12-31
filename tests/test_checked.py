"""Checked sequences on the synthetic menu: every surprise stops them, nothing is ever repeated."""

import asyncio
import time
from dataclasses import replace

import pytest

from ps5_remoteplay_mcp.backend import Button
from ps5_remoteplay_mcp.checked import CheckedSequence, Plan
from ps5_remoteplay_mcp.engine import InputEngine, Step
from ps5_remoteplay_mcp.perception import Watcher

from .conftest import wait_until
from .screens import MENU, TITLE, MenuBackend

pytestmark = pytest.mark.usefixtures("virtual_time")


def press(*buttons: str, **extra) -> list[dict]:
    return [{"op": "press", "button": b, **extra} for b in buttons]


async def play(backend: MenuBackend, steps: list[dict], guard=None, **body):
    if not backend.connected:
        await backend.connect()
    engine = InputEngine(backend, max_hold_ms=2_000)
    plan = Plan.parse({"steps": steps, **body}, engine.max_hold_ms)
    sequence = CheckedSequence(plan, Watcher(backend.latest_frame))
    report = await sequence.run(engine.run, guard)
    assert backend.idle
    return report


def results(report) -> list[str]:
    return [s["result"] for s in report.steps]


async def test_every_step_is_as_expected():
    backend = MenuBackend(fade_s=0.2)
    report = await play(backend, press("down", "down", "cross"), watch=MENU)
    assert report.stopped is None and report.as_expected == report.total == 3
    assert (backend.level, backend.focus) == (1, 0)
    assert report.steps[0]["changed_area"][0] >= MENU[0]


async def test_lost_press_stops_before_the_confirmation():
    backend = MenuBackend(backdrop=True, lost=(2,))
    report = await play(backend, press("down", "down", "cross"), watch=MENU, step_timeout_ms=700)
    assert report.stopped == "no_change" and results(report) == ["as_expected", "no_change"]
    assert backend.presses == 2 and backend.level == 0  # not repeated, and cross never went out


async def test_moving_area_is_refused_before_the_first_input():
    backend = MenuBackend(backdrop=True)
    report = await play(backend, press("down"))
    assert report.stopped == "not_still_before_start" and backend.presses == 0
    assert "nothing was sent" in report.detail


async def test_dialog_over_the_kept_area_stops():
    backend = MenuBackend(dialog_after=2)
    keep = [0.55, 0.25, 0.8, 0.75]  # empty in this menu; the dialog covers it
    report = await play(backend, press("down", "down", "cross"), watch=MENU, keep=keep)
    assert report.stopped == "unexpected_change" and backend.presses == 2


async def test_kept_title_catches_another_menu():
    backend = MenuBackend()
    report = await play(backend, press("down", "cross", "down"), watch=MENU, keep=TITLE)
    assert report.stopped == "unexpected_change" and backend.presses == 2


async def test_edge_of_the_list_expects_no_change():
    report = await play(MenuBackend(), press("up", expect="same") + press("down"), watch=MENU)
    assert report.stopped is None and report.as_expected == 2
    report = await play(MenuBackend(), press("down", expect="same") + press("cross"), watch=MENU)
    assert report.stopped == "unexpected_change" and len(report.steps) == 1


async def test_late_effect_is_not_credited_to_the_next_step():
    """`any` does not judge its step, but the next one must not be confirmed by it."""
    backend = MenuBackend(delay_s=0.4, lost=(2,))
    steps = press("down", expect="any") + press("down", "cross")
    report = await play(backend, steps, watch=MENU, step_timeout_ms=900)
    assert results(report) == ["sent", "no_change"] and backend.level == 0


async def test_effect_during_the_rest_wait_breaks_same():
    backend = MenuBackend(delay_s=1.1)  # after the wait for a change, before the end of the rest wait
    report = await play(backend, press("down", expect="same") + press("cross"), watch=MENU)
    assert report.stopped == "unexpected_change" and backend.presses == 1


async def test_dialog_that_swallows_the_press_is_named():
    """Only the kept area changes: the reason is the dialog, not merely a missing effect."""
    backend = MenuBackend(dialog_after=1)
    watch, keep = [0.03, 0.75, 0.25, 0.95], [0.55, 0.25, 0.8, 0.75]
    report = await play(backend, press("down", "cross"), watch=watch, keep=keep, step_timeout_ms=900)
    assert report.stopped == "unexpected_change" and "stay the same" in report.detail


async def test_slow_effect_is_waited_for():
    backend = MenuBackend(delay_s=1.0)
    steps = [*press("cross"), {"op": "wait", "duration_ms": 10}, *press("down")]
    report = await play(backend, steps, watch=MENU, step_timeout_ms=6_000)
    assert report.stopped is None and (backend.level, backend.focus) == (1, 1)


async def test_frozen_stream_stops():
    backend = MenuBackend()
    task = asyncio.create_task(play(backend, press(*["down"] * 5), watch=MENU, step_timeout_ms=900))
    await wait_until(lambda: backend.presses >= 2)
    backend.freeze()
    report = await task
    assert report.stopped == "no_frames" and backend.presses == 2


async def test_lost_session_stops():
    backend = MenuBackend()
    task = asyncio.create_task(play(backend, press(*["down"] * 5), watch=MENU))
    await wait_until(lambda: backend.presses >= 1)
    await backend.disconnect()
    report = await task
    assert report.stopped == "disconnected" and backend.presses == 1


async def test_refusal_by_the_guard_is_reported():
    backend = MenuBackend()

    def guard() -> None:
        if backend.presses:
            raise RuntimeError("the user took over")

    report = await play(backend, press("down", "down"), guard, watch=MENU)
    assert report.stopped == "interrupted" and "took over" in report.detail
    assert results(report) == ["as_expected"] and backend.presses == 1


async def test_failure_inside_a_step_marks_it_as_possibly_sent():
    backend = MenuBackend()
    backend.fail_next = RuntimeError("socket closed")
    report = await play(backend, press("down", "down"), watch=MENU)
    assert report.stopped == "interrupted" and results(report) == ["interrupted"]


async def test_cancel_stops_at_once_and_releases():
    backend = MenuBackend()
    task = asyncio.create_task(play(backend, press(*["down"] * 5), watch=MENU))
    await wait_until(lambda: backend.presses >= 1)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, 10)
    await asyncio.sleep(0.5)
    assert backend.presses == 1 and backend.idle


async def test_total_time_is_bounded():
    backend, started = MenuBackend(delay_s=0.5), time.monotonic()
    report = await play(backend, press(*["down"] * 7), watch=MENU, timeout_ms=1_500)
    assert report.stopped == "timeout" and backend.presses < 7
    assert time.monotonic() - started < 5


async def test_no_time_to_look_is_not_reported_as_no_change():
    backend = MenuBackend(delay_s=0.3)
    steps = [{"op": "hold", "button": "down", "duration_ms": 950}]
    report = await play(backend, steps, watch=MENU, timeout_ms=1_000)
    assert report.stopped in (None, "timeout")  # the effect may show just in time; never "no_change"


async def test_nothing_is_sent_after_the_deadline():
    backend = MenuBackend()
    await backend.connect()
    engine = InputEngine(backend, max_hold_ms=2_000)
    other = asyncio.create_task(engine.run([Step.parse({"op": "wait", "duration_ms": 1_800})]))
    await asyncio.sleep(0.05)
    sequence = CheckedSequence(
        Plan.parse({"steps": press("down"), "watch": MENU, "timeout_ms": 1_000}),
        Watcher(backend.latest_frame),
    )
    report = await sequence.run(engine.run)
    await other
    assert report.stopped == "timeout" and report.steps == [] and backend.presses == 0


async def test_another_clients_effect_does_not_confirm_a_lost_press():
    """The picture to compare with is taken once the controller is ours, after the other input."""
    backend = MenuBackend(lost=(2,))
    await backend.connect()
    engine = InputEngine(backend, max_hold_ms=2_000)
    theirs = [Step.parse(s) for s in ({"op": "wait", "duration_ms": 700}, *press("down"))]
    other = asyncio.create_task(engine.run(theirs))
    await asyncio.sleep(0.05)
    plan = Plan.parse({"steps": press("down", "cross"), "watch": MENU, "step_timeout_ms": 900})
    report = await CheckedSequence(plan, Watcher(backend.latest_frame)).run(engine.run)
    await other
    assert report.stopped == "no_change" and backend.presses == 2 and backend.level == 0


@pytest.mark.parametrize(
    "body,why",
    [
        ({"steps": []}, "1 to 20 steps"),
        ({"steps": press(*["down"] * 21)}, "1 to 20 steps"),
        ({"steps": press("down", expect="ok")}, "unknown expect"),
        ({"steps": [{"op": "wait", "duration_ms": 9, "expect": "change"}]}, "a wait has no effect"),
        ({"steps": press("down"), "timeout_ms": 90_000}, "timeout_ms"),
        ({"steps": press("down"), "step_timeout_ms": 1}, "step_timeout_ms"),
        ({"steps": press("down", duration_ms=5_000), "timeout_ms": 2_000}, "last longer"),
        ({"steps": press("down", duration_ms=11_000)}, "within 0..10000"),
        ({"steps": press("down"), "watch": [0, 0, 640, 360]}, "not pixels"),
    ],
)
def test_bad_plans_are_refused(body, why):
    with pytest.raises(ValueError, match=why):
        Plan.parse(body)


def test_plan_accepts_the_steps_of_a_plain_sequence():
    steps = [{"op": "press", "button": "down"}, {"op": "wait", "duration_ms": 400}]
    plan = Plan.parse({"steps": steps})
    assert plan.expect == ("change", "any") and plan.steps[0].button is Button.DOWN


async def test_one_old_frame_on_a_busy_computer_is_not_a_stopped_stream():
    backend = MenuBackend()
    await backend.connect()
    fresh, asked = backend.latest_frame, 0

    def sometimes_late():
        nonlocal asked
        asked += 1
        frame = fresh()
        return replace(frame, ts=frame.ts - 2) if asked == 1 else frame

    watcher = Watcher(sometimes_late)
    assert not await watcher.stream_stopped() and asked == 2
    backend.freeze()
    await asyncio.sleep(1)
    assert await watcher.stream_stopped()


async def test_no_change_does_not_claim_that_the_press_failed():
    report = await play(MenuBackend(lost=(1,)), press("down"), watch=MENU, step_timeout_ms=700)
    assert report.stopped == "no_change" and "does not prove" in report.detail
