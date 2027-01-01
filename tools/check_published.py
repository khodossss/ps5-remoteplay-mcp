"""Checks a version published on PyPI the way a user gets it: clean install, upgrade, linking, windows.

usage: python check_published.py install|share|upgrade|link|window|lan   (needs uv; standard library only)

Every run has its own home, uv cache, settings folder and daemon port. No console and no Sony server is
contacted: the console is simulated (PS5_BACKEND=fake) or, for linking, Sony's answer and the console's
answer to the PIN are replaced inside the installed package. Everything else is the published code."""

import contextlib
import json
import os
import platform
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

NEW, OLD = os.environ.get("CHECK_VERSION", "0.3.0"), "0.2.2"
NAME = "ps5-remoteplay-mcp"
POSIX = os.name == "posix"
INTEL_MAC = (sys.platform, platform.machine()) == ("darwin", "x86_64")
REDIRECT = "https://remoteplay.dl.playstation.net/remoteplay/redirect?code=synthetic"
PIN = "12345678"
bad = 0


def check(name, ok, seen=""):
    global bad
    bad += not ok
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else f"\n     {str(seen)[-2500:]}"), flush=True)


def known(name, ok, seen=""):
    """A defect of 0.3.0 that is already in the report: does not fail the run of that version."""
    if NEW != "0.3.0":
        return check(name, ok, seen)
    print(
        ("PASS " if ok else "KNOWN DEFECT ") + name + ("" if ok else f"\n     {str(seen)[-600:]}"), flush=True
    )


def note(text):
    print("     " + text, flush=True)


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class User:
    """A user of this computer who has never installed anything."""

    def __init__(self, base):
        self.home = base / "home"
        drop = ("PS5_", "UV_", "XDG_", "PYTHON", "VIRTUAL_ENV", "PIP_")
        self.env = {k: v for k, v in os.environ.items() if not k.upper().startswith(drop)}
        self.env |= {
            "HOME": str(self.home),
            "USERPROFILE": str(self.home),
            "PYTHONUTF8": "1",
            "NO_COLOR": "1",
            "UV_CACHE_DIR": os.environ.get("CHECK_CACHE", str(base / "cache")),
            "UV_TOOL_DIR": str(base / "tools"),
            "UV_TOOL_BIN_DIR": str(base / "bin"),
            "UV_NO_CONFIG": "1",
            "PS5_BACKEND": "fake",
            "PS5_HOST": "192.0.2.10",
            "PS5_DAEMON_ADDR": f"127.0.0.1:{free_port()}",
        }
        if "CHECK_PYTHON" in os.environ:
            self.env["UV_PYTHON"] = os.environ["CHECK_PYTHON"]
        for folder in ("AppData/Roaming", "AppData/Local") if not POSIX else ():
            (self.home / folder).mkdir(parents=True, exist_ok=True)
        if not POSIX:
            self.env |= {
                "APPDATA": str(self.home / "AppData/Roaming"),
                "LOCALAPPDATA": str(self.home / "AppData/Local"),
            }
        self.home.mkdir(parents=True, exist_ok=True)
        self.conf = self.home / ".config" / NAME
        self.python = base / "tools" / NAME / ("bin/python" if POSIX else "Scripts/python.exe")
        self.ps5rp = [str(base / "bin" / ("ps5rp" if POSIX else "ps5rp.exe"))]
        self.mcp = [str(base / "bin" / (NAME if POSIX else f"{NAME}.exe"))]

    def run(self, *cmd, timeout=900, **kw):
        kw.setdefault("stdin", subprocess.DEVNULL)
        t = time.monotonic()
        r = subprocess.run(
            [str(c) for c in cmd],
            env=self.env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            cwd=self.home,
            **kw,
        )
        r.s, r.all = time.monotonic() - t, f"exit {r.returncode}\n{r.stdout}{r.stderr}"
        for line in r.stderr.splitlines():
            if line.strip().startswith("Built "):
                package = line.strip()[6:]
                # proxy-tools is plain Python. CI machines have Rust and compilers, users may not.
                if package.startswith("proxy-tools==") or (
                    INTEL_MAC and package.startswith("cryptography==")
                ):
                    note(f"no ready build, made from source: {package}")
                else:
                    check("a ready build for this system", False, package)
        return r


