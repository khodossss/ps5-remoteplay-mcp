"""What is known about an input after a call: the vocabulary shared by the daemon, its clients and the
MCP tools."""

from __future__ import annotations

from enum import StrEnum


class Outcome(StrEnum):
    NOT_SENT = "not_sent"  # nothing reached the console; safe to try again
    SENT = "sent"  # handed to a live session in full; says nothing about what the game did with it
    CONFIRMED = "confirmed"  # the console itself acknowledged it (wake, rest mode); never for gamepad input
    UNKNOWN = "unknown"  # some of it may have reached the console; look at the screen before repeating
    CANCELLED = "cancelled"  # stopped on purpose part-way; the steps already sent stay sent
