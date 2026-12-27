# Verify the finished ZIP files the way a user handles them. Runs in CI under Windows PowerShell 5.1.
# It installs the app for the current user, so do not run it on a PC that uses NeoHeart SEO.
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$version = ([IO.File]::ReadAllText((Join-Path $root 'version.json')) | ConvertFrom-Json).version
$work = Join-Path ([IO.Path]::GetTempPath()) ('neoheart-package-' + [Guid]::NewGuid().ToString('N'))
$package = Join-Path $work 'package'
$server = Join-Path $work 'server'
Expand-Archive -LiteralPath (Join-Path $root "dist\NeoHeartSEO-$version-win-x64.zip") -DestinationPath $package
Expand-Archive -LiteralPath (Join-Path $root "dist\NeoHeartSEO-$version-update-server.zip") -DestinationPath $server

function Assert([bool]$condition, [string]$name) {
    if (!$condition) { throw "FAILED: $name" }
    Write-Output "ok: $name"
}

# Without a byte order mark, Japanese Windows opens these files as CP932 and shows garbage.
foreach ($file in Get-ChildItem $package, $server -Recurse -File -Include *.txt, *.ps1) {
    $head = [IO.File]::ReadAllBytes($file.FullName)[0..2]
    Assert (($head -join ',') -eq '239,187,191') "UTF-8 mark in $($file.Name)"
}
foreach ($file in Get-ChildItem $package, $server -Recurse -File -Filter *.ps1) {
    $errors = $null
    [void][Management.Automation.Language.Parser]::ParseFile($file.FullName, [ref]$null, [ref]$errors)
    Assert ($errors.Count -eq 0) "Windows PowerShell can parse $($file.Name)"
}

function Invoke-Script([string]$path) {
    # The scripts end with "pause"; closed input lets it continue.
    cmd.exe /d /c "`"$path`" < nul" | Out-Host
    return $LASTEXITCODE
}
Assert ((Invoke-Script (Join-Path $package 'Install.cmd')) -eq 0) 'Install.cmd succeeds'
$installed = Join-Path $env:LOCALAPPDATA 'Programs\NeoHeartSEO\NeoHeartSEO.exe'
Assert (Test-Path -LiteralPath $installed) 'the program is installed'
Assert (Test-Path -LiteralPath (Join-Path ([Environment]::GetFolderPath('Programs')) 'NeoHeart SEO.lnk')) 'the Start menu entry exists'

$data = Join-Path $work 'data'
$app = Start-Process -FilePath $installed -ArgumentList '--skip-update', '--data-dir', "`"$data`"" -PassThru
try {
    $title = ''
    for ($i = 0; $i -lt 60 -and $title -ne "NeoHeart SEO $version"; $i++) {
        Start-Sleep -Seconds 1
        # The one-file build shows its window from a child process.
        $title = Get-Process -Name NeoHeartSEO -ErrorAction SilentlyContinue |
            Where-Object MainWindowTitle | Select-Object -First 1 -ExpandProperty MainWindowTitle
    }
    Assert ($title -eq "NeoHeart SEO $version") "the window opens (title: $title)"
    Assert (Test-Path -LiteralPath (Join-Path $data 'seo.sqlite3')) 'the database is created'
} finally {
    Get-Process -Name NeoHeartSEO -ErrorAction SilentlyContinue | Stop-Process -Force
}

# Walk through the upload order against a local server.
$public = Join-Path $work 'public'
$updates = Join-Path $public 'neoheart-seo\updates'
New-Item -ItemType Directory -Path $updates -Force | Out-Null
$web = Start-Process -FilePath python -ArgumentList '-m', 'http.server', '8765', '--bind', '127.0.0.1' -WorkingDirectory $public -PassThru -WindowStyle Hidden
try {
    Start-Sleep -Seconds 3
    $check = Join-Path $server 'Check-Update.ps1'
    $source = Join-Path $server 'neoheart-seo\updates'
    function Invoke-Check {
        $lines = powershell.exe -NoProfile -ExecutionPolicy Bypass -File $check -UpdateUrl 'http://127.0.0.1:8765/neoheart-seo/updates/release.json'
        $lines | Out-Host
        return $LASTEXITCODE
    }
    Assert ((Invoke-Check) -eq 1) 'an empty server is reported'
    Copy-Item -LiteralPath (Join-Path $source $version) -Destination $updates -Recurse
    Assert ((Invoke-Check) -eq 1) 'a missing release.json is reported'
    Copy-Item -LiteralPath (Join-Path $source 'release.json') -Destination $updates
    Assert ((Invoke-Check) -eq 0) 'a complete upload is accepted'
    [IO.File]::AppendAllText((Join-Path $updates "$version\NeoHeartSEO.exe"), 'x')
    Assert ((Invoke-Check) -eq 1) 'a damaged program is reported'
} finally {
    Stop-Process -Id $web.Id -Force
}
exit 0
