# Contributing

Thank you for looking into PS5 Remote Play MCP. Bug reports, results from a real console and documentation fixes are welcome.

**Found a security problem?** Follow [SECURITY.md](https://github.com/khodossss/ps5-remoteplay-mcp/blob/main/SECURITY.md) and leave the details out of the issue.

## Report a problem

Open an [issue](https://github.com/khodossss/ps5-remoteplay-mcp/issues) with:

- the output of `uvx ps5-remoteplay-mcp check`, your operating system and your client;
- what you asked, what you expected and what happened;
- whether it was a real PS5, and which game or menu.

Before you attach `daemon.log` or a screenshot, remove your PSN name, e-mail, addresses and messages. Never attach `profiles.json`, `daemon.token` or a PIN: they give access to your console or account.

## Results from a real PS5 help most

The tests use a simulated console. It cannot show how a game reacts, how the video looks or what a lost network packet does. Tell us what you tried, how often it worked and what went wrong.

Test offline, with nothing you would mind losing. Offline play is not an exception to Sony's terms either: read the [risks](https://github.com/khodossss/ps5-remoteplay-mcp/blob/main/README.md#risks-and-limits) first.

## Change the code

You need [uv](https://docs.astral.sh/uv/getting-started/installation/) and Python 3.12 or newer. No console is needed.

```sh
git clone https://github.com/khodossss/ps5-remoteplay-mcp.git
cd ps5-remoteplay-mcp
uv sync
uv run python tools/gate.py
```

The gate runs the linter, the format check and the tests.

- **Open an issue before you write code.** This repository is exported from a private one, so a branch is not merged here as it is. We agree in the issue how to bring your change in.
- To drive the simulated console yourself, set `PS5_BACKEND=fake` and a free port in `PS5_DAEMON_ADDR`. Then you do not reach a daemon that is connected to a real PS5.
- We do not accept features for online, competitive or economy modes, ways around bans, or anything that hides the project from Sony or a game.

By contributing you agree that your work is licensed under [GPL-3.0](https://github.com/khodossss/ps5-remoteplay-mcp/blob/main/LICENSE).
