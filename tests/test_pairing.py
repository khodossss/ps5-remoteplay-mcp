"""Linking on a clean computer and afterwards: nothing is lost, nothing lands elsewhere, errors are readable.
PSN and the console are stubbed at the vendored library's edge; no network."""

import html
import json
import os
import socket
import sys
import types
from pathlib import Path

import pytest

from ps5_remoteplay_mcp import cli, console, login_window, mcp_server, risks
from ps5_remoteplay_mcp.backend import ConsoleError
from ps5_remoteplay_mcp.config import Config
from ps5_remoteplay_mcp.vendor.pyremoteplay import device, profile
from ps5_remoteplay_mcp.vendor.pyremoteplay.oauth import get_login_url

REDIRECT = console.REDIRECT_PREFIX + "?code=synthetic"
PIN = "12345678"


@pytest.fixture
def home(tmp_path, monkeypatch):
    """A user folder where nothing was ever installed."""
    path = tmp_path / "home"
    path.mkdir()
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(path))
    assert Path.home() == path
    return path


@pytest.fixture
def cfg(home):
    return Config(config_dir=home / ".config" / "ps5-remoteplay-mcp")


@pytest.fixture
def confirmed(cfg):
    """The user has confirmed the risks."""
    risks.accept(cfg)


@pytest.fixture
def remote(monkeypatch):
    """Sony and the console: who signs in, which console answers, what it says to the PIN."""
    r = types.SimpleNamespace(name="player_one", mac="AABBCC", accepts=True, codes=0, pins=0)

    def account(url):
        r.codes += 1
        return {"user_rpid": "c3ludGhldGlj", "online_id": r.name}

    def register(host, psn_id, pin, timeout):
        r.pins += 1
        return {"PS5-RegistKey": "00", "RP-Key": "11"} if r.accepts else None

    def status(self):
        self._status = {"host-id": r.mac, "host-type": "PS5"}
        return self._status

    monkeypatch.setattr(profile, "get_user_account", account)
    monkeypatch.setattr(device, "register", register)
    monkeypatch.setattr(device.RPDevice, "get_status", status)
    return r


def saved(cfg) -> dict:
    return json.loads(cfg.profile_path.read_text(encoding="utf-8"))


def pair(cfg) -> str:
    risks.accept(cfg)
    user = console.add_user_from_redirect(cfg, REDIRECT)
    console.link(cfg, "192.0.2.1", user, PIN)
    return user


def test_clean_computer(cfg, home, remote):
    assert pair(cfg) == "player_one"
    assert list(saved(cfg)["player_one"]["hosts"]) == ["AABBCC"]
    assert console.is_set_up(cfg) and console.pending_user(cfg) is None
    assert not (home / ".pyremoteplay").exists()
    # no temporary files left; the first one permits the first session
    assert {p.name for p in cfg.config_dir.iterdir()} == {"console.first_session", "profiles.json"}


def test_linking_survives_a_first_session_mark_that_cannot_be_written(cfg, home, remote, monkeypatch, caplog):
    def denied(self, *args, **kwargs):
        raise PermissionError("denied")

    monkeypatch.setattr(type(cfg.first_session_path), "touch", denied)
    assert pair(cfg) == "player_one" and console.is_set_up(cfg)
    assert "console.first_session" in caplog.text


def test_folder_of_another_pyremoteplay_install_is_not_touched(cfg, home, remote):
    other = home / ".pyremoteplay" / ".profile.json"
    other.parent.mkdir()
    other.write_text('{"someone": {"id": "x", "hosts": {}}}')
    pair(cfg)
    assert other.read_text() == '{"someone": {"id": "x", "hosts": {}}}'
    assert list(saved(cfg)) == ["player_one"]


@pytest.mark.parametrize("folder", ["with space/and more", "Пользователь/設定 é"])
def test_unusual_paths(home, remote, folder):
    cfg = Config(config_dir=home / folder)
    pair(cfg)
    assert console.is_set_up(cfg)


