"""HTTP client to the daemon; starts the daemon if it is not running."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import os
import secrets
import subprocess
import sys
import time
from dataclasses import dataclass
from typing import Protocol

import httpx

from . import access, readonly
from .backend.base import ConsoleError
from .config import Config
from .outcome import Outcome

START_TIMEOUT_S = 45.0  # the first start compiles every dependency; a busy computer needs over 20 s
STOP_TIMEOUT_S = 15.0
HELLO_TIMEOUT_S = 15.0
# Windows takes 2 s to refuse a local connection. Running into this limit says only that the computer is busy;
# that no daemon runs is known from a refusal alone.
CONNECT_TIMEOUT_S = 10.0


class DaemonError(RuntimeError):
    """A refused or failed call. `outcome` says what is known about the action, if it was one."""

    def __init__(self, message: str, outcome: Outcome | None = None) -> None:
        super().__init__(message)
        self.outcome = outcome


class OldDaemonError(DaemonError):
    """The daemon on our port is from before `access.PROTOCOL`: it cannot check who is calling."""

    def __init__(self, url: str, backend: str) -> None:
        super().__init__(
            f"the daemon at {url} is from an older version, so nothing was sent to it. Stop it (the "
            "`disconnect` tool or `uvx ps5-remoteplay-mcp stop`); the next call starts the current one",
            Outcome.NOT_SENT,
        )
        self.backend = backend


def _json(response: httpx.Response) -> dict:
    try:
        data = response.json()
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


@dataclass(frozen=True)
class Snapshot:
    jpeg: bytes
    frame_id: int
    age_ms: int
    width: int
    height: int
    warnings: list[str]
    screen_changed: bool | None = None  # after input: does the screen differ from before it?
    changed_area: list[float] | None = None
    region: list[float] | None = None  # the picture shows only this area of the screen
    source: tuple[int, int] | None = None  # size in stream pixels before any scaling down
    stability: dict | None = None

    @classmethod
    def from_json(cls, data: dict) -> Snapshot:
        return cls(
            base64.b64decode(data["jpeg_b64"]),
            data["frame_id"],
            data["age_ms"],
            data["width"],
            data["height"],
            data.get("warnings", []),
            data.get("screen_changed"),
            data.get("changed_area"),
            data.get("region"),
            (data["source_width"], data["source_height"]) if "source_width" in data else None,
            data.get("stability"),
        )

    def describe(self) -> str:
        text = f"frame_id={self.frame_id} age_ms={self.age_ms} size={self.width}x{self.height}"
        if self.region is not None:
            text += f" region={self.region}"
        if self.source is not None and self.source != (self.width, self.height):
            text += f" (scaled down from {self.source[0]}x{self.source[1]})"
        if self.screen_changed is not None:
            text += f" screen_changed={str(self.screen_changed).lower()}"
        if self.changed_area is not None:
            text += f" changed_area={self.changed_area}"
        if self.stability is not None:
            text += "\n" + describe_stability(self.stability)
        return text + "".join(f"\nWARNING: {w}" for w in self.warnings)


@dataclass(frozen=True)
class InputResult:
    """What is known after an input. `snapshot` is None if no picture was asked for or `snapshot_error`
    says why there is none; the input itself still went out as `outcome` says."""

    outcome: Outcome
    snapshot: Snapshot | None = None
    snapshot_error: str | None = None
    detail: str | None = None
    cancelled: bool = False  # release_all: an input was running and was stopped
    report: str | None = None  # checked_sequence: what each step did


def describe_stability(s: dict) -> str:
    """One line that tells the agent what it may conclude and what to do next."""
    text = f"stability={s['outcome']} after {s['waited_ms']} ms"
    match s["outcome"]:
        case "stable":
            return f"{text}: unchanged for {s['stable_ms']} ms over {s['frames']} frames"
        case "moving":
            return (
                f"{text}: still changing in {s['moving_area']}. If that is a background or an animation, "
                "watch an area without it; if it is a loading indicator, wait again"
            )
        case "timeout":
            return f"{text}: nothing moved, but only for {s['stable_ms']} ms; allow more time"
        case "no_frames":
            return f"{text}: no new frames, so this says nothing about the screen; call wait_ready"
        case _:
            return f"{text}: the session was lost; call wait_ready"


def describe_report(r: dict) -> str:
    """What a checked sequence did, step by step."""
    head = f"sent {r['sent']} of {r['total']} steps, {r['as_expected']} as expected"
    if r["stopped"]:
        head += f"; stopped={r['stopped']}: {r['detail']}. Look at the picture before any further input"
    lines = [
        f"{s['step']}. {s['input']}: {s['result']}"
        + (f" in {s['changed_area']}" if s["changed_area"] else "")
        + f" ({s['waited_ms']} ms)"
        for s in r["steps"]
    ]
    if r["sent"] < r["total"]:
        lines.append(f"{r['sent'] + 1}..{r['total']}: not sent")
    return "\n".join([head, *lines])


class DaemonProcess(Protocol):
    def poll(self) -> int | None: ...
    def kill(self) -> None: ...


def spawn_daemon(cfg: Config, launch_id: str = "") -> DaemonProcess:
    """Start a daemon with exactly this configuration, CLI flags included. It repeats `launch_id` in
    `/hello`, so the caller can tell it from a daemon someone else started. Blocks for some seconds when
    Windows has to start it outside the client's job."""
    # -P: do not import modules from the folder the agent happens to work in
    cmd = [sys.executable, "-P", "-m", "ps5_remoteplay_mcp", "daemon"]
    env = {**cfg.child_env(), access.LAUNCH_ID_ENV: launch_id}
    cfg.config_dir.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        from . import winstart

        return winstart.start(cmd, env, cfg.config_dir, cfg.log_path)
    with open(cfg.log_path, "ab") as log:
        return subprocess.Popen(
            cmd,
            start_new_session=True,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=log,
            close_fds=True,
            env=env,
        )


