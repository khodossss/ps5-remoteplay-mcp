"""Areas, watching and waiting through the daemon and the MCP tools."""

import asyncio
import io
import re

import pytest
from PIL import Image

from ps5_remoteplay_mcp.client import DaemonClient, DaemonError

from .conftest import wait_until
from .screens import MENU, MenuBackend
from .test_daemon_mcp import _image, _text, mcp_session


@pytest.fixture
def fake(request) -> MenuBackend:
    return MenuBackend(**getattr(request, "param", {}))


@pytest.fixture
async def client(cfg, daemon):
    c = DaemonClient(cfg, autostart=False)
    yield c
    await c.aclose()


def scene(**kwargs):
    return pytest.mark.parametrize("fake", [kwargs], indirect=True, ids=[str(kwargs)])


def size(jpeg: bytes) -> tuple[int, int]:
    return Image.open(io.BytesIO(jpeg)).size


# --- snapshot(region) ----------------------------------------------------------
async def test_region_keeps_stream_pixels_and_proportions(client):
    snap = await client.snapshot(region=[0.25, 0.5, 0.75, 1])
    assert size(snap.jpeg) == (640, 360) == snap.source
    small = await client.snapshot(max_width=320, region=[0.25, 0.5, 0.75, 1])
    assert size(small.jpeg) == (320, 180) and small.source == (640, 360)
    assert "scaled down from 640x360" in small.describe() and "scaled" not in snap.describe()


async def test_snapshot_without_region_is_as_before(client):
    snap = await client.snapshot()
    assert size(snap.jpeg) == (1024, 576) and snap.region is None


async def test_mcp_region_errors_reach_the_agent(cfg, daemon):
    async with mcp_session(cfg) as mcp:
        _image(await mcp.call_tool("snapshot", {"region": [0, 0, 0.5, 0.5]}))
        for region, why in (
            ([100, 50, 600, 400], "not pixels"),
            ([0, 0, 0.001, 1], "smallest is"),
            ([0, 0, 1], "four"),
        ):
            result = await mcp.call_tool("snapshot", {"region": region})
            assert result.is_error and why in _text(result)


# --- screen_changed, watch -------------------------------------------------------
@scene(backdrop=True, lost=(1,))
async def test_lost_press_over_a_live_backdrop(client, fake):
    blind = await client.input("press", button="down", snapshot_after_ms=3_000)
    assert blind.screen_changed is True  # the backdrop moved: true, but worthless
    assert any("still moving in" in w for w in blind.warnings)
    fake.lost = (2,)
    watched = await client.input("press", button="down", snapshot_after_ms=3_000, watch=MENU)
    assert watched.screen_changed is False and watched.warnings == [] and fake.idle


@scene(backdrop=True)
async def test_effective_press_over_a_live_backdrop(client, fake):
    snap = await client.input("press", button="down", snapshot_after_ms=5_000, until_change=True, watch=MENU)
    assert fake.focus == 1 and snap.screen_changed is True
    assert snap.changed_area[0] >= MENU[0] and snap.changed_area[2] <= MENU[2]


@scene(delay_s=0.25)
async def test_the_effect_itself_is_not_called_background(client):
    snap = await client.input("press", button="down", snapshot_after_ms=350)
    assert snap.warnings == []


async def test_until_stable_needs_room_to_work(client, fake):
    with pytest.raises(DaemonError, match="at least 1500"):
        await client.input("press", button="down", snapshot_after_ms=300, until_stable=True)
    assert fake.presses == 0


@pytest.mark.parametrize("extra", [{"watch": [0, 0, 1, 1]}, {"until_stable": True}])
async def test_watching_without_a_snapshot_is_refused_before_the_input(client, fake, extra):
    with pytest.raises(DaemonError, match="need snapshot_after_ms"):
        await client.input("press", button="down", **extra)
    assert fake.presses == 0


@pytest.mark.parametrize("watch", [[0, 0, 0.001, 1], [0, 0, 640, 360]])
async def test_bad_watch_is_refused_before_the_input(client, fake, watch):
    with pytest.raises(DaemonError, match="region"):
        await client.input("press", button="down", snapshot_after_ms=100, watch=watch)
    assert fake.presses == 0


# --- until_stable, wait_stable -----------------------------------------------------
@scene(fade_s=0.7)
async def test_input_until_stable_sees_the_finished_transition(client, fake):
    snap = await client.input("press", button="cross", snapshot_after_ms=8_000, until_stable=True)
    assert snap.stability["outcome"] == "stable" and snap.screen_changed is True
    assert snap.stability["stable_ms"] >= 400 and "stability=stable" in snap.describe()


@scene(lost=(1,))
async def test_input_without_effect_returns_early(client):
    snap = await asyncio.wait_for(
        client.input("press", button="cross", snapshot_after_ms=10_000, until_stable=True), 8
    )
    assert snap.screen_changed is False and snap.stability["outcome"] == "stable"


@scene(spinner=True)
async def test_mcp_wait_stable_names_the_loading_indicator(cfg, daemon, fake):
    async with mcp_session(cfg) as mcp:
        moving = await mcp.call_tool("wait_stable", {"timeout_ms": 3_000})
        _image(moving)
        area = re.search(r"still changing in \[([\d.]+), ([\d.]+)", _text(moving))
        assert float(area[1]) > 0.85 and float(area[2]) > 0.8
        assert "stability=stable" in _text(await mcp.call_tool("wait_stable", {"watch": MENU}))
    assert fake.log == []  # waiting never sends anything


async def test_wait_stable_on_a_frozen_stream(client, fake):
    fake.freeze()
    stability, snap = await client.wait_stable(timeout_ms=900)
    assert stability["outcome"] == "no_frames" and snap is not None


async def test_wait_stable_keeps_to_its_timeout_when_the_stream_stalls(client, daemon, fake):
    fake.freeze()
    stability, snap = await asyncio.wait_for(client.wait_stable(timeout_ms=3_500), 15)
    assert daemon.state == "stalled" and stability["outcome"] == "no_frames" and snap is not None


async def test_wait_stable_in_rest_mode_names_the_reason(client, daemon, fake):
    await client.standby()
    await wait_until(lambda: daemon.state == "standby")
    with pytest.raises(DaemonError, match="standby"):
        await client.wait_stable(timeout_ms=500)


async def test_wait_stable_on_a_lost_session(client, daemon, fake):
    fake.backdrop = True
    before = daemon.last_call
    task = asyncio.create_task(client.wait_stable(timeout_ms=20_000))
    await wait_until(lambda: daemon.last_call > before)
    await asyncio.sleep(0.4)
    fake.awake = False
    await fake.disconnect()
    stability, snap = await asyncio.wait_for(task, 12)
    assert stability["outcome"] == "disconnected" and snap is None
