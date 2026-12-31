"""Who may call the daemon: this user's own programs, not web pages, other users or old versions."""

import asyncio
import os

import httpx
import pytest

from ps5_remoteplay_mcp import access
from ps5_remoteplay_mcp.backend import ConsoleError
from ps5_remoteplay_mcp.client import DaemonClient, DaemonError
from ps5_remoteplay_mcp.config import Config, from_env
from ps5_remoteplay_mcp.daemon import serve

from .conftest import PATIENT_S

PRESS = {"op": "press", "button": "right"}


async def post(cfg, headers=None, drop=(), path="/v2/input", **kwargs):
    sent = {**access.request_headers(cfg), **(headers or {})}
    for name in drop:
        del sent[name]
    async with httpx.AsyncClient(timeout=PATIENT_S, base_url=cfg.daemon_url, headers=sent) as http:
        return await http.post(path, **(kwargs or {"json": PRESS}))


async def test_a_known_client_is_served(cfg, daemon, fake):
    assert (await post(cfg)).status_code == 200
    assert fake.index == 1


@pytest.mark.parametrize(
    ("status", "headers", "drop"),
    [
        (403, {"Origin": "https://example.com"}, ()),
        (403, {"Origin": "null"}, ()),
        (403, {"Origin": "http://127.0.0.1:9395"}, ()),
        (403, {"Host": "example.com"}, ()),
        (403, {"Host": "127.0.0.1.example.com:9395"}, ()),
        (403, {"Host": "127.0.0.1:1"}, ()),
        (401, {"Authorization": "Bearer wrong"}, ()),
        (401, {"Authorization": "Bearer"}, ()),
        (401, {}, ("Authorization",)),
        (409, {access.BACKEND_HEADER: "pyremoteplay"}, ()),
        (409, {}, (access.BACKEND_HEADER,)),
    ],
)
async def test_refused_before_anything_is_sent(cfg, daemon, fake, status, headers, drop):
    response = await post(cfg, headers, drop)
    assert response.status_code == status
    assert response.json()["ok"] is False and response.json()["outcome"] == "not_sent"
    assert fake.log == [] and fake.index == 0


@pytest.mark.parametrize("path", ["/status", "/snapshot", "/frame", "/wait_ready"])
async def test_reading_needs_the_key_too(cfg, daemon, path):
    async with httpx.AsyncClient(timeout=PATIENT_S, base_url=access.api_url(cfg)) as http:
        assert (await http.get(path)).status_code == 401
        headers = {**access.request_headers(cfg), "Host": "rebound.example"}
        assert (await http.get(path, headers=headers)).status_code == 403


async def test_a_refused_call_does_not_keep_the_daemon_alive(cfg, daemon):
    daemon.last_call = 0.0
    await post(cfg, drop=("Authorization",))
    assert daemon.last_call == 0.0


async def test_body_rules(cfg, daemon, fake):
    text = await post(cfg, {"Content-Type": "text/plain"}, content='{"op": "press", "button": "right"}')
    assert text.status_code == 415
    for content in ("[]", "{", '"press"'):
        bad = await post(cfg, {"Content-Type": "application/json"}, content=content)
        assert bad.status_code == 400 and bad.json()["outcome"] == "not_sent"
    big = await post(cfg, json={**PRESS, "pad": "x" * access.MAX_BODY_BYTES})
    assert big.status_code == 413
    assert fake.log == []


async def test_hello_tells_only_what_a_refused_client_needs(cfg, daemon):
    async with httpx.AsyncClient(timeout=PATIENT_S, base_url=access.api_url(cfg)) as http:
        response = await http.get("/hello")
        assert set(response.json()) == {"app", "protocol", "version", "backend", "launch_id", "read_only"}
        assert (await http.get("/hello", headers={"Origin": "https://example.com"})).status_code == 403


async def test_paths_of_older_clients_do_nothing(cfg, daemon, fake):
    for path in ("/input", "/shutdown", "/standby"):
        response = await post(cfg, path=path)
        assert response.status_code == 426 and "restart" in response.json()["error"]
    assert fake.log == [] and fake.awake


async def test_client_with_another_settings_folder_is_refused(cfg, daemon, fake, tmp_path):
    from dataclasses import replace

    client = DaemonClient(replace(cfg, config_dir=tmp_path / "other"), autostart=False)
    try:
        with pytest.raises(DaemonError, match="another settings folder"):
            await client.input("press", button="right")
        assert fake.log == []
    finally:
        await client.aclose()


async def test_proxy_settings_do_not_affect_local_calls(cfg, daemon, monkeypatch):
    for name in ("HTTP_PROXY", "http_proxy", "ALL_PROXY"):
        monkeypatch.setenv(name, "http://127.0.0.1:9")
    client = DaemonClient(cfg, autostart=False)
    try:
        assert (await client.status())["session_up"] is True
    finally:
        await client.aclose()


def test_token_is_created_once_and_kept(tmp_path):
    cfg = Config(config_dir=tmp_path / "new folder")
    token = access.load_token(cfg)
    assert len(token) >= 43 and access.load_token(cfg) == token
    if os.name == "posix":
        assert cfg.token_path.stat().st_mode & 0o777 == 0o600


def test_damaged_token_is_an_error_not_an_open_door(tmp_path, monkeypatch):
    monkeypatch.setattr(access.time, "sleep", lambda s: None)
    cfg = Config(config_dir=tmp_path)
    cfg.token_path.write_text("")
    with pytest.raises(ConsoleError, match="damaged"):
        access.load_token(cfg)


@pytest.mark.parametrize("address", ["0.0.0.0:9395", "192.0.2.1:9395", ":::9395", "example.com:9395"])
async def test_only_loopback_is_served(address, tmp_path):
    cfg = from_env({"PS5_DAEMON_ADDR": address, "PS5_BACKEND": "fake", "PS5_CONFIG_DIR": str(tmp_path)})
    with pytest.raises(ValueError, match="loopback"):
        await serve(cfg)


def test_ipv6_loopback_address():
    for address in ("[::1]:9395", "::1:9395"):
        assert from_env({"PS5_DAEMON_ADDR": address}).validate().daemon_url == "http://[::1]:9395"


@pytest.mark.parametrize(
    ("content", "content_type"),
    [("[" * 60_000, "application/json"), ("{}", "application/json; charset=bogus")],
    ids=["deep", "charset"],
)
async def test_unreadable_body_is_not_sent(cfg, daemon, content, content_type):
    headers = {**access.request_headers(cfg), "Content-Type": content_type}
    async with httpx.AsyncClient(timeout=PATIENT_S, trust_env=False) as http:
        answer = await http.post(access.api_url(cfg) + "/input", content=content, headers=headers)
    assert answer.status_code == 400 and answer.json()["outcome"] == "not_sent"


async def test_key_of_a_malformed_request_stays_out_of_the_log(cfg):
    """A real daemon process: it is its own log that must not hold the key."""
    client = DaemonClient(cfg)
    try:
        await client.status()
        token = access.load_token(cfg)
        reader, writer = await asyncio.open_connection("127.0.0.1", cfg.daemon_port)
        writer.write(f"GET /v2/status HTTP/1.1\r\nAuthorization: Bearer {token}\rX\r\n\r\n".encode())
        await reader.read(100)
        writer.close()
    finally:
        await client.shutdown()
        await client.aclose()
    log = cfg.log_path.read_text(encoding="utf-8")
    assert "<key>" in log and token not in log
