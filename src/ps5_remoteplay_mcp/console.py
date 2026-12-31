"""Finding the console and linking this host to it (PSN sign-in + PIN)."""

from __future__ import annotations

import json
import logging
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path

from . import risks
from .backend.base import ConsoleError
from .config import Config

REDIRECT_PREFIX = "https://remoteplay.dl.playstation.net/remoteplay/redirect"
_VENDOR_LOGGER = "ps5_remoteplay_mcp.vendor.pyremoteplay"
_LOG = logging.getLogger(__name__)
# Signed in in this process, waiting for the PIN. Needed when a PSN user that is already linked signs in
# again: the saved links stay, so the profile itself does not look unfinished.
_signed_in: dict[Path, str] = {}


def _storage_error(action: str, path: Path, err: OSError) -> ConsoleError:
    return ConsoleError(
        f"cannot {action} {path}: {err.strerror or err}. Check the folder's permissions and free disk "
        "space, or choose another folder with PS5_CONFIG_DIR"
    )


def require_real_backend(cfg: Config) -> None:
    """Linking looks for a console on the network and signs in to PSN: never in test mode."""
    if cfg.backend != "pyremoteplay":
        raise ConsoleError(f"setup links a real PS5 and is not available with the {cfg.backend} backend")


def prepare(cfg: Config) -> None:
    """Point the protocol library at our credentials file and keep its secrets out of logs."""
    from .vendor.pyremoteplay.profile import Profiles

    # DEBUG logs of the protocol library print the handshake key and ECDH secret.
    vendor = logging.getLogger(_VENDOR_LOGGER)
    vendor.setLevel(max(logging.INFO, vendor.level))
    try:
        cfg.config_dir.mkdir(parents=True, exist_ok=True)
    except OSError as err:
        raise _storage_error("create the settings folder", cfg.config_dir, err) from err
    if os.name == "posix":
        try:
            os.chmod(cfg.config_dir, 0o700)
            if cfg.profile_path.exists():
                os.chmod(cfg.profile_path, 0o600)
        except OSError as err:  # not our folder, or a file system without permissions
            _LOG.warning("cannot make %s private: %s", cfg.config_dir, err)
    Profiles.set_default_path(str(cfg.profile_path))


def _profiles():
    """The saved PSN users. A damaged file is an error, not "no users": the library would treat it as
    empty and the next save would erase what is left in it."""
    from .vendor.pyremoteplay.profile import Profiles

    path = Path(Profiles.default_path())
    try:
        raw = path.read_text(encoding="utf-8") if path.exists() else ""
        if not raw.strip():  # missing, or cut off before anything was written: nothing to lose
            return Profiles({})
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise TypeError("not a table of users")
        profiles = Profiles(data)
        [user.hosts for user in profiles.users]  # parses every entry
        return profiles
    except OSError as err:
        raise _storage_error("read the saved PSN sign-in", path, err) from err
    except (ValueError, KeyError, TypeError, AttributeError, AssertionError) as err:
        raise ConsoleError(
            f"the saved PSN sign-in is damaged: {path}. It was left untouched; rename or remove it, then "
            "run setup again"
        ) from err


def _check_writable(cfg: Config) -> None:
    """Sony's sign-in code and the console's PIN work once: find out that nothing can be saved before
    spending them."""
    try:
        with tempfile.TemporaryFile(dir=cfg.config_dir):
            pass
    except OSError as err:
        raise _storage_error("save the PSN sign-in in", cfg.config_dir, err) from err


def _save(cfg: Config, profiles) -> None:
    try:
        profiles.save()
    except OSError as err:
        raise _storage_error("save the PSN sign-in to", cfg.profile_path, err) from err
    prepare(cfg)


def registered_macs() -> set[str]:
    return {host.name for user in _profiles().users for host in user.hosts}


def is_set_up(cfg: Config) -> bool:
    prepare(cfg)
    return bool(registered_macs())


@dataclass(frozen=True)
class Found:
    host: str
    name: str
    host_type: str
    status: str
    mac: str


async def discover() -> list[Found]:
    from .vendor.pyremoteplay import RPDevice

    devices = await RPDevice.async_search()
    return [
        Found(d.host, d.host_name or "", d.host_type or "", d.status_name or "", d.mac_address or "")
        for d in devices
    ]


def _saved_path(cfg: Config):
    return cfg.config_dir / "console.json"


