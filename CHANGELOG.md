# Changelog

## 0.3.0

Restart every client that uses the server after updating: 0.2.x clients and the 0.3.0 daemon do not work
together. `ps5-remoteplay-mcp stop` can stop a 0.2.x daemon.

### Added

- `combo`: several controls held together, both sticks, diagonals and smooth stick moves. L2 and R2 can only be
  fully pressed in it.
- `checked_sequence`: runs steps one by one, looks at the screen after each and stops at the first that does not
  have the expected effect.
- `snapshot` with `region`: one area of the screen in full stream resolution.
- `wait_stable`, and `until_stable` and `watch` for input tools: wait until the picture, or one area of it, comes
  to rest. Answers name the `changed_area`.
- Read-only mode, `PS5_READ_ONLY=1`: the agent sees the screen but cannot send input.
- `connect`, a tool for a new session with your permission, given in the chat. Claude Code from version 2.1.246 asks
  you before every call, even with its permission prompts turned off. In the Codex CLI from version 0.180.0 the
  server asks, and only a typed `yes` connects. In Codex with Full Access and in other clients the tool does nothing and
  names the command `resume`.
- `resume`, a command for your terminal: permits the agent one new session and connects, with any client. The agent
  is told not to run it, but an agent that can use your terminal could.
- `check` command: tests the installation and prepares the first start without contacting the console.
- Every input answers with an outcome: `sent`, `not_sent`, `cancelled` or `unknown`.
- SECURITY.md, PRIVACY.md and this file.

### Changed

- Every new Remote Play session needs your permission, because it takes the PS5's own controller away from whoever is
  playing. Linking with the PIN permits the first session; each later one takes `connect` or `resume`. That holds
  after you picked up the PS5's own controller, after `disconnect`, rest mode, 10 idle minutes and a restart of the
  daemon. In 0.2.x the daemon connected as soon as it started, and took the controller back by itself.
  A connection lost for less than two minutes still comes back by itself. If you picked up the PS5's own
  controller in that time, it is taken away once: pick it up again.
- `status`, `wake`, `viewer`, the command `view` and starting the daemon no longer open a session. To play with a
  gamepad on the computer without an agent, run `resume` and then `view`.
- `release_all` stops everything: it cancels running and queued input from every agent before it releases the
  controls. In 0.2.x the remaining steps of a `sequence` went on.
- The daemon accepts only requests with a key from the settings folder and refuses requests from web pages.
- A client refuses a daemon that drives another backend or another console than the client is set to.
- Command-line options reach a daemon that the command starts.
- The first start may take up to 45 seconds instead of 20 before it is reported as failed.
- The source package no longer contains the demo GIFs.
- After every input of the agent the released position is sent once more, and `release_all` centers both sticks anew. One
  lost network packet then no longer leaves a button or a stick held. Losing packets was tested with a model of
  the console, not on a PS5.
- In a small area, such as one row of a menu, a changed digit counts as a change. On the full screen it may
  still go unnoticed, and the answers now say that "no change" does not prove that a press was ignored.
- Linking starts with the risks for your account and console. Nothing of Sony's opens and nothing is linked
  until you confirm them, in the window, in the terminal or in the chat.
- `setup --no-gui` asks before it opens the browser.
- The agent is told not to play online, competitive or economy modes.
- The README is shorter; the details moved to docs/reference.md.

### Fixed

- Linking a new computer failed with `FileNotFoundError` or a rejected PIN
  ([#2](https://github.com/khodossss/ps5-remoteplay-mcp/issues/2)). Linking was tried on a real PS5.
- On a computer with a `~/.pyremoteplay` folder, 0.2.x saved your PSN name and account ID there and replaced
  the file of other pyremoteplay programs, including their linked consoles. Now that folder is not touched.
  If no other program uses `~/.pyremoteplay/.profile.json`, you can delete it.
- A client set to the simulated console could reach a daemon connected to a real one.
- On Windows, closing Codex also ended the daemon, without releasing what was held. The daemon now starts
  outside the client's processes, through WMI where nothing else works, and releases the input when the client
  is gone. If that fails too, `status` shows a warning.
- Terminal commands print one line instead of a Python traceback when a 0.2.x daemon is still running, and
  `press` prints the outcome.
- `release_all` without a daemon or a session no longer says that all input is released. Nothing was sent then,
  and the console may still hold an input that was running when the daemon was killed.
- The daemon no longer exits as idle in the middle of a long input.
- A button held on the computer gamepad could be pressed again in the next session when the gamepad had fallen
  silent just before the session was lost. It now has to be let go first, as after a single failure.
- Rest mode and wake that the console does not acknowledge are reported as `unknown`, not as done.

### Tested on a real PS5

With a release candidate: linking a new computer, stopping, letting go of a stick and R2 when the client closes,
a smooth camera move, a changed number in a narrow area, taking over with a DualSense connected to the computer
by USB, picking up the PS5's own controller, `resume`, pulling the network cable out and putting it back, rest
mode and waking up. Once a whole run with Claude Code and a live model. `connect` in Claude Code and in the Codex CLI:
a no, a yes, and a new yes after picking up the PS5's own controller. Only partly: walking with a stick, two
controls at once, a button during a move, a killed daemon. Not tested: partly pressed L2 and R2, a gamepad connected
by Bluetooth, losing Wi-Fi, picking up the PS5's own controller while the connection is lost, Linux.
