<!-- mcp-name: io.github.khodossss/ps5-remoteplay-mcp -->

<h1 align="center"><picture>
  <source media="(prefers-reduced-motion: reduce) and (prefers-color-scheme:dark)" srcset="https://raw.githubusercontent.com/khodossss/ps5-remoteplay-mcp/main/docs/img/banner-dark.svg">
  <source media="(prefers-reduced-motion: reduce)" srcset="https://raw.githubusercontent.com/khodossss/ps5-remoteplay-mcp/main/docs/img/banner-light.svg">
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/khodossss/ps5-remoteplay-mcp/main/docs/img/banner-animated-dark.svg">
  <img src="https://raw.githubusercontent.com/khodossss/ps5-remoteplay-mcp/main/docs/img/banner-animated-light.svg" width="100%" alt="PS5 Remote Play MCP, unofficial. Give your AI agent a controller">
</picture></h1>

<p align="center"><a href="https://pypi.org/project/ps5-remoteplay-mcp/"><img src="https://img.shields.io/pypi/v/ps5-remoteplay-mcp?color=3F7300" alt="pypi: v0.3.0"></a>
<a href="#what-has-been-tested"><img src="https://img.shields.io/badge/tested_on-Windows_11-3F7300" alt="tested on: Windows 11"></a>
<a href="#risks-and-limits"><img src="https://img.shields.io/badge/status-Unofficial-555555" alt="status: Unofficial"></a>
<a href="https://github.com/khodossss/ps5-remoteplay-mcp/blob/main/LICENSE"><img src="https://img.shields.io/badge/license-GPL--3.0-555555" alt="license: GPL-3.0"></a></p>

**Give your AI agent a controller. Stay in control.**

PS5 Remote Play MCP lets your AI agent see your PS5 screen, press buttons and check the result. It can stop a sequence when the screen doesn't change as expected.

Pick up your controller to take over. Touch a gamepad connected to the computer, and the agent waits. Pick up the PS5's own controller, and the agent's session ends.

For Claude Code, Codex and other MCP clients. No jailbreak. No capture card.

<p align="center"><a href="#quick-start">Quick start</a> · <a href="#what-you-can-ask">What you can ask</a> · <a href="#comparison">Comparison</a> · <a href="#what-has-been-tested">What is tested</a> · <a href="#risks-and-limits">Risks</a> · <a href="https://github.com/khodossss/ps5-remoteplay-mcp/blob/main/docs/reference.md">Reference</a></p>

## Demo

<p align="center"><a href="https://github.com/khodossss/ps5-remoteplay-mcp/blob/main/docs/demo.md"><picture>
  <source media="(prefers-reduced-motion: reduce) and (max-width: 600px)" srcset="https://raw.githubusercontent.com/khodossss/ps5-remoteplay-mcp/main/docs/img/demo-narrow-cover.png">
  <source media="(prefers-reduced-motion: reduce)" srcset="https://raw.githubusercontent.com/khodossss/ps5-remoteplay-mcp/main/docs/img/demo-wide-cover.png">
  <source media="(max-width: 600px)" srcset="https://raw.githubusercontent.com/khodossss/ps5-remoteplay-mcp/main/docs/img/demo-narrow.webp">
  <img src="https://raw.githubusercontent.com/khodossss/ps5-remoteplay-mcp/main/docs/img/demo-wide.webp" width="100%" alt="An agent sets up a car in a racing game. It presses right, but traction control stays at 5. It looks closer: the whole panel is selected, not the row. It presses confirm, then right, and the value is 6. After four changes it saves a new setup, in 2 minutes 33 seconds.">
</picture></a></p>

<p align="center"><b><a href="https://github.com/khodossss/ps5-remoteplay-mcp/blob/main/docs/demo.md">▶ See the full demo</a></b><br><sub>Redrawn from a recording on a real PS5, sped up. <a href="https://github.com/khodossss/ps5-remoteplay-mcp/blob/main/docs/demo.md#what-we-prepared">What we prepared</a></sub></p>