def uvx(version):
    return ["uvx", "--from", f"{NAME}=={version}", NAME]


class Server:
    """The MCP server over stdio, as an agent starts it."""

    def __init__(self, user, cmd):
        self.t0, self.n, self.err = time.monotonic(), 0, []
        self.p = subprocess.Popen(
            cmd,
            env=user.env,
            cwd=user.home,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=POSIX,
        )
        threading.Thread(target=lambda: self.err.extend(self.p.stderr), daemon=True).start()

    def ask(self, method, params):
        self.n += 1
        self.send({"jsonrpc": "2.0", "id": self.n, "method": method, "params": params})
        for line in self.p.stdout:
            m = json.loads(line)  # anything else on stdout would break a client
            if m.get("id") == self.n and "method" not in m:
                return m
        raise RuntimeError("server closed: " + b"".join(self.err[-15:]).decode("utf-8", "replace"))

    def send(self, m):
        self.p.stdin.write(json.dumps(m).encode() + b"\n")
        self.p.stdin.flush()

    def hello(self):
        r = self.ask(
            "initialize",
            {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "check", "version": "0"},
            },
        )
        self.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        return r["result"]["serverInfo"]

    def call(self, name, **args):
        r = self.ask("tools/call", {"name": name, "arguments": args})["result"]
        return "\n".join(c.get("text", f"<{c['type']}>") for c in r["content"])


def mode(path):
    return stat.S_IMODE(path.stat().st_mode)


def private(name, conf):
    if POSIX:
        check(
            f"{name}: folder 700, profiles.json 600",
            (mode(conf), mode(conf / "profiles.json")) == (0o700, 0o600),
            [oct(mode(conf)), oct(mode(conf / "profiles.json"))],
        )


def intel_mac(u):
    """cryptography has no ready build for Intel Macs since 49. If that stops the installation, the rest is
    still checked, with the last version that has one. The machines of GitHub have Rust and OpenSSL: how it
    goes without them is the job `intel-without-rust` of the workflow, not this."""
    r = u.run(*uvx(NEW), "check")
    check("Intel Mac of GitHub, with its Rust and OpenSSL: installs", r.returncode == 0, r.all)
    if r.returncode != 0:
        note("from here on with cryptography<49")
        limit = u.home.parent / "constraints.txt"
        limit.write_text("cryptography<49\n")
        u.env["UV_CONSTRAINT"] = str(limit)


