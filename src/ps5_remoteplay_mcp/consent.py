"""The user's permission for a new session, given in the MCP client instead of a terminal.

The server cannot tell a request of the user from the agent's own idea: both arrive as a tool call. So
`connect` works only in a client where a person is known to answer for every session (graph
`ps5-agent-bridge`, node #81):
- Claude Code asks before the call, also with all prompts switched off; neither its settings nor the agent
  can answer.
- Codex may let a tool call through by itself, so there the server asks, with a form that has a field to
  fill in. With Full Access Codex accepts forms by itself, but only empty ones; others it refuses.
Any other client might say yes by itself. One gap is known: a program built on the Claude Agent SDK or on the
Codex app server carries the same name and may answer in its code.
"""

from __future__ import annotations

import re
import secrets
from typing import Any

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.shared.exceptions import MCPError
from mcp.types import (
    ElicitRequest,
    ElicitRequestFormParams,
    ElicitResult,
    InitializeRequestParams,
    InputRequiredResult,
    TextContent,
)

from .outcome import Outcome

# Claude Code then asks on every call, also with all prompts switched off, and offers no "don't ask again"
ASK_EVERY_TIME = {"anthropic/requiresUserInteraction": True}
ASKS = {"claude-code": (2, 1, 246)}  # since this version it does not offer to remember the answer either
SHOWS_FORMS = {"codex-mcp-client": (0, 180, 0)}  # the first version checked


QUESTION = "Let the agent connect to your PS5 for one session? This disconnects the PS5's own controller."
FORM = {
    "type": "object",
    # Typed, not picked from a list: there Codex takes letters and digits as keys, and a person who types
    # "no thanks", or was typing a message when the question appeared, would pick Yes and send it
    "properties": {"answer": {"type": "string", "title": "Type yes to connect"}},
    "required": ["answer"],  # so that an empty answer is not a yes
}
_open_questions: set[str] = set()

# How the daemon ends its refusals. It serves the terminal too, where there is no `connect`.
IN_TERMINAL = (
    "Nothing was sent, and nothing connects by itself. Tell the user: when the PS5 is on and free, run "
    "`uvx ps5-remoteplay-mcp resume` in a terminal, then tell me to go on. Wait for that; `status` shows "
    "whether a session is open. Never run that command yourself: it is the user's permission"
)
IN_CLIENT = (
    "Nothing was sent, and nothing connects by itself. If the user has just asked for something on the PS5, "
    "call `connect`: it asks them for permission. If they took the console or said no, stop, say so and wait "
    "until they ask again. `uvx ps5-remoteplay-mcp resume` is the same permission given in a terminal. Never "
    "run that command yourself: it is the user's"
)
NOT_ASKED = f"this client cannot be relied on to ask the user, so `connect` does nothing here. {IN_TERMINAL}"
SAID_NO = (
    "the user did not answer yes, and nothing was sent. Stop, say so and wait until they ask for the PS5 "
    "again. If they were typing a message to you, it went into the question and never reached you: say so too"
)
NO_YES = (
    "there is no yes from the user, and nothing was sent. Do not call `connect` again until they ask. If "
    "they closed the question, stop and say so. If they saw none, Codex refused it by itself, as it does "
    "with Full Access and in `codex exec`: tell them to run `uvx ps5-remoteplay-mcp resume` in a terminal "
    "while the PS5 is on and free, then to tell you to go on. Never run that command yourself: it is their "
    "permission"
)


def in_client(text: str) -> str:
    return text.replace(IN_TERMINAL, IN_CLIENT)


def _since(client: InitializeRequestParams | None, known: dict[str, tuple[int, int, int]]) -> bool:
    """Whether this is a known client, not older than its version there. Anything unclear is a no."""
    if client is None:
        return False
    since = known.get(client.client_info.name)
    version = re.match(r"(\d+)\.(\d+)\.(\d+)(?![\d.])", client.client_info.version)
    return since is not None and version is not None and tuple(map(int, version.groups())) >= since


def client_asks(client: InitializeRequestParams | None) -> bool:
    """Whether a call that arrived has already been put before a person."""
    return _since(client, ASKS)


def server_asks(client: InitializeRequestParams | None) -> bool:
    """Whether the client shows forms and leaves filling them in to a person."""
    if not _since(client, SHOWS_FORMS):
        return False
    forms = client.capabilities.elicitation
    return forms is not None and (forms.form is not None or forms.url is None)  # `{}` means forms too


def user_is_asked(client: InitializeRequestParams | None) -> bool:
    return client_asks(client) or server_asks(client)


async def ask(ctx: Context) -> InputRequiredResult | None:
    """None: the user said yes to one session. A result: the client has to put this question to them first and
    call again with the answer. Anything else is refused."""
    if client_asks(ctx.session.client_params):
        return None
    if not server_asks(ctx.session.client_params):
        raise ToolError(f"outcome={Outcome.NOT_SENT}: {NOT_ASKED}")
    if not ctx.session.can_send_request:  # since protocol 2026-07-28 a call cannot stop for a question
        if ctx.request_state is None:
            question = secrets.token_urlsafe()
            _open_questions.add(question)
            form = ElicitRequest(params=ElicitRequestFormParams(message=QUESTION, requested_schema=FORM))
            return InputRequiredResult(input_requests={"connect": form}, request_state=question)
        # A repeated call brings the same yes again: each question is good for one answer
        fresh = ctx.request_state in _open_questions
        _open_questions.discard(ctx.request_state)
        reply = (ctx.input_responses or {}).get("connect") if fresh else None
    else:
        try:
            reply = await ctx.session.elicit_form(QUESTION, FORM, ctx.request_id)
        except (ValueError, MCPError):  # not an answer, or the client failed to ask
            reply = None
    answer = (reply.content or {}).get("answer") if _accepted(reply) else None
    if not isinstance(answer, str):
        raise ToolError(f"outcome={Outcome.NOT_SENT}: {NO_YES}")
    if answer.strip().lower() != "yes":
        raise ToolError(f"outcome={Outcome.NOT_SENT}: {SAID_NO}")
    return None


def _accepted(reply: object) -> bool:
    return isinstance(reply, ElicitResult) and reply.action == "accept"


class Server(MCPServer):
    """Where the client asks the user, answers name `connect` as the way to a session. Elsewhere they keep
    naming the terminal: there `connect` leads nowhere."""

    async def call_tool(self, name: str, arguments: dict[str, Any], context: Context | None = None):
        asked = context is not None and user_is_asked(context.session.client_params)
        try:
            result = await super().call_tool(name, arguments, context)
        except ToolError as err:
            if not asked or IN_TERMINAL not in str(err):
                raise
            raise ToolError(in_client(str(err))) from err
        for part in getattr(result, "content", ()) if asked else ():
            if isinstance(part, TextContent):
                part.text = in_client(part.text)
        return result
