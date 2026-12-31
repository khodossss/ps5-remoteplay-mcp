"""Configuration: environment variables, overridable by CLI flags."""

from __future__ import annotations

import os
from dataclasses import dataclass, field, replace
from pathlib import Path

CONFIG_BASE = Path.home() / ".config"
BACKENDS = ("pyremoteplay", "fake")
RESOLUTIONS = ("360p", "540p", "720p", "1080p")
QUALITIES = ("default", "very_low", "low", "medium", "high", "very_high")


def default_config_dir(base: Path | None = None) -> Path:
    """`~/.config/ps5-remoteplay-mcp`. A folder left under the old name `ps5-agent` is moved there, so an
    existing console link survives the rename."""
    base = base or CONFIG_BASE
    new, old = base / "ps5-remoteplay-mcp", base / "ps5-agent"
    if old.is_dir() and not new.exists():
        try:
            old.rename(new)
        except OSError:  # an old daemon holds its log open (move on a later start), or another process won
            return new if new.exists() else old
    return new


@dataclass(frozen=True)
class Config:
    host: str | None = None  # None: use the saved console or discover it on the LAN
    user: str | None = None
    backend: str = "pyremoteplay"
    resolution: str = "720p"
    fps: int = 30
    quality: str = "default"
    daemon_host: str = "127.0.0.1"
    daemon_port: int = 9395
    max_hold_ms: int = 10_000
    idle_exit_s: int = 600  # daemon exits (session closes) after this long without calls; 0 = never
    viewer: bool = False  # the daemon opens a window showing the console picture to the human
    read_only: bool = False  # the agent may look at the screen but not send input, see readonly.py
    fake_frames: str | None = None
    config_dir: Path = field(default_factory=default_config_dir)

    @property
    def daemon_url(self) -> str:
        host = f"[{self.daemon_host}]" if ":" in self.daemon_host else self.daemon_host
        return f"http://{host}:{self.daemon_port}"

    @property
    def profile_path(self) -> Path:
        return self.config_dir / "profiles.json"

    @property
    def log_path(self) -> Path:
        return self.config_dir / "daemon.log"

    @property
    def token_path(self) -> Path:
        return self.config_dir / "daemon.token"

    @property
    def stop_path(self) -> Path:
        return self.config_dir / "daemon.stop"

    @property
    def first_session_path(self) -> Path:
        """Left by linking, removed by the first session, see `Daemon.permit`."""
        return self.config_dir / "console.first_session"

    def to_env(self) -> dict[str, str]:
        """Every setting as the variables `from_env` reads, so a child process gets exactly this
        configuration. Unset optional values are empty strings: they must mask inherited variables."""
        return {
            "PS5_HOST": self.host or "",
            "PS5_USER": self.user or "",
            "PS5_BACKEND": self.backend,
            "PS5_RESOLUTION": self.resolution,
            "PS5_FPS": str(self.fps),
            "PS5_QUALITY": self.quality,
            "PS5_DAEMON_ADDR": f"{self.daemon_host}:{self.daemon_port}",
            "PS5_MAX_HOLD_MS": str(self.max_hold_ms),
            "PS5_IDLE_EXIT_S": str(self.idle_exit_s),
            "PS5_VIEWER": "1" if self.viewer else "0",
            "PS5_READ_ONLY": "1" if self.read_only else "0",
            "PS5_FAKE_FRAMES": self.fake_frames or "",
            "PS5_CONFIG_DIR": str(self.config_dir),
        }

    def stream_settings(self) -> dict[str, str | int]:
        """Settings that only take effect when the daemon starts."""
        names = ("resolution", "fps", "quality", "max_hold_ms", "idle_exit_s")
        return {name: getattr(self, name) for name in names}

    def child_env(self) -> dict[str, str]:
        """Environment for our own child processes; UTF-8 so paths and names survive pipes and logs."""
        return {**os.environ, **self.to_env(), "PYTHONUTF8": "1"}

    def validate(self) -> Config:
        if self.backend not in BACKENDS:
            raise ValueError(f"PS5_BACKEND must be one of {BACKENDS}, not {self.backend!r}")
        if self.resolution not in RESOLUTIONS:
            raise ValueError(f"PS5_RESOLUTION must be one of {RESOLUTIONS}")
        if self.fps not in (30, 60):
            raise ValueError("PS5_FPS must be 30 or 60")
        if self.quality not in QUALITIES:
            raise ValueError(f"PS5_QUALITY must be one of {QUALITIES}")
        if self.daemon_host not in ("127.0.0.1", "localhost", "::1"):
            raise ValueError("the daemon API listens on loopback only (PS5_DAEMON_ADDR)")
        if not 0 < self.daemon_port < 65536:
            raise ValueError("PS5_DAEMON_ADDR must end with a port, e.g. 127.0.0.1:9395")
        return self

    def with_overrides(self, **overrides: object) -> Config:
        return replace(self, **{k: v for k, v in overrides.items() if v is not None})


def _int(env: dict[str, str], name: str, default: int) -> int:
    try:
        return int(env.get(name) or default)
    except ValueError:
        raise ValueError(f"{name} must be a whole number, not {env[name]!r}") from None


def _config_dir(raw: str | None) -> Path:
    # absolute: the daemon and later clients may start from another working directory
    return Path(raw).expanduser().absolute() if raw else default_config_dir()


def from_env(env: dict[str, str] | None = None) -> Config:
    env = dict(os.environ if env is None else env)
    addr = env.get("PS5_DAEMON_ADDR") or "127.0.0.1:9395"
    daemon_host, _, port = addr.rpartition(":")
    if not port.isdigit():
        raise ValueError(f"PS5_DAEMON_ADDR must look like 127.0.0.1:9395, not {addr!r}")
    return Config(
        host=env.get("PS5_HOST") or None,
        user=env.get("PS5_USER") or None,
        backend=env.get("PS5_BACKEND", "pyremoteplay"),
        resolution=env.get("PS5_RESOLUTION", "720p"),
        fps=_int(env, "PS5_FPS", 30),
        quality=env.get("PS5_QUALITY", "default").lower(),
        daemon_host=daemon_host.strip("[]") or "127.0.0.1",
        daemon_port=int(port),
        max_hold_ms=_int(env, "PS5_MAX_HOLD_MS", 10_000),
        idle_exit_s=_int(env, "PS5_IDLE_EXIT_S", 600),
        viewer=env.get("PS5_VIEWER", "").lower() in ("1", "true", "yes", "on"),
        read_only=env.get("PS5_READ_ONLY", "").strip().lower() not in ("", "0", "false", "no", "off"),
        fake_frames=env.get("PS5_FAKE_FRAMES") or None,
        config_dir=_config_dir(env.get("PS5_CONFIG_DIR")),
    )