def test_config_dir_with_tilde_is_the_home_folder(home):
    from ps5_remoteplay_mcp.config import from_env

    assert from_env({"PS5_CONFIG_DIR": "~/ps5 data"}).config_dir == home / "ps5 data"
    assert from_env({"PS5_CONFIG_DIR": "relative"}).config_dir.is_absolute()


def test_other_users_are_kept(cfg, remote):
    pair(cfg)
    remote.name = "player_two"
    pair(cfg)
    assert set(saved(cfg)) == {"player_one", "player_two"}
    assert all(user["hosts"] for user in saved(cfg).values())


def test_signing_in_again_keeps_the_links_until_a_new_pin_is_accepted(cfg, remote):
    pair(cfg)
    before = saved(cfg)
    risks.accept(cfg)
    assert console.add_user_from_redirect(cfg, REDIRECT) == "player_one"
    assert saved(cfg) == before  # giving up now leaves a working link
    assert console.pending_user(cfg) == "player_one"  # the PIN step still knows whose turn it is
    remote.accepts = False
    with pytest.raises(ConsoleError, match="did not accept the link"):
        console.link(cfg, "192.0.2.1", "player_one", PIN)
    assert saved(cfg) == before
    remote.accepts, remote.mac = True, "DDEEFF"
    console.link(cfg, "192.0.2.1", "player_one", PIN)
    assert set(saved(cfg)["player_one"]["hosts"]) == {"AABBCC", "DDEEFF"}
    assert console.pending_user(cfg) is None


@pytest.mark.usefixtures("confirmed")
@pytest.mark.parametrize(
    "content", ['{"player_one": {"id": ', "[]", '{"player_one": 5}', '{"p": {"hosts": {}}}']
)
def test_damaged_profiles_are_reported_and_not_overwritten(cfg, remote, content):
    cfg.config_dir.mkdir(parents=True)
    cfg.profile_path.write_text(content)
    with pytest.raises(ConsoleError, match="damaged"):
        console.add_user_from_redirect(cfg, REDIRECT)
    assert cfg.profile_path.read_text() == content


def test_empty_profiles_file_counts_as_none(cfg, remote):
    cfg.config_dir.mkdir(parents=True)
    cfg.profile_path.write_text("")
    pair(cfg)
    assert console.is_set_up(cfg)


def test_settings_folder_cannot_be_created(home, remote):
    (home / "file").write_text("")
    cfg = Config(config_dir=home / "file" / "x")
    risks.accept(cfg)
    with pytest.raises(ConsoleError, match=r"cannot create the settings folder.*PS5_CONFIG_DIR"):
        console.add_user_from_redirect(cfg, REDIRECT)
    assert remote.codes == 0


@pytest.mark.usefixtures("confirmed")
def test_unwritable_folder_is_found_before_the_code_and_pin_are_spent(cfg, remote, monkeypatch):
    console.add_user_from_redirect(cfg, REDIRECT)

    def denied(*args, **kwargs):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(console.tempfile, "TemporaryFile", denied)
    with pytest.raises(ConsoleError, match=r"Permission denied.*PS5_CONFIG_DIR"):
        console.add_user_from_redirect(cfg, REDIRECT)
    with pytest.raises(ConsoleError, match="Permission denied"):
        console.link(cfg, "192.0.2.1", "player_one", PIN)
    assert (remote.codes, remote.pins) == (1, 0)


def test_failed_save_keeps_the_old_file_and_is_not_called_a_wrong_pin(cfg, remote, monkeypatch):
    pair(cfg)
    before = cfg.profile_path.read_bytes()

    def full(*args, **kwargs):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(json, "dump", full)
    risks.accept(cfg)
    with pytest.raises(ConsoleError, match=r"cannot save the PSN sign-in.*No space left"):
        console.link(cfg, "192.0.2.1", "player_one", PIN)
    assert cfg.profile_path.read_bytes() == before
    assert not list(cfg.config_dir.glob("*.tmp"))