def install(u):
    cli = uvx(NEW)
    r = u.run(*cli, "check")
    note(f"empty cache: {r.s:.0f} s")
    note(r.stdout.strip().replace("\n", "\n     "))
    check(
        "check on a new computer",
        r.returncode == 0
        and f"{NAME} {NEW}" in r.stdout
        and "components: ok" in r.stdout
        and "not linked" in r.stdout
        and "daemon: not running" in r.stdout,
        r.all,
    )
    s = Server(u, cli)
    info = s.hello()
    t = time.monotonic() - s.t0
    check(f"first MCP start in {t:.1f} s (limit of the agents: 30)", info["version"] == NEW and t < 30, info)
    tools = {x["name"] for x in s.ask("tools/list", {})["result"]["tools"]}
    check(
        "tools are offered",
        {"status", "connect", "snapshot", "press", "combo", "checked_sequence", "release_all"} <= tools,
        tools,
    )
    text = s.call("status")
    check("status starts the daemon and opens no session", "daemon: not_connected" in text, text)
    text = s.call("press", button="right")
    check("no input without permission", "resume" in text and "outcome=sent" not in text, text)
    r = u.run(*cli, "resume")
    check("resume", r.returncode == 0 and "connected to the PS5" in r.stdout, r.all)
    text = s.call("snapshot")
    check("snapshot returns a picture", "<image>" in text and "frame_id=" in text, text)
    text = s.call("press", button="right", snapshot_after_ms=500, until_change=True)
    check("press is sent and the picture changes", "outcome=sent" in text and "changed_area=[" in text, text)
    text = s.call("combo", poses=[{"duration_ms": 200, "left_stick": {"direction": "up"}, "buttons": ["r2"]}])
    check("combo is sent", "outcome=sent" in text, text)
    text = s.call("release_all")
    check("release_all answers", "ERROR" not in text and "Traceback" not in text, text)
    if POSIX:
        os.killpg(s.p.pid, signal.SIGKILL)  # what clients do to the server's process group
    else:
        s.p.stdin.close()
    s.p.wait(60)
    time.sleep(1)
    r = u.run(*cli, "status")
    check(
        "the session outlives the MCP server",
        r.returncode == 0 and json.loads(r.stdout)["daemon"] == "up",
        r.all,
    )
    picture = u.home / "screen.jpg"
    r = u.run(*cli, "snapshot", "-o", picture)
    check("snapshot from the terminal", r.returncode == 0 and picture.read_bytes()[:2] == b"\xff\xd8", r.all)
    for cmd in (["press", "cross"], ["latency", "-n", "2"]):
        r = u.run(*cli, *cmd)
        check(f"{cmd[0]} from the terminal", r.returncode == 0 and "Traceback" not in r.all, r.all)
    r = u.run(*cli, "stop")
    check("stop", "daemon stopped" in r.stdout, r.all)
    if POSIX:
        check(
            "settings folder 700, key 600",
            (mode(u.conf), mode(u.conf / "daemon.token")) == (0o700, 0o600),
            list(u.conf.iterdir()),
        )
    check("~/.pyremoteplay does not appear", not (u.home / ".pyremoteplay").exists())
    log = (u.conf / "daemon.log").read_text("utf-8", "replace")
    check("no errors in the daemon's log", "Traceback" not in log and " ERROR " not in log, log)


# --- several clients ---------------------------------------------------------------------------------------
def daemons():
    """Runs inside the installed tool (it has psutil): every daemon for our address, and which serve it. Each
    process is asked about itself: the list of all connections needs administrator rights on macOS."""
    import psutil

    address = os.environ["PS5_DAEMON_ADDR"]
    found, serving = {}, []
    for p in psutil.process_iter(["name"]):
        if "python" not in (p.info["name"] or "").lower():
            continue
        with contextlib.suppress(psutil.Error, OSError):  # gone meanwhile, or of another user
            env = p.environ()
            if env.get("PS5_DAEMON_LAUNCH_ID") and env.get("PS5_DAEMON_ADDR") == address:
                found[p.pid] = p.ppid()
                port = int(address.rpartition(":")[2])
                if any(c.status == "LISTEN" and c.laddr.port == port for c in p.net_connections("tcp4")):
                    serving.append(p.pid)
    print(json.dumps([found, serving]), flush=True)


def the_only_daemon(u):
    """Its pid; None while there is another one (the losers of a race need a moment to leave) or none."""
    for _ in range(10):
        r = u.run(u.python, Path(__file__).resolve(), "daemons", timeout=60)
        found, serving = json.loads(r.stdout)
        if len(serving) == 1:
            pid = serving[0]
            if {int(x) for x in found} <= {pid, found[str(pid)]}:  # on Windows its launcher belongs to it
                return pid, found
        time.sleep(1)
    return None, (found, serving)


