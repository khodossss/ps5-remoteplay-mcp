"""RemotePlayBackend input paths against a stub of the vendored library's device/session/controller."""

import asyncio
from types import SimpleNamespace

import pytest

from ps5_remoteplay_mcp.backend import Button, ConsoleError, ConsoleState, Side
from ps5_remoteplay_mcp.backend.remoteplay import RemotePlayBackend
from ps5_remoteplay_mcp.config import Config
from ps5_remoteplay_mcp.vendor.pyremoteplay.protobuf import ProtoHandler
from ps5_remoteplay_mcp.vendor.pyremoteplay.session import Session


class StubController:
    def __init__(self) -> None:
        self.sent: list[tuple] = []
        self.fail = False

    def button(self, name: str, action: str) -> None:
        if self.fail:
            raise AttributeError("'NoneType' object has no attribute 'append'")
        self.sent.append(("button", name, action))

    def stick(self, side: str, point) -> None:
        self.sent.append(("stick", side, tuple(point)))

    def update_sticks(self) -> None:
        self.sent.append(("update_sticks",))

    def _add_event_buffer(self, event) -> None:
        pass

    def _send_event(self) -> None:
        self.sent.append(("event",))

    def stop(self) -> None:
        pass


class StubDevice:
    def __init__(self) -> None:
        self.transport = SimpleNamespace(closing=False)
        self.transport.is_closing = lambda: self.transport.closing
        stream = SimpleNamespace(_protocol=SimpleNamespace(transport=self.transport))
        self.session = SimpleNamespace(is_ready=True, is_stopped=False, stream=stream)
        self.controller = StubController()

    def disconnect(self) -> None:
        self.session = None


@pytest.fixture
def backend(tmp_path) -> RemotePlayBackend:
    b = RemotePlayBackend(Config(config_dir=tmp_path))
    b.device = StubDevice()
    return b


async def test_release_all_releases_only_what_was_pressed(backend):
    await backend.set_buttons({Button.CROSS})
    backend.device.controller.sent.clear()
    await backend.release_all()
    buttons = [s for s in backend.device.controller.sent if s[0] == "button"]
    assert buttons == [("button", "CROSS", "release")]
    assert ("update_sticks",) in backend.device.controller.sent  # centering sent now, not by a thread


async def test_failed_send_drops_the_session(backend):
    backend.device.controller.fail = True
    with pytest.raises(ConsoleError, match="session lost"):
        await backend.set_buttons({Button.CROSS})
    assert backend.device.session is None and backend._pressed == set()
    assert not backend._session_up


async def test_closed_stream_counts_as_no_session(backend):
    backend.device.transport.closing = True
    assert not backend._session_up
    with pytest.raises(ConsoleError):
        await backend.set_stick(Side.LEFT, 0.5, 0.0)
    assert backend.device.controller.sent == []


# --- who ended the session: the library's own Session and message handler, no console -----------------
class Transport:
    def __init__(self) -> None:
        self.closed = False

    def is_closing(self) -> bool:
        return self.closed

    def close(self) -> None:
        self.closed = True


@pytest.fixture
async def live(backend):
    """The backend with a library session that is ready, as after `connect`."""
    session = Session("192.0.2.1", {"hosts": {}}, loop=asyncio.get_running_loop())
    session._stop_event = asyncio.Event()
    session._state = Session.State.READY
    session._protocol = Session._Protocol(session)
    session._protocol.connection_made(Transport())
    udp = SimpleNamespace(transport=Transport())
    udp.close = udp.transport.close

    def stop() -> None:
        session._stop_event.set()
        udp.close()

    session._stream = SimpleNamespace(
        _protocol=udp, _session=session, stop_event=session._stop_event, stop=stop
    )

    def disconnect() -> None:
        if backend.device.session and not backend.device.session.is_stopped:
            backend.device.session.stop()
        backend.device.session = None

    backend.device.session, backend.device.disconnect = session, disconnect
    backend.device.system_version = backend.device.app_name = None
    backend._was_ready = True
    assert backend._session_up
    return SimpleNamespace(session=session, tcp=session._protocol, udp=udp)


def _goodbye(session, reason: str = "Server shutting down") -> None:
    msg = ProtoHandler.message()
    msg.type = msg.PayloadType.DISCONNECT
    msg.disconnect_payload.reason = reason
    ProtoHandler(session.stream).handle(msg.SerializeToString())


async def _ended(backend) -> bool:
    status = await backend.status()
    assert not status.session_up
    return status.ended_by_console


async def test_the_consoles_goodbye_is_told_and_its_connections_are_closed(backend, live):
    _goodbye(live.session)
    assert await _ended(backend)
    await backend.disconnect()
    assert live.tcp.transport.closed and live.udp.transport.closed
    assert await _ended(backend)  # still known without the session


async def test_goodbye_counts_even_if_input_hits_the_dead_session_first(backend, live):
    _goodbye(live.session)
    live.udp.close()
    with pytest.raises(ConsoleError):
        backend._send(lambda: pytest.fail("sent into a dead session"))
    assert await _ended(backend)


async def test_a_closed_control_connection_is_the_console_too(backend, live):
    live.tcp.connection_lost(None)  # the goodbye in the stream may come later or never
    assert await _ended(backend)


@pytest.mark.parametrize("how", ["reset", "stream", "stall"])
async def test_a_lost_link_is_not_the_console(backend, live, how):
    if how == "reset":
        live.tcp.connection_lost(ConnectionResetError("[WinError 10054]"))
    elif how == "stream":
        live.udp.close()  # fatal write error
        with pytest.raises(ConsoleError):
            backend._send(lambda: None)
    else:
        backend.release_all = lambda: asyncio.sleep(0)
        await backend.disconnect()  # what the daemon does after 10 s without video
    assert not await _ended(backend)


async def test_the_next_connect_forgets_the_goodbye(backend, live):
    _goodbye(live.session)
    assert await _ended(backend)
    with pytest.raises(ConsoleError):
        await backend.connect()  # no console here
    assert not await _ended(backend)


async def test_rest_mode_right_after_the_goodbye_opens_no_session(backend, live):
    _goodbye(live.session)
    backend.device.standby = lambda user: pytest.fail("opened a session to end the user's game")
    with pytest.raises(ConsoleError, match="ended the session"):
        await backend.standby()


@pytest.mark.parametrize("ending", ["goodbye", "closed"])
async def test_goodbye_before_the_first_picture(backend, live, monkeypatch, ending):
    """The user takes the controller while the session is being opened."""
    session = live.session
    backend.device.session = None

    async def awake(force=False):
        return ConsoleState.AWAKE

    async def connected():
        backend.device.session = session
        return True

    async def ready(timeout):  # noqa: ASYNC109
        if ending == "goodbye":
            _goodbye(session)
        else:
            live.tcp.connection_lost(None)
        return True

    monkeypatch.setattr(backend, "_refresh_console", awake)
    backend.device.get_users = lambda: ["someone"]
    backend.device.create_session = lambda user, **kwargs: session
    backend.device.connect, backend.device.async_wait_for_session = connected, ready
    with pytest.raises(ConsoleError, match="no video"):
        await backend.connect()
    assert await _ended(backend)
