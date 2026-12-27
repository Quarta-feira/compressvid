"""Run the package manager after the Windows console launcher exits."""

import json
import os
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

# Keep URLs and paths out of PowerShell source, including quoted query strings.
_SCRIPT = """
$ErrorActionPreference = 'Stop'
$jobInfo = ConvertFrom-Json $env:COMPRESSVID_UPDATE
Remove-Item Env:COMPRESSVID_UPDATE
try {
    $process = Get-Process -Id $jobInfo.pid -ErrorAction SilentlyContinue
    if ($process -and !$process.WaitForExit(30000)) { throw $jobInfo.timeout }
    # The console launcher can outlive its Python child.
    $timer = [Diagnostics.Stopwatch]::StartNew()
    while ($true) {
        try {
            [IO.File]::Open($jobInfo.launcher, 'Open', 'Write', 'None').Dispose()
            break
        } catch [IO.IOException] {
            if ($_.Exception.InnerException -is [IO.FileNotFoundException]) { throw }
            if ($timer.ElapsedMilliseconds -ge 10000) { throw $jobInfo.timeout }
            Start-Sleep -Milliseconds 100
        }
    }
    $program, $arguments = $jobInfo.command
    & $program @arguments
    if ($LASTEXITCODE -ne 0) { throw ($jobInfo.failure -f $LASTEXITCODE) }
    Write-Host $jobInfo.success
} catch {
    [Console]::Error.WriteLine($_.Exception.Message)
    [Console]::Error.WriteLine($jobInfo.manual)
    exit 1
}
"""


def start_windows_update(
    command: list[str],
    messages: dict[str, str],
    spawn: Callable[..., object] = subprocess.Popen,
) -> None:
    """Hand off a pending update, e.g. start_windows_update(argv, messages)."""
    payload = dict(
        messages,
        command=command,
        pid=os.getpid(),
        launcher=str(Path(sys.argv[0]).absolute().with_suffix(".exe")),
    )
    powershell = Path(os.environ.get("SystemRoot", "C:/Windows")) / (
        "System32/WindowsPowerShell/v1.0/powershell.exe"
    )
    spawn(
        [str(powershell), "-NoProfile", "-NonInteractive", "-Command", _SCRIPT],
        env={**os.environ, "COMPRESSVID_UPDATE": json.dumps(payload)},
        stdin=subprocess.DEVNULL,
    )