def test_save_waits_for_a_reader(cfg, remote):
    """The daemon reads the file every few seconds; on Windows that blocks replacing it."""
    import threading

    pair(cfg)
    file = open(cfg.profile_path)  # closed by the timer
    timer = threading.Timer(0.2, file.close)
    timer.start()
    remote.mac = "DDEEFF"
    pair(cfg)
    timer.join()
    assert len(saved(cfg)["player_one"]["hosts"]) == 2


def test_profiles_are_private(cfg, remote):
    pair(cfg)
    if os.name == "posix":  # Windows has no such bits: the user's folder is private there
        assert cfg.profile_path.stat().st_mode & 0o777 == 0o600
    assert not list(cfg.profile_path.parent.glob("*.tmp*"))  # no second copy of the keys left behind


def test_profiles_are_private_from_the_first_byte(cfg, remote, monkeypatch):
    """Making the file private after writing it would leave a moment when others can read the keys."""
    modes, real = {}, os.open

    def spy(path, flags, mode=0o777, **kwargs):
        if flags & os.O_CREAT and os.path.basename(path).startswith("profiles.json"):
            modes[path] = mode
        return real(path, flags, mode, **kwargs)

    monkeypatch.setattr(os, "open", spy)
    pair(cfg)
    assert len(modes) == 2 and set(modes.values()) == {0o600}  # after the sign-in and after the PIN


def test_folder_and_profiles_of_an_older_version_become_private(cfg, monkeypatch):
    """0.2.x wrote the file with the default permissions. Runs on Windows too, where nothing is changed."""
    cfg.config_dir.mkdir(parents=True)
    cfg.profile_path.write_text("{}")
    modes = {}
    monkeypatch.setattr(console, "os", types.SimpleNamespace(name="posix", chmod=modes.__setitem__))
    console.prepare(cfg)
    assert modes == {cfg.config_dir: 0o700, cfg.profile_path: 0o600}


def test_library_saves_where_it_loads_from(cfg, home, remote):
    """Issue #2: the library's own saves, after the sign-in and after the PIN, went to ~/.pyremoteplay."""
    console.prepare(cfg)
    assert profile.Profiles.load().new_user(REDIRECT)
    assert list(saved(cfg)) == ["player_one"]
    console_ = device.RPDevice("192.0.2.1")
    console_.get_status()
    assert console_.register("player_one", PIN)
    assert list(saved(cfg)["player_one"]["hosts"]) == ["AABBCC"]
    assert not (home / ".pyremoteplay").exists()


@pytest.mark.usefixtures("confirmed")
def test_network_error_does_not_show_the_code(cfg, monkeypatch):
    import requests

    def offline(url):
        raise requests.ConnectionError(f"failed: {url}")

    monkeypatch.setattr(profile, "get_user_account", offline)
    with pytest.raises(ConsoleError, match="could not reach Sony") as info:
        console.add_user_from_redirect(cfg, REDIRECT)
    assert "synthetic" not in str(info.value)


@pytest.mark.usefixtures("confirmed")
def test_unknown_user_is_not_called_a_wrong_pin(cfg, remote):
    with pytest.raises(ConsoleError, match="not signed in"):
        console.link(cfg, "192.0.2.1", "nobody", PIN)


# --- the sign-in window ----------------------------------------------------
class FakeWebview(types.ModuleType):
    """A webview whose user signs in at once and types the PIN."""

    def __init__(self):
        super().__init__("webview")
        self.pages, self.answer, self.api, self.loaded = [], None, None, []

    def create_window(self, title, url=None, html=None, js_api=None, **size):
        assert url is None  # nothing of Sony's before the risks are confirmed
        self.first, self.api, self.confirms, self.next = html, js_api, getattr(self, "confirms", True), None
        events = types.SimpleNamespace(loaded=self)
        return types.SimpleNamespace(
            events=events, get_current_url=lambda: REDIRECT, load_html=self.pages.append, destroy=lambda: None
        )

    def __iadd__(self, handler):
        self.loaded.append(handler)
        return self

    def start(self):
        self.loaded[0]()  # the page with the risks
        assert self.pages == []
        if not self.confirms:
            return self.api.close()
        self.next = self.api.accept_risks()
        self.loaded[0]()
        if "Sign-in failed" not in self.pages[-1]:
            self.answer = self.api.submit_pin(PIN)