def share(u):
    """Three agents and a terminal at once, again and again: always one daemon, also after it was killed."""
    tool_install(u, NEW)
    for n in range(1, 6):
        servers = [Server(u, u.mcp) for _ in range(3)]
        for s in servers:
            s.hello()
        with ThreadPoolExecutor(4) as pool:
            answers = [pool.submit(s.call, "status") for s in servers]
            terminal = pool.submit(u.run, *u.ps5rp, "status")
            texts = [a.result(90) for a in answers]
            r = terminal.result(90)
        check(
            f"{n}: all four get an answer",
            all("daemon: not_connected" in t for t in texts) and r.returncode == 0,
            [*texts, r.all],
        )
        pid, seen = the_only_daemon(u)
        check(f"{n}: one daemon", pid, seen)
        if not pid:
            return
        r = u.run(*u.ps5rp, "resume")
        sent = [s.call("press", button="right") for s in servers]
        check(f"{n}: all three play in its session", all("outcome=sent" in t for t in sent), [r.all, *sent])
        os.kill(pid, signal.SIGTERM if not POSIX else signal.SIGKILL)  # on Windows both mean "kill"
        with ThreadPoolExecutor(3) as pool:
            texts = [a.result(90) for a in [pool.submit(s.call, "status") for s in servers]]
        check(f"{n}: killed, all get an answer again", all("daemon: " in t for t in texts), texts)
        again, seen = the_only_daemon(u)
        check(f"{n}: one new daemon", again and again != pid, (pid, seen))
        text = servers[0].call("press", button="right")
        check(
            f"{n}: it has no permission of the killed one",
            "resume" in text and "outcome=sent" not in text,
            text,
        )
        for s in servers:
            s.p.stdin.close()
            s.p.wait(60)
        r = u.run(*u.ps5rp, "stop")
        check(f"{n}: stop", "daemon stopped" in r.stdout, r.all)


def tool_install(u, version):
    r = u.run("uv", "tool", "install", "--force", f"{NAME}=={version}")
    check(f"uv tool install {version}", r.returncode == 0, r.all)


def upgrade(u):
    tool_install(u, OLD)
    r = u.run(*u.ps5rp, "status")
    check(f"daemon of {OLD} runs", r.returncode == 0 and '"daemon"' in r.stdout, r.all)
    (u.conf / "console.json").write_text('{"host": "192.0.2.10", "name": "", "mac": "AABBCC"}')
    code, out = setup(u, OLD, "patched")  # with the one-line fix from the issue, as its author runs it
    check(f"{OLD} with the fix from the issue: linked", code == 0, out)
    profiles = (u.conf / "profiles.json").read_text()
    if POSIX:
        os.chmod(u.conf / "profiles.json", 0o644)
    # another client that is already new: it must not use the old daemon
    r = u.run(*uvx(NEW), "press", "cross")
    check(
        "the new version sends nothing to the old daemon and says so",
        r.returncode != 0 and "older version" in r.stderr and "Traceback" not in r.all,
        r.all,
    )
    # the commands of the reply in issue #2; `uv tool upgrade` would stay on the version that was asked for
    receipt = u.python.parents[1] / "uv-receipt.toml"
    receipt.write_text(receipt.read_text().replace(f'"=={OLD}"', f'"<={NEW}"'))
    r = u.run(*u.ps5rp, "stop")
    check("ps5rp stop", r.returncode == 0 and "stopped" in r.stdout, r.all)
    r = u.run("uv", "tool", "upgrade", NAME)
    check("uv tool upgrade", r.returncode == 0, r.all)
    r = u.run(*u.ps5rp, "check")
    check(
        f"now it is {NEW}, still linked",
        f"{NAME} {NEW}" in r.stdout and "components: ok" in r.stdout and "console: linked" in r.stdout,
        r.all,
    )
    check(
        "the link is kept unchanged",
        (u.conf / "profiles.json").read_text() == profiles and (u.conf / "console.json").exists(),
    )
    private("files of the old version", u.conf)
    r = u.run(*u.ps5rp, "press", "right")
    check("after the upgrade input needs permission", r.returncode != 0 and "resume" in r.stderr, r.all)
    for cmd, want in (
        (["resume"], "connected to the PS5"),
        (["press", "right"], "sent"),
        (["stop"], "daemon stopped"),
    ):
        r = u.run(*u.ps5rp, *cmd)
        check(" ".join(cmd), r.returncode == 0 and want in r.stdout, r.all)


