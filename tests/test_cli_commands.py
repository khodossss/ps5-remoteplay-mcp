"""Terminal commands: what they say when something is wrong, and that none opens a browser by itself."""

import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from ps5_remoteplay_mcp import cli, console, risks, viewer
from ps5_remoteplay_mcp.client import DaemonClient, InputResult
from ps5_remoteplay_mcp.outcome import Outcome
from ps5_remoteplay_mcp.vendor.pyremoteplay.oauth import get_login_url


@pytest.fixture
def old_daemon(cfg, monkeypatch):
    """What 0.2.2 answers: a status without a protocol, nothing under `/v2`."""
    asked = []

    class Old(BaseHTTPRequestHandler):
        def do_GET(self):
            asked.append(self.path)
            body = (
                b'{"watchdog_trips": 0, "backend": "fake"}' if self.path == "/status" else b"404: Not Found"
            )
            self.send_response(200 if self.path == "/status" else 404)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        do_POST = do_GET  # noqa: N815

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer((cfg.daemon_host, cfg.daemon_port), Old)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(cli, "from_env", lambda: cfg)
    yield asked
    server.shutdown()
    server.server_close()


@pytest.mark.parametrize(
    "command",
    [["press", "right"], ["status"], ["snapshot"], ["view"], ["latency", "-n", "1"]],
    ids=lambda c: c[0],
)
def test_an_old_daemon_is_explained_in_one_line(old_daemon, command, monkeypatch):
    monkeypatch.setattr(viewer, "run", lambda cfg: pytest.fail("opened a window"))
    with pytest.raises(SystemExit) as stop:
        cli.main(command)
    text = str(stop.value.code)
    assert text.startswith("error: ") and "\n" not in text
    assert "older version" in text and "uvx ps5-remoteplay-mcp stop" in text
    assert not [path for path in old_daemon if path not in ("/v2/hello", "/status")]


def test_daemon_explains_a_taken_port_in_one_line(old_daemon, cfg):
    done = subprocess.run(
        [sys.executable, "-m", "ps5_remoteplay_mcp", "daemon"],
        env=cfg.child_env(),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert done.returncode == 1
    text = (done.stdout + done.stderr).strip()
    assert "Traceback" not in text and "\n" not in text
    assert str(cfg.daemon_port) in text and "uvx ps5-remoteplay-mcp stop" in text


def test_press_prints_what_is_known(cfg, monkeypatch, capsys):
    async def act(self, op, **body):
        return InputResult(Outcome.UNKNOWN, detail="the session was lost right after the input")

    monkeypatch.setattr(DaemonClient, "act", act)
    monkeypatch.setattr(cli, "from_env", lambda: cfg)
    cli.main(["press", "cross"])
    out = capsys.readouterr().out
    assert "press cross: unknown" in out and "session was lost" in out and "pressed" not in out


@pytest.fixture
def terminal(cfg, monkeypatch):
    """`setup` with a console on the network, up to the sign-in. Returns the pages it opened."""
    opened = []

    async def host(cfg, rediscover=False):
        return "192.0.2.1"

    monkeypatch.setattr(cli, "from_env", lambda: cfg)
    monkeypatch.setattr(console, "require_real_backend", lambda cfg: None)
    monkeypatch.setattr(console, "resolve_host", host)
    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    monkeypatch.setattr("webbrowser.open", opened.append)
    return opened


def answers(monkeypatch, *given):
    left = iter(given)

    def ask(prompt=""):
        try:
            return next(left)
        except StopIteration:
            raise EOFError from None

    monkeypatch.setattr("builtins.input", ask)


@pytest.mark.parametrize(
    ("given", "pages"),
    [(("yes",), 0), (("yes", "n"), 0), (("Yes", ""), 1)],
    ids=["no input", "no", "enter"],
)
def test_no_gui_opens_the_browser_only_when_told_to(terminal, monkeypatch, capsys, given, pages):
    answers(monkeypatch, *given)
    with pytest.raises(SystemExit, match="needs a terminal"):
        cli.main(["setup", "--no-gui"])
    assert len(terminal) == pages
    assert get_login_url() in capsys.readouterr().out  # to open it on another device


@pytest.mark.parametrize("given", [("",), ("no",), ("y",), ()], ids=["enter", "no", "y", "no input"])
def test_no_gui_stops_unless_the_risks_are_confirmed_with_yes(terminal, monkeypatch, capsys, given):
    answers(monkeypatch, *given)
    with pytest.raises(SystemExit, match="risks were not confirmed" if given else "needs a terminal"):
        cli.main(["setup", "--no-gui"])
    out = capsys.readouterr().out
    assert risks.as_text() in out and get_login_url() not in out and not terminal


def test_no_gui_without_any_input_opens_nothing(terminal, monkeypatch):
    monkeypatch.setattr("sys.stdin", None)  # as under pythonw
    with pytest.raises(SystemExit) as stop:
        cli.main(["setup", "--no-gui"])
    assert stop.value.code == cli.GUI_UNAVAILABLE and not terminal


@pytest.mark.parametrize("ready", [True, False])
def test_resume_says_whether_it_is_connected(cfg, monkeypatch, capsys, ready):
    async def resume(self):
        return {"ready": ready, "daemon": "up" if ready else "standby", "last_error": ""}

    monkeypatch.setattr(cli, "from_env", lambda: cfg)
    monkeypatch.setattr(DaemonClient, "resume", resume)
    if ready:
        cli.main(["resume"])
        assert "connected" in capsys.readouterr().out
    else:
        with pytest.raises(SystemExit, match=r"standby.*Turn the PS5 on"):
            cli.main(["resume"])


def test_view_opens_no_session(cfg, monkeypatch):
    asked = []

    async def note(name):
        asked.append(name)
        return {}

    monkeypatch.setattr(cli, "from_env", lambda: cfg)
    monkeypatch.setattr(viewer, "run", lambda cfg: asked.append("window"))
    monkeypatch.setattr(DaemonClient, "ensure", lambda self: note("ensure"))
    monkeypatch.setattr(DaemonClient, "_call", lambda self, method, path, **_: note(path))  # any request
    cli.main(["view"])
    assert asked == ["ensure", "window"]