def save_host(cfg: Config, found: Found) -> None:
    path = _saved_path(cfg)
    try:
        cfg.config_dir.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"host": found.host, "name": found.name, "mac": found.mac}))
    except OSError as err:  # only a cache of the discovery: the console is found again next time
        _LOG.warning("cannot remember the console in %s: %s", path, err)


def saved_host(cfg: Config) -> str | None:
    try:
        return json.loads(_saved_path(cfg).read_text())["host"]
    except (OSError, ValueError, KeyError, TypeError):
        return None


async def resolve_host(cfg: Config, rediscover: bool = False) -> str:
    """PS5_HOST if set; else the saved console; else discover — preferring a registered console."""
    if cfg.host:
        return cfg.host
    saved = None if rediscover else saved_host(cfg)
    if saved:
        return saved
    found = [f for f in await discover() if f.host_type == "PS5"]
    if not found:
        raise ConsoleError(
            "no PS5 found on the local network; is it on and on the same subnet? (or set PS5_HOST)"
        )
    macs = registered_macs()
    known = [f for f in found if f.mac in macs]
    pick = (known or found)[0]
    save_host(cfg, pick)
    return pick.host


# --- linking: PSN sign-in, then PIN ------------------------------------------
def login_url(cfg: Config) -> str:
    risks.require_accepted(cfg)
    from .vendor.pyremoteplay.oauth import get_login_url

    return get_login_url()


def add_user_from_redirect(cfg: Config, redirect_url: str) -> str:
    """Exchange the URL Sony redirected to after sign-in for a stored PSN user; returns its name."""
    risks.require_accepted(cfg)
    prepare(cfg)
    if not redirect_url.startswith(REDIRECT_PREFIX) or "code=" not in redirect_url:
        raise ConsoleError("that is not the page Sony redirects to after sign-in (it must contain code=)")
    _check_writable(cfg)
    profiles = _profiles()
    linked = {user.name: dict(user.data.get("hosts") or {}) for user in profiles.users}
    try:
        profile = profiles.new_user(redirect_url.strip(), save=False)
    except OSError as err:  # requests' errors are OSErrors
        raise ConsoleError(
            f"could not reach Sony to finish the sign-in ({type(err).__name__}); check the internet "
            "connection and sign in again"
        ) from None  # the original names the URL with the code
    if profile is None:
        raise ConsoleError("Sony rejected the sign-in code; sign in again (codes expire within minutes)")
    # Signing in again must not drop the consoles this user is already linked to.
    profile.data["hosts"] = linked.get(profile.name, {})
    profiles.update_user(profile)
    _save(cfg, profiles)
    _signed_in[cfg.profile_path] = profile.name
    return profile.name


def pending_user(cfg: Config) -> str | None:
    """A PSN user that signed in and still has to enter the PIN."""
    prepare(cfg)
    if user := _signed_in.get(cfg.profile_path):
        return user
    for user in _profiles().users:
        if not user.hosts:
            return user.name
    return None


def link(cfg: Config, host: str, user: str, pin: str) -> None:
    """Register this host with the console using the PIN from Settings > System > Remote Play."""
    from .vendor.pyremoteplay import RPDevice

    risks.require_accepted(cfg)
    prepare(cfg)
    pin = pin.strip().replace(" ", "")
    if not (pin.isdigit() and len(pin) == 8):
        raise ConsoleError("the PIN must be 8 digits")
    _check_writable(cfg)
    profiles = _profiles()
    if user not in profiles.usernames:
        raise ConsoleError(f"PSN user {user} is not signed in on this computer; run setup again")
    try:
        device = RPDevice(host)  # resolves the name
    except OSError as err:
        raise ConsoleError(f"no such address: {host} ({err}). Check PS5_HOST") from err
    try:
        if not device.get_status():
            raise ConsoleError(f"console at {host} is not reachable")
        linked = device.register(user, pin, profiles=profiles, save=False)
    except OSError as err:
        raise ConsoleError(f"lost the connection to the console at {host} while linking: {err}") from err
    if not linked:
        raise ConsoleError(
            "the console did not accept the link: the PIN is wrong or expired, or the Pair Device screen was "
            "closed. Open Pair Device on the PS5 again and enter the new PIN"
        )
    _save(cfg, profiles)
    _signed_in.pop(cfg.profile_path, None)
    try:
        cfg.first_session_path.touch()  # the PIN from the TV is the permission for the first session
    except OSError as err:  # the link itself is saved; the user can still run `resume`
        _LOG.warning("cannot write %s: %s", cfg.first_session_path.name, err)
    risks.forget(cfg)