@pytest.fixture
def webview(monkeypatch):
    fake = FakeWebview()
    monkeypatch.setitem(sys.modules, "webview", fake)
    return fake


def test_window_links_on_a_clean_computer(cfg, remote, webview):
    assert login_window.run(cfg, "192.0.2.1") is True
    assert webview.answer == {"ok": True} and console.is_set_up(cfg)


def test_window_shows_the_risks_first(cfg, remote, webview):
    login_window.run(cfg, "192.0.2.1")
    assert risks.TITLE in webview.first and risks.CONFIRM in webview.first
    assert all(html.escape(body) in webview.first for _, body in risks.POINTS)
    assert webview.next["url"].startswith("https://")


@pytest.mark.parametrize("user", [None, "player_one"], ids=["new", "waiting for the PIN"])
def test_window_closed_on_the_risks_links_nothing(cfg, remote, webview, user):
    risks.accept(cfg)  # a yes given earlier does not count for a new window
    webview.confirms = False
    with pytest.raises(ConsoleError, match=r"risks were not confirmed; nothing was linked"):
        login_window.run(cfg, "192.0.2.1", user)
    assert (remote.codes, remote.pins) == (0, 0) and not cfg.profile_path.exists()


def test_window_asks_for_the_pin_after_the_risks_when_already_signed_in(cfg, remote, webview, monkeypatch):
    risks.accept(cfg)
    user = console.add_user_from_redirect(cfg, REDIRECT)
    monkeypatch.setattr(FakeWebview, "start", lambda self: setattr(self, "next", self.api.accept_risks()))
    login_window.run(cfg, "192.0.2.1", user)
    assert "Pair Device" in webview.next["html"] and "url" not in webview.next


def test_window_shows_a_storage_error_instead_of_hanging(cfg, remote, webview, monkeypatch):
    def denied(*args, **kwargs):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(profile, "write_profiles", denied)
    with pytest.raises(ConsoleError, match="Permission denied"):
        login_window.run(cfg, "192.0.2.1")
    assert "Sign-in failed" in webview.pages[-1] and "Permission denied" in webview.pages[-1]


def test_window_shows_an_unexpected_error_without_details(cfg, remote, webview, monkeypatch):
    def broken(url):
        raise RuntimeError(url)

    monkeypatch.setattr(profile, "get_user_account", broken)
    with pytest.raises(ConsoleError, match="unexpected error: RuntimeError") as info:
        login_window.run(cfg, "192.0.2.1")
    assert "synthetic" not in str(info.value) + webview.pages[-1]


@pytest.mark.usefixtures("confirmed")
def test_unknown_address_is_named(cfg, remote, monkeypatch):
    def unresolved(host):
        raise socket.gaierror(11001, "getaddrinfo failed")

    user = console.add_user_from_redirect(cfg, REDIRECT)
    monkeypatch.setattr("ps5_remoteplay_mcp.vendor.pyremoteplay.RPDevice", unresolved)
    with pytest.raises(ConsoleError, match=r"no such address: ps5\.invalid"):
        console.link(cfg, "ps5.invalid", user, PIN)
    assert remote.pins == 0


# --- the risks come before Sony and the console -----------------------------
def test_nothing_happens_before_the_risks_are_confirmed(cfg, remote):
    for step in (
        lambda: console.login_url(cfg),
        lambda: console.add_user_from_redirect(cfg, REDIRECT),
        lambda: console.link(cfg, "192.0.2.1", "player_one", PIN),
    ):
        with pytest.raises(ConsoleError, match="risks were not confirmed"):
            step()
    assert (remote.codes, remote.pins) == (0, 0) and not cfg.config_dir.exists()


