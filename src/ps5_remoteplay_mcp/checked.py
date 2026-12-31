"""A sequence that looks at the screen after every step and stops at the first surprise.

It never decides what a screen means and never repeats an input. The caller says which area should react
(`watch`), which must not (`keep`), and per step whether a change is expected.
"""

from __future__ import annotations

import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from .backend import ConsoleError
from .engine import InputAbortedError, InputStoppedError, Step
from .outcome import Outcome
from .perception import Look, Region, Watcher, difference

MAX_STEPS = 20
MAX_TOTAL_MS = 60_000
SETTLE_MS = 250  # the next input is sent only after the watched area has rested this long
# An effect that has not shown by now is taken as none. Press to picture is 110-265 ms, but a game may
# think longer: an effect later than this after a `same` or `any` step counts for the step after it.
SAME_WAIT_S = 1.0
REST_LIMIT_S = 1.5  # an area that does not come to rest within this before the first step moves by itself
PREPARE = Step("wait", duration_ms=0)  # sent first: its check runs once the controller is ours
EXPECT = ("change", "same", "any")

# What a finished check says about its step; everything except these two stops the sequence. Not "confirmed":
# that is an `Outcome` only the console can give, a changed picture proves nothing about the game.
AS_EXPECTED, UNCHECKED = "as_expected", "sent"


class StepSurpriseError(ConsoleError):
    """The screen did not react to a step as expected."""


@dataclass(frozen=True)
class Plan:
    steps: tuple[Step, ...]
    expect: tuple[str, ...]
    watch: Region | None = None
    keep: Region | None = None
    step_timeout_ms: int = 2_000
    timeout_ms: int = 30_000

    @classmethod
    def parse(cls, body: dict, max_hold_ms: int = 10_000) -> Plan:
        """Everything is validated here, before the first input."""
        raw = body.get("steps") or []
        if not 1 <= len(raw) <= MAX_STEPS:
            raise ValueError(f"a checked sequence has 1 to {MAX_STEPS} steps, not {len(raw)}")
        steps = tuple(Step.parse({k: v for k, v in s.items() if k != "expect"}) for s in raw)
        expect = tuple(
            s.get("expect") or ("any" if step.op == "wait" else "change")
            for s, step in zip(raw, steps, strict=True)
        )
        if unknown := set(expect) - set(EXPECT):
            raise ValueError(f"unknown expect {unknown.pop()!r}; use change, same or any")
        if any(s.op == "wait" and e != "any" for s, e in zip(steps, expect, strict=True)):
            # the step before may already have taken in the change, so the wait would miss it
            raise ValueError("a wait has no effect to expect; give the input before it more step_timeout_ms")
        plan = cls(
            steps,
            expect,
            Region.parse(body.get("watch")),
            Region.parse(body.get("keep")),
            int(body.get("step_timeout_ms", 2_000)),
            int(body.get("timeout_ms", 30_000)),
        )
        if not 300 <= plan.step_timeout_ms <= 10_000:
            raise ValueError("step_timeout_ms must be within 300..10000")
        if not 1_000 <= plan.timeout_ms <= MAX_TOTAL_MS:
            raise ValueError(f"timeout_ms must be within 1000..{MAX_TOTAL_MS}")
        if any(s.op != "wait" and s.duration_ms > max_hold_ms for s in steps):
            raise ValueError(f"duration_ms must be within 0..{max_hold_ms}")
        if sum(s.duration_ms for s in steps) > plan.timeout_ms:
            raise ValueError("the steps alone last longer than timeout_ms")
        return plan


def _name(step: Step) -> str:
    return " ".join(str(v) for v in (step.op, step.button or step.side) if v is not None)


@dataclass
class Report:
    total: int
    steps: list[dict] = field(default_factory=list)  # one entry per step that was started
    stopped: str | None = None
    detail: str = ""
    acted: bool = False  # a step that presses something was started
    on_purpose: bool = False  # interrupted by release_all, the user's gamepad or the daemon stopping

    @property
    def as_expected(self) -> int:
        return sum(s["result"] == AS_EXPECTED for s in self.steps)

    @property
    def outcome(self) -> Outcome:
        """What is known about the input; what the screen did is in `stopped` and in the steps."""
        if not self.acted:
            return Outcome.NOT_SENT
        if self.stopped == "disconnected" or (self.stopped == "interrupted" and not self.on_purpose):
            return Outcome.UNKNOWN
        if self.stopped == "interrupted" or len(self.steps) < self.total:
            return Outcome.CANCELLED
        return Outcome.SENT

    def as_dict(self) -> dict:
        return {
            "total": self.total,
            "sent": len(self.steps),
            "as_expected": self.as_expected,
            "stopped": self.stopped,
            "detail": self.detail,
            "steps": self.steps,
        }


Check = Callable[[int, Step], Awaitable[None]]
Runner = Callable[[list[Step], Callable[[], None] | None, Check], Awaitable[None]]


