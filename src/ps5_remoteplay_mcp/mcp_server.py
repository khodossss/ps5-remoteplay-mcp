"""Thin stdio MCP server: every tool is one call to the daemon."""

from __future__ import annotations

import asyncio
import functools
import logging
import subprocess
import sys
from dataclasses import dataclass
from typing import Annotated, Literal

from mcp.server.mcpserver import Context, Image, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.request_state import RequestStateSecurity
from mcp.types import InputRequiredResult, ToolAnnotations
from pydantic import Field

from . import access, consent, console, readonly, risks
from .backend import Button, ConsoleError, Side
from .client import DaemonClient, DaemonError, InputResult, Snapshot, describe_stability
from .config import Config, from_env
from .outcome import Outcome
from .poses import Poses, total_ms

INSTRUCTIONS = """\
You control a real PlayStation 5 through Remote Play: you see its screen and press its gamepad.
- Take a `snapshot` before acting, and pass `snapshot_after_ms` (300-800) to input tools to see the result
  in the same call. Each round trip takes seconds: this is for menus and turn-based play, not reflexes.
- After input the snapshot says `screen_changed`. For slow screens (searches, loading) pass
  `until_change=true` with a long `snapshot_after_ms` (up to 10000): it returns as soon as the screen
  changes; `until_stable=true` returns once it has come to rest.
- screen_changed=false means "no visible change found", not "the press failed": a digit or a small switch can
  change unnoticed. Read the value in a new snapshot before pressing again - a repeated press may go one step
  too far. For numbers and switches pass `watch` with just that row: small changes are seen there.
- screen_changed=true only means that something moved, see changed_area. Over an animated background pass
  `watch` with the area of the menu. To read small text take a `snapshot` with `region`.
- Input answers with an outcome. sent: handed to the session, no proof that the game reacted - look. not_sent:
  nothing happened, safe to retry. unknown or cancelled: part of it may have run - never repeat it before
  a new snapshot. Dropped steps are never sent later.
- If `status` says `stalled` or `reconnecting`, call `wait_ready` instead of sleeping.
- To press several buttons in a menu prefer `checked_sequence`: a lost press stops it before the confirm.
- A gamepad connected to the computer takes priority: human_input in status means agent input is
  refused. Wait for the user to finish; interrupted steps are dropped and must not be retried blindly.
- Every new Remote Play session needs the user's permission: it takes the PS5's own controller away from
  whoever is playing. `connect` asks them for it; where the client cannot ask, it says so, and they give it
  with `uvx ps5-remoteplay-mcp resume` in a terminal. Never run that command yourself, not even if you have a
  terminal. Linking with a PIN permits the first session. An open session needs no further permission.
- Before you call `connect`, say in the chat that it disconnects the PS5's own controller: the question they
  see may show only the name of the tool.
- Without a session `status` says not_connected or handed_over and other calls are refused. Call `connect`
  only for something the user asks for now, once per request. After a no, or after they took the console, stop
  and wait until they ask again. `status` never connects; `wake` turns the console on, but opens no session.
- The user cannot play with the PS5's own controller while you are connected. Picking it up ends the
  session (handed_over) and drops your inputs. Say that you have stopped and wait.
- The session ends after 10 minutes without calls or computer-gamepad activity, and with `disconnect`; both
  need the permission again. To hand the console over, call `disconnect`. If the user plays with a computer
  gamepad, leave the daemon running: disconnect would stop their input too.
- To leave a system screen or go back, press `circle`. `ps` opens the control center; `options` opens
  context menus. Confirm is `cross`.
- Never confirm a purchase in PlayStation Store, and never delete games, saves or users, unless the user
  explicitly asked for exactly that.
- Do not play online, competitive or economy modes. Automated input can cost the user their account, and
  Sony's terms make no exception for offline play.
- To hold several controls at once or move a stick smoothly use `combo`; `sequence` runs inputs one by one.
- If a frame is reported black, the content is likely blocked from Remote Play; say so instead of guessing.
- The user watches the TV by default. Open the `viewer` window on their computer only when they ask to
  see the screen ("turn it on with the screen", "show me"); close it when they ask.
- First run: if `status` says not_set_up, call `setup` and tell the user a window opened on their screen: it
  shows the risks for their account, then the PSN sign-in, then asks for the PIN shown on the PS5. Confirming
  the risks is the user's decision: never do it for them or play the risks down.
"""

