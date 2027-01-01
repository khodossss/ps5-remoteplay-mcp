"""Test mode can never reach a real console: settings travel to the daemon whole, and every command names
the backend it is meant for."""

import asyncio
import contextlib
import json
import os
import subprocess
import sys
from dataclasses import replace

import pytest
from aiohttp import web

from ps5_remoteplay_mcp import access, cli, client, console
from ps5_remoteplay_mcp.backend import ConsoleError, make_backend
from ps5_remoteplay_mcp.backend.fake import FakeBackend
from ps5_remoteplay_mcp.client import DaemonClient, DaemonError
from ps5_remoteplay_mcp.config import Config, from_env
from ps5_remoteplay_mcp.daemon import Daemon, build_app, make_runner

from .conftest import free_port, wait_until


class RealConsole(FakeBackend):
    """Stands in for the real backend: whatever lands in `log` would have reached the user's PS5."""

    host = "192.0.2.10"


@pytest.fixture
async def real(cfg):
    """A daemon that believes it drives a real console."""
    backend = RealConsole()
    daemon = Daemon(replace(cfg, backend="pyremoteplay"), backend)
    runner = make_runner(build_app(daemon))
    await runner.setup()
    await web.TCPSite(runner, cfg.daemon_host, cfg.daemon_port).start()
    await backend.connect()
    daemon.state = "up"
    daemon.engine.start()
    yield backend
    await daemon.engine.stop()
    await runner.cleanup()


async def attempt(cfg, *calls):
    c = DaemonClient(cfg, autostart=False)
    try:
        for name, *args in calls:
            with pytest.raises(DaemonError) as info:
                await getattr(c, name)(*args)
            assert info.value.outcome == "not_sent"
        return str(info.value)
    finally:
        await c.aclose()


# --- settings reach the daemon ----------------------------------------------
def spawned(monkeypatch, argv) -> Config:
    """The configuration a daemon started by this command line would read."""
    seen = {}

    def popen(cmd, **kwargs):
        seen.update(cmd=cmd, env=kwargs.get("env") or dict(os.environ))
        raise OSError("not started: test")

    monkeypatch.setattr(client.subprocess, "Popen", popen)
    with pytest.raises((SystemExit, OSError)):
        cli.main(argv)
    assert seen["cmd"][-1] == "daemon"
    return from_env(seen["env"])


def test_flags_reach_an_autostarted_daemon(monkeypatch, tmp_path):
    monkeypatch.setenv("PS5_BACKEND", "pyremoteplay")
    monkeypatch.setenv("PS5_DAEMON_ADDR", f"127.0.0.1:{free_port()}")
    monkeypatch.setenv("PS5_CONFIG_DIR", str(tmp_path / "with space é"))
    flags = "--backend fake --host 192.0.2.7 --user someone --resolution 1080p --fps 60 --quality low"
    got = spawned(monkeypatch, [*flags.split(), "press", "cross"])
    assert (got.backend, got.host, got.user) == ("fake", "192.0.2.7", "someone")
    assert (got.resolution, got.fps, got.quality) == ("1080p", 60, "low")
    assert got.config_dir == tmp_path / "with space é"


def test_every_setting_survives_the_trip(tmp_path):
    wanted = Config(
        host="192.0.2.7",
        user="пользователь",
        backend="fake",
        resolution="540p",
        fps=60,
        quality="high",
        daemon_host="::1",
        daemon_port=1234,
        max_hold_ms=5,
        idle_exit_s=0,
        viewer=True,
        read_only=True,
        fake_frames="frames",
        config_dir=tmp_path,
    )
    assert from_env(wanted.to_env()) == wanted
    assert all(getattr(wanted, name) != getattr(Config(), name) for name in Config.__dataclass_fields__)


def test_unset_values_mask_inherited_ones(monkeypatch, tmp_path):
    monkeypatch.setenv("PS5_HOST", "192.0.2.99")
    assert from_env(Config(config_dir=tmp_path).child_env()).host is None


@pytest.mark.parametrize("name", ["fakee", "FAKE", " fake", ""])
def test_unclear_backend_name_is_never_the_real_one(name, tmp_path):
    with pytest.raises(ValueError, match="backend"):
        make_backend(Config(backend=name, config_dir=tmp_path))


async def test_unclear_backend_name_stops_the_client(cfg, daemon, fake):
    assert "PS5_BACKEND" in await attempt(replace(cfg, backend="fakee"), ("input", "release_all"), ("wake",))
    assert fake.log == []