# --- linking (issue #2) ------------------------------------------------------------------------------------
def stubbed(version, answer="accept"):
    """Runs inside the installed tool: the published `setup --no-gui`, Sony and the console replaced."""
    from ps5_remoteplay_mcp import cli
    from ps5_remoteplay_mcp.vendor.pyremoteplay import device, profile

    def status(self):
        self._status = {"host-id": "AABBCC", "host-type": "PS5"}
        return self._status

    def network(*args, **kwargs):
        raise AssertionError("a connection was attempted")

    import webbrowser

    webbrowser.open = lambda *a, **k: False
    if POSIX:  # on Windows asyncio itself needs a local connection
        socket.socket.connect = network
    profile.get_user_account = lambda url: {"user_rpid": "c3ludGhldGlj", "online_id": "player_one"}
    device.register = lambda *a, **k: None if answer == "refuse" else {"PS5-RegistKey": "00", "RP-Key": "11"}
    if answer == "patched":
        profile.Profiles.save = lambda self, path="": profile.write_profiles(
            self.data, path or self.default_path()
        )
    device.RPDevice.get_status = status
    if not POSIX:
        sys.stdin.isatty = lambda: True
    cli.main(["setup", "--no-gui"])


def setup(u, version, answer="accept", umask=0o022):
    """Types the answers into a real terminal (a pipe on Windows); returns exit code and output."""
    lines = [REDIRECT, PIN] if version == OLD else ["yes", "n", REDIRECT, PIN]
    env = u.env | {"PS5_BACKEND": "pyremoteplay", "PS5_HOST": "127.0.0.1"}
    cmd = [str(u.python), str(Path(__file__).resolve()), "stubbed", version, answer]
    typed = "".join(x + "\n" for x in lines).encode()
    if not POSIX:
        r = subprocess.run(
            cmd,
            env=env,
            cwd=u.home,
            input=typed,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=300,
        )
        return r.returncode, r.stdout.decode("utf-8", "replace")
    import pty

    main, side = pty.openpty()
    p = subprocess.Popen(
        cmd,
        env=env,
        cwd=u.home,
        stdin=side,
        stdout=side,
        stderr=side,
        start_new_session=True,
        preexec_fn=lambda: os.umask(umask),
    )
    os.close(side)
    os.write(main, typed)
    out = b""
    limit = threading.Timer(300, lambda: os.killpg(p.pid, signal.SIGKILL))  # a question nobody answers
    limit.start()
    with contextlib.suppress(OSError):  # Linux reports the closed terminal as an error
        while chunk := os.read(main, 65536):
            out += chunk
    limit.cancel()
    os.close(main)
    return p.wait(60), out.decode("utf-8", "replace")


def snapshot_of(folder):
    return {
        str(p.relative_to(folder)): (
            oct(mode(p)),
            p.stat().st_mtime_ns,
            p.read_bytes() if p.is_file() else None,
        )
        for p in [folder, *folder.rglob("*")]
    }


def another_pyremoteplay(u):
    folder = u.home / ".pyremoteplay"
    folder.mkdir()
    (folder / ".profile.json").write_text('{"someone": {"id": "x", "hosts": {}}}')
    (folder / ".options.json").write_text("{}")
    return folder


