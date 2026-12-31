from __future__ import annotations

import asyncio
import socket
import time
import webbrowser
from collections.abc import Callable
from pathlib import Path

import pytest
from aiohttp import web

from ps5_remoteplay_mcp import checked, config, pad_bridge
from ps5_remoteplay_mcp.backend.fake import FakeBackend
from ps5_remoteplay_mcp.config import Config
from ps5_remoteplay_mcp.daemon import Daemon, build_app, make_runner

PATIENT_S = 60.0  # for calls over real sockets: only ends a test that hangs, however busy the computer is


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


async def wait_until(predicate: Callable[[], bool], timeout_s: float = 15.0) -> None:
    """The limit only ends a test that hangs; no claim about speed: a busy computer needs it wide."""
    deadline = time.monotonic() + timeout_s
    while not predicate():
        assert time.monotonic() < deadline, "condition not reached"
        await asyncio.sleep(0.005)


@pytest.fixture(autouse=True)
def _home_config(request, tmp_path_factory, monkeypatch):
    """Keep the default config folder out of the real home; hardware tests need the real credentials."""
    if request.node.get_closest_marker("hardware") is None:
        monkeypatch.setattr(config, "CONFIG_BASE", tmp_path_factory.mktemp("home"))


@pytest.fixture(autouse=True)
def _no_browser(monkeypatch):
    """No test may open Sony's sign-in page, or any page, on the computer it runs on."""
    monkeypatch.setattr(webbrowser, "open", lambda url, *_: pytest.fail(f"opened a browser: {url}"))


@pytest.fixture
async def virtual_time(monkeypatch):
    """Time that passes only while everything waits: a busy computer cannot change the result, and no test
    waits for real. For tests without sockets, processes and threads."""
    now = [time.monotonic()]
    selector = asyncio.get_running_loop()._selector
    real_select = selector.select

    def select(timeout=None):
        if timeout:
            now[0] += timeout
        return real_select(0 if timeout is not None else None)

    async def inline(fn, *args, **kwargs):
        return fn(*args, **kwargs)

    monkeypatch.setattr(time, "monotonic", lambda: now[0])
    monkeypatch.setattr(asyncio, "to_thread", inline)
    monkeypatch.setattr(selector, "select", select)


@pytest.fixture
def patient(monkeypatch):
    """For tests over real sockets that are not about these limits: on a busy computer one sample of the
    gamepad may expire, and a checked sequence may refuse to start, both rightly."""
    monkeypatch.setattr(pad_bridge, "READER_TIMEOUT_S", 60.0)
    monkeypatch.setattr(checked, "REST_LIMIT_S", 15.0)


@pytest.fixture
def fake() -> FakeBackend:
    return FakeBackend()


@pytest.fixture
def cfg(tmp_path: Path) -> Config:
    return Config(backend="fake", daemon_port=free_port(), max_hold_ms=2_000, config_dir=tmp_path)


@pytest.fixture
async def daemon(cfg: Config, fake: FakeBackend):
    """A running daemon on a real loopback port, backed by FakeBackend."""
    d = Daemon(cfg, fake)
    app = build_app(d)
    runner = make_runner(app)
    await runner.setup()
    await web.TCPSite(runner, cfg.daemon_host, cfg.daemon_port).start()
    await d.start()
    d.permit()  # as `resume` does
    for _ in range(100):  # supervisor connects the fake session
        if fake.connected:
            break
        await asyncio.sleep(0.01)
    yield d
    await d.stop()
    await runner.cleanup()
