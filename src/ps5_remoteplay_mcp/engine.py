"""Input engine: presses, holds and sequences built on backend primitives.

Invariant: whatever happens — exception, timeout, cancellation (client gone), watchdog —
no button stays pressed and no stick/trigger stays deflected.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass

from .backend import Button, ConsoleBackend, ConsoleError, Side
from .combo import ComboInterruptedError, play
from .outcome import Outcome
from .poses import Pose, parse_poses, total_ms

_LOG = logging.getLogger(__name__)
MAX_SEQUENCE_MS = 60_000
MAX_SEQUENCE_STEPS = 100
PRESS_MS = 80
# Short taps of these were missed by games in the field; ~250 ms registered reliably.
LONG_PRESS_MS = 250
# A stop waits this long for the running input to let go, then releases regardless. The cleanup of an input
# gives up on a hanging backend after the same time.
STOP_WAIT_S = 1.0
# After an input the release is sent a second time this much later: packets are not acknowledged, and one that
# is lost would leave the console holding the button or stick. Apart in time, or both could be lost at once.
REPEAT_AFTER_MS = 30
HUMAN_TOOK_OVER = "preempted: the user took over with the gamepad"
LONG_PRESS_BUTTONS = frozenset({Button.OPTIONS, Button.CREATE, Button.TOUCHPAD, Button.PS})


def default_press_ms(button: Button) -> int:
    return LONG_PRESS_MS if button in LONG_PRESS_BUTTONS else PRESS_MS


class InputStoppedError(ConsoleError):
    """Input ended on purpose: release_all, the user's gamepad, or the daemon stopping."""


class InputAbortedError(ConsoleError):
    """A sequence stopped part-way; the rest of it was dropped, not queued for later."""

    def __init__(
        self,
        done: int,
        total: int,
        cause: BaseException,
        sent_any: bool = True,
        in_step: bool = False,
        *,
        unit: str = "step",
    ) -> None:
        self.done, self.total = done, total
        stopped = isinstance(cause, InputStoppedError)
        if not sent_any:
            self.outcome = Outcome.NOT_SENT
        else:
            self.outcome = Outcome.CANCELLED if stopped else Outcome.UNKNOWN
        reason = str(cause) or type(cause).__name__
        text = f"input stopped after {done} of {total} {unit}s ({reason}); the remaining {unit}s were dropped"
        if in_step:
            text += f"; {unit} {done + 1} " + (
                "had started and was released early" if stopped else "may or may not have reached the console"
            )
        super().__init__(text)


@dataclass(frozen=True)
class Step:
    op: str  # press | hold | stick | trigger | wait | combo
    button: Button | None = None
    side: Side | None = None
    x: float = 0.0
    y: float = 0.0
    value: float = 0.0
    duration_ms: int = 80
    poses: tuple[Pose, ...] = ()

    @classmethod
    def combo(cls, raw_poses: object) -> Step:
        poses = parse_poses(raw_poses)
        return cls("combo", poses=poses, duration_ms=total_ms(poses))

    @classmethod
    def parse(cls, raw: dict) -> Step:
        op = raw.get("op") or raw.get("type")
        if op not in ("press", "hold", "stick", "trigger", "wait"):
            raise ValueError(f"unknown step op {op!r}; use press, hold, stick, trigger or wait")
        button = Button(str(raw["button"]).lower()) if op in ("press", "hold") else None
        default_ms = default_press_ms(button) if op == "press" else 0
        step = cls(
            op=op,
            button=button,
            side=Side(str(raw["side"]).lower()) if op in ("stick", "trigger") else None,
            x=float(raw.get("x", 0.0)),
            y=float(raw.get("y", 0.0)),
            value=float(raw.get("value", 0.0)),
            duration_ms=int(raw.get("duration_ms", raw.get("ms", default_ms))),
        )
        if step.duration_ms < 0:
            raise ValueError("duration_ms must be >= 0")
        if not (-1.0 <= step.x <= 1.0 and -1.0 <= step.y <= 1.0):
            raise ValueError("stick x and y must be within -1..1")
        if not 0.0 <= step.value <= 1.0:
            raise ValueError("trigger value must be within 0..1")
        return step