def test_every_linking_asks_again(cfg, remote):
    pair(cfg)
    with pytest.raises(ConsoleError, match="risks were not confirmed"):
        console.login_url(cfg)


def test_the_text_does_not_promise_that_offline_play_is_allowed():
    text = risks.as_text()
    assert "Playing offline, on your own console or only in menus does not make it allowed" in text
    assert "depend on the country" in text and risks.TERMS_URL in text
    assert not {"safe", "official", "legal to"} & set(text.lower().replace(".", "").split())


@pytest.fixture
def no_window(cfg, monkeypatch, no_window_exit):
    """The MCP `setup` tool where no window can be opened."""

    async def host(cfg, rediscover=False):
        return "192.0.2.1"

    class Child:
        def __init__(self):
            self.returncode = no_window_exit[0]

        async def communicate(self):
            return b"", None

    async def spawn(*args, **kwargs):
        return Child()

    monkeypatch.setattr(console, "resolve_host", host)
    monkeypatch.setattr(mcp_server.asyncio, "create_subprocess_exec", spawn)
    return cfg


@pytest.fixture
def no_window_exit():
    """How the window's process ends; a test may change it."""
    return [cli.GUI_UNAVAILABLE]


async def test_chat_shows_the_risks_before_the_sign_in_link(no_window, remote):
    text = await mcp_server.run_setup(no_window, accepted_in_chat=True)  # a yes to a text nobody has seen
    sign_in = get_login_url()
    assert risks.as_text() in text and sign_in not in text
    assert risks.TITLE in await mcp_server.run_setup(no_window)  # asking again is not a yes
    assert sign_in in await mcp_server.run_setup(no_window, accepted_in_chat=True)
    assert "Signed in as player_one" in await mcp_server.run_setup(no_window, REDIRECT)
    assert "Linked" in await mcp_server.run_setup(no_window, pin=PIN)
    assert console.is_set_up(no_window)


async def test_chat_takes_no_code_and_no_pin_before_the_risks(no_window, remote):
    for given in ({"redirect_url": REDIRECT}, {"pin": PIN}, {"pin": PIN, "accepted_in_chat": True}):
        with pytest.raises(ConsoleError, match="has not confirmed the risks"):
            await mcp_server.run_setup(no_window, **given)
    assert (remote.codes, remote.pins) == (0, 0)


async def test_a_no_in_the_window_cannot_become_a_yes_in_the_chat(no_window, no_window_exit, remote):
    await mcp_server.run_setup(no_window)  # no window this time: the text went to the chat
    no_window_exit[0] = 1  # now it opens, and the user closes it
    with pytest.raises(ConsoleError, match="did not complete"):
        await mcp_server.run_setup(no_window, accepted_in_chat=True)
    for args in ({"redirect_url": REDIRECT}, {"pin": PIN}):  # the yes given just before is over too
        with pytest.raises(ConsoleError, match="has not confirmed the risks"):
            await mcp_server.run_setup(no_window, **args)
    assert (remote.codes, remote.pins) == (0, 0)
    with pytest.raises(ConsoleError, match="did not complete"):
        await mcp_server.run_setup(no_window)
    with pytest.raises(ConsoleError, match="has not confirmed the risks"):
        await mcp_server.run_setup(no_window, pin=PIN, accepted_in_chat=True)
    assert remote.pins == 0


async def test_a_new_start_in_the_chat_asks_again(no_window, remote):
    await mcp_server.run_setup(no_window)
    assert get_login_url() in await mcp_server.run_setup(no_window, accepted_in_chat=True)
    assert risks.TITLE in await mcp_server.run_setup(no_window)
    with pytest.raises(ConsoleError, match="has not confirmed the risks"):
        await mcp_server.run_setup(no_window, REDIRECT)