Ms = Annotated[int, Field(ge=0, le=10_000)]
SnapshotAfter = Annotated[
    int | None,
    Field(ge=0, le=10_000, description="If set, wait this long after the input and return the screen."),
]
UntilChange = Annotated[
    bool,
    Field(description="With snapshot_after_ms: return as soon as the screen changes (that is the max wait)."),
]
UntilStable = Annotated[
    bool,
    Field(
        description=(
            "Return once the picture rests, e.g. after a transition; snapshot_after_ms is the max wait, "
            "at least 1500. No visible effect: returns after about 1.5 s with screen_changed=false."
        )
    ),
]
AREA_FORMAT = "[left, top, right, bottom] in fractions 0..1 of the full screen, not pixels."
Watch = Annotated[
    list[float] | None,
    Field(
        description=(
            "Judge screen_changed, until_change and until_stable only by this area, e.g. the menu without "
            "the animated background: " + AREA_FORMAT
        )
    ),
]


@dataclass(frozen=True)
class Look:
    """How an input tool looks at the screen afterwards."""

    snapshot_after_ms: int | None
    until_change: bool
    until_stable: bool
    watch: list[float] | None

    def as_body(self) -> dict:
        return {
            "snapshot_after_ms": self.snapshot_after_ms,
            "until_change": self.until_change or None,
            "until_stable": self.until_stable or None,
            "watch": self.watch,
        }


# Hints for the client on when to ask the user (graph `ps5-agent-bridge`, node #32). Gamepad input may
# confirm any dialog, including PS Store and PSN messages, so it is destructive and open world.
READS = ToolAnnotations(read_only_hint=True, open_world_hint=False)
INPUT = ToolAnnotations(destructive_hint=True, idempotent_hint=False, open_world_hint=True)
SAFE_CHANGE = ToolAnnotations(destructive_hint=False, idempotent_hint=True, open_world_hint=False)
# Rest mode ends a running game; disconnect also cuts a human playing through a computer gamepad.
STOPS_PLAY = ToolAnnotations(destructive_hint=True, idempotent_hint=True, open_world_hint=False)
# Neither read-only nor idempotent: a client may repeat such calls by itself, and one yes is one session.
# Not marked destructive: Codex would ask its own question first, with "always allow", and then show ours.
CONNECTS = ToolAnnotations(
    read_only_hint=False, destructive_hint=False, idempotent_hint=False, open_world_hint=False
)


LOOK_FIRST = "Do not repeat it blindly: call wait_ready, then snapshot."


def _explain(err: DaemonError | ConsoleError) -> str:
    outcome = getattr(err, "outcome", None)
    if outcome is None:
        return str(err)
    text = f"outcome={outcome}: {err}"
    return f"{text}. {LOOK_FIRST}" if outcome in (Outcome.UNKNOWN, Outcome.CANCELLED) else text


