"""What the picture shows, without knowing what it means: areas, visible change, stillness.

Everything here works on `Frame`s and never sends input. Coordinates are fractions of the full screen,
so they do not depend on the stream resolution or on how far a snapshot was scaled down.
"""

from __future__ import annotations

import asyncio
import math
import time
from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass

import numpy as np
from PIL import Image

from .backend import Frame

MIN_REGION_PX = 16  # smaller areas hold no readable content and too few cells to compare
GRID = (160, 90)  # at most this many cells per frame or area; a cell is the unit of comparison
MIN_CELL_PX = 4
CELL_DELTA = 16  # how far a cell's average colour must move; video compression stays well below it
MIN_CELLS = 6  # fewer changed cells than this is a compression artefact
# An area the size of one menu row has little room for artefacts, and a digit there changes only 2-5 cells.
SMALL_AREA_CELLS = 2_000
MIN_CELLS_SMALL = 2
POLL_S = 0.06  # about every second frame at 30 fps: enough to see motion, half the work
NO_FRAMES_S = 0.5  # with nothing decoded for this long the stream has stopped, however still it looks
MOTION_WINDOW_S = 1.0


@dataclass(frozen=True)
class Region:
    """An area of the screen as fractions: left, top, right, bottom; (0, 0) is the top left corner."""

    left: float = 0.0
    top: float = 0.0
    right: float = 1.0
    bottom: float = 1.0

    @classmethod
    def parse(cls, raw: Sequence[float] | None) -> Region | None:
        if raw is None:
            return None
        if isinstance(raw, str) or not isinstance(raw, Sequence) or len(raw) != 4:
            raise ValueError("region must be four numbers [left, top, right, bottom]")
        if any(isinstance(v, bool) or not isinstance(v, int | float) or not math.isfinite(v) for v in raw):
            raise ValueError("region must be four numbers [left, top, right, bottom]")
        left, top, right, bottom = map(float, raw)
        if max(left, top, right, bottom) > 1 or min(left, top, right, bottom) < 0:
            raise ValueError(
                f"region {list(raw)} is outside the screen: values are fractions 0..1, not pixels "
                "(x / picture width, y / picture height)"
            )
        if left >= right or top >= bottom:
            raise ValueError(f"region {list(raw)} is empty: it needs left < right and top < bottom")
        return cls(left, top, right, bottom)

    def pixels(self, width: int, height: int) -> tuple[int, int, int, int]:
        """The covering pixel box: rounded outwards, so nothing the caller asked for is cut off."""
        # the epsilon keeps 0.7 * 1280 = 896.0000000000001 from growing the box by a pixel
        x0, y0 = math.floor(self.left * width + 1e-6), math.floor(self.top * height + 1e-6)
        x1, y1 = math.ceil(self.right * width - 1e-6), math.ceil(self.bottom * height - 1e-6)
        if x1 - x0 < MIN_REGION_PX or y1 - y0 < MIN_REGION_PX:
            raise ValueError(
                f"region is {x1 - x0}x{y1 - y0} px on this {width}x{height} stream; "
                f"the smallest is {MIN_REGION_PX}x{MIN_REGION_PX}"
            )
        return x0, y0, x1, y1

    def as_list(self) -> list[float]:
        return [round(v, 3) for v in (self.left, self.top, self.right, self.bottom)]


FULL = Region()


def crop(rgb: np.ndarray, region: Region | None) -> np.ndarray:
    if region is None:
        return rgb
    height, width = rgb.shape[:2]
    x0, y0, x1, y1 = region.pixels(width, height)
    return rgb[y0:y1, x0:x1]


# --- change ----------------------------------------------------------------
@dataclass(frozen=True)
class Look:
    """One frame reduced to the average colour of each cell; cheap to keep and to compare."""

    cells: np.ndarray  # rows x columns x 3, int16
    region: Region
    ts: float


@dataclass(frozen=True)
class Difference:
    cells: int
    area: Region | None  # where on the full screen the changed cells are

    @property
    def changed(self) -> bool:
        return self.area is not None


def look(frame: Frame, region: Region | None = None) -> Look:
    pixels = crop(frame.rgb, region)
    height, width = pixels.shape[:2]
    cell = max(MIN_CELL_PX, math.ceil(width / GRID[0]), math.ceil(height / GRID[1]))
    small = Image.fromarray(np.ascontiguousarray(pixels)).reduce(cell)
    return Look(np.asarray(small, dtype=np.int16), region or FULL, frame.ts)


def moved_cells(a: Look, b: Look) -> np.ndarray:
    if a.cells.shape != b.cells.shape:  # the stream came back with another resolution
        return np.ones(b.cells.shape[:2], dtype=bool)
    # the strongest colour channel, not brightness: a highlight may differ from the text in hue only
    return np.abs(a.cells - b.cells).max(axis=2) > CELL_DELTA


