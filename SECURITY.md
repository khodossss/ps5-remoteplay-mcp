# Security policy

## Supported versions

Older releases do not receive fixes.

## Reporting a vulnerability

There is no private reporting form yet. Open an
[issue](https://github.com/khodossss/ps5-remoteplay-mcp/issues) that says only that you have found a security
problem and how to reach you, **without any details**: issues are public.

Once a private channel is agreed, send the version (`uvx ps5-remoteplay-mcp check` prints it), the operating system and the steps to
reproduce.

Do not send `profiles.json`, `daemon.token`, a PIN, or the address of the page you land on after signing in to PSN: they
give access to your console or account. Check `daemon.log` and screenshots for private data before you send
them.

This is a project maintained in spare time, so there is no guaranteed response time.

## What the project relies on

- **Your user account is the boundary.** The daemon listens on `127.0.0.1` only. Every request needs the key in
  `~/.config/ps5-remoteplay-mcp/daemon.token`, and requests from web pages are refused. Any program that runs
  under your account can read the key, see the PS5 screen and press buttons. Stop the daemon when you do not
  need it.
- **Credentials are stored unencrypted** in `~/.config/ps5-remoteplay-mcp/profiles.json`, protected only by
  the permissions of your files.
- **The model is not a security control.** It is told not to buy or delete anything, but the server cannot
  tell what a button press confirms, and text on the screen may mislead the model. Use a password for
  purchases and your client's confirmation for input tools.
- **Read-only mode is a safeguard, not a sandbox.** With `PS5_READ_ONLY=1` the server offers no input tools and
  the daemon refuses input. A program under your account, including an agent that may run commands, can still
  stop that daemon and start an ordinary one.

## Not vulnerabilities

- The agent misreads a screen or presses a wrong button.
- A PlayStation or game rule restricts automated control. See the README.