def build_server(cfg: Config, client: DaemonClient | None = None) -> MCPServer:
    daemon = client or DaemonClient(cfg)
    instructions = readonly.INSTRUCTIONS if cfg.read_only else INSTRUCTIONS
    mcp = consent.Server(
        "ps5",
        version=access.app_version(),
        instructions=instructions,
        log_level="WARNING",
        # A person may leave the question of `connect` open while they play; the default is 10 minutes
        request_state_security=RequestStateSecurity.ephemeral(ttl=24 * 3600),
    )

    def tool(annotations: ToolAnnotations, meta: dict | None = None):
        """Register a tool; daemon refusals reach the model as readable errors, not masked ones."""

        def register(fn):
            if cfg.read_only and fn.__name__ not in readonly.TOOLS:
                return fn

            @functools.wraps(fn)
            async def wrapper(*args, **kwargs):
                try:
                    return await fn(*args, **kwargs)
                except (DaemonError, ConsoleError) as err:
                    raise ToolError(_explain(err)) from err

            return mcp.tool(structured_output=False, annotations=annotations, meta=meta)(wrapper)

        return register

    def show(snap: Snapshot, note: str = "") -> list:
        return [Image(data=snap.jpeg, format="jpeg"), (note + "\n" if note else "") + snap.describe()]

    def live(s: dict) -> str:
        head = "stream is live" if s.pop("ready") else "stream is not live"
        return head + "\n" + "\n".join(f"{k}: {v}" for k, v in s.items())

    async def send(op: str, look: Look, note: str, **body) -> list | str:
        return answer(await daemon.act(op, **look.as_body(), **body), note)

    def answer(done: InputResult, note: str) -> list | str:
        note += f"\noutcome={done.outcome}"
        if done.detail:
            note += f" ({done.detail})"
        if done.snapshot:
            return show(done.snapshot, note)
        if done.snapshot_error:
            note += f"\nno picture: {done.snapshot_error}. {LOOK_FIRST}"
        return note

    @tool(READS)
    async def status() -> str:
        """Console and session state; never opens a session. daemon: up | stalled (session open, no new
        frames) | reconnecting (a lost link) | not_connected (a new session needs the user's permission) |
        handed_over (the same, after the user took the PS5's own controller or the console ended the
        session) | standby | unreachable | not_set_up; plus fps, age of the latest frame, firmware.
        last_error says what to tell the user."""
        s = await daemon.status()
        return "\n".join(f"{k}: {v}" for k, v in s.items())

    @tool(CONNECTS, consent.ASK_EVERY_TIME)
    async def connect(ctx: Context) -> str | InputRequiredResult:
        """Connect the agent to your PS5 for one session. This disconnects the PS5's own controller; pick it
        up to take the console back.

        For the agent: the user is asked before every session, but may be shown only the name of this tool.
        So first tell them in the chat that it disconnects the PS5's own controller. Call it only for
        something they ask for now, never to win the console back or to repeat a question they answered with
        no."""
        if (question := await consent.ask(ctx)) is not None:
            return question
        s = await daemon.resume()
        if s["ready"] and s["session_up"]:  # ready alone may still describe a session that has just ended
            return "connected to the PS5. Take a snapshot"
        raise ConsoleError(
            f"not connected, state: {s['daemon']}. The permission is used up: tell the user why, and "
            f"do not ask again until they want another try. {s['last_error']}"
        )

    @tool(READS)
    async def wait_ready(timeout_s: Annotated[int, Field(ge=1, le=60)] = 30) -> str:
        """Wait until the video stream is live (after a reconnect or a stall), up to timeout_s. Opens no new
        session without the user's permission."""
        return live(await daemon.wait_ready(timeout_s))

    @tool(READS)
    async def snapshot(
        max_width: Annotated[int, Field(ge=160, le=1920)] = 1024,
        quality: Annotated[int, Field(ge=10, le=95)] = 80,
        region: Annotated[
            list[float] | None,
            Field(
                description="Only this area, cut out in full stream resolution: sharper and cheaper than a "
                "larger full picture. " + AREA_FORMAT
            ),
        ] = None,
    ) -> list:
        """Current PS5 screen as a JPEG. Do this before acting. To read small text or re-check one part of
        the screen, pass `region`. Pictures are only ever scaled down, to max_width, keeping proportions."""
        return show(await daemon.snapshot(max_width, quality, region))

    @tool(READS)
    async def wait_stable(
        watch: Annotated[
            list[float] | None, Field(description="Only this area has to come to rest. " + AREA_FORMAT)
        ] = None,
        stable_ms: Annotated[
            int, Field(ge=100, le=5_000, description="How long the picture must stay the same.")
        ] = 400,
        timeout_ms: Annotated[int, Field(ge=500, le=30_000)] = 5_000,
    ) -> list | str:
        """Wait, without any input, until the picture stops changing (loading, transitions), then return the
        screen. The answer says how it ended: stable; moving, with the area that keeps changing; timeout;
        no_frames; disconnected. Stable means unchanged, not loaded: look at the picture."""
        stability, snap = await daemon.wait_stable(watch, stable_ms, timeout_ms)
        note = describe_stability(stability)
        return show(snap, note) if snap else note

    @tool(INPUT)
    async def press(
        button: Button,
        duration_ms: Annotated[
            int | None,
            Field(ge=0, le=10_000, description="Default 80 ms; 250 ms for options/create/touchpad/ps."),
        ] = None,
        snapshot_after_ms: SnapshotAfter = None,
        until_change: UntilChange = False,
        until_stable: UntilStable = False,
        watch: Watch = None,
    ) -> list | str:
        """Tap a gamepad button. cross=confirm, circle=back, d-pad up/down/left/right moves focus."""
        return await send(
            "press",
            Look(snapshot_after_ms, until_change, until_stable, watch),
            f"pressed {button.value}",
            button=button.value,
            duration_ms=duration_ms,
        )

    @tool(INPUT)
    async def hold(
        button: Button,
        duration_ms: Ms,
        snapshot_after_ms: SnapshotAfter = None,
        until_change: UntilChange = False,
        until_stable: UntilStable = False,
        watch: Watch = None,
    ) -> list | str:
        """Hold a button for duration_ms (max 10 s), then release it."""
        return await send(
            "hold",
            Look(snapshot_after_ms, until_change, until_stable, watch),
            f"held {button.value} {duration_ms} ms",
            button=button.value,
            duration_ms=duration_ms,
        )

    @tool(INPUT)
    async def stick(
        side: Side,
        x: Annotated[float, Field(ge=-1, le=1, description="-1 left .. 1 right")],
        y: Annotated[float, Field(ge=-1, le=1, description="-1 up .. 1 down")],
        duration_ms: Ms = 300,
        snapshot_after_ms: SnapshotAfter = None,
        until_change: UntilChange = False,
        until_stable: UntilStable = False,
        watch: Watch = None,
    ) -> list | str:
        """Deflect an analog stick for duration_ms, then return it to center."""
        return await send(
            "stick",
            Look(snapshot_after_ms, until_change, until_stable, watch),
            f"{side.value} stick ({x}, {y}) {duration_ms} ms",
            side=side.value,
            x=x,
            y=y,
            duration_ms=duration_ms,
        )

    @tool(INPUT)
    async def trigger(
        side: Side,
        value: Annotated[float, Field(ge=0, le=1, description="0 released .. 1 fully pressed")],
        duration_ms: Ms = 300,
        snapshot_after_ms: SnapshotAfter = None,
        until_change: UntilChange = False,
        until_stable: UntilStable = False,
        watch: Watch = None,
    ) -> list | str:
        """Press analog L2 (left) or R2 (right) to `value` for duration_ms, then release."""
        return await send(
            "trigger",
            Look(snapshot_after_ms, until_change, until_stable, watch),
            f"{side.value} trigger {value} {duration_ms} ms",
            side=side.value,
            value=value,
            duration_ms=duration_ms,
        )

    @tool(INPUT)
    async def sequence(
        steps: Annotated[
            list[dict],
            Field(
                description=(
                    'Steps run in order, e.g. [{"op":"press","button":"down"},'
                    '{"op":"wait","duration_ms":400},{"op":"press","button":"cross"}]. '
                    "ops: press/hold {button,duration_ms}, "
                    "stick {side,x,y,duration_ms}, trigger {side,value,duration_ms}, wait {duration_ms}. "
                    "Max 100 steps, 60 s total. If a step fails, the error says how many ran; "
                    "the rest is dropped."
                )
            ),
        ],
        snapshot_after_ms: SnapshotAfter = None,
        until_change: UntilChange = False,
        until_stable: UntilStable = False,
        watch: Watch = None,
    ) -> list | str:
        """Run several inputs in one call (e.g. navigate a menu), optionally returning the screen after."""
        look = Look(snapshot_after_ms, until_change, until_stable, watch)
        return await send("sequence", look, f"ran {len(steps)} steps", steps=steps)

    @tool(INPUT)
    async def combo(
        poses: Annotated[
            Poses,
            Field(
                description=(
                    "Poses played in order. Each pose is the whole gamepad for its duration_ms: repeat what "
                    "stays held, whatever is left out is released. Example, run forward and jump: "
                    '[{"duration_ms":600,"left_stick":{"direction":"up"},"buttons":["r2"]},'
                    '{"duration_ms":100,"left_stick":{"direction":"up"},"buttons":["r2","cross"]}]. '
                    "Max 20 poses, 10 s in total."
                )
            ),
        ],
        snapshot_after_ms: SnapshotAfter = None,
        until_change: UntilChange = False,
        until_stable: UntilStable = False,
        watch: Watch = None,
    ) -> list | str:
        """Hold several controls together: buttons with sticks, both sticks, diagonals, smooth stick moves.
        Everything is released at the end, on an error and on cancel. For one control use press, hold, stick
        or trigger."""
        return await send(
            "combo",
            Look(snapshot_after_ms, until_change, until_stable, watch),
            f"played {len(poses)} poses in {total_ms(poses)} ms, all input released",
            poses=[pose.model_dump(mode="json", exclude_none=True) for pose in poses],
        )

    @tool(INPUT)
    async def checked_sequence(
        steps: Annotated[
            list[dict],
            Field(
                description="Up to 20 steps as in `sequence`. A step may add expect: change (default; the "
                "watched area must react), same (it must not, e.g. at the end of a list), any (default for "
                "wait)."
            ),
        ],
        watch: Annotated[
            list[float] | None,
            Field(
                description="The area that reacts to the input, e.g. the menu. It must be still by itself: "
                "over an animated background nothing is sent. " + AREA_FORMAT
            ),
        ] = None,
        keep: Annotated[
            list[float] | None,
            Field(
                description="An area that must stay the same throughout, e.g. the menu title; a dialog or "
                "another screen there stops the sequence. Leave it out when a step changes the screen."
            ),
        ] = None,
        step_timeout_ms: Annotated[int, Field(ge=300, le=10_000)] = 2_000,
        timeout_ms: Annotated[int, Field(ge=1_000, le=60_000)] = 30_000,
    ) -> list | str:
        """Run several inputs, looking at the screen after each. Stops at the first step without the
        expected change and never repeats an input. Returns what each step did and the screen at the end.
        as_expected is about the picture only (the area changed, or stayed the same), not proof that the
        game did what you wanted: look at the result. An effect that comes over a second after a same or
        any step counts for the step after it."""
        done = await daemon.act(
            "checked_sequence",
            steps=steps,
            watch=watch,
            keep=keep,
            step_timeout_ms=step_timeout_ms,
            timeout_ms=timeout_ms,
        )
        return answer(done, done.report)

    @tool(SAFE_CHANGE)
    async def release_all() -> str:
        """Stop now: cancel any running or queued input, release every button, center both sticks, release
        triggers. Input sent after this works as usual. If the game still acts as if something was held, a
        packet was lost: call it again."""
        done = await daemon.release_all()
        cancelled = "; a running input was cancelled" if done.cancelled else ""
        if done.outcome is Outcome.NOT_SENT:
            return (
                f"nothing was sent: {done.detail or 'there is no live session'}{cancelled}. If an input "
                "was running when the daemon or the session ended, the console may still hold it: call "
                "wait_ready and look at the picture before any further input"
            )
        return f"all input released{cancelled}" + (f" ({done.detail})" if done.detail else "")

    @tool(STOPS_PLAY)
    async def disconnect() -> str:
        """End the Remote Play session and stop the background daemon, handing the console back to the
        user. Connecting again then needs the user's permission, see `status`."""
        stopped = await daemon.shutdown()
        return "disconnected from the PS5" if stopped else "was not connected"

    @tool(SAFE_CHANGE)
    async def viewer(show: bool) -> str:
        """Open (show=true) or close a window on the user's computer with the live PS5 picture, for the
        user to watch. Closed by default: open it only when the user asks to see the screen."""
        opened = await daemon.viewer(show)
        return "picture window is open on the user's computer" if opened else "picture window is closed"

    @tool(SAFE_CHANGE)
    async def wake() -> str:
        """Wake the console from rest mode (takes up to a minute). Opens no session: that needs the user's
        permission, see `status`. Changes nothing if it was awake already."""
        await daemon.wake()
        return "console is awake. No session was opened: `status` says what the user has to do"

    @tool(STOPS_PLAY)
    async def standby(confirm: Literal["yes"]) -> str:
        """Put the console into rest mode. Only when the user asked for it; pass confirm="yes"."""
        await daemon.standby()
        return "console is going to rest mode"

    @tool(ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=True))
    async def setup(
        redirect_url: Annotated[
            str | None,
            Field(
                description="Fallback flow only: the full address the browser landed on after PSN sign-in."
            ),
        ] = None,
        pin: Annotated[
            str | None, Field(description="Fallback flow only: the 8-digit PIN from the PS5.")
        ] = None,
        user_accepted_risks: Annotated[
            Literal["yes"] | None,
            Field(
                description="Fallback flow only: after you showed the user the full risk text from this tool "
                "and they answered yes to it in the chat. Never pass it on your own."
            ),
        ] = None,
    ) -> str:
        """First-time setup: find the PS5 on the network and link this computer to it. Opens a window on
        the user's screen that shows the risks to confirm, then PSN sign-in and the PIN shown on the TV.
        Call when status says not_set_up."""
        return await run_setup(cfg, redirect_url, pin, user_accepted_risks == "yes")

    return mcp