You ask for a car setup. The agent reads the screen and presses a button. The value does not move, so it looks closer, finds out why and tries again. Four changes later it saves the setup under a new name and explains each one.

## What you can ask

Good tasks wait for you, in the menus or in a single-player game: settings, car setups, turn-based battles, dialogue choices.

> What is on my PS5 screen? Suggest three things you could help me with here.

> Open Settings, tell me the system software version, then go back to the home screen.

> Find a setup for this car and this track, apply it and explain each change.

**Not for action games.** Every move is a screenshot, a decision and a press, and that takes seconds. Only the car setup above has been recorded from start to finish; in other games we tried single actions only.

## How it works

<picture>
  <source media="(max-width: 600px) and (prefers-color-scheme:dark)" srcset="https://raw.githubusercontent.com/khodossss/ps5-remoteplay-mcp/main/docs/img/loop-narrow-dark.svg">
  <source media="(max-width: 600px)" srcset="https://raw.githubusercontent.com/khodossss/ps5-remoteplay-mcp/main/docs/img/loop-narrow-light.svg">
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/khodossss/ps5-remoteplay-mcp/main/docs/img/loop-wide-dark.svg">
  <img src="https://raw.githubusercontent.com/khodossss/ps5-remoteplay-mcp/main/docs/img/loop-wide-light.svg" width="100%" alt="Four steps in a loop: look at a screenshot, choose a button, press it, look at a new screenshot to check. Then again until the task is done.">
</picture>

