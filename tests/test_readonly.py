"""Read-only mode: refused where input is executed, not only hidden from the agent."""

import dataclasses

import pytest

from ps5_remoteplay_mcp import config, readonly
from ps5_remoteplay_mcp.backend import Button, ConsoleError, Side
from ps5_remoteplay_mcp.client import DaemonClient, DaemonError
from ps5_remoteplay_mcp.engine import InputEngine, Step


@pytest.mark.parametrize(
    "value,on",
    [(None, False), ("", False), ("0", False), ("off", False), ("1", True), ("true", True), ("ture", True)],
)
def test_a_typo_does_not_switch_the_protection_off(value, on):
    assert config.from_env({} if value is None else {"PS5_READ_ONLY": value}).read_only is on


STEPS = [
    {"op": "press", "button": "cross"},
    {"op": "hold", "button": "r2", "duration_ms": 10},
    {"op": "stick", "side": "left", "x": 1, "duration_ms": 10},
    {"op": "trigger", "side": "left", "value": 1, "duration_ms": 10},
]


@pytest.mark.parametrize("raw", STEPS, ids=lambda s: s["op"])
async def test_engine_cannot_press(fake, raw):
    await fake.connect()
    engine = InputEngine(readonly.ReadOnlyBackend(fake))
    with pytest.raises(ConsoleError, match="read-only"):
        await engine.run([Step.parse(raw)])
    assert {op for _, op, _ in fake.log} <= {"release_all"} and fake.idle


async def test_backend_refuses_whatever_is_not_listed(fake):
    guarded = readonly.ReadOnlyBackend(fake)
    await guarded.connect()
    assert guarded.latest_frame() is not None
    for name in ("set_buttons", "set_stick", "set_trigger", "wake", "standby", "added_next_year"):
        with pytest.raises(readonly.ReadOnlyError):
            getattr(guarded, name)


def test_api_allow_list_works_with_and_without_a_version_prefix():
    for prefix in ("", "/v2"):
        assert readonly.allows("GET", f"{prefix}/snapshot")
        for path in ("/input", "/wake", "/standby", "/latency", "/anything"):
            assert not readonly.allows("POST", prefix + path)
    assert not readonly.allows("POST", "/status")


async def test_client_refuses_a_daemon_that_accepts_input(cfg, daemon, fake):
    client = DaemonClient(dataclasses.replace(cfg, read_only=True), autostart=False)
    try:
        for call in (client.snapshot(), client.status(), client.input("press", button="cross")):
            with pytest.raises(DaemonError, match="read-only"):
                await call
    finally:
        await client.aclose()
    assert fake.log == []


async def test_human_gamepad_path_is_not_blocked(fake):
    """The gamepad bridge talks to the real backend; only the engine's view is restricted."""
    guarded = readonly.ReadOnlyBackend(fake)
    await fake.connect()
    await fake.set_stick(Side.LEFT, 0.5, 0)
    await fake.set_buttons({Button.CROSS})
    assert fake.pressed
    await guarded.release_all()
    assert fake.idle
