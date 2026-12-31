"""Long-lived daemon: owns the single Remote Play session, serves a loopback HTTP API."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import logging
import os
import signal
import subprocess
import time
from dataclasses import dataclass

from aiohttp import web

from . import access, frames, perception, readonly
from .backend import (
    Button,
    ConsoleBackend,
    ConsoleError,
    ConsoleState,
    Frame,
    Side,
    UnconfirmedError,
    make_backend,
)
from .checked import CheckedSequence, Plan
from .config import Config
from .engine import STOP_WAIT_S, InputAbortedError, InputEngine, InputStoppedError, Step
from .outcome import Outcome
from .pad_bridge import PadBridge
from .pad_reader import PadReader
from .perception import Difference, Look, Region, Stability, Watcher
from .viewer import spawn_viewer
from .winstart import TIED_ENV

_LOG = logging.getLogger(__name__)
STALE_FRAME_S = 2.0
STALL_RECONNECT_S = 10.0  # a session with no video this long is treated as dead
SHUTDOWN = web.AppKey("shutdown", asyncio.Event)
BACKOFF_MAX_S = 5.0  # `resume` must hit the moment when the console is free again, see PERMIT_S
DISCONNECT_WAIT_S = 5.0
RECONNECT_S = 120.0  # so long a lost link still belongs to the same session
PERMIT_S = 45.0  # `resume` tries for so long; a killed daemon's session blocks the console for 30-40 s
LINK_PERMIT_S = 600.0  # linking with a PIN permits the first session for so long
WAITING_STATES = ("starting", "connecting", "reconnecting", "stalled")
CHANGE_SETTLE_S = 0.4  # after the first change, let the transition finish before the snapshot
FRESH_FRAME_WAIT_S = 2.0
NO_EFFECT_S = 1.0  # until_stable: an input that shows nothing for this long is taken as without effect
STABLE_MS = 400
MIN_UNTIL_STABLE_MS = 1_500  # less cannot hold NO_EFFECT_S and STABLE_MS
EFFECT_SHOWN_S = 0.5  # motion later than this is no longer the plain effect of a press
MOTION_CHECK_S = 0.25  # is the picture still moving: the last frame is compared with one this much older
FRAME_PATH = "/frame"
OTHER_INPUT = (
    "another input was sent around the same time: a change on the screen may be its effect, not yours"
)
TIED = (
    "Windows did not let the daemon leave the MCP client's process group: when the client closes, the daemon "
    "may end at once and leave a button or stick held. Avoid long holds, and run "
    "`uvx ps5-remoteplay-mcp stop` before closing the client"
)
HOW_TO_RESUME = (
    "Nothing was sent, and nothing connects by itself. Tell the user: when the PS5 is on and free, run "
    "`uvx ps5-remoteplay-mcp resume` in a terminal, then tell me to go on. Wait for that; `status` shows "
    "whether a session is open. Never run that command yourself: it is the user's permission"
)
HANDED_OVER = (
    "the console ended the Remote Play session, as it does when the user picks up the PS5's own controller: "
    f"the console is theirs now. {HOW_TO_RESUME}"
)
NEEDS_RESUME = (
    "There is no Remote Play session, and every new one needs the user's permission: it takes the PS5's own "
    f"controller away from whoever is playing. {HOW_TO_RESUME}"
)
ASLEEP = f"the console is in standby (rest mode); `wake` turns it on, but opens no session. {NEEDS_RESUME}"
JUST_LINKED = "linked a moment ago: the first session is permitted, take a snapshot to connect"
NOT_SET_UP = "the PS5 is not set up yet: call `setup` first; if it was just linked, retry in 5 seconds"


@dataclass(frozen=True)
class AfterInput:
    """What the wait after an input has seen."""

    watch: Region | None = None
    stability: Stability | None = None
    shortly_before: Look | None = None  # the watched area a moment before the end of the wait


class Daemon:
    def __init__(self, cfg: Config, backend: ConsoleBackend | None = None) -> None:
        self.cfg = cfg
        self.backend = backend or make_backend(cfg)
        # the user's gamepad (PadBridge) keeps the real backend: read-only limits the agent
        agent_backend = readonly.ReadOnlyBackend(self.backend) if cfg.read_only else self.backend
        self.engine = InputEngine(agent_backend, cfg.max_hold_ms)
        self.pad = PadBridge(self)
        self.pad_reader: PadReader | None = None
        # starting | not_connected | connecting | up | stalled | reconnecting | handed_over | standby |
        # unreachable | not_set_up
        self.state = "starting"
        self.last_error = ""
        self.started = time.monotonic()
        self.last_call = time.monotonic()
        self.requests = 0  # being answered right now, see `exit_when_idle`
        self.inputs = 0  # accepted requests for input: tells one that another came in between
        self.ready_timeout_s = 20.0  # how long input waits for a live stream before it is refused
        self._supervisor: asyncio.Task | None = None
        self._wakeup = asyncio.Event()
        self._stopping = False
        self._was_up = False
        self.session_epoch = 0  # bumped on every session loss
        self.handed_over = False  # the console ended the last session, e.g. for the PS5's own controller
        # A new session takes the PS5's own controller away from whoever is playing, so it needs the user's
        # permission. Until this time the daemon may open one; only in memory: a restart takes it back.
        self._permitted_until = 0.0
        self._resting = False  # rest mode was asked for: the end of this session is no lost link
        self._spent_link = 0  # the link whose first session is over, in case its file cannot be removed
        self.spawn_viewer = lambda: spawn_viewer(cfg)  # tests replace it: no real window
        self._viewer: subprocess.Popen | None = None

    # --- session supervision ---------------------------------------------
    async def start(self) -> None:
        self.engine.start()
        self.pad.start()
        if self.cfg.backend != "fake":
            loop = asyncio.get_running_loop()
            self.pad_reader = PadReader(
                lambda state: loop.call_soon_threadsafe(self.pad.submit, state, time.monotonic())
            )
            self.pad_reader.start()
        self._supervisor = asyncio.create_task(self._supervise())

    @property
    def viewer_open(self) -> bool:
        return self._viewer is not None and self._viewer.poll() is None  # the user may close it

    def set_viewer(self, show: bool) -> None:
        """Open or close the picture window on the user's computer (graph `ps5-agent-bridge`, node #29)."""
        if show and not self.viewer_open:
            self._viewer = self.spawn_viewer()
        elif not show and self.viewer_open:
            self._viewer.terminate()
            self._viewer = None

    async def stop_input(self, reason: str) -> bool:
        """Stop every agent's input and the user's gamepad, and release everything. True when the release
        was sent."""
        released = await self.engine.abort(reason)
        with contextlib.suppress(TimeoutError):  # a hung backend must not hold the answer back
            async with asyncio.timeout(STOP_WAIT_S):
                await self.pad.reset()
        return released

    async def stop(self) -> None:
        self._stopping = True
        await self.engine.stop()  # first: nothing may stay pressed while the rest shuts down
        self.set_viewer(False)
        if self.pad_reader:
            await asyncio.to_thread(self.pad_reader.stop)
        with contextlib.suppress(TimeoutError):  # a hung backend must not keep the process alive
            async with asyncio.timeout(STOP_WAIT_S):
                await self.pad.stop()
        if self._supervisor:
            self._supervisor.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._supervisor
        with contextlib.suppress(Exception):
            async with asyncio.timeout(DISCONNECT_WAIT_S):
                await self.backend.disconnect()

    def kick(self) -> None:
        """Re-check the session now instead of waiting out the backoff."""
        self._wakeup.set()

    def permit(self, seconds: float = PERMIT_S) -> None:
        """The user allows one session. Ends when it is open, when the console is found asleep, or soon."""
        self._permitted_until = max(self._permitted_until, time.monotonic() + seconds)
        self.state = "connecting"
        self.kick()

    def _just_linked(self) -> bool:
        """The user has entered the PIN from the TV and no session was opened since."""
        try:
            linked = self.cfg.first_session_path.stat()
        except OSError:
            return False
        fresh = 0 <= time.time() - linked.st_mtime < LINK_PERMIT_S
        return fresh and linked.st_mtime_ns != self._spent_link

    def _spend_link(self) -> None:
        """The first session is open, or the console was taken or fell asleep before that."""
        try:
            linked = self.cfg.first_session_path.stat().st_mtime_ns
        except OSError:  # as a rule there is none
            return
        if linked == self._spent_link:
            return
        self._spent_link = linked
        try:
            self.cfg.first_session_path.unlink()
        except OSError as err:
            _LOG.warning("cannot remove %s: %s", self.cfg.first_session_path.name, err)

    async def _started(self, deadline: float) -> None:
        while self.state == "starting" and time.monotonic() < deadline:  # noqa: ASYNC110
            await asyncio.sleep(0.05)

    async def resume(self) -> bool:
        """The user permits a session. The permission does not outlive this call."""
        await self._started(time.monotonic() + 15)
        if self.state in ("up", *WAITING_STATES):  # the session is there, or its lost link is being restored
            return await self.wait_ready()
        self.permit()
        try:
            while self.state != "up" and (  # noqa: ASYNC110
                time.monotonic() < self._permitted_until or self.state in WAITING_STATES
            ):
                await asyncio.sleep(0.1)
            return self.state == "up"
        finally:
            if self.state != "up":
                self._permitted_until = 0.0

    def _refuse_without_session(self) -> None:
        if self.state in ("handed_over", "not_connected", "standby"):
            raise ConsoleError(self.last_error)

    async def standby(self) -> None:
        self.pad.require_agent()
        # without a session the backend would open one, and then end the user's game
        if not (await self.backend.status()).session_up:
            self._refuse_without_session()
            raise ConsoleError(f"rest mode needs a live session. {NEEDS_RESUME}")
        await self.engine.abort("the console is going to rest mode")
        self._resting, self._permitted_until = True, 0.0
        try:
            await self.backend.standby()
        finally:
            self._resting, self._permitted_until = False, 0.0
            self.kick()

    async def wake(self) -> None:
        """Turns the console on, no more: a session needs the user's permission."""
        await self.backend.wake()
        self.kick()

    async def _sleep(self, seconds: float) -> None:
        self._wakeup.clear()
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(self._wakeup.wait(), seconds)

    async def _supervise(self) -> None:
        backoff = 1.0
        failure = ""  # of the last attempt to connect
        tried = False  # an attempt to connect has failed since the last look at the console
        while not self._stopping:
            try:
                status = await self.backend.status()
            except Exception as err:
                self.state, self.last_error = "unreachable", str(err)
                if self.pad.active:
                    await self.pad.reset()
                await self._sleep(5)
                continue
            now = time.monotonic()
            if status.session_up:
                self._permitted_until = 0.0 if self._resting else now + RECONNECT_S  # for a lost link only
                self.handed_over = False
                self._spend_link()
                frame_age = None if status.last_frame_ts is None else time.monotonic() - status.last_frame_ts
                stale = frame_age is None or frame_age > STALE_FRAME_S
                self.state, self._was_up, backoff = ("stalled" if stale else "up"), True, 1.0
                if stale and self.pad.active:
                    await self.pad.reset()
                if frame_age is not None and frame_age > STALL_RECONNECT_S:
                    self.last_error = f"no video for {frame_age:.0f} s; reconnecting"
                    _LOG.warning("%s", self.last_error)
                    with contextlib.suppress(Exception):
                        await self.backend.disconnect()
                await self._sleep(0.5)
                continue
            if self._was_up:
                # session dropped under us: make sure nothing is left pressed, and end the epoch so
                # an input still running cannot continue into the next session
                await self.pad.reset()
                self._was_up = False
                self.session_epoch += 1
            # after an attempt it is a new goodbye: the user took the console again
            if status.ended_by_console and (tried or not self.handed_over):
                self._permitted_until, self.handed_over = 0.0, True
                self._spend_link()
                with contextlib.suppress(Exception):
                    await self.backend.disconnect()  # close what is left of the session
            tried = False
            if status.console is ConsoleState.STANDBY:
                # or it would take the console from the user who turns it on later
                self._permitted_until = 0.0
                self._spend_link()
                self.state, self.last_error = "standby", ASLEEP
                await self._sleep(5)
                continue
            if status.console is ConsoleState.NOT_SET_UP:
                self._permitted_until = 0.0
            if status.console in (ConsoleState.UNREACHABLE, ConsoleState.NOT_SET_UP):
                self.state, self.last_error = status.console.value, status.detail
                await self._sleep(5)
                continue
            if now >= self._permitted_until:
                if self.handed_over:
                    self.state, self.last_error = "handed_over", HANDED_OVER
                else:
                    self.state, self.last_error = "not_connected", NEEDS_RESUME
                if self._just_linked():
                    self.last_error = JUST_LINKED
                if failure:
                    self.last_error += f". The last attempt failed: {failure}"
                await self._sleep(5)
                continue
            self.state = "reconnecting" if self.state in ("up", "stalled", "reconnecting") else "connecting"
            try:
                await self.backend.connect()
                self.last_error = failure = ""
                if not self._permitted_until:  # taken back while the attempt was running
                    await self.backend.disconnect()
                continue
            except Exception as err:
                tried = True
                self.last_error = failure = str(err) or type(err).__name__
                _LOG.warning("connect failed (%s); retry in %.0f s", self.last_error, backoff)
            await self._sleep(max(0.05, min(backoff, self._permitted_until - time.monotonic())))
            backoff = min(backoff * 2, BACKOFF_MAX_S)

    # --- views -----------------------------------------------------------
    async def status_dict(self) -> dict:
        status = await self.backend.status()
        frame = self.backend.latest_frame()
        age = round(time.monotonic() - frame.ts, 2) if frame else None
        return {
            "daemon": self.state,
            "console": status.console.value,
            "session_up": status.session_up,
            "fps": round(status.fps, 1),
            "frame_age_s": age,
            "firmware": status.firmware,
            "app": status.app,
            "last_error": self.last_error or status.detail,
            "watchdog_trips": self.engine.watchdog_trips,
            "backend": self.cfg.backend,
            "version": access.app_version(),
            "read_only": self.cfg.read_only,
            "gamepad": self.pad_reader.name if self.pad_reader else None,
            "human_input": self.pad.active,
            "viewer": self.viewer_open,
            **({"warning": TIED} if os.environ.get(TIED_ENV) else {}),
        }

    async def wait_ready(self, timeout_s: float = 20.0) -> bool:
        """Let a request that arrives while the session is (re)connecting or stalled wait for a live
        stream, not fail. True when the stream is live."""
        deadline = time.monotonic() + timeout_s
        await self._started(deadline)
        self.kick()  # skip a pending backoff once; not in the loop, or we would hammer the console
        while self.state == "not_set_up" and self._just_linked() and time.monotonic() < deadline:  # noqa: ASYNC110
            await asyncio.sleep(0.1)  # the daemon has not noticed the new link yet
        if self.state in ("not_connected", "handed_over") and self._just_linked():
            self.permit(deadline - time.monotonic())  # no attempt begins after this request has ended
        # polling a plain state attribute the supervisor owns; an Event per transition is not worth it
        while self.state in WAITING_STATES and time.monotonic() < deadline:  # noqa: ASYNC110
            await asyncio.sleep(0.2)
        return self.state == "up"

    async def require_ready(self) -> None:
        """Input is sent only into a live stream: never queued for a session that comes back later."""
        self.pad.require_agent()
        if not await self.wait_ready(self.ready_timeout_s):
            self._refuse_without_session()
            if self.state == "not_set_up":  # waiting does not help here, linking does
                raise ConsoleError(NOT_SET_UP)
            raise ConsoleError(
                f"input not sent: the stream is not live (state: {self.state}"
                + (f"; {self.last_error}" if self.last_error else "")
                + "). Check `status` or call `wait_ready`."
            )

    def check_input(self, epoch: int, stops: int) -> None:
        if stops != self.engine.stops:
            raise InputStoppedError(self.engine.stop_reason)
        if self.session_epoch != epoch:
            raise ConsoleError("the Remote Play session was lost during this input")
        self.pad.require_agent()

    async def snapshot(
        self,
        max_width: int = 1024,
        quality: int = 80,
        before: Frame | None = None,
        sent_at: float | None = None,
        region: Region | None = None,
        after: AfterInput | None = None,
        wait: bool = True,
    ) -> dict:
        """The latest frame, or its `region` in stream resolution. With `before`/`sent_at` (a snapshot
        after input) it also says whether and where the screen differs from before the input and warns when
        no frame was decoded since the input. `wait=False`: whatever there is now, even if it is old."""
        if wait:
            await self.wait_ready()
        self._refuse_without_session()  # the last picture is from before the user took the console
        frame = self.backend.latest_frame()
        if frame is None:
            if self.state == "not_set_up":
                raise ConsoleError(NOT_SET_UP)
            raise ConsoleError(f"no frame available (daemon state: {self.state}; {self.last_error})")
        pixels = perception.crop(frame.rgb, region)
        jpeg, width, height = await asyncio.to_thread(frames.to_jpeg, pixels, max_width, quality)
        age = time.monotonic() - frame.ts
        warnings = []
        if age > STALE_FRAME_S:
            warnings.append(
                f"frame is {age:.1f} s old - stream stalled or reconnecting (state: {self.state})"
            )
        if sent_at is not None and frame.ts <= sent_at:
            warnings.append("no frame decoded since the input - this picture may predate it")
        if await asyncio.to_thread(frames.is_black, frame.rgb):
            warnings.append("frame is black - content may be blocked from Remote Play, or screen is off")
        result = {
            "jpeg_b64": base64.b64encode(jpeg).decode(),
            "frame_id": frame.frame_id,
            "age_ms": round(age * 1000),
            "width": width,
            "height": height,
            "source_width": pixels.shape[1],
            "source_height": pixels.shape[0],
            "region": region.as_list() if region else None,
            "warnings": warnings,
        }
        if after is not None and after.stability is not None:
            result["stability"] = after.stability.as_dict()
        # without a frame decoded after the input there is nothing to compare: the keys are left out
        if before is not None and (sent_at is None or frame.ts > sent_at):
            after = after or AfterInput()
            change = await self._compare(before, frame, after.watch)
            result["screen_changed"] = change.changed
            result["changed_area"] = change.area.as_list() if change.area else None
            moving = after.stability.moving_area if after.stability else None
            if after.shortly_before is not None:
                current = await asyncio.to_thread(perception.look, frame, after.watch)
                moving = perception.difference(after.shortly_before, current).area
            if moving is not None:
                warnings.append(
                    f"the picture is still moving in {moving.as_list()}: a transition that has not finished, "
                    "or a background. A background makes screen_changed worthless; then pass `watch` with an "
                    "area that only your input changes"
                )
        return result

    @staticmethod
    async def _compare(a: Frame, b: Frame, watch: Region | None) -> Difference:
        if a.frame_id == b.frame_id:
            return Difference(0, None)
        la, lb = await asyncio.gather(
            asyncio.to_thread(perception.look, a, watch), asyncio.to_thread(perception.look, b, watch)
        )
        return perception.difference(la, lb)

    def watcher(self) -> Watcher:
        """Follows the picture of the current session only."""
        epoch = self.session_epoch
        return Watcher(self.backend.latest_frame, lambda: self.session_epoch == epoch)

    async def await_after_input(
        self,
        before: Frame | None,
        sent_at: float,
        wait_ms: int,
        until_change: bool,
        until_stable: bool = False,
        watch: Region | None = None,
    ) -> AfterInput:
        """Wait `wait_ms` after the input, or less: with `until_change` until the watched area has changed
        (plus a short settle), with `until_stable` until it has also come to rest. Then wait for a frame
        decoded after the input."""
        deadline = sent_at + wait_ms / 1000
        watcher, stability, shortly_before = self.watcher(), None, None
        changed = None
        if before is not None and (until_change or until_stable):
            base = await asyncio.to_thread(perception.look, before, watch)
            limit = deadline if until_change else min(deadline, sent_at + NO_EFFECT_S)
            changed = await watcher.until_changed(base, watch, limit, after=sent_at)
        if until_stable and (changed or not until_change):
            stability = await watcher.until_stable(watch, STABLE_MS, deadline, after=sent_at)
        else:
            end = time.monotonic() + CHANGE_SETTLE_S if changed else deadline
            await asyncio.sleep(max(0.0, end - MOTION_CHECK_S - time.monotonic()))
            now = time.monotonic()
            if end - now > MOTION_CHECK_S / 2 and now - sent_at >= EFFECT_SHOWN_S:
                shortly_before = await watcher.look(watch)
            await asyncio.sleep(max(0.0, end - time.monotonic()))
        fresh_deadline = time.monotonic() + FRESH_FRAME_WAIT_S
        while time.monotonic() < fresh_deadline:
            cur = self.backend.latest_frame()
            if cur is not None and cur.ts > sent_at:
                break
            await asyncio.sleep(0.02)
        return AfterInput(watch, stability, shortly_before)

    async def wait_stable(self, watch: Region | None, stable_ms: int, timeout_ms: int, **picture) -> dict:
        """Wait until the picture rests; the answer carries the screen unless the session was lost."""
        await self.wait_ready(timeout_ms / 1000)
        self._refuse_without_session()
        frame = self.backend.latest_frame()
        if frame is None:
            return await self.snapshot(wait=False)  # raises with the reason: standby, not set up, ...
        if watch is not None:
            watch.pixels(frame.rgb.shape[1], frame.rgb.shape[0])
        deadline = time.monotonic() + (timeout_ms / 1000 if self.state == "up" else 0)
        stability = await self.watcher().until_stable(watch, stable_ms, deadline)
        result: dict = {"stability": stability.as_dict()}
        if stability.outcome != "disconnected":
            with contextlib.suppress(ConsoleError):  # lost just now: how the wait ended still counts
                result["snapshot"] = await self.snapshot(**picture, wait=False)
        return result

    async def checked_sequence(self, plan: Plan, stops: int, max_width: int, quality: int) -> dict:
        """A stop is an answer, not an error: the report says which inputs went out. `stops`: the engine's
        counter when the request came in, so that release_all ends the whole sequence."""
        await self.require_ready()
        frame, epoch = self.backend.latest_frame(), self.session_epoch
        for area in (plan.watch, plan.keep):
            if area and frame:
                area.pixels(frame.rgb.shape[1], frame.rgb.shape[0])
        sequence = CheckedSequence(plan, self.watcher())
        report = await sequence.run(self.engine.run, lambda: self.check_input(epoch, stops))
        result: dict = {"ok": True, "outcome": report.outcome, "report": report.as_dict()}
        if report.acted and self.session_epoch != epoch:
            result["outcome"] = Outcome.UNKNOWN
            result["detail"] = "the session was lost during the sequence"
        try:
            result["snapshot"] = await self.snapshot(max_width, quality, wait=False)
        except Exception as err:  # the inputs are out: nothing may hide the report
            _LOG.warning("no picture after a checked sequence: %s", err)
            result["snapshot_error"] = str(err) or type(err).__name__
        return result

    async def latency(self, samples: int = 10) -> dict:
        """Median press -> visible change, alternating right/left (home screen is a good bench)."""
        stops = self.engine.stops
        await self.require_ready()
        epoch = self.session_epoch
        results = []
        for i in range(samples):
            before = self.backend.latest_frame()
            if before is None:
                raise ConsoleError("no frames")
            base = await asyncio.to_thread(frames.small_gray, before.rgb)
            t0 = time.monotonic()
            await self.engine.run(
                [Step("press", button=Button.RIGHT if i % 2 == 0 else Button.LEFT, duration_ms=80)],
                lambda: self.check_input(epoch, stops),
            )
            seen = before.frame_id
            while time.monotonic() - t0 < 3.0:
                cur = self.backend.latest_frame()
                if cur and cur.frame_id != seen:
                    seen = cur.frame_id
                    gray = await asyncio.to_thread(frames.small_gray, cur.rgb)
                    if frames.changed_fraction(base, gray) > 0.002:
                        results.append((cur.ts - t0) * 1000)
                        break
                await asyncio.sleep(0.005)
            await asyncio.sleep(0.8)
        results.sort()
        median = results[len(results) // 2] if results else None
        return {"samples_ms": [round(r) for r in results], "median_ms": median and round(median)}


# --- HTTP API ------------------------------------------------------------
def _side(value) -> Side:
    return Side(str(value).lower())


async def _json(request: web.Request) -> dict:
    try:
        body = await request.json() if request.can_read_body else {}
    except (RecursionError, LookupError) as err:  # nested too deep, or an unknown charset
        raise ValueError(f"unreadable body: {type(err).__name__}") from err
    if not isinstance(body, dict):
        raise ValueError("the body must be a JSON object")
    return body


def _region(query: str | None) -> Region | None:
    """`left,top,right,bottom` from a query string."""
    return None if not query else Region.parse([float(v) for v in query.split(",")])


def build_app(daemon: Daemon, token: str | None = None) -> web.Application:
    """The API under `/v2`. Callers and rules: `access.py`."""
    routes = web.RouteTableDef()
    token = token or access.load_token(daemon.cfg)
    hello_path, frame_path = access.API_PREFIX + "/hello", access.API_PREFIX + FRAME_PATH
    action_paths = {access.API_PREFIX + path for path in access.ACTIONS}

    @routes.get("/hello")
    async def hello(request: web.Request) -> web.Response:
        """Who listens here. The only path without a token: a client needs it to explain a refusal."""
        return web.json_response(
            {
                "app": access.APP,
                "protocol": access.PROTOCOL,
                "version": access.app_version(),
                "backend": daemon.cfg.backend,
                "read_only": daemon.cfg.read_only,
                "launch_id": os.environ.get(access.LAUNCH_ID_ENV, ""),
            }
        )

    @routes.get("/status")
    async def status(request: web.Request) -> web.Response:
        return web.json_response({**await daemon.status_dict(), "settings": daemon.cfg.stream_settings()})

    @routes.get("/wait_ready")
    async def wait_ready(request: web.Request) -> web.Response:
        timeout_s = max(0.0, min(float(request.query.get("timeout_s", 30)), 60.0))
        ready = await daemon.wait_ready(timeout_s)
        return web.json_response(
            {"ready": ready, **await daemon.status_dict(), "settings": daemon.cfg.stream_settings()}
        )

    @routes.get("/snapshot")
    async def snapshot(request: web.Request) -> web.Response:
        q = request.query
        return web.json_response(
            await daemon.snapshot(
                int(q.get("max_width", 1024)), int(q.get("quality", 80)), region=_region(q.get("region"))
            )
        )

    @routes.get("/wait_stable")
    async def wait_stable(request: web.Request) -> web.Response:
        q = request.query
        stable_ms = max(100, min(int(q.get("stable_ms", STABLE_MS)), 5_000))
        timeout_ms = max(0, min(int(q.get("timeout_ms", 5_000)), 30_000))
        return web.json_response(
            await daemon.wait_stable(
                _region(q.get("watch")),
                stable_ms,
                timeout_ms,
                max_width=int(q.get("max_width", 1024)),
                quality=int(q.get("quality", 80)),
            )
        )

    @routes.get(FRAME_PATH)
    async def frame(request: web.Request) -> web.Response:
        """The newest frame as JPEG for the viewer window; 204 while it is still frame `after`.
        Ids restart with every session, so "different", not "greater"."""
        q = request.query
        cur = daemon.backend.latest_frame()
        if cur is None or cur.frame_id == int(q.get("after", 0)):
            return web.Response(status=204)
        jpeg, _, _ = await asyncio.to_thread(
            frames.to_jpeg, cur.rgb, int(q.get("max_width", 1920)), int(q.get("quality", 85))
        )
        return web.Response(body=jpeg, content_type="image/jpeg", headers={"X-Frame-Id": str(cur.frame_id)})

    @routes.post("/input")
    async def input_(request: web.Request) -> web.Response:
        stops = daemon.engine.stops  # first: a stop from now on also covers this input
        body = await _json(request)
        op = body.get("op")
        if op == "release_all":
            return await release_all()
        # Everything is read before sending: a bad value found afterwards would look like input not sent.
        try:
            max_width, quality = int(body.get("max_width", 1024)), int(body.get("quality", 80))
            if op == "checked_sequence":
                plan = Plan.parse(body, daemon.cfg.max_hold_ms)
            elif op == "sequence":
                steps = [Step.parse(s) for s in body.get("steps", [])]
            elif op in ("press", "hold", "stick", "trigger"):
                steps = [Step.parse(body)]
            elif op == "combo":
                steps = [Step.combo(body.get("poses"))]
            else:
                raise ValueError(f"unknown op {op!r}")
            ms, watch = body.get("snapshot_after_ms"), Region.parse(body.get("watch"))
            wait_ms = None if ms is None else max(0, min(int(ms), 10_000))
            until_change, until_stable = bool(body.get("until_change")), bool(body.get("until_stable"))
            # a checked sequence looks at its `watch` after every step without being asked for a picture
            if op != "checked_sequence" and wait_ms is None and (watch or until_stable):
                raise ValueError("watch and until_stable need snapshot_after_ms")
            if until_stable and wait_ms < MIN_UNTIL_STABLE_MS:
                raise ValueError(f"until_stable needs snapshot_after_ms of at least {MIN_UNTIL_STABLE_MS}")
        except (TypeError, AttributeError, OverflowError) as err:  # null, a list for a number, infinity
            raise ValueError(f"wrong value in the input: {err}") from err
        if op == "checked_sequence":
            daemon.inputs += 1
            return web.json_response(await daemon.checked_sequence(plan, stops, max_width, quality))
        daemon.inputs += 1
        mine, shared = daemon.inputs, daemon.engine.busy
        await daemon.require_ready()
        before = daemon.backend.latest_frame()
        if watch and before:  # an impossible area must be refused before the input, not after it
            watch.pixels(before.rgb.shape[1], before.rgb.shape[0])
        epoch = daemon.session_epoch

        own_turn = False

        def same_session() -> None:
            nonlocal before, own_turn
            daemon.check_input(epoch, stops)
            if not own_turn:  # not earlier: another input may have changed the screen while this one waited
                before, own_turn = daemon.backend.latest_frame(), True

        await daemon.engine.run(steps, same_session)
        # From here on the input is out: nothing below may turn the answer into an error.
        acted = any(step.op != "wait" for step in steps)
        outcome = Outcome.SENT if acted else Outcome.NOT_SENT
        result: dict = {"ok": True, "outcome": outcome, "steps_done": len(steps)}
        if wait_ms is not None:
            sent_at = time.monotonic()
            try:
                after = await daemon.await_after_input(
                    before, sent_at, wait_ms, until_change, until_stable, watch
                )
                result["snapshot"] = await daemon.snapshot(max_width, quality, before, sent_at, after=after)
                if shared or daemon.inputs != mine:
                    result["snapshot"]["warnings"].append(OTHER_INPUT)
            except Exception as err:
                _LOG.warning("no picture after the input: %s", err)
                result["snapshot_error"] = str(err) or type(err).__name__
        if acted and daemon.session_epoch != epoch:
            result["outcome"] = Outcome.UNKNOWN
            result["detail"] = (
                "the session was lost right after the input; it may not have reached the console"
            )
        return web.json_response(result)

    async def release_all() -> web.Response:
        was_running, live = daemon.engine.busy, daemon.state in ("up", "stalled")
        # shield: a caller that gives up must not leave the stop half done
        released = await asyncio.shield(daemon.stop_input("stopped by release_all"))
        if not released:
            error = "the release could not be sent; `disconnect` ends the session, which releases everything"
            return web.json_response(
                {"ok": False, "error": error, "outcome": Outcome.UNKNOWN, "cancelled": was_running},
                status=409,
            )
        outcome = Outcome.SENT if live else Outcome.NOT_SENT
        return web.json_response({"ok": True, "outcome": outcome, "cancelled": was_running})

    @routes.post("/viewer")
    async def viewer(request: web.Request) -> web.Response:
        daemon.set_viewer(bool((await _json(request))["show"]))
        return web.json_response({"ok": True, "viewer": daemon.viewer_open})

    @routes.post("/wake")
    async def wake(request: web.Request) -> web.Response:
        await daemon.wake()
        return web.json_response({"ok": True, "outcome": Outcome.CONFIRMED})

    @routes.post("/standby")
    async def standby(request: web.Request) -> web.Response:
        await daemon.standby()
        return web.json_response({"ok": True, "outcome": Outcome.CONFIRMED})

    @routes.post("/resume")
    async def resume(request: web.Request) -> web.Response:
        ready = await daemon.resume()
        return web.json_response(
            {"ready": ready, **await daemon.status_dict(), "settings": daemon.cfg.stream_settings()}
        )

    @routes.post("/latency")
    async def latency(request: web.Request) -> web.Response:
        samples = int((await _json(request)).get("samples", 10))
        try:
            return web.json_response(await daemon.latency(samples))
        except ConsoleError as err:  # many presses: whatever stopped it, earlier ones may be out
            raise UnconfirmedError(str(err)) from err

    @routes.post("/shutdown")
    async def shutdown(request: web.Request) -> web.Response:
        try:
            await daemon.engine.stop()  # now, not when the server gets to it
        finally:  # also when the caller is gone: a daemon that refuses all input must not stay
            asyncio.get_running_loop().call_later(0.1, stop_event.set)
        return web.json_response({"ok": True})

    @web.middleware
    async def errors(request: web.Request, handler) -> web.StreamResponse:
        if refused := refusal(request):
            status, error = refused
            _LOG.warning("refused %s %s: %s", request.method, request.path, error)
            return failure(error, status, Outcome.NOT_SENT)
        acts = request.path in action_paths
        # only agent calls keep the session alive: an open viewer window must not hold it forever
        touch = request.path not in (frame_path, hello_path)
        if touch:
            daemon.last_call = time.monotonic()
            daemon.requests += 1
        try:
            return await handler(request)
        except (ValueError, KeyError) as err:
            return failure(f"bad request: {err}", 400, Outcome.NOT_SENT if acts else None)
        except InputAbortedError as err:
            return failure(str(err), 409, err.outcome, steps_done=err.done, steps_total=err.total)
        except UnconfirmedError as err:
            return failure(str(err), 409, Outcome.UNKNOWN)
        except ConsoleError as err:  # refused before anything was sent
            return failure(str(err), 409, Outcome.NOT_SENT if acts else None)
        except web.HTTPException as err:
            return failure(f"HTTP {err.status}: {err.reason}", err.status, Outcome.NOT_SENT)
        except Exception as err:  # the agent gets the reason, not a bare "Error executing tool"
            _LOG.exception("request %s failed", request.path)
            return failure(
                f"daemon error: {type(err).__name__}: {err}", 500, Outcome.UNKNOWN if acts else None
            )
        finally:
            if touch:
                daemon.last_call = time.monotonic()
                daemon.requests -= 1

    def failure(error: str, status: int, outcome: Outcome | None = None, **extra) -> web.Response:
        body = {"ok": False, "error": error, **extra}
        if outcome is not None:
            body["outcome"] = outcome
        return web.json_response(body, status=status)

    def refusal(request: web.Request) -> tuple[int, str] | None:
        """Every rule about who may call, in one place; the order gives the most useful message."""
        if why := access.web_refusal(request.headers, daemon.cfg.daemon_port):
            return 403, why
        if request.path == hello_path:
            return None
        if not access.has_token(request.headers, token):
            return 401, "wrong or missing key: the daemon was started with another settings folder or user"
        console_host = getattr(daemon.backend, "host", None) or daemon.cfg.host
        if why := access.target_refusal(request.headers, daemon.cfg, console_host):
            return 409, why
        if daemon.cfg.read_only and not readonly.allows(request.method, request.path):
            return 403, readonly.REFUSED
        if request.can_read_body and request.content_type != "application/json":
            return 415, "the body must be application/json"
        return None

    async def old_client(request: web.Request) -> web.Response:
        error = "this daemon is newer than the client that called it: restart the agent or program"
        return failure(error, 426, Outcome.NOT_SENT)

    stop_event = asyncio.Event()
    api = web.Application(middlewares=[errors], client_max_size=access.MAX_BODY_BYTES)
    api.add_routes(routes)
    app = web.Application(client_max_size=access.MAX_BODY_BYTES)
    app.add_subapp(access.API_PREFIX, api)
    app.router.add_route("*", "/{path:.*}", old_client)
    app[SHUTDOWN] = stop_event
    return app


class PortTakenError(Exception):
    pass


def make_runner(app: web.Application) -> web.AppRunner:
    # handler_cancellation: a client that disconnects mid-hold cancels the handler,
    # and the engine's cleanup releases the input right away instead of at hold end.
    return web.AppRunner(app, handle_signals=False, handler_cancellation=True)


async def exit_when_idle(daemon: Daemon, stop: asyncio.Event) -> None:
    """Hand the console back when no agent has called for a while: the session would otherwise
    hold Remote Play forever, since the daemon reconnects on its own."""
    limit = daemon.cfg.idle_exit_s
    if limit <= 0:
        return
    while True:
        idle_s = time.monotonic() - daemon.last_call
        if idle_s >= limit and not daemon.requests and not daemon.pad.active:
            _LOG.info("no calls for %d s: closing the session and exiting", round(idle_s))
            stop.set()
            return
        await asyncio.sleep(max(0.1, min(limit - idle_s, 30)) + 0.1)


async def serve(cfg: Config, backend: ConsoleBackend | None = None) -> None:
    cfg.validate()
    daemon = Daemon(cfg, backend)
    app = build_app(daemon)
    runner = make_runner(app)
    await runner.setup()
    site = web.TCPSite(runner, cfg.daemon_host, cfg.daemon_port)
    try:
        await site.start()
    except OSError as err:
        raise PortTakenError(
            f"cannot listen on {cfg.daemon_url} ({err.strerror}). Probably another daemon is running, "
            "perhaps of an older version: run `uvx ps5-remoteplay-mcp stop`, or set another PS5_DAEMON_ADDR"
        ) from err
    await daemon.start()
    _LOG.info("daemon listening on %s (backend %s)", cfg.daemon_url, cfg.backend)
    daemon.set_viewer(cfg.viewer)

    loop = asyncio.get_running_loop()
    stop = app[SHUTDOWN]
    for sig in (signal.SIGINT, signal.SIGTERM, getattr(signal, "SIGBREAK", None)):
        if sig is not None:
            signal.signal(sig, lambda *_: loop.call_soon_threadsafe(stop.set))
    idle = asyncio.create_task(exit_when_idle(daemon, stop))
    try:
        await stop.wait()
    finally:
        idle.cancel()
        _LOG.info("shutting down: releasing input and closing the session")
        await daemon.stop()
        await runner.cleanup()


def run(cfg: Config) -> None:
    async def main() -> None:
        code = 0
        try:
            token = access.load_token(cfg)
            for handler in logging.getLogger().handlers:
                handler.setFormatter(access.HidingFormatter(handler.formatter or logging.Formatter(), token))
            await serve(cfg)
        except PortTakenError as err:
            _LOG.error("%s", err)
            code = 1
        except Exception:
            _LOG.exception("daemon crashed")
            code = 1
        finally:
            # pyremoteplay leaves a pending UDP overlapped op; asyncio.run's loop close would
            # then hang forever on Windows, so exit from inside the loop once cleanup is done.
            logging.shutdown()
            os._exit(code)

    asyncio.run(main())
