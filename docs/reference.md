# Reference

Tools, clients, settings and commands of PS5 Remote Play MCP 0.3.0. New here? Start with the [README](../README.md#quick-start).

- [Tools](#tools) · [Taking over and stopping](#taking-over-and-stopping) · [Read-only mode](#read-only-mode)
- [Other clients](#other-clients) · [Mac with an Intel processor](#mac-with-an-intel-processor) · [Commands](#commands) · [Settings](#settings)
- [Troubleshooting](#troubleshooting) · [More limits](#more-limits) · [Sony's terms](#sonys-terms) · [Uninstall](#uninstall)

## Tools

| Tool | Arguments | What it does |
|---|---|---|
| `setup` | `user_accepted_risks?`, `redirect_url?`, `pin?` (chat fallback only) | Show the risks, then find the PS5 and link this computer to it |
| `status` | — | State of the console and the session, frame age, firmware. Never connects |
| `connect` | — | Open one Remote Play session with your permission. You are asked every time, in Claude Code and in the Codex CLI; where you cannot be asked, it does nothing and names the command [`resume`](#every-new-session-needs-your-permission) |
| `wait_ready` | `timeout_s=30` | Wait until the video stream is live, for example after a lost connection. Opens no new session |
| `snapshot` | `max_width=1024`, `quality=80`, `region?` | Current screen as a JPEG; with `region`, only that area in full stream resolution |
| `wait_stable` | `watch?`, `stable_ms=400`, `timeout_ms=5000` | Wait, without input, until the picture stops changing, then return it |
| `press` | `button`, `duration_ms` (80; 250 for `options create touchpad ps`) | Tap a button |
| `hold` | `button`, `duration_ms` (≤ 10 000) | Hold a button, then release it |
| `stick` | `side`, `x`, `y` (-1..1; y=-1 is up), `duration_ms` | Tilt a stick, then center it |
| `trigger` | `side`, `value` (0..1), `duration_ms` | Analog L2 / R2, one at a time |
| `combo` | `poses[]` (≤ 20, 10 s in total) | Several controls held together: buttons with sticks, both sticks, smooth stick moves. L2 / R2 only fully pressed |
| `sequence` | `steps[]` (≤ 100, 60 s in total) | Several inputs in one call: press, hold, stick, trigger, wait |
| `checked_sequence` | `steps[]` (≤ 20), `watch?`, `keep?`, `step_timeout_ms=2000`, `timeout_ms=30000` | The same steps, but it looks at the screen after each one and stops at the first that does not have the expected effect |
| `release_all` | — | Stop now: cancel running and queued input from every agent, then release every button, stick and trigger |
| `disconnect` | — | End the session and stop the daemon |
| `wake` | — | Wake the console from rest mode. Opens no session |
| `standby` | `confirm="yes"` | Put the console into rest mode. Needs a session |
| `viewer` | `show` | Open or close a window with the live picture on your computer |

`press`, `hold`, `stick`, `trigger`, `sequence` and `combo` can return the screen afterwards: `snapshot_after_ms` sets how long to wait, `until_change` returns as soon as the screen changes, `until_stable` once it has come to rest, and `watch` limits both to one area, such as a menu over an animated background. Areas (`region`, `watch`, `keep`) are `[left, top, right, bottom]` in fractions of the screen, 0 to 1.

Every input answers with an outcome:

| Outcome | Meaning |
|---|---|
| `sent` | Handed to the Remote Play session. It does not prove that the game reacted: look at the screen |
| `not_sent` | Nothing happened; safe to try again |
| `cancelled` | Stopped part way; look before repeating |
| `unknown` | It may have been carried out; look before repeating |

The server never repeats an input by itself. `screen_changed` and the step results of `checked_sequence` describe the picture only: an animation changes it too.

Buttons: `cross circle square triangle up down left right l1 r1 l2 r2 l3 r3 options create touchpad ps`.

**`screen_changed: false` does not prove that nothing changed.** A small change, such as a digit from 5 to 6, can stay below the threshold when the whole screen is compared. For numbers and switches, pass a narrow `watch` around that one row: small changes are found there more reliably. On a real PS5 a number that went from 55 to 60 was noticed 5 times out of 5 in an area around its row. Still read the value in the picture before you press again.

**`screen_changed: true` proves nothing over a moving background.** On a real PS5 with an animated background, 8 of 8 checks of the full screen reported a change although nothing had been pressed; in a narrow row none of 8 did. The focus frame on the PS5 home screen shimmers by itself as well. There, `until_change` and `checked_sequence` need a narrow `watch`.

## Taking over and stopping

The daemon holds the Remote Play session. It starts with the first request and exits after 10 minutes without requests and without a gamepad in use on the computer.

- **Stop now:** interrupt the agent in its client, or run `uvx ps5-remoteplay-mcp stop`. The agent cannot connect again until you permit it.
- **Take over with a gamepad on the computer:** just touch it. The agent's inputs are refused until the gamepad has been idle for two seconds. `release_all` and `disconnect` still work and also stop your input. You and the agent stay connected together.
- **Take over with the PS5's own controller:** pick it up. The console then ends the Remote Play session and is yours: `status` says `handed_over`. Inputs that were running or waiting are dropped, not sent later.
- **Let the agent connect:** while the console is on, ask it to connect and answer **Yes** in Claude Code, or type `yes` in the Codex CLI. Elsewhere, and in Codex with Full Access, run `uvx ps5-remoteplay-mcp resume` in a terminal. After you took the console the agent may first answer only that the session has ended: ask it once more to connect.
- **Watch:** on the TV, or run `uvx ps5-remoteplay-mcp view`.

### Every new session needs your permission

A new session takes the PS5's own controller away from whoever is playing, and without a session the server cannot see whether somebody is. So it never opens one unasked, not even for a screenshot.

- **In Claude Code you answer in the chat.** The agent calls the tool `connect`, and Claude Code, from version 2.1.246, asks you each time. Allow rules, `PreToolUse` and `PermissionRequest` hooks that say yes, and the mode without permission prompts do not skip the question, and it cannot be answered once for all. We checked this in the terminal with version 2.1.358 and a simulated console. In the VS Code extension we checked the `PermissionRequest` hook and the mode without permission prompts. The VS Code extension shows only the name of the tool, so the agent is told to say first that connecting disconnects the PS5's own controller. **Yes** is preselected, and in the terminal Enter chose it even after we had typed other words: if the question appears while you are typing a message, press Esc. The answer counts when you give it: if you pick up the controller while the question is open and then answer **Yes**, the agent connects. With `claude -p` nobody can answer, so nothing connects, not even with a `PermissionRequest` hook that says yes or with `--permission-prompt-tool`.
- **In the Codex CLI you also answer in the chat.** Codex can approve a tool call by itself, so there the server asks, from version 0.180.0 of Codex: "Let the agent connect to your PS5 for one session? This disconnects the PS5's own controller." Only a typed `yes` connects; any other text is a no. If the question appears while you are typing a message, the rest of your text goes into it: press Esc and send the message again. Neither approving the tool `connect` for good in the Codex settings nor a `PermissionRequest` hook that says yes skips the question.
  - With the approval policy `never`, which **Full Access** uses, Codex refuses the question without showing it. Nothing connects, and the agent tells you to run `resume`. The same happens in `codex exec` and with a `granular` policy that switches off `mcp_elicitations`.
  - We checked this with Codex CLI 0.180.0 on Windows 11 and a simulated console: the policies `on-request` (also without a sandbox and with the automatic reviewer), `never` and `granular`, and `codex exec`. We have not tested the question in the Codex extension for VS Code. If you see none there, use `resume`.
- **In other clients you run `resume`.** The server cannot know whether they would ask you or answer by themselves, so there `connect` does nothing. `resume` works with Claude Code and Codex as well.
- **Either one permits one session.** It tries for about 45 seconds. If it fails or you interrupt it, the permission is gone: nothing connects later. `resume` needs the same `PS5_…` variables as your client: with another `PS5_DAEMON_ADDR` the session opens in another daemon, and a daemon that `resume` starts takes its settings, such as `PS5_IDLE_EXIT_S`, from the terminal.
- **Linking with the PIN permits the first session** for 10 minutes. The first request that needs the picture opens it. Do not play with the PS5's own controller in that time: the request would take it away. If you pick it up while the session opens, or the console goes to sleep, the permission is gone.
- **Within a session** the agent needs no further permission.

On a real PS5 we checked the question in Claude Code 2.1.358 and in the Codex CLI 0.180.0, each with its live model: a no opened nothing and the agent did not ask again, a yes opened one session, and after we picked up the PS5's own controller only a new yes connected. While the question was open, the controller kept working.

**Two ways around your permission remain.**

- An agent that can use your terminal could run `resume` itself, in any client. It is told not to, but the server cannot tell who typed the command. Keep your client's confirmation for terminal commands, or do not give the agent a terminal.
- A program built on the Claude Agent SDK or on the Codex app server can answer the question in its code. Whether a person is asked there is up to that program.

The agent is told to call `connect` only after you ask for something on the PS5, and not to repeat it by itself after a no or after you took the console. This is a rule for the agent, not a technical guarantee: the server cannot tell your request from the agent's own idea. What the server does enforce is that every new session needs a permission.

In this table, **permission** means **Yes** to `connect` or the command `resume`.

| What happens | Then |
|---|---|
| You pick up the PS5's own controller, or the console ends the session for another reason | The session is over: permission |
| The connection is lost for less than two minutes | The same session: the daemon reconnects by itself |
| It is lost for longer | Permission |
| `disconnect`, `stop`, 10 minutes without requests, the daemon is killed or restarted | Permission |
| The console goes to sleep, whoever chose it | Permission, also after `wake` or after you turned it on |

For a task with longer pauses, raise [`PS5_IDLE_EXIT_S`](#settings).

| Without a session | |
|---|---|
| `status`, `check`, `view`, `viewer`, starting the client or the daemon | Work and do not connect. `status` asks the console over the network only whether it is on, asleep or unreachable |
| `wake` | Turns the console on, opens no session |
| `snapshot`, `wait_stable`, inputs, `latency`, `standby` | Refused. The answer tells the agent what to ask you for |
| `wait_ready` | Says that there is no session |

**Taking over while the connection is lost.** The daemon cannot see then that you picked up the PS5's own controller. If the connection comes back within two minutes, the daemon restores the session without asking and takes the controller away once. Pick it up again: the console then ends the session, and the next one needs your permission. This follows from how the daemon reconnects; we have not tried this case on a real PS5.

On a real PS5 we picked up its own controller twice and used it for a minute each time while two agents went on asking for pictures and presses: no session opened. We also pulled the PS5's network cable twice, for a short time that we did not measure exactly, and the daemon reconnected by itself; each time the picture was gone for more than 40 seconds. After rest mode and `wake` no session opened. Longer losses, 10 idle minutes and a killed daemon were tested on a simulated console only.

Held input is released when a call fails, the daemon stops or the session drops. A watchdog releases whatever the agent holds for longer than `PS5_MAX_HOLD_MS` (10 seconds). It does not limit your own gamepad.

**When the client closes.** The daemon keeps running, releases what the agent held, and exits when it has been idle. We tested this on Windows 11 with a simulated console, by closing and by killing Claude Code, `codex exec` and the Codex app server. The interactive Codex window was not tested. The versions were Claude Code 2.1.358 and Codex 0.180.0-alpha.5.1; connecting, tools and pictures were tested with Claude Code 2.1.332 and 2.1.358 and Codex CLI 0.180.0.

On Windows the daemon may have to be started through WMI, a Windows system service, to stay independent of the client. If Windows refuses that, `status` shows a warning: the daemon may then end at once with the client and leave a button or stick held. In that case avoid long holds and run `stop` before you close the client.

### Read-only mode

With `PS5_READ_ONLY=1` the agent can look at the screen but gets no tool that sends input, and the daemon refuses input from any client. A gamepad connected to the computer keeps working. In Claude Code:

```
claude mcp add --env PS5_READ_ONLY=1 --transport stdio --scope user ps5 -- uvx ps5-remoteplay-mcp
```


Run `uvx ps5-remoteplay-mcp stop` when you switch the mode on or off, so that a running daemon does not keep the old one.

This protects you from the agent's mistakes, not from a program that works against you. An agent that can run commands on your computer can stop the read-only daemon and start an ordinary one.

An ordinary client can do the same with its own tools: its `disconnect` stops the read-only daemon, and its next request starts an ordinary one, which accepts input once you permit the next session. Add the setting to every client that should only watch.

## Other clients

Claude Code and Codex are in the [Quick start](../README.md#quick-start). These have not been tested with this server.

**VS Code (Copilot agent mode).** Run **MCP: Add Server** from the Command Palette, choose the stdio command type and enter `uvx ps5-remoteplay-mcp`. The entry it creates looks like this:

```json
{ "servers": { "ps5": { "command": "uvx", "args": ["ps5-remoteplay-mcp"] } } }
```

**MCP: List Servers** starts, stops and shows the output of the server.

**Claude Desktop, Cursor and others.** Most clients accept this entry:

```json
{ "mcpServers": { "ps5": { "command": "uvx", "args": ["ps5-remoteplay-mcp"] } } }
```

In Claude Desktop, open **Settings → Developer → Edit Config**, add the entry, then quit the app completely and start it again. If the client cannot find `uvx`, use its full path: `(Get-Command uvx).Source` in PowerShell, `which uvx` on macOS and Linux.

**Codex** does not pass your terminal's variables to the server. Put `PS5_…` settings into `[mcp_servers.ps5.env]`. With `codex exec` the first request to the model can go out before the server is ready, so the model may not see the PS5 tools in its first step.

## Mac with an Intel processor

PyPI has no ready build of the current `cryptography`, a library the server needs, for these Macs. `uvx` tries to compile it, and the client gives up waiting. Install the server once in a terminal instead.

**Install.** You need neither uv, Homebrew nor a compiler. It took about a minute in our test:

```sh
mkdir ~/ps5-mcp && (cd ~/ps5-mcp && curl -fsSL https://micro.mamba.pm/api/micromamba/osx-64/latest | tar -xj bin/micromamba && export HOME="$PWD/home" XDG_CACHE_HOME="$PWD/home/cache" CONDA_PKGS_DIRS="$PWD/root/pkgs" PIP_NO_CACHE_DIR=1 && bin/micromamba create -y --no-rc -r "$PWD/root" -p "$PWD/env" -c conda-forge python=3.13 cryptography pip && env/bin/pip install ps5-remoteplay-mcp) && ~/ps5-mcp/env/bin/ps5-remoteplay-mcp check
```

This downloads the installer micromamba, takes Python and `cryptography` from conda-forge and the server from PyPI, and keeps them in the new folder `~/ps5-mcp`, about 400 MB. Your other Python and conda environments are not touched. At the end you should see `components: ok`.

If it stops with `File exists`, you already have this folder, and nothing was changed. If an interrupted installation left it and it holds nothing of yours, delete it and run the line again.

**Add it to your client.** Claude Code:

```sh
claude mcp add --transport stdio --scope user ps5 -- ~/ps5-mcp/env/bin/ps5-remoteplay-mcp
```

In Codex and other clients, set `command` to the full path, `/Users/<you>/ps5-mcp/env/bin/ps5-remoteplay-mcp`, and leave `args` empty. Then go on with [step 3](../README.md#quick-start).

**Use this path instead of `uvx`.** Wherever this documentation or a message of the program says `uvx ps5-remoteplay-mcp`, type the path. For example, to permit a session:

```sh
~/ps5-mcp/env/bin/ps5-remoteplay-mcp resume
```

**Update.** Stop the daemon, update, then restart every client that uses it:

```sh
~/ps5-mcp/env/bin/ps5-remoteplay-mcp stop
(cd ~/ps5-mcp && export HOME="$PWD/home" XDG_CACHE_HOME="$PWD/home/cache" CONDA_PKGS_DIRS="$PWD/root/pkgs" PIP_NO_CACHE_DIR=1 && bin/micromamba update -y --no-rc -r "$PWD/root" -p "$PWD/env" -c conda-forge --all && env/bin/pip install -U ps5-remoteplay-mcp)
```

**Remove.** Remove the server from your client and close the client. This line stops the daemon and deletes the whole folder `~/ps5-mcp`, including anything you put there later:

```sh
~/ps5-mcp/env/bin/ps5-remoteplay-mcp stop; rm -rf ~/ps5-mcp
```

Your link to the console stays in `~/.config/ps5-remoteplay-mcp`. An installation through `uvx` uses the same folder, so delete it only if you no longer use the server at all: it holds your credentials.

Tested on macOS 15 with a simulated console, version 0.3.0. Not tested: a real PS5, the picture and sign-in windows, and a real Claude Code or Codex on such a Mac.

## Commands

`uvx ps5-remoteplay-mcp <command>`:

| Command | What it does |
|---|---|
| `check` | Check the installation; does not contact the console |
| `setup` | Link this computer. Shows the risks and asks you to confirm them first (`--no-gui`: asks before it opens your browser for the sign-in; then paste the address and the PIN into the terminal). An agent with a terminal could type that answer too: run it yourself. |
| `status` | State of the console and the session. Never connects |
| `snapshot -o screen.jpg` | Save the current screen |
| `press cross` | Tap a button and print the outcome |
| `latency` | Measure the time from a press to a change on screen |
| `view` | Show the picture of the open session in a window |
| `daemon` | Run the daemon in the foreground, with its log. It does not connect by itself |
| `resume` | Permit the agent [one new session](#every-new-session-needs-your-permission) and connect, in any client. For you, not for the agent |
| `stop` | Release all input and stop the daemon |

If no sign-in window can be opened, the agent guides you through the sign-in in the chat. It has to show you the risks in full first and wait for your own yes. The server cannot check that the answer came from you and not from the agent. The one-time code and the PIN then pass through the conversation.

## Settings

All optional. Set them as environment variables of the server, for example `claude mcp add --env PS5_HOST=192.168.1.50 --transport stdio --scope user ps5 -- uvx ps5-remoteplay-mcp`. A running daemon keeps its old settings until you stop it.

Commands typed in a terminal do not see variables stored in the MCP client. Set the same ones in the terminal, above all `PS5_DAEMON_ADDR`: otherwise `stop` and `resume` do not find the daemon, and commands such as `status` start another one with default settings. Command-line options such as `--host` work like the variables for a daemon that the command starts; a daemon that is already running keeps its settings.

| Variable | Default | Purpose |
|---|---|---|
| `PS5_HOST` | found on the network | Console IP address, for several consoles or when it is not found |
| `PS5_USER` | first linked | PSN user for the session |
| `PS5_RESOLUTION` / `PS5_FPS` | `720p` / `30` | Stream size (`360p` to `1080p`) and rate (`30` or `60`) |
| `PS5_QUALITY` | `default` | Video bitrate, `very_low` to `very_high` |
| `PS5_READ_ONLY` | off | `1`: the agent can look but not press, see [Read-only mode](#read-only-mode) |
| `PS5_VIEWER` | off | `1`: open the picture window whenever the daemon starts. It stays empty until there is a session |
| `PS5_IDLE_EXIT_S` | `600` | Seconds without requests or gamepad input before the daemon ends the session and exits; `0` = never |
| `PS5_MAX_HOLD_MS` | `10000` | Longest time any input may be held; single input tools never exceed 10 000 |
| `PS5_DAEMON_ADDR` | `127.0.0.1:9395` | Daemon address; loopback only |
| `PS5_CONFIG_DIR` | `~/.config/ps5-remoteplay-mcp` | Folder for credentials, the daemon's key and the log |
| `PS5_BACKEND` | `pyremoteplay` | `fake`: a simulated console, for development. A client refuses a daemon with another backend, so give a second daemon its own `PS5_DAEMON_ADDR` |

## Troubleshooting

| Symptom | What to do |
|---|---|
| The client reports a timeout or `Failed to connect` on the first start | Run `uvx ps5-remoteplay-mcp check`, then reconnect the server or restart the client |
| `spawn uvx ENOENT`, `uvx` not found | Install uv, open a new terminal and restart the client; or use the full path of `uvx` |
| `check` reports that a component does not load | The message names it; include it in an [issue](https://github.com/khodossss/ps5-remoteplay-mcp/issues) |
| `daemon did not start` | On a busy computer the daemon may need longer than 45 seconds: try again. Otherwise look at `daemon.log` in the settings folder |
| `not_set_up`, "the PS5 is not set up yet" | This computer is not linked: [link the console](../README.md#quick-start) |
| `the saved PSN sign-in is damaged` | Rename `profiles.json` in the settings folder and link the console again |
| `the daemon … is from an older version` | Run `uvx ps5-remoteplay-mcp stop`, then restart your client |
| `the daemon drives the … backend`, `… another console` | The running daemon has other settings: stop it, or use another `PS5_DAEMON_ADDR` |
| `no PS5 found on the local network` | Turn the console on and use the same network; otherwise set `PS5_HOST`. The address is under Settings → System → System Software → Console Information |
| `handed_over` | You picked up the PS5's own controller, or the console ended the session. When the console is free, [permit a new session](#every-new-session-needs-your-permission) |
| `not_connected`, "every new one needs the user's permission" | Normal: there is no session. [Permit one](#every-new-session-needs-your-permission) |
| `connect` answers "this client cannot be relied on to ask the user" | Your client is neither Claude Code 2.1.246 or later nor Codex 0.180.0 or later. Run `uvx ps5-remoteplay-mcp resume` in a terminal, then tell the agent to go on |
| `connect` answers "there is no yes from the user", and you saw no question | Codex refused it by itself, as with Full Access. Run `uvx ps5-remoteplay-mcp resume` in a terminal, then tell the agent to go on |
| `Another Remote Play session is connected to host`, or the answer says that the console is not free | Disconnect the other device, or wait 30–40 seconds if the daemon was killed. Then permit the session again |
| The console rejects the PIN | PINs expire after a few minutes: open Pair Device again |
| `wake` fails | Settings → System → Power Saving → Features Available in Rest Mode: turn on **Stay Connected to the Internet** and **Enable Turning On PS5 from Network** |
| Garbled picture on Wi-Fi | Set `PS5_QUALITY=low` or `PS5_RESOLUTION=540p` |
| A button stays pressed or a stick stays tilted | Ask the agent for `release_all`; if it does not help, call it again. If the daemon was killed during an input, permit a new session first. In the new session `release_all` returns the sticks and triggers, but it does not know about a button held before: press that button once |

## More limits

- **If the daemon is killed** while the agent holds something, nobody lets go of it at once. On a real PS5 the game went to its pause screen after about 3 seconds. The session comes back only with your permission. Whether the character stopped by itself was not seen.
- **Lost packets.** The console does not confirm input. After every input of the agent the server therefore sends the release once more, and `release_all` always centers both sticks anew. In a model of the console this repaired any single lost packet; it has not been tested on a PS5. Several packets lost in a row can still leave something held, and so can a packet lost while you play with a gamepad on the computer: `release_all` helps in both cases.
- **A button held on the gamepad across a failure.** If the session drops, forwarding fails or `release_all` runs while you hold something on the gamepad connected to the computer, it is released on the console. The agent can call `release_all` too. Until you let go of everything, the agent may send input, and nothing else you press on the gamepad gets through. Let go and press again to take over.
- **Very long input ends the session.** A session can carry 65,536 stick updates in total, not per movement: about 9 minutes of constant movement with a gamepad on the computer. Button and trigger events have the same limit of their own. After that the connection drops and the daemon reconnects. The interrupted input is not repeated.
- **Speed of a press.** In one menu, all 100 presses changed the picture, and none of 20 checks without a press did. From the command to a finished picture: median 848 ms, p95 907 ms, including a deliberate 400 ms wait for the animation. Without the model and MCP. A release candidate of 0.3.0 (dc4b19a), one console on a cable, the computer on Wi-Fi, December 30, 2026. We discarded two earlier runs on the home screen: the picture there changed without a press. These numbers say nothing about speed in games.
- **Not tested on a real PS5:** partly pressed L2 and R2, a gamepad connected by Bluetooth, losing Wi-Fi.
- **Linux:** there is no sign-in window. `setup` continues in your browser, and you paste the address back.
- **Windows on ARM:** use Python for x64: add `--python cpython-3.14-windows-x86_64-none` after `uvx`. With Python for ARM, `check` reports an error, and the picture and sign-in windows do not open.
- **Alpine Linux** and other systems with musl: not tested. SDL2, which the picture window needs, has no ready build for them.
- **One Remote Play session per console.** While someone else is connected, the daemon waits.
- Some apps hide their picture from Remote Play. The agent then gets a black screen with a warning.
- The console may ignore a press during a screen transition.

## Sony's terms

Read on December 29, 2026. Terms change, and this is a summary, not legal advice. The terms for the country of your PlayStation account apply to you.

| Document | Where it applies | What it says |
|---|---|---|
| [PS5 System Software License Agreement](https://www.playstation.com/en-us/legal/ps5-ssla/), version 2.0, section 2 | Everywhere | No "unauthorized [...] software with System Software", no tools to bypass "encryption, security or authentication", no use of the system software to "develop, update or distribute unauthorized software" |
| [PlayStation Terms of Service, US](https://www.playstation.com/en-us/legal/terms-of-service/), April 2026, sections 10.6 and 10.7 | US; the terms for Canada, Mexico, Brazil, Japan and Hong Kong also name bots | No "automated methods, such as bots or scripts to interact with Content, or otherwise in connection with your Account" |
| PlayStation Terms of Service, version 12, April 2026, sections 24.6 and 24.8: [Ireland](https://www.playstation.com/en-ie/legal/terms-of-service/), [UK](https://www.playstation.com/en-gb/legal/terms-of-service/), [Israel](https://www.playstation.com/en-il/legal/terms-of-service/) | European Union, UK, Israel, Australia | No "unauthorised hardware or software", no avoiding of "authentication, encryption or security measures", no helping others to do so. Bots and scripts are not named |
| [Software license for games](https://www.playstation.com/en-us/legal/software-eula/), version 1.0, section 1.4 | Everywhere, next to the publisher's own terms | No cheating, no "boosting", no results "not solely based on your own actual gameplay" |

- **None of them makes an exception** for offline play, for your own console or for your home network.
- **Not named does not mean allowed.** Sony has not authorized this software in any country.
- **Sanctions.** Sony can suspend or close the account, with the games you bought, and closing is irreversible. The PS5 license also lists "disabling use of this PS5 system online or offline". In version 12 of the terms, section 22.2 covers other accounts on the same console, so your family's can be affected.
- **Games have their own rules.** Publishers can ban players themselves. Do not use the server in online, competitive or economy modes.
- **How you sign in.** You type your password on Sony's page. The request uses the app identifier of Sony's Remote Play app for Windows, as other open-source clients do. Sony has not approved this and can block it at any time.

## Uninstall

1. Stop the daemon: `uvx ps5-remoteplay-mcp stop`.
2. Remove the server from your client (see [Install](../README.md#quick-start)).
3. Delete the folder `~/.config/ps5-remoteplay-mcp` (on Windows `%USERPROFILE%\.config\ps5-remoteplay-mcp`). It holds your credentials.
4. If you used 0.2.2 or older, credentials may also be in `~/.pyremoteplay/.profile.json`. Delete that file unless another pyremoteplay program uses it.
5. Free the disk space: `uv cache clean ps5-remoteplay-mcp`. Shared dependencies stay in uv's cache until `uv cache prune`.
6. On the PS5, turn off **Enable Remote Play** if you no longer use it. This applies to all your devices.
