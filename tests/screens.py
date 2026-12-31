"""Synthetic console screens: a menu with an optional live backdrop, transitions, dialogs, lost input.

`MenuBackend` plays them in real time through the backend contract, so the daemon and the MCP server see
what a console would send. All drawing is a function of time, so a scenario repeats exactly.
"""

from __future__ import annotations

import functools
import math
import time

import numpy as np
from PIL import Image, ImageDraw

from ps5_remoteplay_mcp.backend import Button, Frame
from ps5_remoteplay_mcp.backend.fake import FakeBackend

SIZE = (1280, 720)
MENU = [0.03, 0.12, 0.5, 0.95]  # the area that holds the list, as an agent would name it
TITLE = [0.03, 0.02, 0.5, 0.11]
BACKDROP_X = 700  # the animated part of the screen starts here
ITEMS = 8


@functools.lru_cache(maxsize=64)
def menu(focus: int = 0, level: int = 0, style: str = "outline", dialog: bool = False) -> np.ndarray:
    """A static menu. `style` is how the focused item differs: outline | fill | hue | faint."""
    img = Image.new("RGB", SIZE, (24, 26, 40))
    draw = ImageDraw.Draw(img)
    draw.text((50, 25), f"MENU LEVEL {level}", fill=(255, 255, 255), font_size=36)
    for i in range(ITEMS):
        top, on = 100 + i * 70, i == focus
        box = (50, top, 600, top + 56)
        fill, text = (52, 56, 78), (215, 215, 215)
        if on and style == "fill":
            fill = (90, 110, 190)
        if on and style == "faint":
            fill = (74, 78, 100)
        if style == "hue":  # the same brightness, another colour
            text = (90, 190, 255) if on else (255, 145, 60)
        draw.rectangle(
            box, fill=fill, outline=(240, 240, 240) if on and style == "outline" else None, width=4
        )
        draw.text(
            (75, top + 12),
            f"Option {level}-{i}  value {(i * 37 + level * 11) % 100}",
            fill=text,
            font_size=28,
        )
    if dialog:
        draw.rectangle((340, 220, 940, 500), fill=(225, 225, 230))
        draw.text((380, 300), "Connection to the server was lost", fill=(20, 20, 20), font_size=30)
    return np.asarray(img, dtype=np.uint8)


def with_backdrop(rgb: np.ndarray, t: float) -> np.ndarray:
    """A bright shape drifting behind the right part of the menu, like an in-game scene."""
    out = rgb.copy()
    x = int(BACKDROP_X + 220 * (1 + math.sin(t * 2.1)))
    y = int(200 + 100 * (1 + math.cos(t * 1.3)))
    out[y : y + 160, x : x + 120] = (170, 120, 70)
    return out


def with_spinner(rgb: np.ndarray, t: float) -> np.ndarray:
    """A small loading indicator in the bottom right corner."""
    out = rgb.copy()
    angle = t * 2 * math.pi
    x, y = int(1200 + 24 * math.cos(angle)), int(650 + 24 * math.sin(angle))
    out[y - 9 : y + 9, x - 9 : x + 9] = 235
    return out


class MenuBackend(FakeBackend):
    """A menu that reacts to the d-pad, cross and circle after a delay, and streams frames at `fps`."""

    def __init__(
        self,
        *,
        backdrop: bool = False,
        spinner: bool = False,
        style: str = "outline",
        delay_s: float = 0.12,
        fade_s: float = 0.0,
        lost: tuple[int, ...] = (),
        dialog_after: int | None = None,
        fps: int = 30,
    ) -> None:
        super().__init__()
        self.backdrop, self.spinner, self.style = backdrop, spinner, style
        self.delay_s, self.fade_s, self.lost, self.dialog_after, self.fps = (
            delay_s,
            fade_s,
            lost,
            dialog_after,
            fps,
        )
        self.focus = self.level = self.presses = 0
        self.dialog = False
        self.frozen_at: float | None = None
        self._t0 = time.monotonic()
        # (visible from, picture) in order; the last one reached is on the screen
        self._timeline: list[tuple[float, np.ndarray]] = [(0.0, self._picture())]
        self._cached: Frame | None = None

    def _picture(self) -> np.ndarray:
        return menu(self.focus, self.level, self.style, self.dialog)

    def freeze(self) -> None:
        """The session stays up but no new frame is decoded."""
        self.frozen_at = time.monotonic()

    async def set_buttons(self, pressed: set[Button]) -> None:
        newly = pressed - self.pressed
        self._record("buttons", sorted(pressed))
        self.pressed = set(pressed)
        for button in newly:
            self.presses += 1
            if self.presses not in self.lost:
                self._react(button)

    def _react(self, button: Button) -> None:
        if self.presses == self.dialog_after:
            self.dialog = True
        elif button is Button.DOWN:
            self.focus = min(self.focus + 1, ITEMS - 1)
        elif button is Button.UP:
            self.focus = max(self.focus - 1, 0)
        elif button is Button.CROSS:
            self.level, self.focus = self.level + 1, 0
        elif button is Button.CIRCLE:
            self.level, self.focus = max(self.level - 1, 0), 0
        self._timeline.append((time.monotonic() + self.delay_s, self._picture()))

    def _draw(self, now: float) -> np.ndarray:
        shown = [i for i, (since, _) in enumerate(self._timeline) if since <= now][-1]
        since, picture = self._timeline[shown]
        if shown and now - since < self.fade_s:
            share = (now - since) / self.fade_s
            picture = (self._timeline[shown - 1][1] * (1 - share) + picture * share).astype(np.uint8)
        if self.backdrop:
            picture = with_backdrop(picture, now - self._t0)
        if self.spinner:
            picture = with_spinner(picture, now - self._t0)
        return picture

    def latest_frame(self) -> Frame | None:
        if not self.connected:
            return None
        number = int(((self.frozen_at or time.monotonic()) - self._t0) * self.fps)
        if self._cached is None or self._cached.frame_id != number + 1:
            ts = self._t0 + number / self.fps
            self._cached = Frame(self._draw(ts), number + 1, ts)
        return self._cached

    def _frame_ts(self) -> float:
        frame = self.latest_frame()
        return frame.ts if frame else super()._frame_ts()
