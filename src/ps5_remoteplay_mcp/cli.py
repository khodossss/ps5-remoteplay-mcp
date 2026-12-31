"""`ps5rp` CLI: check | setup | daemon | view | status | snapshot | press | latency | resume | stop."""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
from pathlib import Path

from .backend import Button
from .config import Config, from_env


def _config(args: argparse.Namespace) -> Config:
    return from_env().with_overrides(
        host=args.host,
        user=args.user,
        backend=args.backend,
        resolution=args.resolution,
        fps=args.fps,
        quality=args.quality,
    )


def _run(coro_fn, cfg: Config):
    from .client import DaemonClient

    async def main():
        client = DaemonClient(cfg)
        try:
            return await coro_fn(client)
        finally:
            await client.aclose()

    return asyncio.run(main())


def cmd_daemon(cfg: Config, args: argparse.Namespace) -> None:
    from .daemon import run

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    logging.getLogger("aiohttp.access").setLevel(logging.WARNING)
    run(cfg.with_overrides(viewer=args.view or None).validate())


def cmd_view(cfg: Config, args: argparse.Namespace) -> None:
    from . import viewer

    cfg = cfg.with_overrides(viewer=False)  # a daemon started from here must not open a second window
    _run(lambda c: c.ensure(), cfg)
    viewer.run(cfg)


def cmd_status(cfg: Config, args: argparse.Namespace) -> None:
    print(json.dumps(_run(lambda c: c.status(), cfg), indent=2, ensure_ascii=False))


def cmd_snapshot(cfg: Config, args: argparse.Namespace) -> None:
    snap = _run(lambda c: c.snapshot(args.max_width, args.jpeg_quality), cfg)
    Path(args.output).write_bytes(snap.jpeg)
    print(f"saved {args.output}: {snap.describe()}")


def cmd_press(cfg: Config, args: argparse.Namespace) -> None:
    done = _run(lambda c: c.act("press", button=args.button, duration_ms=args.duration_ms), cfg)
    print(f"press {args.button}: {done.outcome}" + (f" ({done.detail})" if done.detail else ""))


def cmd_latency(cfg: Config, args: argparse.Namespace) -> None:
    print(json.dumps(_run(lambda c: c.latency(args.samples), cfg), indent=2))


def cmd_resume(cfg: Config, args: argparse.Namespace) -> None:
    status = _run(lambda c: c.resume(), cfg)
    if status["daemon"] in ("standby", "unreachable"):
        sys.exit(f"error: not connected, state: {status['daemon']}. Turn the PS5 on, then run this again")
    if status["daemon"] == "not_set_up":
        sys.exit("error: this computer is not linked to the PS5 yet: run setup")
    if not status["ready"]:
        why = status["last_error"].partition("The last attempt failed: ")[2] or "the console is not free"
        sys.exit(f"error: not connected, state: {status['daemon']}. {why}. Run this again when it is free")
    print("connected to the PS5; the agent can work until this session ends")


def cmd_stop(cfg: Config, args: argparse.Namespace) -> None:
    from .client import DaemonClient

    async def main():
        client = DaemonClient(cfg, autostart=False)
        try:
            return await client.shutdown()
        finally:
            await client.aclose()

    print("daemon stopped" if asyncio.run(main()) else "daemon was not running")


# What the MCP server, the daemon and the sign-in window need; loading them also compiles them, so the
# agent's first start fits its start-up limit (30 s in Claude Code and Codex).
COMPONENTS = (
    "ps5_remoteplay_mcp.mcp_server",
    "ps5_remoteplay_mcp.daemon",
    "ps5_remoteplay_mcp.backend.remoteplay",
    "ps5_remoteplay_mcp.vendor.pyremoteplay",
    "av",
    "sdl2",
    "webview",
)


