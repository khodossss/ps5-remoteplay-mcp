"""The daemon must outlive an MCP client that closes everything it has started."""

import asyncio
import ctypes
import json
import os
import subprocess
import sys
import time

import httpx
import psutil
import pytest

from ps5_remoteplay_mcp import access
from ps5_remoteplay_mcp.client import DaemonClient

if os.name != "nt":
    pytest.skip("Windows job objects", allow_module_level=True)

from ps5_remoteplay_mcp import winstart

KILL_ON_JOB_CLOSE = 0x2000
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
kernel32.CreateJobObjectW.restype = ctypes.c_void_p

# An MCP server as its client starts it: launches the daemon, then waits to be killed.
SERVER = """
import sys, time
from ps5_remoteplay_mcp.client import spawn_daemon
from ps5_remoteplay_mcp.config import from_env
process = spawn_daemon(from_env(), "mine")
print(type(process).__name__, process.pid, flush=True)
time.sleep(60)
"""


def closing_job() -> ctypes.c_void_p:
    """A job like the one Codex keeps its servers in: whatever is inside dies when the handle is closed."""
    job = ctypes.c_void_p(kernel32.CreateJobObjectW(None, None))
    limits = (ctypes.c_byte * 144)()  # JOBOBJECT_EXTENDED_LIMIT_INFORMATION, 64 bit
    ctypes.c_uint32.from_buffer(limits, 16).value = KILL_ON_JOB_CLOSE
    assert kernel32.SetInformationJobObject(job, 9, limits, len(limits)), ctypes.get_last_error()
    return job


def hello(cfg) -> dict | None:
    try:
        return httpx.get(access.api_url(cfg) + "/hello", timeout=2, trust_env=False).json()
    except httpx.TransportError:
        return None


async def stop(cfg) -> bool:
    client = DaemonClient(cfg, autostart=False)
    try:
        return await client.shutdown()
    finally:
        await client.aclose()


def test_daemon_outlives_a_client_that_closes_its_job(cfg):
    job = closing_job()
    server = subprocess.Popen(
        [sys.executable, "-c", SERVER], env=cfg.child_env(), stdout=subprocess.PIPE, text=True
    )
    try:
        assert kernel32.AssignProcessToJobObject(job, ctypes.c_void_p(int(server._handle)))
        kind, pid = server.stdout.readline().split()
        assert kind == "WmiProcess"  # the job was closed in time, so the ordinary start was not enough
        deadline = time.monotonic() + 45
        while (up := hello(cfg)) is None and time.monotonic() < deadline:
            time.sleep(0.3)
        assert up is not None and up["launch_id"] == "mine"  # the settings arrived
        kernel32.CloseHandle(job)
        server.wait(10)
        time.sleep(0.5)
        assert hello(cfg) == up, kind
    finally:
        server.kill()
        stopped = asyncio.run(stop(cfg))
    assert stopped
    assert "shutting down: releasing input" in cfg.log_path.read_text("utf-8")  # it keeps its log
    deadline = time.monotonic() + 5
    while psutil.pid_exists(int(pid)) and time.monotonic() < deadline:
        time.sleep(0.1)
    assert not psutil.pid_exists(int(pid))


class Started:
    def __init__(self, cmd, **kwargs):
        self.env, self.killed = kwargs["env"], False

    def kill(self):
        self.killed = True

    def wait(self, timeout):
        return 1


@pytest.fixture
def started(monkeypatch):
    all_ = []

    def popen(cmd, **kwargs):
        all_.append(Started(cmd, **kwargs))
        return all_[-1]

    monkeypatch.setattr(winstart.subprocess, "Popen", popen)
    return all_


def start(tmp_path):
    return winstart.start(["python"], {"A": "ü"}, tmp_path, tmp_path / "daemon.log")


def test_outside_a_job_wmi_is_not_needed(started, monkeypatch, tmp_path):
    monkeypatch.setattr(winstart, "in_job", lambda process: False)
    monkeypatch.setattr(winstart, "start_with_wmi", lambda *_: pytest.fail("used WMI"))
    assert start(tmp_path) is started[0] and not started[0].killed


def test_without_wmi_the_daemon_says_that_it_may_end_with_the_client(started, monkeypatch, tmp_path):
    def refused(*args, **kwargs):
        return subprocess.CompletedProcess(args, 1, "", "Access denied")

    monkeypatch.setattr(winstart, "in_job", lambda process: True)
    monkeypatch.setattr(winstart.subprocess, "run", refused)
    assert start(tmp_path) is started[1] and started[0].killed
    assert started[1].env == {"A": "ü", winstart.TIED_ENV: "1"}


async def test_status_warns_about_a_tied_daemon(cfg, daemon, monkeypatch):
    client = DaemonClient(cfg, autostart=False)
    assert "warning" not in await client.status()
    monkeypatch.setenv(winstart.TIED_ENV, "1")
    assert "ps5-remoteplay-mcp stop" in json.dumps(await client.status())
    await client.aclose()
