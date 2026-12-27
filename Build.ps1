$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$release = Get-Content -Raw -LiteralPath version.json | ConvertFrom-Json
$version = $release.version
$commit = git rev-parse --verify HEAD
if ($LASTEXITCODE -ne 0) { throw 'Build requires a committed Git revision.' }
if (git status --porcelain) { throw 'Commit source changes before building a versioned package.' }
python -m PyInstaller --noconfirm --onefile --windowed --name NeoHeartSEO --add-data 'version.json:.' app.py
if ($LASTEXITCODE -ne 0) { throw 'PyInstaller failed.' }
$stage = Join-Path $PSScriptRoot "dist\NeoHeartSEO-$version"
New-Item -ItemType Directory -Path $stage -Force | Out-Null
Copy-Item -LiteralPath 'dist\NeoHeartSEO.exe','Install.ps1','packaging\Install.cmd','packaging\START-HERE.txt' -Destination $stage -Force
# Ship the documents as .txt with a byte order mark and CRLF so that Notepad on Japanese Windows shows them correctly.
foreach ($name in 'README', 'CHANGELOG') {
    $text = [IO.File]::ReadAllText((Join-Path $PSScriptRoot "$name.md")) -replace "`r?`n", "`r`n"
    [IO.File]::WriteAllText((Join-Path $stage "$name.txt"), $text, (New-Object Text.UTF8Encoding $true))
}
$exe = Join-Path $stage 'NeoHeartSEO.exe'
$hash = (Get-FileHash -LiteralPath $exe -Algorithm SHA256).Hash
$manifest = [ordered]@{ version = $version; git_commit = $commit; executable_sha256 = $hash; update_url = $release.update_url }
$manifest | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $stage 'release.json') -Encoding utf8
$zip = "$stage-win-x64.zip"
Compress-Archive -Path (Join-Path $stage '*') -DestinationPath $zip -Force
(Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash | Set-Content -LiteralPath "$zip.sha256"
$feed = Join-Path $PSScriptRoot "dist\update-feed-$version\neoheart-seo\updates"
$versionFolder = Join-Path $feed $version
New-Item -ItemType Directory -Path $versionFolder -Force | Out-Null
Copy-Item -LiteralPath $exe -Destination $versionFolder -Force
Copy-Item -LiteralPath (Join-Path $stage 'release.json') -Destination $feed -Force
$feedZip = Join-Path $PSScriptRoot "dist\NeoHeartSEO-$version-update-server.zip"
$feedRoot = Split-Path -Parent (Split-Path -Parent $feed)
Copy-Item -LiteralPath 'packaging\Check-Update.cmd','packaging\Check-Update.ps1','packaging\HOW-TO-UPLOAD.txt' -Destination $feedRoot -Force
Compress-Archive -Path (Join-Path $feedRoot '*') -DestinationPath $feedZip -Force
Write-Output $zip
Write-Output $feedZip

