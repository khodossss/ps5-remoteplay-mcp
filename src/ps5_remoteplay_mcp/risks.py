"""What linking can cost the user, in one wording for the window, the terminal and the chat."""

from __future__ import annotations

import html
from pathlib import Path

from .backend.base import ConsoleError
from .config import Config

TITLE = "Before you link: this can cost you your account"
POINTS = (
    ("Unofficial.", "Sony has not authorized this software and does not support it."),
    (
        "Sony's terms.",
        "The PS5 software license forbids unauthorized software. The account terms depend on the country of "
        "your PlayStation account: some, such as the US terms, also forbid bots and scripts. If yours do "
        "not name them, that still does not allow them.",
    ),
    (
        "No exception for offline play.",
        "Playing offline, on your own console or only in menus does not make it allowed.",
    ),
    (
        "What can happen.",
        "Sony can suspend or close your account for good, with the games you bought, and restrict the "
        "console. Other accounts on the console, including your family's, can be affected.",
    ),
    (
        "Never use it in online, competitive or economy modes.",
        "Game publishers have their own rules and bans.",
    ),
)
TERMS_URL = "https://github.com/khodossss/ps5-remoteplay-mcp/blob/main/docs/reference.md#sonys-terms"
ADVICE = "This is not legal advice. Read the terms for your country:"
CONFIRM = "I understand these risks and want to link this computer"

# Settings folders, for this process only: every new linking asks again.
_accepted: set[Path] = set()
_shown_in_chat: set[Path] = set()


class RisksNotAcceptedError(ConsoleError):
    def __init__(self) -> None:
        super().__init__("the risks were not confirmed; nothing was linked")


def accept(cfg: Config) -> None:
    """Only after the user has seen the text and said yes."""
    _accepted.add(cfg.profile_path)


def show_in_chat(cfg: Config) -> str:
    _shown_in_chat.add(cfg.profile_path)
    return (
        "No window can be opened here, so do it in the chat. First show the user this text in full, in their "
        f"language, without softening it:\n\n{as_text()}\n\nThen ask: do you understand these risks and "
        'want to link this computer? Only if the user answers yes, call setup(user_accepted_risks="yes"). '
        "Otherwise stop: nothing has been linked."
    )


def accept_in_chat(cfg: Config) -> None:
    """The agent reports the user's yes. Who said it cannot be seen here, only that the text went out."""
    if cfg.profile_path in _shown_in_chat:
        accept(cfg)


def forget(cfg: Config) -> None:
    _accepted.discard(cfg.profile_path)
    _shown_in_chat.discard(cfg.profile_path)


def accepted(cfg: Config) -> bool:
    return cfg.profile_path in _accepted


def require_accepted(cfg: Config) -> None:
    if not accepted(cfg):
        raise RisksNotAcceptedError


def as_text() -> str:
    points = "\n".join(f"- {head} {body}" for head, body in POINTS)
    return f"{TITLE}\n\n{points}\n\n{ADVICE}\n{TERMS_URL}"


def as_html() -> str:
    points = "".join(f"<li><b>{html.escape(head)}</b> {html.escape(body)}</li>" for head, body in POINTS)
    link = f'<a href="{TERMS_URL}" target="_blank">{TERMS_URL}</a>'  # opens in the browser
    return f"<h2>{html.escape(TITLE)}</h2><ul>{points}</ul><p>{html.escape(ADVICE)}<br>{link}</p>"
