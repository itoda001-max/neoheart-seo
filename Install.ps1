$ErrorActionPreference = 'Stop'
$source = Join-Path $PSScriptRoot 'NeoHeartSEO.exe'
if (!(Test-Path -LiteralPath $source -PathType Leaf)) { throw 'NeoHeartSEO.exe が同じフォルダーに必要です。' }
$folder = Join-Path $env:LOCALAPPDATA 'Programs\NeoHeartSEO'
$destination = Join-Path $folder 'NeoHeartSEO.exe'
New-Item -ItemType Directory -Path $folder -Force | Out-Null
Copy-Item -LiteralPath $source -Destination $destination -Force
$programs = [Environment]::GetFolderPath('Programs')
$link = (New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $programs 'NeoHeart SEO.lnk'))
$link.TargetPath = $destination
$link.WorkingDirectory = $folder
$link.Save()
Write-Output $destination