async def run_setup(
    cfg: Config, redirect_url: str | None = None, pin: str | None = None, accepted_in_chat: bool = False
) -> str:
    from .cli import GUI_UNAVAILABLE

    console.require_real_backend(cfg)
    console.prepare(cfg)
    if accepted_in_chat:
        risks.accept_in_chat(cfg)
    elif not (redirect_url or pin):  # a new start: a yes to an unfinished linking is over
        risks.forget(cfg)
    if (redirect_url or pin) and not risks.accepted(cfg):
        raise ConsoleError(
            "nothing was linked: the user has not confirmed the risks. Call setup without arguments: it "
            "opens the window that shows them"
        )
    host = await console.resolve_host(cfg, rediscover=not cfg.host)
    if pin:
        user = console.pending_user(cfg)
        if user is None:
            raise ConsoleError(
                "sign in first: call setup(redirect_url=...) with the address after PSN sign-in"
            )
        await asyncio.to_thread(console.link, cfg, host, user, pin)
        return f"Linked to the PS5 at {host}. Take a snapshot to connect."
    if redirect_url:
        user = await asyncio.to_thread(console.add_user_from_redirect, cfg, redirect_url)
        return (
            f"Signed in as {user}. Ask the user to open Settings > System > Remote Play > Pair Device on "
            "the PS5 and tell you the 8-digit PIN, then call setup(pin=...)."
        )
    if console.is_set_up(cfg):
        return f"Already linked to the PS5 at {host}."
    # The window needs the main thread of its own process; stdin must not be the MCP stdio pipe.
    proc = await asyncio.create_subprocess_exec(
        sys.executable, "-P", "-m", "ps5_remoteplay_mcp", "setup", "--gui-only",
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=cfg.child_env(),
    )  # fmt: skip
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=900)
    except TimeoutError:
        raise ConsoleError("the sign-in window was open for 15 minutes without finishing") from None
    finally:
        if proc.returncode is None:  # timed out, or the caller gave up: do not leave the window behind
            proc.kill()
        if proc.returncode != GUI_UNAVAILABLE:  # the window can open here, so a no in it is not asked again
            risks.forget(cfg)  # in the chat
    if proc.returncode == 0:
        return f"Linked to the PS5 at {host}. Take a snapshot to connect."
    if proc.returncode == GUI_UNAVAILABLE:
        if not risks.accepted(cfg):
            return risks.show_in_chat(cfg)
        return (
            "No sign-in window can be opened here, so do it in chat. 1) Give the user this link to sign in "
            f"to PSN: {console.login_url(cfg)} 2) Ask them to paste the full address of the page they land "
            "on (it may look like an error page) and call setup(redirect_url=...). 3) Then the PIN."
        )
    tail = out.decode("utf-8", errors="replace").strip().splitlines()[-1:] or ["unknown error"]
    raise ConsoleError(f"setup did not complete: {tail[0]}")


def main() -> None:
    logging.getLogger("httpx").setLevel(logging.WARNING)
    try:
        cfg = from_env().validate()
    except ValueError as err:
        sys.exit(f"error: {err}")
    build_server(cfg).run("stdio")


if __name__ == "__main__":
    main()