def link(u):
    def clean():
        for name in (".config", ".pyremoteplay", "ps5-link-test", "closed"):
            if (u.home / name).exists():
                os.chmod(u.home / name, 0o700)
                shutil.rmtree(u.home / name)
        u.env.pop("PS5_CONFIG_DIR", None)

    tool_install(u, OLD)
    code, out = setup(u, OLD)
    check(
        f"{OLD}, clean computer: the crash of the issue is reproduced",
        code != 0 and "FileNotFoundError" in out and ".pyremoteplay" in out,
        out,
    )
    clean()
    other = another_pyremoteplay(u)
    code, out = setup(u, OLD)
    check(
        f"{OLD}, other pyremoteplay installed: its profile is overwritten and the PIN is blamed",
        code != 0 and "rejected the PIN" in out and "player_one" in (other / ".profile.json").read_text(),
        out,
    )
    clean()

    tool_install(u, NEW)
    code, out = setup(u, NEW)
    check(f"{NEW}, clean computer: linked", code == 0 and "linked; credentials saved in" in out, out)
    saved = json.loads((u.conf / "profiles.json").read_text())
    check(
        "the profile with the console is in ~/.config/ps5-remoteplay-mcp",
        list(saved["player_one"]["hosts"]) == ["AABBCC"],
        saved,
    )
    private("clean computer", u.conf)
    check(
        "nothing else is left there",
        {p.name for p in u.conf.iterdir()} == {"profiles.json", "console.first_session"},
        list(u.conf.iterdir()),
    )
    check("~/.pyremoteplay does not appear", not (u.home / ".pyremoteplay").exists())
    r = u.run(*u.ps5rp, "check")
    check("check sees the link", "console: linked" in r.stdout, r.all)

    usual = snapshot_of(u.conf)
    u.env["PS5_CONFIG_DIR"] = str(u.home / "ps5-link-test")
    code, out = setup(u, NEW, umask=0)
    check("a separate PS5_CONFIG_DIR, umask 000: linked", code == 0, out)
    private("separate folder", u.home / "ps5-link-test")
    check("the usual link is untouched", snapshot_of(u.conf) == usual)
    clean()

    before = snapshot_of(another_pyremoteplay(u))
    code, out = setup(u, NEW)
    check("other pyremoteplay installed: linked", code == 0, out)
    check(
        "its ~/.pyremoteplay is untouched: contents, permissions, times",
        snapshot_of(u.home / ".pyremoteplay") == before,
    )
    private("other pyremoteplay installed", u.conf)
    clean()

    code, out = setup(u, NEW, answer="refuse")
    check(
        "a wrong PIN is called a wrong PIN",
        code != 0 and "the PIN is wrong or expired" in out and "Traceback" not in out,
        out,
    )
    clean()
    if POSIX and os.geteuid() != 0:
        (u.home / "closed").mkdir(mode=0o500)
        u.env["PS5_CONFIG_DIR"] = str(u.home / "closed" / "ps5")
        code, out = setup(u, NEW)
        check(
            "a folder that cannot be written: says so, no word about the PIN",
            code != 0
            and "cannot create the settings folder" in out
            and "PIN is wrong" not in out
            and "Traceback" not in out,
            out,
        )
        clean()


# --- windows -----------------------------------------------------------------------------------------------
def signin_window():
    """Runs inside the installed tool: opens the real first page, then closes it."""
    import webview

    from ps5_remoteplay_mcp import login_window
    from ps5_remoteplay_mcp.config import from_env

    create = webview.create_window

    def closing(*args, **kwargs):
        window = create(*args, **kwargs)

        def loaded():
            print("PAGE", window.evaluate_js("document.getElementById('go').innerText"), flush=True)
            window.destroy()

        window.events.loaded += lambda: threading.Thread(target=loaded, daemon=True).start()
        return window

    webview.create_window = closing
    login_window.run(from_env(), "127.0.0.1")


