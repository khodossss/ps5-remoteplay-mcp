"""Backend A: Remote Play via the vendored, patched pyremoteplay (protocol based on Chiaki)."""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from collections import deque

from .. import console
from ..config import Config
from .base import Button, ConsoleError, ConsoleState, Frame, Side, Status, UnconfirmedError

_LOG = logging.getLogger(__name__)
_STATUS_TTL_S = 3.0
# What the library's session says when the console closed the control connection in an orderly way.
_CLOSED_BY_PEER = "Session disconnected unexpectedly"
_SMALLEST_TILT = 1.5 / 0x7FFF  # one unit of the 16-bit stick position after rounding down

# pyremoteplay names; Create is SHARE in its enum.
_BUTTON_NAMES = {b: ("SHARE" if b is Button.CREATE else b.value.upper()) for b in Button}


def _stream_open(session) -> bool:
    """A closed UDP transport (fatal write error, socket gone) leaves the session looking ready;
    only the transport tells that input and video are dead."""
    protocol = getattr(getattr(session, "stream", None), "_protocol", None)
    transport = getattr(protocol, "transport", None)
    return transport is not None and not transport.is_closing()


def _make_receiver():
    from ..vendor.pyremoteplay.receiver import QueueReceiver

    class VideoOnlyReceiver(QueueReceiver):
        """Keeps the newest decoded video frames with ids and timestamps; drops audio."""

        def __init__(self) -> None:
            super().__init__(max_frames=4)
            self.lock = threading.Lock()
            self.frame_id = 0
            self.frame_ts = 0.0
            self.arrivals: deque[float] = deque(maxlen=120)

        def _get_audio_codec(self, header: bytes) -> None:  # audio unused; skip decoder + resampler
            return None

        def handle_audio_data(self, buf: bytes) -> None:
            return None

        def handle_video(self, frame) -> None:  # called from the library's decoder thread
            now = time.monotonic()
            with self.lock:
                self.frame_id += 1
                self.frame_ts = now
                self.arrivals.append(now)
            super().handle_video(frame)

        def newest(self):
            with self.lock:
                return self.frame_id, self.frame_ts, self.get_latest_video_frame()

        def fps(self) -> float:
            with self.lock:
                recent = [t for t in self.arrivals if t > time.monotonic() - 2.0]
            return len(recent) / 2.0

    return VideoOnlyReceiver()