# --- meeting a daemon that already runs ---------------------------------------
async def test_fake_client_cannot_touch_a_real_console(cfg, real):
    message = await attempt(
        cfg,
        ("act", "press"),
        ("release_all",),
        ("standby",),
        ("wake",),
        ("latency",),
        ("snapshot",),
        ("shutdown",),
    )
    assert "'pyremoteplay'" in message and "'fake'" in message
    assert real.log == [] and real.awake and real.connected


async def test_real_client_does_not_mistake_the_fake_for_a_console(cfg, daemon, fake):
    await attempt(replace(cfg, backend="pyremoteplay"), ("act", "press"), ("snapshot",))
    assert fake.log == []


async def test_daemon_swapped_between_the_check_and_the_command(cfg, real, monkeypatch):
    """The client's own check has passed; the daemon still refuses, so there is no gap to slip through."""

    async def passed(self):
        return None

    monkeypatch.setattr(DaemonClient, "ensure", passed)
    await attempt(cfg, ("act", "press"), ("standby",))
    assert real.log == [] and real.awake


async def test_another_console_or_user_is_refused(cfg, real):
    mine = replace(cfg, backend="pyremoteplay")
    await attempt(replace(mine, host="192.0.2.11"), ("act", "press"))
    await attempt(replace(mine, user="someone"), ("act", "press"))
    assert real.log == []
    c = DaemonClient(replace(mine, host="192.0.2.11"), autostart=False)
    await c.release_all()  # stopping is never refused for this reason
    await c.aclose()
    assert [op for _, op, _ in real.log] == ["release_all"] * len(real.log) and real.log
    for same in (mine, replace(mine, host="192.0.2.10")):
        c = DaemonClient(same, autostart=False)
        await c.input("press", button="cross", duration_ms=1)
        await c.aclose()
    assert "buttons" in [op for _, op, _ in real.log]


async def test_settings_that_need_a_restart_are_named(cfg, daemon):
    c = DaemonClient(replace(cfg, resolution="1080p"), autostart=False)
    try:
        assert "resolution=720p (you asked for 1080p)" in (await c.status())["settings_note"]
    finally:
        await c.aclose()
    c = DaemonClient(cfg, autostart=False)
    try:
        assert "settings_note" not in await c.status()
    finally:
        await c.aclose()


# --- daemons from before 0.3 and foreign programs -----------------------------
@pytest.fixture
async def listener(cfg):
    """Another program on the daemon's port; yields the requests it got."""
    got, status = [], {"daemon": "up", "watchdog_trips": 0, "backend": "fake"}
    started = []

    async def start(answer=status):
        async def handle(request):
            got.append((request.method, request.path))
            if request.path == "/shutdown" and answer is status:
                asyncio.get_running_loop().call_later(0.05, lambda: asyncio.ensure_future(site.stop()))
                return web.json_response({"ok": True})
            if request.path == "/status" and answer is not None:
                return web.json_response(answer)
            return web.Response(status=404, text="404: Not Found")

        app = web.Application()
        app.router.add_route("*", "/{path:.*}", handle)
        runner = web.AppRunner(app)
        started.append(runner)
        await runner.setup()
        site = web.TCPSite(runner, cfg.daemon_host, cfg.daemon_port)
        await site.start()
        return got

    yield start
    for runner in started:
        await runner.cleanup()


async def test_old_daemon_gets_no_input_but_can_be_stopped(cfg, listener):
    got = await listener()
    assert "older version" in await attempt(cfg, ("act", "press"), ("standby",))
    assert {method for method, _ in got} == {"GET"}
    c = DaemonClient(cfg, autostart=False)
    try:
        assert await c.shutdown() is True
    finally:
        await c.aclose()
    assert ("POST", "/shutdown") in got


async def test_old_daemon_of_a_real_console_is_not_stopped_by_test_mode(cfg, listener):
    got = await listener({"daemon": "up", "watchdog_trips": 0, "backend": "pyremoteplay"})
    await attempt(cfg, ("shutdown",))
    assert {method for method, _ in got} == {"GET"}


async def test_foreign_program_on_the_port(cfg, listener):
    got = await listener(None)
    assert "PS5_DAEMON_ADDR" in await attempt(cfg, ("act", "press"), ("shutdown",))
    assert {method for method, _ in got} == {"GET"}