async def _daemon_state(cfg: Config) -> str:
    from .client import DaemonClient, DaemonError

    client = DaemonClient(cfg, autostart=False)
    try:
        if not await client.running():
            return "not running (it starts with the first request)"
        status = await client.status()
    except DaemonError as err:  # also an older daemon, another program on our port, other settings
        return f"cannot be used: {err}"
    finally:
        await client.aclose()
    return f"running, state: {status['daemon']}"


def cmd_check(cfg: Config, args: argparse.Namespace) -> None:
    """Is the package complete, is this computer linked? Starts nothing and does not contact the console."""
    import importlib
    import platform
    import warnings

    from . import access

    print(f"ps5-remoteplay-mcp {access.app_version()} (Python {platform.python_version()})")
    for name in COMPONENTS:
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")  # sdl2 announces which DLL it uses
                importlib.import_module(name)
        except Exception as err:  # a missing package or a DLL that does not load on this system
            sys.exit(f"error: {name} does not load: {type(err).__name__}: {err}")
    print("components: ok")
    from . import console

    try:
        linked = console.is_set_up(cfg)
    except console.ConsoleError as err:
        print(f"console: {err}")
    else:
        hint = "linked" if linked else "not linked yet - ask your agent to set it up, or run setup"
        print(f"console: {hint}")
    print(f"daemon: {asyncio.run(_daemon_state(cfg))}")


GUI_UNAVAILABLE = 3


def cmd_setup(cfg: Config, args: argparse.Namespace) -> None:
    """Find the console and link this computer to it: the risks, PSN sign-in, then the PIN from the TV."""
    import webbrowser

    from . import console, risks
    from .backend.base import ConsoleError

    try:
        console.require_real_backend(cfg)
        console.prepare(cfg)
        host = asyncio.run(console.resolve_host(cfg, rediscover=not cfg.host))
    except ConsoleError as err:
        sys.exit(f"error: {err}")
    print(f"PS5 found at {host}")
    try:
        linked, user = console.is_set_up(cfg), console.pending_user(cfg)
    except ConsoleError as err:
        sys.exit(f"error: {err}")
    if linked and not args.force:
        print("this computer is already linked; pass --force to link another PSN user")
        return
    if not args.no_gui:
        try:
            from . import login_window

            linked = login_window.run(cfg, host, user)
        except ConsoleError as err:
            sys.exit(f"error: {err}")
        except Exception as err:  # no webview backend (headless Linux, missing WebView2, ...)
            print(f"sign-in window unavailable ({err}); falling back to the browser")
        else:
            if not linked:
                sys.exit("setup was not completed")
            print(f"linked; credentials saved in {cfg.profile_path}")
            return
    if args.gui_only or sys.stdin is None or not sys.stdin.isatty():
        sys.exit(GUI_UNAVAILABLE)
    try:
        print(f"\n{risks.as_text()}\n")
        if input(f'{risks.CONFIRM}. Type "yes" to continue: ').strip().lower() != "yes":
            raise risks.RisksNotAcceptedError
        risks.accept(cfg)
        if user is None:
            url = console.login_url(cfg)
            print(f"1. Sign in to PSN in your browser:\n\n{url}\n")
            # Asked first: without a terminal this ends here (EOFError), and no browser has been opened.
            if not input("Press Enter to open this page, or type n to open it yourself: ").strip():
                webbrowser.open(url)
            redirect = input(
                "2. Paste the full address of the page you land on (may look like an error):\n> "
            )
            user = console.add_user_from_redirect(cfg, redirect)
            print(f"signed in as {user}")
        pin = input("3. On the PS5: Settings > System > Remote Play > Pair Device. 8-digit PIN:\n> ")
        console.link(cfg, host, user, pin)
    except ConsoleError as err:
        sys.exit(f"error: {err}")
    except EOFError:  # `< NUL` on Windows still claims to be a terminal
        sys.exit("error: setup needs a terminal to ask for the address and the PIN")
    print(f"linked; credentials saved in {cfg.profile_path}")