class InputEngine:
    def __init__(self, backend: ConsoleBackend, max_hold_ms: int = 10_000) -> None:
        self.backend = backend
        self.max_hold_ms = max_hold_ms
        self._lock = asyncio.Lock()
        self._preempted = asyncio.Event()
        self._generation = 0
        self.stop_reason = HUMAN_TOOK_OVER
        self._closed = False
        self.stops = 0  # bumped by every abort(): input accepted before it must not start after it
        self.busy = False  # an agent's input is running
        self._pressed: set[Button] = set()
        self._active_since: float | None = None
        self._watchdog: asyncio.Task | None = None
        self.watchdog_trips = 0

    # --- lifecycle -------------------------------------------------------
    def start(self) -> None:
        self._closed = False
        if self._watchdog is None:
            self._watchdog = asyncio.create_task(self._watch())

    async def stop(self) -> None:
        self._closed = True
        if self._watchdog:
            self._watchdog.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._watchdog
            self._watchdog = None
        await self.abort("the daemon is stopping")

    async def _watch(self) -> None:
        while True:
            await asyncio.sleep(0.25)
            since = self._active_since
            if since is not None and (time.monotonic() - since) * 1000 > self.max_hold_ms + 500:
                _LOG.warning("watchdog: input held past %d ms, releasing everything", self.max_hold_ms)
                self.watchdog_trips += 1
                self._signal_stop("held longer than the limit")
                await self._release()

    # --- primitives ------------------------------------------------------
    async def _release(self, repeat: bool = False) -> bool:
        """False when the backend could not send the release (the session is dying: the console lets go of
        everything together with it). `repeat` only for callers that own the controller: it must not let go
        of what somebody else has pressed meanwhile."""
        self._pressed = set()
        self._active_since = None
        try:
            await self.backend.release_all()
        except Exception:
            _LOG.exception("release_all failed")
            return False
        if repeat:
            with contextlib.suppress(ConsoleError):  # the release itself went out
                await self._repeat_neutral()
        return True

    async def _repeat_neutral(self) -> None:
        await asyncio.sleep(REPEAT_AFTER_MS / 1000)
        await self.backend.repeat_neutral()

    async def _release_in_time(self) -> None:
        try:
            async with asyncio.timeout(STOP_WAIT_S):
                await self._release(repeat=True)
        except TimeoutError:
            _LOG.warning("the release did not go out in %.0f s; giving up on it", STOP_WAIT_S)

    async def _clean_up(self) -> None:
        """A cancelled request must still get its buttons released, and keep the lock until that is over: what
        is left of it would let go of what the next owner has pressed. Only this cleanup is bounded: an input
        whose own send hangs keeps the controller until abort(). The real library sends without waiting."""
        release = asyncio.ensure_future(self._release_in_time())
        cancelled = None
        while not release.done():
            try:
                await asyncio.shield(release)
            except asyncio.CancelledError as err:
                cancelled = err
        if cancelled is not None:
            raise cancelled

    @contextlib.asynccontextmanager
    async def _active(self, guard: Callable[[], None] | None = None) -> AsyncIterator[None]:
        """Serialize input; on any exit path that is not clean, release everything."""
        generation = self._generation
        async with self._lock:
            # Refused queued input never owned the controller, so must not release human input.
            if self._closed:
                raise InputStoppedError("the daemon is stopping")
            if generation != self._generation:
                raise InputStoppedError(self.stop_reason)
            if guard is not None:
                guard()
            self._preempted.clear()
            clean = False
            self.busy = True
            try:
                yield
                clean = True
            finally:
                self.busy = False
                if not clean:
                    await self._clean_up()

    def _check_duration(self, duration_ms: int) -> None:
        if not 0 <= duration_ms <= self.max_hold_ms:
            raise ValueError(f"duration_ms must be within 0..{self.max_hold_ms}")

    @contextlib.asynccontextmanager
    async def _held(self) -> AsyncIterator[None]:
        """The watchdog times one held input; waits between inputs are not holds."""
        self._active_since = time.monotonic()
        try:
            yield
        finally:
            self._active_since = None

    def _check_held(self) -> None:
        """A combo sends for a long time: before each update, was it stopped, or released from outside (a lost
        session clears the mark while the input is still running)?"""
        if self._preempted.is_set():
            raise InputStoppedError(self.stop_reason)
        if self._active_since is None:
            raise ConsoleError("the input was released from outside")

    async def _do(self, step: Step) -> None:
        if step.op == "wait":
            await self._pause(step.duration_ms)
            return
        async with self._held():
            await self._hold(step)
        await self._repeat_neutral()

    async def _hold(self, step: Step) -> None:
        if step.op in ("press", "hold"):
            self._check_duration(step.duration_ms)
            self._pressed = self._pressed | {step.button}
            await self.backend.set_buttons(self._pressed)
            try:
                await self._pause(step.duration_ms)
            finally:
                self._pressed = self._pressed - {step.button}
                await self.backend.set_buttons(self._pressed)
        elif step.op == "stick":
            self._check_duration(step.duration_ms)
            await self.backend.set_stick(step.side, step.x, step.y)
            try:
                await self._pause(step.duration_ms)
            finally:
                await self.backend.set_stick(step.side, 0.0, 0.0)
        elif step.op == "trigger":
            self._check_duration(step.duration_ms)
            await self.backend.set_trigger(step.side, step.value)
            try:
                await self._pause(step.duration_ms)
            finally:
                await self.backend.set_trigger(step.side, 0.0)
        elif step.op == "combo":
            await play(step.poses, self.backend, self._pause, self._check_held)

    # --- public ops ------------------------------------------------------
    async def press(self, button: Button, duration_ms: int = PRESS_MS) -> None:
        await self.run([Step("press", button=button, duration_ms=duration_ms)])

    async def hold(self, button: Button, duration_ms: int) -> None:
        await self.run([Step("hold", button=button, duration_ms=duration_ms)])

    async def stick(self, side: Side, x: float, y: float, duration_ms: int) -> None:
        await self.run(
            [Step.parse({"op": "stick", "side": side, "x": x, "y": y, "duration_ms": duration_ms})]
        )

    async def trigger(self, side: Side, value: float, duration_ms: int) -> None:
        await self.run(
            [Step.parse({"op": "trigger", "side": side, "value": value, "duration_ms": duration_ms})]
        )

    async def run(
        self,
        steps: list[Step],
        guard: Callable[[], None] | None = None,
        check: Callable[[int, Step], Awaitable[None]] | None = None,
    ) -> None:
        """`guard` runs before each step and raises to stop the rest (e.g. the session changed). `check`
        runs after each step with nothing pressed, still owning the controller, and raises likewise."""
        if len(steps) > MAX_SEQUENCE_STEPS:
            raise ValueError(f"at most {MAX_SEQUENCE_STEPS} steps per sequence")
        if sum(s.duration_ms for s in steps) > MAX_SEQUENCE_MS:
            raise ValueError(f"a sequence may last at most {MAX_SEQUENCE_MS} ms")
        for step in steps:
            if step.op != "wait":
                self._check_duration(step.duration_ms)
        async with self._active(guard):
            sent_any = False
            for done, step in enumerate(steps):
                in_step = False
                try:
                    if self._preempted.is_set():  # stopped while the previous step was letting go
                        raise InputStoppedError(self.stop_reason)
                    if guard is not None:
                        guard()
                    in_step = step.op != "wait"
                    sent_any = sent_any or in_step
                    await self._do(step)
                    if check is not None:
                        in_step = False  # the step itself is complete
                        await self._unless_preempted(check(done, step))
                except ComboInterruptedError as stop:
                    in_pose = stop.done < stop.total  # else it failed while letting go after the last pose
                    raise InputAbortedError(
                        stop.done, stop.total, stop.cause, sent_any, in_pose, unit="pose"
                    ) from stop.cause
                except Exception as err:
                    raise InputAbortedError(done, len(steps), err, sent_any, in_step) from err

    async def _pause(self, ms: float) -> None:
        """Sleep for a step, but end at once if the input is preempted."""
        try:
            await asyncio.wait_for(self._preempted.wait(), ms / 1000)
        except TimeoutError:
            return
        raise InputStoppedError(self.stop_reason)

    async def _unless_preempted(self, check: Awaitable[None]) -> None:
        """Run a check, but end it at once if the input is preempted."""
        work = asyncio.ensure_future(check)
        stop = asyncio.ensure_future(self._preempted.wait())
        try:
            await asyncio.wait({work, stop}, return_when=asyncio.FIRST_COMPLETED)
            if stop.done():
                raise InputStoppedError(self.stop_reason)
            await work
        finally:
            work.cancel()
            stop.cancel()
            await asyncio.gather(work, stop, return_exceptions=True)

    def _signal_stop(self, reason: str) -> None:
        """Running and queued input ends with this reason; input that arrives later is not affected."""
        self.stop_reason = reason
        self._generation += 1
        self._preempted.set()

    async def abort(self, reason: str) -> bool:
        """Stop all agent input and release everything, in a bounded time even if a backend call hangs.
        True when the release was sent."""
        self.stops += 1
        self._signal_stop(reason)
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(STOP_WAIT_S), self._lock:
                return await self._release(repeat=True)
        _LOG.warning("the running input did not let go in %.0f s; releasing over it", STOP_WAIT_S)
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(STOP_WAIT_S):
                return await self._release()
        return False

    async def preempt(self) -> None:
        """The user's gamepad takes over: stop the running input (its cleanup releases everything) and
        wait until it is gone."""
        self._signal_stop(HUMAN_TOOK_OVER)
        if self._lock.locked():
            async with self._lock:
                pass

    @contextlib.asynccontextmanager
    async def manual(self) -> AsyncIterator[None]:
        """Human input uses the same lock after preempting the agent's cleanup."""
        async with self._lock:
            yield

    async def release_all(self, repeat: bool = False) -> None:
        # Not behind the lock on purpose: must work while a hold is in progress.
        await self._release(repeat)