# --- setup --------------------------------------------------------------------
async def test_setup_is_refused_in_test_mode(cfg, monkeypatch, capsys):
    from ps5_remoteplay_mcp.mcp_server import run_setup

    async def discover():
        raise AssertionError("must not search the network")

    monkeypatch.setattr(console, "discover", discover)
    with pytest.raises(ConsoleError, match="fake backend"):
        await run_setup(cfg)
    monkeypatch.setenv("PS5_CONFIG_DIR", str(cfg.config_dir))
    with pytest.raises(SystemExit, match="fake backend"):
        await asyncio.to_thread(cli.main, ["--backend", "fake", "setup"])


# --- real processes -------------------------------------------------------------
async def test_several_clients_start_one_daemon_and_recover_when_it_dies(tmp_path, monkeypatch):
    import psutil

    monkeypatch.setattr(client, "START_TIMEOUT_S", 60.0)  # a busy machine starts Python slowly
    # inherited settings say "real console": only the configuration may decide
    monkeypatch.setenv("PS5_BACKEND", "pyremoteplay")
    monkeypatch.setenv("PS5_HOST", "192.0.2.1")
    cfg = Config(backend="fake", daemon_port=free_port(), config_dir=tmp_path / "настройки 1")
    clients = [DaemonClient(cfg) for _ in range(3)]
    try:
        states = await asyncio.gather(*(c.status() for c in clients))
        assert {s["backend"] for s in states} == {"fake"}

        address = f"127.0.0.1:{cfg.daemon_port}"

        def daemons():
            """Our daemons for this port, and which of them serve it. Each process is asked about itself:
            the list of all connections needs administrator rights on macOS."""
            found, serving = {}, set()
            for p in psutil.process_iter(["name"]):
                if "python" not in (p.info["name"] or "").lower():
                    continue
                with contextlib.suppress(psutil.Error, OSError):  # gone meanwhile, or of another user
                    env = p.environ()
                    if env.get(access.LAUNCH_ID_ENV) and env.get("PS5_DAEMON_ADDR") == address:
                        found[p.pid] = p.ppid()
                        for c in p.net_connections("tcp4"):
                            if c.status == "LISTEN" and c.laddr.port == cfg.daemon_port:
                                serving.add(p.pid)
            return found, serving

        def the_only_one():
            """Its pid, or None while there are others. On Windows its launcher belongs to it."""
            found, serving = daemons()
            if len(serving) != 1:  # none seen is no proof either
                return None
            (pid,) = serving
            return pid if set(found) <= {pid, found[pid]} else None

        async def settled():
            """The losers of a race leave, they do not wait for the port."""
            seen = []
            await wait_until(lambda: seen.append(the_only_one()) or seen[-1], 10)
            return seen[-1]

        pid = await settled()
        psutil.Process(pid).kill()
        assert (await clients[1].status())["backend"] == "fake"  # started again with the same settings
        assert await settled() != pid
        with pytest.raises(DaemonError, match="needs the user's permission"):  # the killed one had it
            await clients[0].input("press", button="right", duration_ms=1)
        assert (await clients[0].resume())["ready"] is True
        await clients[0].input("press", button="right", duration_ms=1)
    finally:
        await clients[0].shutdown()
        for c in clients:
            await c.aclose()


def test_command_line_end_to_end(tmp_path):
    env = {**os.environ, "PS5_BACKEND": "pyremoteplay", "PS5_HOST": "192.0.2.1", "PYTHONUTF8": "1"}
    env |= {"PS5_DAEMON_ADDR": f"127.0.0.1:{free_port()}", "PS5_CONFIG_DIR": str(tmp_path)}

    def run(*args):
        cmd = [sys.executable, "-m", "ps5_remoteplay_mcp", *args]
        return subprocess.run(cmd, env=env, capture_output=True, text=True, encoding="utf-8", timeout=90)

    try:
        started = run("--backend", "fake", "status")
        assert json.loads(started.stdout)["backend"] == "fake", started.stderr
        refused = run("press", "cross")  # the same shell without the flag means the real console
        assert refused.returncode != 0 and "backend" in refused.stderr
    finally:
        run("--backend", "fake", "stop")


@pytest.mark.parametrize("name", ["Fake", "fakee", ""])
def test_setup_with_an_unclear_backend_never_looks_for_a_console(name, monkeypatch):
    from ps5_remoteplay_mcp import cli, console

    async def searched(*args, **kwargs):
        pytest.fail("looked for a console")

    monkeypatch.setattr(console, "resolve_host", searched)
    monkeypatch.setenv("PS5_BACKEND", name)
    with pytest.raises(SystemExit, match="PS5_BACKEND must be one of"):
        cli.main(["setup"])
    with pytest.raises(console.ConsoleError, match="not available"):
        console.require_real_backend(Config(backend=name))