def main(argv: list[str] | None = None, prog: str = "ps5rp") -> None:
    parser = argparse.ArgumentParser(prog=prog, description="Drive a PS5 over Remote Play.")
    parser.add_argument("--host", help="console IP (PS5_HOST)")
    parser.add_argument("--user", help="registered PSN user (PS5_USER)")
    parser.add_argument("--backend", choices=["pyremoteplay", "fake"], help="PS5_BACKEND")
    parser.add_argument("--resolution", choices=["360p", "540p", "720p", "1080p"], help="PS5_RESOLUTION")
    parser.add_argument("--fps", type=int, choices=[30, 60], help="PS5_FPS")
    parser.add_argument(
        "--quality",
        choices=["default", "very_low", "low", "medium", "high", "very_high"],
        help="video bitrate (PS5_QUALITY); lower it on weak Wi-Fi",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("check", help="check the installation; also prepares the agent's first start")
    p.set_defaults(fn=cmd_check)
    p = sub.add_parser("daemon", help="run the daemon in the foreground")
    p.add_argument("--view", action="store_true", help="open a window with the console picture (PS5_VIEWER)")
    p.set_defaults(fn=cmd_daemon)
    p = sub.add_parser("view", help="show the picture of the open session in a window")
    p.set_defaults(fn=cmd_view)
    sub.add_parser("status", help="console and session state; does not connect").set_defaults(fn=cmd_status)
    p = sub.add_parser("snapshot", help="save the current screen as JPEG")
    p.add_argument("-o", "--output", default="snapshot.jpg")
    p.add_argument("--max-width", type=int, default=1280)
    p.add_argument("--jpeg-quality", type=int, default=85)
    p.set_defaults(fn=cmd_snapshot)
    p = sub.add_parser("press", help="tap a button")
    p.add_argument("button", choices=[b.value for b in Button])
    p.add_argument("--duration-ms", type=int, help="default 80 ms; 250 ms for options/create/touchpad/ps")
    p.set_defaults(fn=cmd_press)
    p = sub.add_parser("latency", help="median press-to-screen latency (start on the home screen)")
    p.add_argument("-n", "--samples", type=int, default=10)
    p.set_defaults(fn=cmd_latency)
    p = sub.add_parser("setup", aliases=["register"], help="find the console and link this computer to it")
    p.add_argument("--force", action="store_true", help="link even if already linked")
    p.add_argument("--no-gui", action="store_true", help="ask in the terminal, sign in with the browser")
    p.add_argument("--gui-only", action="store_true", help=argparse.SUPPRESS)  # used by the MCP setup tool
    p.set_defaults(fn=cmd_setup)
    p = sub.add_parser(
        "resume", help="permit the agent one new session and connect; it takes the PS5's own controller away"
    )
    p.set_defaults(fn=cmd_resume)
    sub.add_parser("stop", help="stop the daemon (releases all input first)").set_defaults(fn=cmd_stop)
    args = parser.parse_args(argv)
    # a path or name the terminal cannot show must not fail the command
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="backslashreplace")
    try:
        cfg = _config(args).validate()
    except ValueError as err:
        sys.exit(f"error: {err}")
    try:
        args.fn(cfg, args)
    except Exception as err:  # surface daemon errors as one line
        from .client import DaemonError  # here: `--help` must not load the client

        if isinstance(err, DaemonError):
            sys.exit(f"error: {err}")
        raise


if __name__ == "__main__":
    main()


def entry() -> None:
    """`ps5-remoteplay-mcp`: no arguments runs the MCP server (what agents launch); otherwise the CLI."""
    if len(sys.argv) > 1:
        main(prog="ps5-remoteplay-mcp")
    else:
        if sys.stdin.isatty():  # a person, not an MCP client: without this it looks like a hang
            print(
                "MCP server on stdio: your agent starts this command. Ctrl+C, then --help.", file=sys.stderr
            )
        from .mcp_server import main as mcp_main

        mcp_main()
