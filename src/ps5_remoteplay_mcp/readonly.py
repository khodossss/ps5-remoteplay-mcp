"""Read-only mode (`PS5_READ_ONLY=1`): the agent sees the screen and cannot send input.

Three independent layers, each an allow-list, so whatever is added later is refused until it is listed here:
the MCP server registers only `TOOLS`, the client and the daemon accept only `API`, and the input engine
gets a backend that can do nothing but `BACKEND`. The user's own gamepad does not go through the engine and
keeps working.
"""

from __future__ import annotations

from .backend import ConsoleBackend, ConsoleError

TOOLS = frozenset({"status", "connect", "wait_ready", "snapshot", "wait_stable", "viewer"})
API = frozenset(
    {
        ("GET", "hello"),
        ("GET", "status"),
        ("GET", "wait_ready"),
        ("GET", "snapshot"),
        ("GET", "wait_stable"),
        ("GET", "frame"),
        ("POST", "viewer"),
        ("POST", "resume"),  # `connect` and `ps5rp resume`: the user's permission
        ("POST", "shutdown"),  # `ps5rp stop` for the user; no MCP tool leads here in this mode
    }
)
BACKEND = frozenset({"connect", "disconnect", "status", "latest_frame", "release_all", "repeat_neutral"})
REFUSED = "read-only mode (PS5_READ_ONLY): input is switched off; nothing was sent"
INSTRUCTIONS = """\
Read-only mode: you see the user's PlayStation 5 but cannot press anything; the user plays.
- `snapshot` shows the screen; pass `region` to read small text. `wait_stable` waits out loading and
  transitions. Describe and advise; never claim that you did something on the console.
- If `status` says `stalled` or `reconnecting`, call `wait_ready`. If it says not_set_up, ask the user to
  run `uvx ps5-remoteplay-mcp setup`.
- Every new Remote Play session needs the user's permission: it takes the PS5's own controller away from
  whoever is playing. Without one `status` says `not_connected` or `handed_over`. Call `connect` only for
  something the user asks for now, and first say that it disconnects the PS5's own controller: it asks them
  for permission, but may show only its name. After a no, or after they took the console, wait
  until they ask again. Where the client cannot ask, they run `uvx ps5-remoteplay-mcp resume` in a terminal.
  Never run that command yourself. `status` never connects.
- If a frame is reported black, the content is likely blocked from Remote Play; say so instead of guessing.
- Open the `viewer` window only when the user asks to see the screen on the computer.
"""


class ReadOnlyError(ConsoleError):
    def __init__(self) -> None:
        super().__init__(REFUSED)


def allows(method: str, path: str) -> bool:
    return (method.upper(), path.rstrip("/").rsplit("/", 1)[-1]) in API


class ReadOnlyBackend:
    """What the input engine gets instead of the backend: it can let go of everything, never press."""

    def __init__(self, backend: ConsoleBackend) -> None:
        self._backend = backend

    def __getattr__(self, name: str):
        if name not in BACKEND:
            raise ReadOnlyError
        return getattr(self._backend, name)