class RemotePlayBackend:
    def __init__(self, cfg: Config) -> None:
        console.prepare(cfg)
        self.cfg = cfg
        self.device = None  # created once the console's address is known
        self.receiver = None
        self._status_at = 0.0
        self._console = ConsoleState.UNKNOWN
        self._detail = ""
        self._rgb_cache: tuple[int, Frame] | None = None
        self._pressed: set[Button] = set()
        self._tilted: set[Side] = set()  # moved since the last `repeat_neutral`
        self._was_ready = False  # the current session got as far as being usable
        self._ended_by_console = False

    @property
    def host(self) -> str | None:
        """Address of the console this backend drives; None until it is known."""
        return self.device.host if self.device else self.cfg.host

    # --- helpers ---------------------------------------------------------
    async def _ensure_device(self, rediscover: bool = False):
        from ..vendor.pyremoteplay import RPDevice

        if self.device is None or rediscover:
            host = await console.resolve_host(self.cfg, rediscover=rediscover)
            if self.device is None or self.device.host != host:
                self.device = RPDevice(host)
        return self.device

    def _user(self) -> str:
        users = self.device.get_users()
        if self.cfg.user:
            if self.cfg.user not in users:
                raise ConsoleError(f"PSN user {self.cfg.user!r} is not linked to this console; run setup")
            return self.cfg.user
        if not users:
            raise ConsoleError("this computer is not linked to the console yet; run setup")
        return users[0]

    async def _refresh_console(self, force: bool = False) -> ConsoleState:
        if not force and time.monotonic() - self._status_at <= _STATUS_TTL_S:
            return self._console
        self._status_at = time.monotonic()
        try:
            linked, why = console.is_set_up(self.cfg), "not set up yet: run the setup tool"
        except ConsoleError as err:  # unreadable credentials: say so instead of asking to link again
            linked, why = False, str(err)
        if not linked:
            self._console, self._detail = ConsoleState.NOT_SET_UP, why
            return self._console
        try:
            device = await self._ensure_device()
            status = await device.async_get_status()
            if not status and not self.cfg.host:
                # the console may have a new address (DHCP): look for it again
                device = await self._ensure_device(rediscover=True)
                status = await device.async_get_status()
        except ConsoleError as err:
            self._console, self._detail = ConsoleState.UNREACHABLE, str(err)
            return self._console
        if not status:
            self._console, self._detail = ConsoleState.UNREACHABLE, f"no answer from {self.device.host}"
        else:
            self._console = ConsoleState.AWAKE if self.device.is_on else ConsoleState.STANDBY
            self._detail = ""
        return self._console

    @property
    def _session_up(self) -> bool:
        session = self.device.session if self.device else None
        return bool(session and session.is_ready and not session.is_stopped and _stream_open(session))

    def _note_end(self) -> None:
        """Remember that the console closed the session. Call it before ending a session ourselves: a session
        found stopped was not stopped by us. The console says goodbye in the stream ("Server shutting down")
        and closes the control connection; whichever arrives first ends the session here. A lost link brings
        neither: it shows as a stall, a reset or a failed send."""
        session = self.device.session if self.device else None
        if session is None or not session.is_stopped:
            return
        closed = self._was_ready and session.error == _CLOSED_BY_PEER
        if session.disconnect_reason or closed:
            self._ended_by_console = True

    def _drop_session(self) -> None:
        self._note_end()
        session = self.device.session
        self.device.disconnect()
        if session is not None and session.is_stopped:
            # After the console's goodbye the library leaves its connections open and keeps answering on them.
            for owner in (session, session.stream):
                if (protocol := getattr(owner, "_protocol", None)) is not None:
                    protocol.close()

    def _controller(self):
        if not self._session_up:
            raise ConsoleError("no Remote Play session")
        return self.device.controller

    def _send(self, fn, *args, **kwargs) -> None:
        """One controller send; a failed send means the stream is dead, so drop the session now
        (the daemon reconnects) instead of letting later input hit a closed transport."""
        try:
            if not _stream_open(self.device.session):
                raise ConsoleError("the video/input stream is closed")
            fn(*args, **kwargs)
        except Exception as err:
            _LOG.warning("input send failed (%s); dropping the session", err)
            self._pressed = set()
            self.device.controller.stop()
            self._drop_session()
            raise ConsoleError(f"Remote Play session lost while sending input: {err}") from err

    # --- ConsoleBackend --------------------------------------------------
    async def connect(self) -> None:
        if self._session_up:
            return
        self._ended_by_console = self._was_ready = False
        if self.device:
            self.device.disconnect()  # the old session: its end must not count for the new one
        state = await self._refresh_console(force=True)
        if state is not ConsoleState.AWAKE:
            raise ConsoleError(self._detail or f"console is {state.value}")
        self.receiver = _make_receiver()
        session = self.device.create_session(
            self._user(),
            receiver=self.receiver,
            resolution=self.cfg.resolution,
            fps=self.cfg.fps,
            quality=self.cfg.quality,
            loop=asyncio.get_running_loop(),
        )
        if session is None:
            raise ConsoleError("could not create session (profile not found?)")
        if not await self.device.connect():
            raise ConsoleError(f"session refused: {getattr(session, 'error', '') or 'connect failed'}")
        if not await self.device.async_wait_for_session(timeout=20):
            self._drop_session()
            raise ConsoleError("session did not become ready")
        self._was_ready = True
        deadline = time.monotonic() + 15
        while self.receiver.frame_id == 0:
            if time.monotonic() > deadline or session.is_stopped:
                self._drop_session()
                raise ConsoleError("no video frames received")
            await asyncio.sleep(0.05)
        self.device.controller.start()
        self._pressed = set()

    async def disconnect(self) -> None:
        if self.device is None:
            return
        try:
            if self._session_up:
                await self.release_all()
        finally:
            self.device.controller.stop()
            self._drop_session()

    async def status(self) -> Status:
        try:
            state = await self._refresh_console()
        except OSError as err:
            return Status(ConsoleState.UNREACHABLE, False, detail=str(err))
        up = self._session_up
        self._note_end()
        return Status(
            console=state,
            session_up=up,
            fps=self.receiver.fps() if up and self.receiver else 0.0,
            last_frame_ts=self.receiver.frame_ts if up and self.receiver and self.receiver.frame_id else None,
            firmware=self.device.system_version if self.device else None,
            app=self.device.app_name if self.device else None,
            detail=self._detail,
            ended_by_console=self._ended_by_console,
        )

    def latest_frame(self) -> Frame | None:
        if self.receiver is None:
            return None
        frame_id, ts, av_frame = self.receiver.newest()
        if av_frame is None:
            return None
        if self._rgb_cache and self._rgb_cache[0] == frame_id:
            return self._rgb_cache[1]
        frame = Frame(av_frame.to_ndarray(format="rgb24"), frame_id, ts)
        self._rgb_cache = (frame_id, frame)
        return frame

    async def set_buttons(self, pressed: set[Button]) -> None:
        controller = self._controller()
        for button in self._pressed - pressed:
            self._send(controller.button, _BUTTON_NAMES[button], "release")
            self._pressed.discard(button)
        for button in pressed - self._pressed:
            self._send(controller.button, _BUTTON_NAMES[button], "press")
            self._pressed.add(button)

    async def set_stick(self, side: Side, x: float, y: float) -> None:
        controller = self._controller()
        self._tilted.add(side)
        controller.stick(side.value, point=(float(x), float(y)))
        # send now, from this thread: left to the controller's worker thread, a centering sent
        # right before a disconnect is dropped with the closed stream
        self._send(controller.update_sticks)

    async def set_trigger(self, side: Side, value: float) -> None:
        from ..vendor.pyremoteplay.stream_packets import FeedbackEvent

        controller = self._controller()
        level = round(max(0.0, min(1.0, value)) * 255)

        class AnalogEvent(FeedbackEvent):
            @property
            def state(self) -> int:
                return level

        button = FeedbackEvent.Type.L2 if side is Side.LEFT else FeedbackEvent.Type.R2
        controller._add_event_buffer(AnalogEvent(button, is_active=level > 0))
        self._send(controller._send_event)

    async def release_all(self) -> None:
        if not self._session_up:
            self._pressed = set()
            return
        # Only what we pressed: a release burst for every button floods the stream for nothing.
        await self.set_buttons(set())
        for side in Side:
            await self._center_again(side)
            await self.set_trigger(side, 0.0)

    async def _center_again(self, side: Side) -> None:
        """The library sends a stick only when its position changed, so a lost centering would never be
        repeated. The smallest step the packet can carry makes the center new again; no game can feel it."""
        await self.set_stick(side, _SMALLEST_TILT, 0.0)
        await self.set_stick(side, 0.0, 0.0)

    async def repeat_neutral(self) -> None:
        if not self._session_up or self._pressed:
            return
        for side in sorted(self._tilted):
            await self._center_again(side)
        self._tilted.clear()
        # Every button packet carries the last five events, so any new event repeats the releases before it.
        # A released trigger is one that changes nothing. Never the old packet again: the console takes a
        # repeated history under a new number for new events.
        await self.set_trigger(Side.LEFT, 0.0)

    async def wake(self) -> None:
        state = await self._refresh_console(force=True)
        if state is ConsoleState.AWAKE:
            return
        if state is not ConsoleState.STANDBY:
            raise ConsoleError(self._detail or f"console is {state.value}")
        self.device.wakeup(user=self._user())
        if not await self.device.async_wait_for_wakeup(timeout=60):
            raise UnconfirmedError(
                "console did not wake within 60 s (is 'Enable Turning On PS5 from Network' on?)"
            )
        self._status_at = 0.0

    async def standby(self) -> None:
        if self._session_up:
            await self.release_all()
            ok = await self.device.session.async_standby()
        else:
            # without a session the library opens one, and that would end the game of a user who took over
            self._note_end()
            if self._ended_by_console:
                raise ConsoleError("the console has just ended the session")
            state = await self._refresh_console(force=True)
            if state is not ConsoleState.AWAKE:
                raise ConsoleError(self._detail or f"console is {state.value}")
            ok = await self.device.standby(self._user())
        self.device.controller.stop()
        self._drop_session()
        self._status_at = 0.0
        if not ok:
            raise UnconfirmedError("standby request was not acknowledged")
