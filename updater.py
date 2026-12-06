"""Install verified releases from a folder controlled by the operator."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from base64 import b64encode

EXE_NAME = "NeoHeartSEO.exe"


def version_tuple(value):
    if not isinstance(value, str) or not re.fullmatch(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)", value):
        raise ValueError("更新情報のバージョンが不正です。")
    return tuple(map(int, value.split(".")))


def file_hash(path):
    with open(path, "rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def stage_update(folder, current, executable):
    folder = Path(folder)
    manifest_path = folder / "release.json"
    if not manifest_path.is_file():
        return None
    with manifest_path.open(encoding="utf-8-sig") as stream:
        release = json.loads(stream.read(8192))
    if not isinstance(release, dict):
        raise ValueError("更新情報の形式が不正です。")
    version = release.get("version")
    if version_tuple(version) <= version_tuple(current):
        return None
    checksum = release.get("executable_sha256")
    commit = release.get("git_commit")
    if (not isinstance(checksum, str) or not re.fullmatch("[0-9a-fA-F]{64}", checksum)
            or not isinstance(commit, str) or not re.fullmatch("[0-9a-fA-F]{40,64}", commit)):
        raise ValueError("更新情報のハッシュまたはGitコミットが不正です。")

    # The staged executable shares the installation volume for atomic replacement.
    with tempfile.NamedTemporaryFile(prefix=".neoheart-update-", suffix=".tmp", dir=Path(executable).parent,
                                     delete=False) as output:
        staged = Path(output.name)
    try:
        shutil.copyfile(folder / EXE_NAME, staged)
        if file_hash(staged) != checksum.lower():
            raise ValueError("更新ファイルを照合できません。次回起動時に再確認します。")
        return version, staged, checksum.lower()
    except Exception:
        staged.unlink(missing_ok=True)
        raise


INSTALL_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
$state = ConvertFrom-Json ([Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('__STATE__')))
$previous = $state.exe + '.previous'
$log = $state.exe + '.update-error.log'
$lock = $null
$replaced = $false
$env:PYINSTALLER_RESET_ENVIRONMENT = '1'
function Get-Sha256($path) {
    $algorithm = [Security.Cryptography.SHA256]::Create()
    try {
        $stream = [IO.File]::OpenRead($path)
        try {
            return [BitConverter]::ToString($algorithm.ComputeHash($stream)).Replace('-', '')
        } finally { $stream.Dispose() }
    } finally { $algorithm.Dispose() }
}
function Start-NeoHeart($arguments) {
    $info = New-Object Diagnostics.ProcessStartInfo
    $info.FileName = $state.exe
    $info.Arguments = $arguments
    $info.WorkingDirectory = $state.working_directory
    $info.UseShellExecute = $false
    $process = [Diagnostics.Process]::Start($info)
    $process.Dispose()
}
try {
    $lock = [IO.File]::Open(($state.exe + '.update-lock'), 'OpenOrCreate', 'ReadWrite', 'None')
    try {
        $running = [Diagnostics.Process]::GetProcessById($state.pid)
        try { [void]$running.WaitForExit(20000) } finally { $running.Dispose() }
    } catch [ArgumentException] {}
    if ((Get-Sha256 $state.staged) -ne $state.checksum) {
        throw 'Staged file checksum changed.'
    }
    if ((Get-Sha256 $state.exe) -ne $state.previous_hash) {
        throw 'Installed executable changed during update.'
    }
    for ($attempt = 0; $attempt -lt 60; $attempt++) {
        try {
            [IO.File]::Replace($state.staged, $state.exe, $previous)
            $replaced = $true
            break
        } catch [IO.IOException] {
            if ($attempt -eq 59) { throw }
            Start-Sleep -Milliseconds 250
        }
    }
    Start-NeoHeart $state.args
    try { [IO.File]::Delete($log) } catch [IO.IOException] {}
} catch {
    [IO.File]::AppendAllText($log, ([DateTime]::Now.ToString('s') + ' ' + $_.Exception.Message + [Environment]::NewLine))
    if ($replaced) {
        [IO.File]::Replace($previous, $state.exe, $null)
    }
    if ($lock) {
        Start-NeoHeart ($state.args + ' --skip-update')
    }
} finally {
    if ($lock) { $lock.Dispose() }
    [IO.File]::Delete($state.staged)
}
"""


def install_after_exit(candidate, executable, data_directory):
    _, staged, checksum = candidate
    executable = Path(executable).resolve()
    # Force quotes, including when the path contains shell-sensitive characters.
    data_path = str(Path(data_directory).resolve())
    if data_path.endswith("\\"):
        data_path += "\\"
    state = dict(pid=os.getpid(), exe=str(executable), staged=str(staged), checksum=checksum,
                 previous_hash=file_hash(executable), args=f'--data-dir "{data_path}"',
                 working_directory=str(executable.parent))
    encoded_state = b64encode(json.dumps(state).encode()).decode("ascii")
    command = INSTALL_SCRIPT.replace("__STATE__", encoded_state)
    encoded_command = b64encode(command.encode("utf-16-le")).decode("ascii")
    powershell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    return subprocess.Popen([str(powershell), "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded_command],
                            creationflags=subprocess.CREATE_NO_WINDOW, close_fds=True)


def executable_path():
    return Path(sys.executable).resolve() if getattr(sys, "frozen", False) else None

