"""`check`: the install health check, and what a fresh install pays for at start-up."""

import dataclasses
import subprocess
import sys

import httpx
import pytest

from ps5_remoteplay_mcp import cli, console
from ps5_remoteplay_mcp.client import DaemonClient


def _check(monkeypatch, capsys, cfg) -> str:
    monkeypatch.setattr(cli, "from_env", lambda: cfg)
    cli.main(["check"])
    return capsys.readouterr().out


def test_check_on_a_fresh_install(monkeypatch, capsys, cfg):
    def no_network(*args, **kwargs):
        raise AssertionError("check must not look for a console")

    monkeypatch.setattr(console, "resolve_host", no_network)
    monkeypatch.setattr("ps5_remoteplay_mcp.client.spawn_daemon", no_network)
    out = _check(monkeypatch, capsys, cfg)
    assert "ps5-remoteplay-mcp " in out and "components: ok" in out
    assert "not linked" in out and "setup" in out  # says what to do next
    assert "daemon: not running" in out


def test_check_when_linked(monkeypatch, capsys, cfg):
    monkeypatch.setattr(console, "registered_macs", lambda: {"AAAA"})
    assert "console: linked" in _check(monkeypatch, capsys, cfg)


async def test_check_reports_a_running_daemon(monkeypatch, cfg, daemon):
    assert "up" in await cli._daemon_state(cfg)


def test_check_names_the_broken_component(monkeypatch, capsys, cfg):
    monkeypatch.setattr(cli, "COMPONENTS", ("ps5_remoteplay_mcp.no_such_module",))
    with pytest.raises(SystemExit) as stop:
        _check(monkeypatch, capsys, cfg)
    assert "no_such_module" in str(stop.value)


def test_mcp_server_does_not_load_numpy():
    # only the daemon handles frames; numpy would delay every start of the MCP server
    code = "import sys, ps5_remoteplay_mcp.mcp_server; print('numpy' in sys.modules)"
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert done.stdout.strip() == "False"


async def test_check_does_not_call_a_failing_daemon_stopped(monkeypatch, cfg, daemon):
    async def broken():
        raise RuntimeError("boom")

    monkeypatch.setattr(daemon, "status_dict", broken)
    state = await cli._daemon_state(cfg)
    assert "not running" not in state and "boom" in state


async def test_check_names_a_daemon_it_cannot_use(cfg, daemon):
    other = dataclasses.replace(cfg, backend="pyremoteplay")
    state = await cli._daemon_state(other)
    assert "not running" not in state and "'fake' backend" in state


async def test_check_tells_a_foreign_program_from_no_daemon(monkeypatch, cfg, daemon):
    async def hello(self):
        return httpx.Response(200, json={"hello": "world"})

    monkeypatch.setattr(DaemonClient, "_ask_hello", hello)
    state = await cli._daemon_state(cfg)
    assert "not running" not in state and "cannot be used" in state


def test_check_survives_damaged_credentials(monkeypatch, capsys, cfg):
    cfg.profile_path.write_text("{ not json", encoding="utf-8")
    out = _check(monkeypatch, capsys, cfg)
    assert "not linked" not in out and "profiles.json" in out and "daemon: not running" in out