def window(u):
    """Sign-in window and picture window. Without a display both must end with a clear message."""
    tool_install(u, NEW)
    display = (
        not sys.platform.startswith("linux") or "DISPLAY" in os.environ or "WAYLAND_DISPLAY" in os.environ
    )
    note(f"display: {display}")
    if sys.platform.startswith("linux"):  # uv installs no GTK or Qt bindings, with a display or without
        u.env["PS5_BACKEND"] = "pyremoteplay"
        r = u.run(*u.ps5rp, "setup", timeout=120)
        check(
            "no sign-in window: falls back to the browser",
            r.returncode == 3 and "falling back to the browser" in r.stdout,
            r.all,
        )
        known("without two alarming tracebacks of pywebview", "Traceback" not in r.all, r.stderr)
        note(r.stdout.strip().splitlines()[-1][:300])
        u.env["PS5_BACKEND"] = "fake"
    else:
        r = u.run(u.python, Path(__file__).resolve(), "signin_window", timeout=180)
        check(
            "the sign-in window opens and shows the risks page",
            "PAGE Continue" in r.stdout and "risks were not confirmed" in r.all,
            r.all,
        )
    r = u.run(*u.ps5rp, "resume")
    check("resume", r.returncode == 0, r.all)
    p = subprocess.Popen(
        [*u.ps5rp, "view"],
        env=u.env,
        cwd=u.home,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    time.sleep(12)
    open_ = p.poll() is None
    u.run(*u.ps5rp, "stop")
    out = p.communicate(timeout=60)[0].decode("utf-8", "replace")
    if display:
        check(
            "the picture window stays open and ends with the daemon",
            open_ and p.returncode == 0,
            (p.returncode, out),
        )
    else:
        known(
            "no display: `view` says that there is no window",
            not open_ and "error: no window" in out,
            "it keeps running and shows nothing",
        )
        check("no display: `view` does not crash", "Traceback" not in out, (p.returncode, out))
    server = Server(u, u.mcp)
    server.hello()
    text = server.call("viewer", show=True)
    if display:
        check("`viewer` opens the window", "window is open" in text, text)
        text = server.call("viewer", show=False)
        check("`viewer` closes it", "window is closed" in text, text)
    else:
        known("no display: `viewer` does not call the window open", "window is open" not in text, text)
    server.p.stdin.close()
    server.p.wait(60)
    u.run(*u.ps5rp, "stop")


# --- finding the console -----------------------------------------------------------------------------------
def find():
    """Runs inside the installed tool: asks a simulated console on this computer for its state."""
    import asyncio

    from ps5_remoteplay_mcp.vendor.pyremoteplay import RPDevice, ddp

    device = RPDevice("127.0.0.1")
    print("SYNC", (device.get_status() or {}).get("host-name"), flush=True)
    print(
        "ASYNC",
        (asyncio.run(ddp.async_get_status("127.0.0.1", host_type="PS5")) or {}).get("host-name"),
        flush=True,
    )


def lan(u):
    """Not Windows: other code asks for the console's state there. The answer comes from this computer."""
    tool_install(u, NEW)
    console = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    console.bind(("127.0.0.1", 9302))
    answer = (
        b"HTTP/1.1 200 Ok\nhost-id:AABBCC\nhost-type:PS5\nhost-name:Simulated\nhost-request-port:997\n"
        b"device-discovery-protocol-version:00030010\nsystem-version:10000000\n"
    )

    def serve():
        while True:
            with contextlib.suppress(ConnectionResetError):
                _, who = console.recvfrom(2048)
                console.sendto(answer, who)

    threading.Thread(target=serve, daemon=True).start()
    r = u.run(u.python, Path(__file__).resolve(), "find", timeout=120)
    check(
        "the console's state is read", "SYNC Simulated" in r.stdout and "ASYNC Simulated" in r.stdout, r.all
    )


def main(name):
    base = Path(tempfile.mkdtemp(prefix=f"ps5-{name}-")).resolve()
    user = User(base)
    print(f"{name}: {NAME} {NEW}, {sys.platform}", flush=True)
    try:
        if INTEL_MAC:
            intel_mac(user)
        globals()[name](user)
    except Exception as err:
        check("the check ran to its end", False, f"{type(err).__name__}: {err}")
    finally:
        with contextlib.suppress(Exception):  # only the daemon of this run: the port is its own
            user.env["PS5_BACKEND"] = "fake"
            user.run(*uvx(NEW), "stop", timeout=120)
        shutil.rmtree(base, ignore_errors=True)
    print("failed:", bad, flush=True)
    sys.stdout.flush()
    os._exit(bool(bad))


if __name__ == "__main__":
    what = sys.argv[1]
    if what == "stubbed":
        stubbed(*sys.argv[2:])
    elif what in ("signin_window", "find", "daemons"):
        globals()[what]()
    elif what in ("install", "share", "upgrade", "link", "window", "lan"):
        main(what)
    else:
        sys.exit(__doc__)
