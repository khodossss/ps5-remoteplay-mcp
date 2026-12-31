from __future__ import annotations

from ..config import Config
from .base import (
    Button,
    ConsoleBackend,
    ConsoleError,
    ConsoleState,
    Frame,
    Side,
    Status,
    UnconfirmedError,
)


def make_backend(cfg: Config) -> ConsoleBackend:
    if cfg.backend == "fake":
        from .fake import FakeBackend

        return FakeBackend(cfg.fake_frames)
    if cfg.backend != "pyremoteplay":  # a typo must never end up driving the real console
        raise ValueError(f"unknown backend {cfg.backend!r}")
    from .remoteplay import RemotePlayBackend

    return RemotePlayBackend(cfg)


__all__ = [
    "Button",
    "ConsoleBackend",
    "ConsoleError",
    "ConsoleState",
    "Frame",
    "Side",
    "Status",
    "UnconfirmedError",
    "make_backend",
]
