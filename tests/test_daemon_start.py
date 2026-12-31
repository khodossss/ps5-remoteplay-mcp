"""What a computer that is not linked is told, and how the server introduces itself."""

import pytest
from mcp import Client

from ps5_remoteplay_mcp import access
from ps5_remoteplay_mcp.backend.base import ConsoleState, Status
from ps5_remoteplay_mcp.client import DaemonClient, DaemonError
from ps5_remoteplay_mcp.mcp_server import build_server
from ps5_remoteplay_mcp.outcome import Outcome


async def test_input_on_a_computer_that_is_not_linked_points_to_setup(cfg, daemon, fake):
    async def status():
        return Status(ConsoleState.NOT_SET_UP, False)

    fake.status = status
    fake.connected = False
    daemon.state = "not_set_up"
    client = DaemonClient(cfg, autostart=False)
    with pytest.raises(DaemonError, match="setup") as refused:
        await client.input("press", button="cross")
    await client.aclose()
    assert refused.value.outcome is Outcome.NOT_SENT and fake.idle


async def test_the_server_reports_its_version(cfg):
    async with Client(build_server(cfg)) as session:
        assert session.server_info.version == access.app_version()