def summarize(moved: np.ndarray, region: Region) -> Difference:
    count = int(moved.sum())
    if count < (MIN_CELLS_SMALL if moved.size <= SMALL_AREA_CELLS else MIN_CELLS):
        return Difference(count, None)
    rows, cols = np.flatnonzero(moved.any(axis=1)), np.flatnonzero(moved.any(axis=0))
    width, height = region.right - region.left, region.bottom - region.top
    return Difference(
        count,
        Region(
            region.left + width * int(cols[0]) / moved.shape[1],
            region.top + height * int(rows[0]) / moved.shape[0],
            region.left + width * (int(cols[-1]) + 1) / moved.shape[1],
            region.top + height * (int(rows[-1]) + 1) / moved.shape[0],
        ),
    )


def difference(a: Look, b: Look) -> Difference:
    return summarize(moved_cells(a, b), b.region)


# --- stillness -------------------------------------------------------------
@dataclass(frozen=True)
class Stability:
    """`outcome`:
    stable - all frames sampled over the asked time showed the same picture;
    moving - time ran out while `moving_area` kept changing;
    timeout - nothing moved, but time ran out before the picture had been still long enough;
    no_frames - the stream delivered nothing new, so nothing is known about the screen;
    disconnected - the session ended while waiting."""

    outcome: str
    waited_ms: int
    stable_ms: int  # how long the picture had been unchanged, by frame timestamps
    frames: int  # frames that were actually compared
    moving_area: Region | None = None  # what moved during the last second

    def as_dict(self) -> dict:
        return {
            "outcome": self.outcome,
            "waited_ms": self.waited_ms,
            "stable_ms": self.stable_ms,
            "frames": self.frames,
            "moving_area": self.moving_area.as_list() if self.moving_area else None,
        }


class Watcher:
    """Follows the newest frame. `alive` is False once the session the caller started in is gone."""

    def __init__(self, latest: Callable[[], Frame | None], alive: Callable[[], bool] = lambda: True) -> None:
        self._latest = latest
        self._alive = alive

    def frame(self) -> Frame | None:
        return self._latest() if self._alive() else None

    async def look(self, region: Region | None = None) -> Look | None:
        frame = self.frame()
        return None if frame is None else await asyncio.to_thread(look, frame, region)

    async def stream_stopped(self) -> bool:
        """An old frame alone may mean that this computer was too busy to fetch a newer one: look twice."""
        for attempt in range(2):
            frame = self.frame()
            if frame is None or time.monotonic() - frame.ts <= NO_FRAMES_S:
                return False
            if attempt == 0:
                await asyncio.sleep(POLL_S)
        return True

    async def until_changed(
        self, before: Look, region: Region | None, deadline: float, after: float = 0.0
    ) -> Difference | None:
        """The first difference that two frames in a row confirm, among frames decoded later than `after`;
        None when the deadline passes or the session ends."""
        seen, confirmed = max(before.ts, after), False
        while time.monotonic() < deadline and self._alive():
            frame = self._latest()
            if frame is not None and frame.ts > seen:
                seen = frame.ts
                diff = difference(before, await asyncio.to_thread(look, frame, region))
                if diff.changed and confirmed:
                    return diff
                confirmed = diff.changed
            await asyncio.sleep(POLL_S)
        return None

    async def until_stable(
        self, region: Region | None, stable_ms: int, deadline: float, min_frames: int = 3, after: float = 0.0
    ) -> Stability:
        """Wait until all frames sampled over `stable_ms` show the same picture.

        Time is counted between frame timestamps, so a frozen stream never looks like a still screen.
        Frames are compared with the first one of the still period, not with the previous one: a slow
        fade would otherwise pass as no change at all.
        """
        started = time.monotonic()
        anchor: Look | None = None
        last_ts, compared, streak = after, 0, 0
        motion: deque[tuple[float, np.ndarray]] = deque()

        def result(outcome: str, area: Region | None = None) -> Stability:
            still = 0 if anchor is None else round((last_ts - anchor.ts) * 1000)
            return Stability(outcome, round((time.monotonic() - started) * 1000), still, compared, area)

        while True:
            frame = self.frame()
            if frame is None:
                return result("disconnected")
            if frame.ts > last_ts and time.monotonic() - frame.ts < NO_FRAMES_S:
                current = await asyncio.to_thread(look, frame, region)
                gap = compared > 0 and frame.ts - last_ts > NO_FRAMES_S
                last_ts, compared = frame.ts, compared + 1
                if gap:  # nobody saw what happened meanwhile, so the still period starts anew
                    anchor = None
                moved = None if anchor is None else moved_cells(anchor, current)
                if moved is None or summarize(moved, current.region).changed:
                    if moved is not None:
                        motion.append((frame.ts, moved))
                        while frame.ts - motion[0][0] > MOTION_WINDOW_S:
                            motion.popleft()
                    anchor, streak = current, 1
                else:
                    streak += 1
                    if streak >= min_frames and (frame.ts - anchor.ts) * 1000 >= stable_ms:
                        return result("stable")
            if time.monotonic() >= deadline:
                break
            await asyncio.sleep(POLL_S)

        # the newest frame decides, not the last compared one: a comparison can take long on a busy computer
        if compared == 0 or await self.stream_stopped():
            return result("no_frames")
        if self.frame() is None:
            return result("disconnected")
        recent = [m for ts, m in motion if last_ts - ts <= MOTION_WINDOW_S and m.shape == motion[-1][1].shape]
        area = summarize(np.logical_or.reduce(recent), region or FULL).area if recent else None
        return result("moving" if area else "timeout", area)
