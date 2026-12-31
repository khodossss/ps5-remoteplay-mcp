"""Areas, change and rest on synthetic screens, without a daemon."""

import asyncio
import time

import numpy as np
import pytest
from PIL import Image, ImageDraw

from ps5_remoteplay_mcp import perception as p
from ps5_remoteplay_mcp.backend import Button, Frame

from . import screens

pytestmark = pytest.mark.usefixtures("virtual_time")
MENU = p.Region.parse(screens.MENU)


def frame(rgb: np.ndarray, ts: float = 0.0) -> Frame:
    return Frame(rgb, 1, ts)


def diff(a: np.ndarray, b: np.ndarray, region: p.Region | None = None) -> p.Difference:
    return p.difference(p.look(frame(a), region), p.look(frame(b), region))


# --- areas -------------------------------------------------------------------
@pytest.mark.parametrize("size", [(640, 360), (960, 540), (1280, 720), (1920, 1080)])
def test_same_fractions_mean_the_same_place_at_every_resolution(size):
    x0, y0, x1, y1 = p.Region.parse([0.25, 0.5, 0.75, 1]).pixels(*size)
    assert (x0, y0, x1, y1) == (size[0] // 4, size[1] // 2, size[0] * 3 // 4, size[1])


def test_area_is_rounded_outwards_and_stays_on_the_screen():
    assert p.Region.parse([0.0001, 0.0001, 0.9999, 0.9999]).pixels(1280, 720) == (0, 0, 1280, 720)
    assert p.Region.parse([0.1, 0.1, 0.7, 0.7]).pixels(1280, 720) == (128, 72, 896, 504)


@pytest.mark.parametrize(
    "raw,why",
    [
        ([100, 50, 600, 400], "not pixels"),
        ([-0.1, 0, 0.5, 0.5], "outside the screen"),
        ([0.5, 0, 0.5, 1], "empty"),
        ([0.6, 0, 0.5, 1], "left < right"),
        ([0, 0, 1], "four numbers"),
        ("0,0,1,1", "four numbers"),
        ([0, 0, float("nan"), 1], "four numbers"),
        ([0, 0, True, 1], "four numbers"),
        ([0, 0, "1", 1], "four numbers"),
    ],
)
def test_bad_areas_are_explained(raw, why):
    with pytest.raises(ValueError, match=why):
        p.Region.parse(raw)


def test_too_small_an_area_names_its_size():
    with pytest.raises(ValueError, match="13x8 px on this 1280x720 stream"):
        p.Region.parse([0.5, 0.5, 0.51, 0.51]).pixels(1280, 720)


# --- change ------------------------------------------------------------------
@pytest.mark.parametrize("style", ["outline", "fill", "hue", "faint"])
def test_moved_selection_is_seen_and_located(style):
    d = diff(screens.menu(2, 0, style), screens.menu(3, 0, style))
    assert d.changed
    assert 0.03 < d.area.left < 0.08 and 0.3 < d.area.top < 0.36 and d.area.bottom < 0.55


def test_area_ignores_the_backdrop_and_reports_full_screen_coordinates():
    still = screens.menu(0)
    a, b = screens.with_backdrop(still, 0.0), screens.with_backdrop(still, 0.6)
    assert diff(a, b).area.left > 0.5
    assert not diff(a, b, MENU).changed
    moved = diff(a, screens.with_backdrop(screens.menu(1), 0.6), MENU)
    assert MENU.left <= moved.area.left and moved.area.right <= MENU.right


def test_noise_is_not_a_change():
    rng = np.random.default_rng(0)
    base = screens.menu(0).astype(np.int16)
    noisy = [np.clip(base + rng.normal(0, 6, base.shape), 0, 255).astype(np.uint8) for _ in range(2)]
    assert not diff(*noisy).changed and not diff(*noisy, MENU).changed


def test_another_resolution_counts_as_changed():
    assert diff(np.zeros((720, 1280, 3), np.uint8), np.zeros((360, 1000, 3), np.uint8)).changed


# --- rest --------------------------------------------------------------------
async def stable(backend, region=None, stable_ms=300, timeout_s=1.5, alive=lambda: True) -> p.Stability:
    watcher = p.Watcher(backend.latest_frame, alive)
    return await watcher.until_stable(region, stable_ms, time.monotonic() + timeout_s)


@pytest.fixture
async def make():
    async def start(**kwargs) -> screens.MenuBackend:
        backend = screens.MenuBackend(**kwargs)
        await backend.connect()
        return backend

    return start


async def test_still_screen_is_stable(make):
    s = await stable(await make())
    assert s.outcome == "stable" and s.stable_ms >= 300 and s.frames >= 3


async def test_live_backdrop_is_moving_and_located(make):
    backend = await make(backdrop=True)
    s = await stable(backend)
    assert s.outcome == "moving" and s.moving_area.left > 0.5
    assert (await stable(backend, MENU)).outcome == "stable"


async def test_loading_indicator_keeps_the_screen_moving(make):
    s = await stable(await make(spinner=True))
    assert s.outcome == "moving" and s.moving_area.left > 0.85 and s.moving_area.top > 0.8


async def test_waits_for_the_end_of_a_transition(make):
    backend = await make(fade_s=0.8, delay_s=0.0)
    await backend.set_buttons({Button.CROSS})
    s = await stable(backend, timeout_s=6)
    assert s.outcome == "stable" and s.waited_ms >= 900


async def test_slow_fade_is_not_stable():
    """Neighbouring frames look alike; only the comparison with the first one shows the fade."""
    start = time.monotonic()

    def fading() -> Frame:
        now = time.monotonic()
        return Frame(np.full((360, 640, 3), int(40 + (now - start) * 80) % 256, np.uint8), 1, now)

    s = await p.Watcher(fading).until_stable(None, 600, start + 1.5)
    assert s.outcome == "moving"


async def test_frozen_stream_is_not_stable(make):
    backend = await make()
    backend.freeze()
    s = await stable(backend, timeout_s=1.0)
    assert s.outcome == "no_frames" and s.stable_ms == 0


async def test_a_session_lost_at_the_very_end_is_not_a_timeout(make, monkeypatch):
    backend = await make()

    async def lost_meanwhile(fn, *args):
        await asyncio.sleep(1)
        await backend.disconnect()
        return fn(*args)

    monkeypatch.setattr(asyncio, "to_thread", lost_meanwhile)
    assert (await stable(backend, timeout_s=0.5)).outcome == "disconnected"


async def test_same_frame_served_again_is_not_evidence():
    one = Frame(screens.menu(0), 7, time.monotonic())
    s = await p.Watcher(lambda: one).until_stable(None, 200, time.monotonic() + 1.0)
    assert s.outcome == "no_frames"


async def test_a_slow_comparison_is_not_a_stopped_stream(make, monkeypatch):
    """Frames keep coming while one comparison takes longer than the limit for a stopped stream."""

    async def slow(fn, *args):
        await asyncio.sleep(p.NO_FRAMES_S + 0.2)
        return fn(*args)

    monkeypatch.setattr(asyncio, "to_thread", slow)
    assert (await stable(await make(backdrop=True))).outcome in ("moving", "timeout")
    frozen = await make()
    task = asyncio.create_task(stable(frozen))
    await asyncio.sleep(0.1)
    frozen.freeze()
    assert (await task).outcome == "no_frames"


async def test_a_gap_without_frames_starts_the_wait_anew():
    start, still = time.monotonic(), screens.menu(0)

    def latest() -> Frame:  # frames for 0.2 s, nothing for 0.8 s, then frames again
        now = time.monotonic()
        return Frame(still, 1, now if not 0.2 < now - start < 1.0 else start + 0.2)

    s = await p.Watcher(latest).until_stable(None, 400, start + 4)
    assert s.outcome == "stable" and s.waited_ms >= 1_300 and s.stable_ms < 900


async def test_too_little_time_is_a_timeout(make):
    s = await stable(await make(), stable_ms=5_000, timeout_s=0.6)
    assert s.outcome == "timeout" and s.moving_area is None


@pytest.mark.parametrize("how", ["no frame", "new session"])
async def test_lost_session_ends_the_wait(make, how):
    backend, gone = await make(backdrop=True), asyncio.Event()
    task = asyncio.create_task(stable(backend, timeout_s=10, alive=lambda: not gone.is_set()))
    await asyncio.sleep(0.2)
    if how == "no frame":
        await backend.disconnect()
    else:
        gone.set()
    assert (await asyncio.wait_for(task, 6)).outcome == "disconnected"


async def test_wait_can_be_cancelled(make):
    task = asyncio.create_task(stable(await make(backdrop=True), timeout_s=30))
    await asyncio.sleep(0.2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, 10)


async def test_one_odd_frame_is_not_a_change():
    still, odd = screens.menu(0), screens.menu(0, 3)
    shown = [still, odd] + [still] * 200

    def latest() -> Frame:
        return Frame(shown.pop(0), 1, time.monotonic())

    watcher = p.Watcher(latest)
    base = p.look(Frame(still, 1, 0.0))
    assert await watcher.until_changed(base, None, time.monotonic() + 0.4) is None


def _value(text: str, moving: float | None = None) -> Frame:
    """A row with a number or a switch, over a still or moving scene."""
    img = Image.fromarray(screens.menu().copy())
    draw = ImageDraw.Draw(img)
    draw.rectangle((50, 100, 600, 156), fill=(24, 26, 34))
    draw.text((75, 112), "Traction control", fill=(225, 225, 225), font_size=22)
    draw.text((540, 112), text, fill=(225, 225, 225), font_size=22)
    rgb = np.asarray(img, dtype=np.uint8)
    return Frame(rgb if moving is None else screens.with_backdrop(rgb, moving), 1, 1.0)


@pytest.mark.parametrize(("old", "new"), [("5", "6"), ("3", "8"), ("49", "50"), ("Off", "On")])
@pytest.mark.parametrize("moving", [False, True])
def test_a_small_change_is_seen_in_its_own_row(old, new, moving):
    row = p.Region(0.04, 0.14, 0.47, 0.215)
    times = (0.0, 1.0) if moving else (None, None)
    a, b = (p.look(_value(text, t), row) for text, t in zip((old, new), times, strict=True))
    assert p.difference(a, b).changed
    assert not p.difference(a, p.look(_value(old, times[1]), row)).changed
