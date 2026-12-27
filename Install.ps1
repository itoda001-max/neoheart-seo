$ErrorActionPreference = 'Stop'
$source = Join-Path $PSScriptRoot 'NeoHeartSEO.exe'
if (!(Test-Path -LiteralPath $source -PathType Leaf)) { throw 'NeoHeartSEO.exe が同じフォルダーに必要です。ZIPを「すべて展開」してから実行してください。' }
$folder = Join-Path $env:LOCALAPPDATA 'Programs\NeoHeartSEO'
$destination = Join-Path $folder 'NeoHeartSEO.exe'
New-Item -ItemType Directory -Path $folder -Force | Out-Null
try {
    Copy-Item -LiteralPath $source -Destination $destination -Force
} catch [IO.IOException] {
    throw 'NeoHeart SEOを上書きできません。起動中のNeoHeart SEOを閉じてから、もう一度実行してください。'
}
$programs = [Environment]::GetFolderPath('Programs')
$link = (New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $programs 'NeoHeart SEO.lnk'))
$link.TargetPath = $destination
$link.WorkingDirectory = $folder
$link.Save()
Write-Output 'インストールしました。スタートメニューの「NeoHeart SEO」から起動できます。'
Write-Output $destination