- **It checks its own work.** A press can get lost or land in the wrong place. After an input the agent can look at the screen again, and `checked_sequence` stops at the first step without the expected effect.
- **It says what it knows.** Every input answers `sent`, `not_sent`, `cancelled` or `unknown`. `sent` does not mean that the game reacted.
- **You come first.** Touch a gamepad connected to the computer, and the agent's inputs are refused until you put it down. Pick up the PS5's own controller, and the console ends the agent's session. The server does not reconnect by itself: every later session needs your permission. In Claude Code and the Codex CLI you can answer in the chat; otherwise you type a command in a terminal, and an agent that can use your terminal could type it too. If the connection drops or `release_all` runs while you hold a button or a stick, let go and press again to take over: [why](https://github.com/khodossss/ps5-remoteplay-mcp/blob/main/docs/reference.md#more-limits).
- **It can only watch, if you want.** In [read-only mode](https://github.com/khodossss/ps5-remoteplay-mcp/blob/main/docs/reference.md#read-only-mode) the agent sees the screen and has no buttons.

<picture>
  <source media="(max-width: 600px) and (prefers-color-scheme:dark)" srcset="https://raw.githubusercontent.com/khodossss/ps5-remoteplay-mcp/main/docs/img/architecture-narrow-dark.svg">
  <source media="(max-width: 600px)" srcset="https://raw.githubusercontent.com/khodossss/ps5-remoteplay-mcp/main/docs/img/architecture-narrow-light.svg">
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/khodossss/ps5-remoteplay-mcp/main/docs/img/architecture-wide-dark.svg">
  <img src="https://raw.githubusercontent.com/khodossss/ps5-remoteplay-mcp/main/docs/img/architecture-wide-light.svg" width="100%" alt="Your computer runs the agent, the MCP server and the daemon. The daemon talks to the PS5 over Remote Play on your home network. When the client closes, the daemon keeps running, releases what the agent held, and exits after 10 minutes without requests.">
</picture>

## Comparison

**Your agent acts, checks the screen, and gives way to you.** Touch a gamepad connected to the computer, and the agent's input is refused. Other tools offer direct text input, game library access, or use with a real PS5 from macOS or Linux.

|  | A new session | You take over with |
|---|---|---|
| **PS5 Remote Play MCP** | **Needs your permission after the first†** | **A gamepad on the PC** |
| [ps5-agent-remote](https://github.com/Jeff-Kazzee/ps5-agent-remote) | Opens by itself | Its web page |
| [pscon&shy;nector](https://github.com/loykin/psconnector) | You open it in the app | A controller, source build only |
| [ludus-ps5](https://github.com/GabryXnLab/ludus-ps5) | The agent opens it | A gamepad, opt-in |

|  | Checks the result | Read-only mode |
|---|---|---|
| **PS5 Remote Play MCP** | **✓ stops at a failed step\*** | **Opt-in** |
| [ps5-agent-remote](https://github.com/Jeff-Kazzee/ps5-agent-remote) | Sends a picture; checks one fixed route\* | Hints only |
| [pscon&shy;nector](https://github.com/loykin/psconnector) | Scripts can read the screen | By default |
| [ludus-ps5](https://github.com/GabryXnLab/ludus-ps5) | ✓ after each action | While paused |

|  | Strong points | Runs on |
|---|---|---|
| **PS5 Remote Play MCP** | **Says if a press was sent, not sent, stopped or unknown** | **Windows 11, macOS, Linux‡** |
| [ps5-agent-remote](https://github.com/Jeff-Kazzee/ps5-agent-remote) | Types text directly, game library, store prices, web page | Windows 10, 11 |
| [pscon&shy;nector](https://github.com/loykin/psconnector) | Full player app, scripts, game notes | macOS, Windows |
| [ludus-ps5](https://github.com/GabryXnLab/ludus-ps5) | Published success rates, purchase block in code | Linux |

<sub>✓ yes · Opt-in: off until you turn it on</sub>

**Which one fits you?** [Detailed comparison and when to choose each tool](https://github.com/khodossss/ps5-remoteplay-mcp/blob/main/docs/comparison.md)

<sub>\* Ours: stopping was tested on a simulated console only. ps5-agent-remote: its route opens Terraria, and its docs report synthetic tests only.<br>† Linking with the PIN permits the first session. Later, Claude Code and Codex CLI ask you; other clients need a command in your terminal. An agent that can use your terminal could run that command itself.<br>‡ With a real PS5 we tried ours from Windows 11 only. On macOS and Linux it was tested with a simulated console. A Mac with an Intel processor needs [another installation](https://github.com/khodossss/ps5-remoteplay-mcp/blob/main/docs/reference.md#mac-with-an-intel-processor). [What the others tried](https://github.com/khodossss/ps5-remoteplay-mcp/blob/main/docs/comparison.md#what-you-need).</sub>

**Not for action games:** every decision takes seconds. As far as we know, Sony has authorized none of these tools: read about the [account risk](#risks-and-limits).

<sub>Checked on January 2, 2027, from docs and code; we did not run the other tools. [Sources and versions](https://github.com/khodossss/ps5-remoteplay-mcp/blob/main/docs/comparison.md#versions)</sub>

## Quick start

You need a PS5 and a computer on the same network, a PSN account, access to the TV for a one-time PIN, and [uv](https://docs.astral.sh/uv/getting-started/installation/). Only Windows 11 has been used with a real PS5. Linux and macOS were tested [with a simulated console](#what-has-been-tested).

**Intel Mac?** [Follow the installation guide](https://github.com/khodossss/ps5-remoteplay-mcp/blob/main/docs/reference.md#mac-with-an-intel-processor) instead of steps 1 and 2. It took about a minute in our test.

[Read the usage guidelines and risks](#risks-and-limits) before connecting.

**1. Download the server.** Do this once in a terminal, before you add it to a client. It downloads about 70 MB and does not contact the console:

```sh
uvx ps5-remoteplay-mcp check
```

**2. Add it to your client.**

Claude Code:

```sh
claude mcp add --transport stdio --scope user ps5 -- uvx ps5-remoteplay-mcp
```

Codex, in `~/.codex/config.toml` (on Windows `%USERPROFILE%\.codex\config.toml`):

```toml
[mcp_servers.ps5]
command = "uvx"
args = ["ps5-remoteplay-mcp"]
startup_timeout_sec = 120
tool_timeout_sec = 960
```

[VS Code, Claude Desktop, Cursor and others](https://github.com/khodossss/ps5-remoteplay-mcp/blob/main/docs/reference.md#other-clients)

**3. Prepare the PS5.** Turn on **Settings → System → Remote Play → Enable Remote Play**. Protect purchases with a password in the account settings: the agent is told not to buy anything, but the server cannot prevent it.

**4. Ask your agent:**

> Connect to my PS5.

A window opens on your computer. It first shows the risks for your account and console, and nothing is linked until you confirm them. Then sign in to PSN on Sony's page and type the 8-digit PIN from **Settings → System → Remote Play → Pair Device** on the PS5.

**5. Start with something that changes nothing:**

> What is on my PS5 screen?

Watch the TV while the agent works, and keep your client's confirmation for button presses at first.

**6. Permit every later session.** Linking with the PIN permits the first one if it starts within ten minutes. After that, the agent needs your permission each time. Turn the PS5 on first.

- **Claude Code 2.1.246 or later:** ask the agent to connect. Claude Code asks whether it may use the tool `connect`. Answer **Yes**: this permits one session and disconnects the PS5's own controller. It asks every time, even when you have turned its permission prompts off. **Yes** is preselected: if the question appears while you are typing a message, Enter can mean **Yes**, whatever you typed. Press Esc instead.
- **Codex CLI 0.180.0 or later:** ask the agent to connect. The server asks you in the chat each time. Type `yes` and press Enter: this permits one session and disconnects the PS5's own controller. Any other answer is a no.
- **Codex with Full Access or in the VS Code extension, other clients, or no question in the chat:** run this in a terminal, then tell the agent to go on:

```sh
uvx ps5-remoteplay-mcp resume
```

If you have set `PS5_…` variables in your client, [set them in the terminal too](https://github.com/khodossss/ps5-remoteplay-mcp/blob/main/docs/reference.md#settings).

Within a session the agent works without asking you again. The session ends when you pick up the PS5's own controller, when the agent disconnects, when the console goes to sleep, after 10 minutes without requests, or when the connection is lost for two minutes. A shorter loss is restored without asking. The server cannot see whether you picked up the PS5's own controller in that time, so the restored session takes it away once: pick it up again.

**To play while the agent is connected, use a gamepad connected to the computer.** The PS5's own controller does not work next to Remote Play: when you pick it up, the console ends the session and is yours.

The agent is told to ask for a session only when you want something on the PS5, not to ask again by itself after a no or after you took the console, and not to run `resume` itself. These are rules for the agent, not a technical guarantee. **An agent that can use your terminal could run `resume` anyway**, in Claude Code and Codex too: the server cannot tell who typed it. If you do not want that, do not let the agent run this command without asking you. [Taking over](https://github.com/khodossss/ps5-remoteplay-mcp/blob/main/docs/reference.md#taking-over-and-stopping)

<details>
<summary><b>It does not connect</b></summary>

<br>

- **A timeout on the first start:** run `uvx ps5-remoteplay-mcp check`, then restart the client.
- **No PS5 found:** turn the console on and use the same network, or set its address in [`PS5_HOST`](https://github.com/khodossss/ps5-remoteplay-mcp/blob/main/docs/reference.md#settings).
- **The PIN is rejected:** it expires after a few minutes. Open Pair Device again.

[All known problems](https://github.com/khodossss/ps5-remoteplay-mcp/blob/main/docs/reference.md#troubleshooting)

</details>

<details>
<summary><b>Update from 0.2.x</b></summary>

<br>

Stop the old daemon **first**, then download the new version and restart every client that uses it:

```sh
uvx ps5-remoteplay-mcp stop
uvx ps5-remoteplay-mcp@latest check
```

An old client and a new daemon do not work together, and an old client still connects to the PS5 by itself: restart them all. New in 0.3.0: every session after the first needs your permission, see step 6. If linking failed in 0.2.x, ask the agent to connect again.

</details>

<details>
<summary><b>Remove it</b></summary>

<br>

Run `uvx ps5-remoteplay-mcp stop`, then `claude mcp remove --scope user ps5` or `codex mcp remove ps5`, and delete the folder `~/.config/ps5-remoteplay-mcp`: it holds your credentials. [What else to clean up](https://github.com/khodossss/ps5-remoteplay-mcp/blob/main/docs/reference.md#uninstall)

</details>

## How to stop it

1. Interrupt the agent in its client.
2. Run `uvx ps5-remoteplay-mcp stop`. It cancels all input, releases every button and ends the session.

**Closing the client is not enough.** The daemon releases what the agent held, but keeps the session until 10 minutes pass without requests. If `status` shows a warning that the daemon may end together with the client, always run `stop` first.

## What has been tested

| | Where |
|---|---|
| Seeing the screen, pressing buttons, typing on the on-screen keyboard, saving a setup | **On a real PS5**, with earlier versions. [One session, step by step](https://github.com/khodossss/ps5-remoteplay-mcp/blob/main/docs/demo.md) |
| Linking a new computer, the new stop, letting go of a stick and R2 when the client closes, a smooth camera move, a changed number in a narrow area, a short `checked_sequence` in such an area, taking over with a DualSense on the computer by USB | **On a real PS5**, with a release candidate of 0.3.0 |
| No new session without `resume`: after you pick up the PS5's own controller, after `disconnect`, after rest mode and waking up; reconnecting by itself after the PS5's network cable was pulled out and put back | **On a real PS5**, with a release candidate of 0.3.0, once or twice each |
| A whole run with Claude Code and a live model: installing, linking, pictures, menu presses, taking over with a gamepad on the computer and with the PS5's own controller, the agent asking for `resume` | **On a real PS5**, with a release candidate of 0.3.0, once |
| The question before `connect` in Claude Code and in the Codex CLI, each with its live model: a no opens nothing, a yes opens one session with a fresh picture, and after you pick up the PS5's own controller only a new yes connects; linking through the Codex CLI | **On a real PS5**, with a release candidate of 0.3.0, once or twice each |
| Walking with a stick, two controls at once, a button during a move, a killed daemon | **Only partly** on a real PS5: sent and released, but the effect in the game was not clearly seen |
| `resume` after 10 idle minutes, after a killed daemon and after a loss of more than two minutes; `checked_sequence` stopping at a wrong step; read-only mode | **On a simulated console only** |
| The same question in the VS Code extension of Claude Code and with the permission prompts of Claude Code turned off; pressing Esc at it in the Codex CLI, and Codex with Full Access, which does not show it | With a simulated console and a scripted model |
| Claude Code and Codex on Windows 11: connecting, tools, pictures, closing the client during a hold | With a simulated console and a scripted model |
| Installing from PyPI, upgrading from 0.2.2, linking, the MCP server, the commands, and several clients sharing one daemon: Ubuntu (x64 and ARM), macOS on Apple Silicon, macOS on Intel with OpenSSL installed, Windows Server 2025 | With a simulated console, version 0.3.0 |
| Mac with an Intel processor, [installed from conda-forge](https://github.com/khodossss/ps5-remoteplay-mcp/blob/main/docs/reference.md#mac-with-an-intel-processor): installing, updating from 0.2.2, starting the server, `check`, `resume`, a button press, `stop` | With a simulated console and a script in place of the agent's client, macOS 15, version 0.3.0 |
| Partly pressed L2 and R2, a gamepad connected by Bluetooth, losing Wi-Fi, picking up the PS5's own controller while the connection is lost, a real PS5 from Linux or macOS, a Steam Deck, the question before `connect` in the Codex extension for VS Code, other clients | **Not tested** |

A simulated console shows that the program behaves as designed. It does not show how your PS5, your network or a game reacts.

## Risks and limits

- **Usage guidelines.** This project uses an independent implementation of the PS Remote Play protocol. It is not affiliated with Sony. Check the PlayStation terms applicable to your region before use. Do not use it in online, competitive or economy modes. [What the terms say and what can happen](https://github.com/khodossss/ps5-remoteplay-mcp/blob/main/docs/reference.md#sonys-terms)
- **The agent makes mistakes.** It can misread the screen or press the wrong button, also in the store, in messages and over your saves. The server cannot tell what a press confirms. Stay near and back up important saves.
- **Your screen goes to your model's provider.** Every screenshot becomes part of the conversation, with your messages, PSN name, e-mail or balance if they are on the screen. Close such screens first.
- **Your console credentials stay on your computer, unencrypted.** Anyone who can read your files can use them.
- **Lost network packets can leave a button or a stick held.** The server sends the release after every input of the agent twice, so one lost packet should do no harm. Releases from your own gamepad on the computer are sent once. If several are lost in a row, ask the agent for `release_all`. This was tested only on a simulated console.
- **Small changes can go unnoticed.** When a digit changes, `screen_changed` may still say no, above all when the agent watches the full screen. Ask the agent to read the value before it presses again.
- **A moving background hides the effect of a press.** On the PS5 home screen and over animated menus something always changes, so `screen_changed` for the full screen proves nothing there. The agent has to `watch` a narrow area, such as one row.
- **No sound**, one Remote Play session per console, and a system update can break the connection at any time.

[Privacy](https://github.com/khodossss/ps5-remoteplay-mcp/blob/main/PRIVACY.md) · [Security](https://github.com/khodossss/ps5-remoteplay-mcp/blob/main/SECURITY.md) · [More limits](https://github.com/khodossss/ps5-remoteplay-mcp/blob/main/docs/reference.md#more-limits)

## Documentation

- [Comparison](https://github.com/khodossss/ps5-remoteplay-mcp/blob/main/docs/comparison.md): other tools, sources and when to choose each
- [Full demo](https://github.com/khodossss/ps5-remoteplay-mcp/blob/main/docs/demo.md): one session on a real PS5, step by step
- [Reference](https://github.com/khodossss/ps5-remoteplay-mcp/blob/main/docs/reference.md): tools, clients, settings, commands, troubleshooting
- [Changelog](https://github.com/khodossss/ps5-remoteplay-mcp/blob/main/CHANGELOG.md) · [Contributing](https://github.com/khodossss/ps5-remoteplay-mcp/blob/main/CONTRIBUTING.md)

## Credits and license

The Remote Play protocol comes from [pyremoteplay](https://github.com/ktnrg45/pyremoteplay) by ktnrg45; a modified copy is included. [chiaki-ng](https://github.com/chiaki-ng/chiaki-ng) was the reference for protocol details, [leolobato/ps5-mcp](https://github.com/leolobato/ps5-mcp) inspired the tools and the split into two programs.

[GPL-3.0](https://github.com/khodossss/ps5-remoteplay-mcp/blob/main/LICENSE), because the included copy of pyremoteplay is GPL-3.0. PlayStation, PS5 and DualSense are trademarks of Sony Interactive Entertainment Inc. Other names belong to their owners.

## More from the author

Made by [Alexander Khodos](https://github.com/khodossss). Other open-source tools for AI agents:

<table>
<tr>
<td align="center" valign="top" width="33%"><a href="https://github.com/khodossss/live-agent-review"><img src="https://raw.githubusercontent.com/khodossss/ps5-remoteplay-mcp/main/docs/img/projects/live-agent-review.svg" width="64" height="64" alt=""><br><b>Live Agent Review</b></a><br>Write and review code at the same time.</td>
<td align="center" valign="top" width="33%"><a href="https://github.com/khodossss/open-ui-mcp"><img src="https://raw.githubusercontent.com/khodossss/ps5-remoteplay-mcp/main/docs/img/projects/open-ui-mcp.svg" width="64" height="64" alt=""><br><b>Open UI MCP</b></a><br>Give your AI agent better design taste. Unofficial.</td>
<td align="center" valign="top" width="33%"><a href="https://github.com/khodossss/incognito-sql"><img src="https://raw.githubusercontent.com/khodossss/ps5-remoteplay-mcp/main/docs/img/projects/incognito-sql.svg" width="64" height="64" alt=""><br><b>Incognito SQL</b></a><br>Give AI access to your database. Choose what it can see.</td>
</tr>
</table>
