"""Rules for talking to the daemon, shared by both sides: who may call it and for which console.

Every request except `/hello` carries the token from the settings folder and the backend the caller
expects. The daemon checks both itself, so a command meant for the fake backend cannot reach a console
even if another daemon took over the port between two requests.
"""

from __future__ import annotations

import contextlib
import hmac
import logging
import os
import secrets
import time
from collections.abc import Mapping
from importlib.metadata import PackageNotFoundError, version
from urllib.parse import quote

from .backend.base import ConsoleError
from .config import Config

APP = "ps5-remoteplay-mcp"
# Part of the path: a daemon from before these rules has no such paths, so it refuses our input instead of
# ignoring headers it does not know. Raise it when an old and a new version must not understand each other.
PROTOCOL = 2
API_PREFIX = f"/v{PROTOCOL}"
BACKEND_HEADER = "X-PS5-Backend"
HOST_HEADER = "X-PS5-Host"
USER_HEADER = "X-PS5-User"
LAUNCH_ID_ENV = "PS5_DAEMON_LAUNCH_ID"  # set by the client that starts a daemon, echoed in /hello
ACTIONS = ("/input", "/latency", "/wake", "/standby", "/resume")  # paths that change something on the console
MAX_BODY_BYTES = 64 * 1024
_TOKEN_CHARS = 43  # secrets.token_urlsafe(32)


def app_version() -> str:
    try:
        return version(APP)
    except PackageNotFoundError:
        return "unknown"


def api_url(cfg: Config) -> str:
    return cfg.daemon_url + API_PREFIX


def load_token(cfg: Config) -> str:
    """The secret of this settings folder, created on first use. It outlives daemon restarts, so clients
    that start the daemon at the same moment cannot end up with different ones."""
    path = cfg.token_path
    try:
        cfg.config_dir.mkdir(parents=True, exist_ok=True)
        for _ in range(40):
            try:
                handle = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            except FileExistsError:
                token = path.read_text(encoding="ascii", errors="replace").strip()
                if len(token) == _TOKEN_CHARS and token.isascii():
                    return token
                time.sleep(0.05)  # another process has created it and is about to write it
                continue
            token = secrets.token_urlsafe(32)
            with open(handle, "w", encoding="ascii") as file:
                file.write(token)
            return token
    except OSError as err:
        raise ConsoleError(
            f"cannot use the daemon's key {path}: {err.strerror or err}. Check the folder's permissions, or "
            "choose another folder with PS5_CONFIG_DIR"
        ) from err
    raise ConsoleError(
        f"the daemon's key {path} is damaged. End the daemon's process if one is running (without the key it "
        "cannot be asked to stop), then remove the file"
    )


def mark_stop(cfg: Config) -> None:
    """Tell clients whose input still waits for the daemon to start that it was stopped: no daemon knows
    about that input yet."""
    with contextlib.suppress(OSError):
        cfg.config_dir.mkdir(parents=True, exist_ok=True)
        cfg.stop_path.write_text(secrets.token_hex(8), encoding="ascii")


def last_stop(cfg: Config) -> bytes:
    try:
        return cfg.stop_path.read_bytes()
    except OSError:
        return b""


class HidingFormatter(logging.Formatter):
    """Keeps the token out of the log: aiohttp quotes a header line it cannot parse."""

    def __init__(self, inner: logging.Formatter, token: str) -> None:
        super().__init__()
        self._inner, self._token = inner, token

    def format(self, record: logging.LogRecord) -> str:
        return self._inner.format(record).replace(self._token, "<key>")


def request_headers(cfg: Config, any_console: bool = False) -> dict[str, str]:
    """What a client sends with every request. Host and user only if the caller asked for specific ones."""
    headers = {"Authorization": f"Bearer {load_token(cfg)}", BACKEND_HEADER: cfg.backend}
    if cfg.host and not any_console:
        headers[HOST_HEADER] = quote(cfg.host)
    if cfg.user and not any_console:
        headers[USER_HEADER] = quote(cfg.user)
    return headers


def backend_mismatch(wanted: str, running: str) -> str:
    return (
        f"the daemon drives the {running!r} backend, but this client is set to {wanted!r}. To use or "
        f"stop that daemon set PS5_BACKEND={running}, or give this client its own with PS5_DAEMON_ADDR"
    )


def web_refusal(headers: Mapping[str, str], port: int) -> str | None:
    """Requests that come from a web page: they carry an Origin, or a foreign name that resolves here."""
    if headers.get("Host", "").lower() not in {f"{h}:{port}" for h in ("127.0.0.1", "localhost", "[::1]")}:
        return "the Host header does not name this computer"
    if "Origin" in headers:
        return "requests from web pages are not accepted"
    return None


def has_token(headers: Mapping[str, str], token: str) -> bool:
    given = headers.get("Authorization", "").encode("utf-8", "replace")
    return hmac.compare_digest(given, f"Bearer {token}".encode())


def target_refusal(headers: Mapping[str, str], cfg: Config, console_host: str | None) -> str | None:
    """Is this daemon the one the caller means? Anything unclear is a refusal."""
    wanted = headers.get(BACKEND_HEADER, "")
    if wanted != cfg.backend:
        return backend_mismatch(wanted, cfg.backend)
    if cfg.backend == "fake":
        return None  # there is no console to mix up
    host, user = headers.get(HOST_HEADER), headers.get(USER_HEADER)
    if host is not None and host != quote(console_host or ""):
        return (
            "the daemon drives another console than PS5_HOST asks for. Stop it, so the next call starts one "
            "with your settings"
        )
    if user is not None and user != quote(cfg.user or ""):
        return "the daemon was not started for the PSN user in PS5_USER. Stop it to switch"
    return None
