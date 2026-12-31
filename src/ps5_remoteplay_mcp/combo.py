"""Plays a combo: poses with several controls held together and smooth stick motion.

Owning the controller, preemption and the release after a failure stay in `engine`.
"""

from __future__ import annotations

import time
from collections.abc import Awaitable, Callable

from .backend import Button, ConsoleBackend, Side
from .poses import CENTER, Pose

TICK_MS = 20  # stick updates while gliding: 50 per second
CATCH_UP = 0.2  # share of its duration a pose may give back to stay on schedule


class ComboInterruptedError(Exception):
    """Carries how far the combo got; the engine reports `cause` with it."""

    def __init__(self, done: int, total: int, cause: Exception) -> None:
        super().__init__(str(cause))
        self.done, self.total, self.cause = done, total, cause


class _Player:
    def __init__(
        self,
        backend: ConsoleBackend,
        pause: Callable[[float], Awaitable[None]],
        check_held: Callable[[], None],
    ) -> None:
        self.backend, self.pause, self.check_held = backend, pause, check_held
        self.down: set[Button] = set()
        self.at = dict.fromkeys(Side, CENTER)
        self.clock = time.monotonic()  # when the next pose is due

    async def buttons(self, pressed: set[Button]) -> None:
        if pressed != self.down:
            self.check_held()
            await self.backend.set_buttons(pressed)
            self.down = pressed

    async def sticks(self, target: dict[Side, tuple[float, float]]) -> None:
        for side, point in target.items():
            if point != self.at[side]:
                self.check_held()
                await self.backend.set_stick(side, *point)
                self.at[side] = point

    async def move(self, pressed: set[Button], target: dict[Side, tuple[float, float]]) -> None:
        """Games read the direction when a button goes down or up, so the stick moves in between."""
        await self.buttons(self.down & pressed)
        await self.sticks(target)
        await self.buttons(pressed)

    async def pose(self, pose: Pose) -> None:
        # Timers wake late; a late pose gives back up to a fifth of its time, or the delays of many poses
        # would add up and trip the watchdog.
        started = max(self.clock, time.monotonic() - pose.duration_ms * CATCH_UP / 1000)
        self.clock = started + pose.duration_ms / 1000
        origin, target = dict(self.at), {side: pose.stick(side) for side in Side}
        if pose.glide_ms:
            await self.buttons(set(pose.buttons))
            while (done := (time.monotonic() - started) * 1000 / pose.glide_ms) < 1:
                await self.sticks({s: _between(origin[s], target[s], done) for s in Side})
                await self.pause(min(TICK_MS, pose.glide_ms * (1 - done)))
        await self.move(set(pose.buttons), target)
        await self.pause(max(0.0, (self.clock - time.monotonic()) * 1000))


def _between(a: tuple[float, float], b: tuple[float, float], share: float) -> tuple[float, float]:
    return (a[0] + (b[0] - a[0]) * share, a[1] + (b[1] - a[1]) * share)


async def play(
    poses: tuple[Pose, ...],
    backend: ConsoleBackend,
    pause: Callable[[float], Awaitable[None]],
    check_held: Callable[[], None],
) -> None:
    """Play the poses and return to neutral. `pause` sleeps for some ms and raises when the input is
    preempted; `check_held` raises when the input was released from outside, so that a gliding stick is not
    deflected again. On any error the caller releases everything."""
    player = _Player(backend, pause, check_held)
    done = 0
    try:
        for pose in poses:
            await player.pose(pose)
            done += 1
        await player.move(set(), dict.fromkeys(Side, CENTER))
    except Exception as err:
        raise ComboInterruptedError(done, len(poses), err) from err