def _area(name: str, region: list[float] | None) -> dict[str, str]:
    return {} if region is None else {name: ",".join(map(str, region))}


class DaemonClient:
    def __init__(self, cfg: Config, autostart: bool = True) -> None:
        self.cfg = cfg
        self.autostart = autostart
        # trust_env: HTTP_PROXY and the like must not route loopback calls (and the key) elsewhere
        # no keep-alive: a command written into a connection whose daemon has died is neither sent nor
        # refused, it is lost; a new connection fails cleanly
        self._http = httpx.AsyncClient(
            base_url=access.api_url(cfg),
            timeout=httpx.Timeout(150.0, connect=CONNECT_TIMEOUT_S),
            limits=httpx.Limits(max_keepalive_connections=0),
            trust_env=False,
        )

    async def aclose(self) -> None:
        await self._http.aclose()

    async def _ask_hello(self) -> httpx.Response:
        """A daemon that is just dying still accepts connections and drops them: asking again is harmless
        and tells whether it is gone."""
        for attempt in range(5):
            try:
                return await self._http.get(
                    "/hello", timeout=httpx.Timeout(HELLO_TIMEOUT_S, connect=CONNECT_TIMEOUT_S)
                )
            except (httpx.ReadError, httpx.WriteError, httpx.RemoteProtocolError):
                if attempt == 4:
                    raise
                await asyncio.sleep(0.2)
        raise AssertionError("unreachable")

    async def _hello(self) -> dict | None:
        """What the daemon on our port says about itself; None when nothing listens there. Raises for a daemon
        we cannot talk to and for a program that is not ours."""
        url = self.cfg.daemon_url
        try:
            data = _json(await self._ask_hello())
            if data.get("app") == access.APP and data.get("protocol") == access.PROTOCOL:
                return data
            if data.get("app") != access.APP:
                old = _json(await self._http.get(f"{url}/status", timeout=HELLO_TIMEOUT_S))
                if "watchdog_trips" in old and "backend" in old:
                    raise OldDaemonError(url, str(old["backend"]))
        except httpx.ConnectError:
            return None
        except httpx.TransportError as err:
            raise DaemonError(
                f"no usable answer from {url} ({type(err).__name__}); nothing was sent", Outcome.NOT_SENT
            ) from None
        raise DaemonError(
            f"the program listening at {url} is not a daemon this version can use; nothing was sent. Choose "
            "another address with PS5_DAEMON_ADDR",
            Outcome.NOT_SENT,
        )

    async def running(self) -> bool:
        """Does our daemon listen here? Starts nothing; raises for a daemon or program we cannot use."""
        return await self._hello() is not None

    async def ensure(self) -> None:
        """A daemon with our backend is running; starts one if allowed. Raises before anything is sent."""
        try:
            self.cfg.validate()
        except ValueError as err:
            raise DaemonError(f"bad configuration: {err}", Outcome.NOT_SENT) from None
        hello = await self._hello()
        if hello is None:
            if not self.autostart:
                raise DaemonError(f"daemon not running at {self.cfg.daemon_url}", Outcome.NOT_SENT)
            hello = await self._start()
        self._require_backend(hello.get("backend"))
        if self.cfg.read_only and hello.get("read_only") is not True:
            # not in _hello: `ps5rp stop` must still be able to stop that daemon
            raise DaemonError(
                "read-only mode was asked for, but the running daemon accepts input; ask the user to run "
                "`uvx ps5-remoteplay-mcp stop`, the next call then starts a read-only one",
                Outcome.NOT_SENT,
            )

    def _require_backend(self, running: str | None) -> None:
        if running != self.cfg.backend:
            raise DaemonError(access.backend_mismatch(self.cfg.backend, str(running)), Outcome.NOT_SENT)

    async def _start(self) -> dict:
        launch_id = secrets.token_hex(8)
        try:
            process = await asyncio.to_thread(spawn_daemon, self.cfg, launch_id)
        except OSError as err:
            raise DaemonError(f"could not start the daemon: {err}", Outcome.NOT_SENT) from err
        deadline = time.monotonic() + START_TIMEOUT_S
        while time.monotonic() < deadline:
            await asyncio.sleep(0.5)
            # before asking: ours may have lost the port to another client's daemon, which then answers
            exited = process.poll() is not None
            if (hello := await self._hello()) is not None:
                if hello.get("launch_id") != launch_id:
                    # Several clients started one at once and another won. Ours has no port and no session
                    # yet; left alone it could take the port later, after somebody stopped the winner.
                    process.kill()
                return hello
            if exited:
                break
        raise DaemonError(f"daemon did not start; see {self.cfg.log_path}", Outcome.NOT_SENT)

    async def _call(self, method: str, path: str, any_console: bool = False, **kwargs) -> dict:
        """`any_console`: for stopping, which must work whatever PS5_HOST and PS5_USER say."""
        if self.cfg.read_only and not readonly.allows(method, path):
            raise DaemonError(readonly.REFUSED, Outcome.NOT_SENT)
        stops = access.last_stop(self.cfg)
        await self.ensure()
        if path in access.ACTIONS and not any_console and access.last_stop(self.cfg) != stops:
            raise DaemonError("stopped before it reached the daemon; nothing was sent", Outcome.NOT_SENT)
        try:
            headers = access.request_headers(self.cfg, any_console)
            response = await self._http.request(method, path, headers=headers, **kwargs)
        except ConsoleError as err:
            raise DaemonError(str(err), Outcome.NOT_SENT) from err
        except httpx.ConnectError:
            raise DaemonError("the daemon has just stopped; nothing was sent", Outcome.NOT_SENT) from None
        except httpx.ConnectTimeout:
            raise DaemonError("the daemon did not answer; nothing was sent", Outcome.NOT_SENT) from None
        except httpx.TransportError as err:
            why = "did not answer in time" if isinstance(err, httpx.TimeoutException) else "went away"
            if path not in access.ACTIONS:
                raise DaemonError(f"the daemon {why} during {path}") from None
            raise DaemonError(
                f"the daemon {why} during {path}; it may be partly done", Outcome.UNKNOWN
            ) from None
        data = _json(response)
        if response.status_code >= 400 or data.get("ok") is False or not data:
            raise DaemonError(
                data.get("error") or f"HTTP {response.status_code}: {response.text[:300]}",
                Outcome(data["outcome"]) if "outcome" in data else None,
            )
        return data

    def _with_settings_note(self, data: dict) -> dict:
        """A running daemon keeps the settings it was started with: name those that differ from ours."""
        running, wanted = data.pop("settings", {}), self.cfg.stream_settings()
        default = Config(config_dir=self.cfg.config_dir).stream_settings()
        differ = [
            f"{name}={running[name]} (you asked for {value})"
            for name, value in wanted.items()
            if name in running and value not in (running[name], default[name])
        ]
        if differ:
            data["settings_note"] = "restart the daemon to apply: " + ", ".join(differ)
        return data

    async def status(self) -> dict:
        return self._with_settings_note(await self._call("GET", "/status"))

    async def wait_ready(self, timeout_s: float = 30.0) -> dict:
        return self._with_settings_note(
            await self._call("GET", "/wait_ready", params={"timeout_s": timeout_s})
        )

    async def resume(self) -> dict:
        """Only on the user's word: takes the PS5's own controller away from them."""
        return self._with_settings_note(await self._call("POST", "/resume"))

    async def snapshot(
        self, max_width: int = 1024, quality: int = 80, region: list[float] | None = None
    ) -> Snapshot:
        params = {"max_width": max_width, "quality": quality, **_area("region", region)}
        return Snapshot.from_json(await self._call("GET", "/snapshot", params=params))

    async def wait_stable(
        self, watch: list[float] | None = None, stable_ms: int = 400, timeout_ms: int = 5_000
    ) -> tuple[dict, Snapshot | None]:
        """How the wait ended, and the screen unless the session was lost."""
        params = {"stable_ms": stable_ms, "timeout_ms": timeout_ms, **_area("watch", watch)}
        data = await self._call("GET", "/wait_stable", params=params)
        return data["stability"], Snapshot.from_json(data["snapshot"]) if "snapshot" in data else None

    async def act(self, op: str, **body) -> InputResult:
        """Send one input. Returns only if it went out; otherwise DaemonError.outcome says what is known."""
        body = {k: v for k, v in body.items() if v is not None}
        stops = op == "release_all"
        data = await self._call("POST", "/input", any_console=stops, json={"op": op, **body})
        return InputResult(
            outcome=Outcome(data["outcome"]),
            snapshot=Snapshot.from_json(data["snapshot"]) if "snapshot" in data else None,
            snapshot_error=data.get("snapshot_error"),
            detail=data.get("detail"),
            cancelled=data.get("cancelled", False),
            report=describe_report(data["report"]) if "report" in data else None,
        )

    async def input(self, op: str, **body) -> Snapshot | None:
        """`act` for callers that only want the picture. None does not mean that the input failed."""
        return (await self.act(op, **body)).snapshot

    async def release_all(self) -> InputResult:
        """Stop all input. Does not start a daemon: without one nothing is running."""
        if not self.cfg.read_only:
            access.mark_stop(self.cfg)
        if not await self.running():
            return InputResult(Outcome.NOT_SENT, detail="the daemon is not running")
        return await self.act("release_all")

    async def viewer(self, show: bool) -> bool:
        return (await self._call("POST", "/viewer", json={"show": show}))["viewer"]

    async def wake(self) -> None:
        await self._call("POST", "/wake")

    async def standby(self) -> None:
        await self._call("POST", "/standby")

    async def latency(self, samples: int = 10) -> dict:
        return await self._call("POST", "/latency", json={"samples": samples})

    async def shutdown(self) -> bool:
        """Stop the daemon and wait until it is gone, so a later call can start a fresh one.
        False when no daemon was running."""
        access.mark_stop(self.cfg)
        url, headers = "/shutdown", {}
        try:
            hello = await self._hello()
            if hello is None:
                return False
            backend = hello.get("backend")
            headers = access.request_headers(self.cfg, any_console=True)
        except OldDaemonError as old:  # updating: the only thing we ask of it is to leave
            backend, url = old.backend, f"{self.cfg.daemon_url}/shutdown"
        except ConsoleError as err:
            raise DaemonError(str(err)) from err
        self._require_backend(backend)
        with contextlib.suppress(httpx.TransportError):  # it may be gone before it answers
            response = await self._http.post(url, headers=headers)
            if response.status_code >= 400:
                raise DaemonError(_json(response).get("error") or f"HTTP {response.status_code}")
        deadline = time.monotonic() + STOP_TIMEOUT_S
        while time.monotonic() < deadline:
            await asyncio.sleep(0.3)
            try:
                await self._http.get("/hello", timeout=httpx.Timeout(2.0, connect=CONNECT_TIMEOUT_S))
            except httpx.ConnectError:
                return True
            except httpx.TransportError:
                continue
        raise DaemonError(f"daemon did not stop within {STOP_TIMEOUT_S:.0f} s; see {self.cfg.log_path}")