class CheckedSequence:
    def __init__(self, plan: Plan, watcher: Watcher) -> None:
        self.plan, self.watcher = plan, watcher
        self.report = Report(len(plan.steps))
        self._base: Look | None = None  # the watched area before the step that is running
        self._keep: Look | None = None
        self._deadline = 0.0
        self._sending = 0  # the step whose input may be on its way

    async def run(self, runner: Runner, guard: Callable[[], None] | None = None) -> Report:
        """Returns a report whatever happens to the input; only cancellation passes through."""
        self._deadline = time.monotonic() + self.plan.timeout_ms / 1000

        def tracked() -> None:
            if guard is not None:
                guard()
            if self._base is None:  # not prepared yet: the next step is only PREPARE
                return
            number = len(self.report.steps) + 1
            if time.monotonic() >= self._deadline:
                raise self._stop("timeout", f"time ran out; step {number} and later were not sent")
            self._sending = number

        async def check(number: int, step: Step) -> None:
            await (self._check(number - 1, step) if number else self._prepare())

        try:
            await runner([PREPARE, *self.plan.steps], tracked, check)
        except StepSurpriseError:
            pass  # already in the report
        except Exception as err:
            if self.report.stopped is None:
                cause = err.__cause__ if isinstance(err, InputAbortedError) else err
                self.report.on_purpose = isinstance(cause, InputStoppedError)
                if self._sending > len(self.report.steps):
                    self._record(self.plan.steps[len(self.report.steps)], "interrupted")
                self.report.stopped, self.report.detail = "interrupted", str(cause) or type(cause).__name__
        return self.report

    def _stop(self, reason: str, detail: str) -> StepSurpriseError:
        self.report.stopped, self.report.detail = reason, detail
        return StepSurpriseError(detail)

    def _record(
        self, step: Step, result: str, area: Region | None = None, since: float | None = None
    ) -> None:
        self.report.acted = self.report.acted or step.op != "wait"
        self.report.steps.append(
            {
                "step": len(self.report.steps) + 1,
                "input": _name(step),
                "result": result,
                "changed_area": area.as_list() if area else None,
                "waited_ms": 0 if since is None else round((time.monotonic() - since) * 1000),
            }
        )

    async def _look(self) -> None:
        self._base = await self.watcher.look(self.plan.watch)
        self._keep = await self.watcher.look(self.plan.keep) if self.plan.keep else None

    async def _prepare(self) -> None:
        """On an area that moves by itself every step would look confirmed, so nothing is sent then."""
        for area in (self.plan.watch, self.plan.keep) if self.plan.keep else (self.plan.watch,):
            rest = await self.watcher.until_stable(area, 2 * SETTLE_MS, time.monotonic() + REST_LIMIT_S)
            if rest.outcome != "stable":
                where = f" in {rest.moving_area.as_list()}" if rest.moving_area else ""
                raise self._stop(
                    "not_still_before_start" if rest.outcome in ("moving", "timeout") else rest.outcome,
                    f"nothing was sent: before the first step the area was {rest.outcome}{where}",
                )
        await self._look()

    async def _check(self, number: int, step: Step) -> None:
        """Called after the step's input was released; raises to stop the sequence."""
        plan, since = self.plan, time.monotonic()
        limit = min(self._deadline, since + plan.step_timeout_ms / 1000)
        expect = plan.expect[number]

        def surprise(reason: str, detail: str, area: Region | None = None) -> StepSurpriseError:
            self._record(step, reason, area, since)
            return self._stop(reason, f"step {number + 1} ({_name(step)}): {detail}")

        before, kept_before = self._base, self._keep
        wait = limit if expect == "change" else min(limit, since + SAME_WAIT_S)
        change = await self.watcher.until_changed(before, plan.watch, wait)
        rest = None
        if change or expect != "change":
            rest = await self.watcher.until_stable(plan.watch, SETTLE_MS, limit)
        if await self.watcher.stream_stopped():
            raise surprise("no_frames", "sent, but no new frames came, so its effect is unknown")
        await self._look()
        if self._base is None or (plan.keep and self._keep is None):
            raise surprise("disconnected", "the session was lost, so its effect is unknown")
        if kept_before and self._keep and (kept := difference(kept_before, self._keep)).changed:
            raise surprise("unexpected_change", "the area that must stay the same changed", kept.area)

        # what the step left behind, not what flashed by during a transition
        left = difference(before, self._base)
        out_of_time = time.monotonic() >= self._deadline
        if expect == "same" and (change or left.changed):
            area = left.area or (change.area if change else None)
            raise surprise("unexpected_change", "the watched area changed", area)
        if expect == "change" and not left.changed:
            if out_of_time:
                raise surprise("timeout", "sent, but time ran out before its effect could be judged")
            how = "a change that went back" if change else "no visible change"
            raise surprise(
                "no_change",
                f"sent, with {how} in the watched area. That does not prove the press was ignored, "
                "a digit can change unnoticed: read the picture first. Nothing was repeated",
            )
        last = number + 1 == len(plan.steps)
        if rest is not None and rest.outcome != "stable" and not (last and expect == "any"):
            reason = "timeout" if out_of_time else "not_still"
            raise surprise(reason, "the watched area did not come to rest in time", rest.moving_area)
        self._record(step, UNCHECKED if expect == "any" else AS_EXPECTED, left.area, since)
