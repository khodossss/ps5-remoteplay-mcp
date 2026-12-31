"""Windows: start the daemon so that it does not end together with the MCP client.

A client may keep its servers in a job object that is closed with it. Codex does, and it grants
`CREATE_BREAKAWAY_FROM_JOB` without an error although the process stays inside; the daemon was then killed in
the middle of a hold, with no chance to let go. A process started through WMI is a child of a system service
and belongs to no job of the client.
"""

from __future__ import annotations

import ctypes
import logging
import os
import subprocess
from pathlib import Path

import psutil

_LOG = logging.getLogger(__name__)
LOG_FILE_ENV = "PS5_DAEMON_LOG_FILE"  # WMI passes no handles on, so the daemon opens the log itself
TIED_ENV = "PS5_DAEMON_TIED"  # set for a daemon that could not leave the client's job
WMI_TIMEOUT_S = 20
DETACHED_PROCESS = 0x00000008

# CreateFlags 8 is DETACHED_PROCESS. The command and the settings travel in this process's environment, not on
# a command line others can read.
_SCRIPT = """
$ErrorActionPreference = 'Stop'
$command = $env:PS5_WMI_COMMAND; $folder = $env:PS5_WMI_FOLDER
Remove-Item env:PS5_WMI_COMMAND, env:PS5_WMI_FOLDER
$variables = @(Get-ChildItem env: | ForEach-Object { $_.Name + '=' + $_.Value })
$startup = New-CimInstance -ClassName Win32_ProcessStartup -ClientOnly -Property @{
  CreateFlags = [uint32]8; ShowWindow = [uint16]0; EnvironmentVariables = [string[]]$variables }
$started = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{
  CommandLine = $command; CurrentDirectory = $folder; ProcessStartupInformation = $startup }
Write-Output "$($started.ReturnValue) $($started.ProcessId)"
"""


class WmiProcess:
    """The part of `subprocess.Popen` that the client uses, for a process that is not our child."""

    def __init__(self, pid: int) -> None:
        self.pid = pid
        try:
            self._process: psutil.Process | None = psutil.Process(pid)  # remembers the start time too
        except psutil.NoSuchProcess:
            self._process = None

    def poll(self) -> int | None:
        return None if self._process is not None and self._process.is_running() else 1

    def kill(self) -> None:
        if self._process is not None:
            try:
                self._process.kill()
            except psutil.NoSuchProcess:
                pass


def in_job(process: subprocess.Popen) -> bool:
    """Is it still in some job? Whether that job ends with the client cannot be asked from outside, so any
    job counts. True when Windows does not say."""
    result = ctypes.c_int(1)
    handle = ctypes.c_void_p(int(process._handle))
    ctypes.windll.kernel32.IsProcessInJob(handle, None, ctypes.byref(result))
    return bool(result.value)


def start_with_wmi(cmd: list[str], env: dict[str, str], folder: Path, log: Path) -> WmiProcess:
    """Raises OSError when WMI or PowerShell is missing, blocked by a policy or too slow."""
    powershell = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0"
    try:
        done = subprocess.run(
            [str(powershell / "powershell.exe"), "-NoProfile", "-NonInteractive", "-Command", _SCRIPT],
            env={
                **env,
                LOG_FILE_ENV: str(log),
                "PS5_WMI_COMMAND": subprocess.list2cmdline(cmd),
                "PS5_WMI_FOLDER": str(folder),
            },
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=WMI_TIMEOUT_S,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    except subprocess.TimeoutExpired as err:
        raise OSError(f"WMI did not start the daemon within {WMI_TIMEOUT_S} s") from err
    code, _, pid = done.stdout.strip().partition(" ")
    if code != "0" or not pid.isdigit():
        raise OSError(f"WMI refused to start the daemon: {(done.stdout + done.stderr).strip()[:300]}")
    return WmiProcess(int(pid))


def start(cmd: list[str], env: dict[str, str], folder: Path, log: Path) -> subprocess.Popen | WmiProcess:
    detached = DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP

    def plain(flags: int, extra: dict[str, str]) -> subprocess.Popen:
        with open(log, "ab") as out:
            return subprocess.Popen(
                cmd,
                creationflags=flags,
                stdin=subprocess.DEVNULL,
                stdout=out,
                stderr=out,
                close_fds=True,
                env={**env, **extra},
            )

    try:
        process = plain(detached | subprocess.CREATE_BREAKAWAY_FROM_JOB, {})
        if not in_job(process):
            return process
        process.kill()  # it has only begun to load; its successor must find the port free
        process.wait(5)
    except (OSError, subprocess.TimeoutExpired) as err:  # the job says no to breaking away
        _LOG.info("the daemon cannot leave the client's job directly: %s", err)
    try:
        return start_with_wmi(cmd, env, folder, log)
    except OSError as err:
        _LOG.warning("the daemon stays in the client's job and may end together with it: %s", err)
        return plain(detached, {TIED_ENV: "1"})
