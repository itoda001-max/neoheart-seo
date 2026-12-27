# Compare the update files in this folder with the ones on the public server. Read-only.
param([string]$UpdateUrl)
$ErrorActionPreference = 'Stop'
[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12

function Get-Sha256([IO.Stream]$stream) {
    $algorithm = [Security.Cryptography.SHA256]::Create()
    try { return [BitConverter]::ToString($algorithm.ComputeHash($stream)).Replace('-', '') }
    finally { $algorithm.Dispose() }
}

# The app refuses redirects, so a redirect has to count as a failure here too.
function Read-Server([string]$url, [scriptblock]$reader) {
    $request = [Net.WebRequest]::Create($url)
    $request.AllowAutoRedirect = $false
    $request.Timeout = 30000
    $request.Headers.Add('Cache-Control', 'no-cache')
    $response = $request.GetResponse()
    try {
        if ([int]$response.StatusCode -ne 200) { throw "HTTP $([int]$response.StatusCode)" }
        $stream = $response.GetResponseStream()
        try { return & $reader $stream } finally { $stream.Dispose() }
    } finally { $response.Dispose() }
}

$updates = Join-Path $PSScriptRoot 'neoheart-seo\updates'
$manifest = Join-Path $updates 'release.json'
if (!(Test-Path -LiteralPath $manifest)) { throw 'neoheart-seo フォルダーがありません。ZIPを「すべて展開」してから実行してください。' }
$local = [IO.File]::ReadAllText($manifest) | ConvertFrom-Json
if (!$UpdateUrl) { $UpdateUrl = $local.update_url }
$exeUrl = $UpdateUrl.Substring(0, $UpdateUrl.LastIndexOf('/') + 1) + $local.version + '/NeoHeartSEO.exe'

Write-Output "確認する版: $($local.version)"
$file = [IO.File]::OpenRead((Join-Path (Join-Path $updates $local.version) 'NeoHeartSEO.exe'))
try { $localHash = Get-Sha256 $file } finally { $file.Dispose() }
if ($localHash -ne $local.executable_sha256) {
    Write-Output '[NG] 手元の本体ファイルが壊れています。ZIPをダウンロードし直してください。'
    exit 1
}

Write-Output "本体を確認中: $exeUrl"
$exeProblem = ''
try {
    if ((Read-Server $exeUrl { param($s) Get-Sha256 $s }) -ne $local.executable_sha256) { $exeProblem = '内容が手元のファイルと違います' }
} catch { $exeProblem = $_.Exception.GetBaseException().Message }

Write-Output "更新情報を確認中: $UpdateUrl"
$published = $null
$manifestProblem = ''
try {
    $published = Read-Server $UpdateUrl { param($s) (New-Object IO.StreamReader($s, [Text.Encoding]::UTF8)).ReadToEnd() } | ConvertFrom-Json
} catch { $manifestProblem = $_.Exception.GetBaseException().Message }
$isPublished = $published -and $published.version -eq $local.version -and $published.executable_sha256 -eq $local.executable_sha256

Write-Output ''
if ($exeProblem) {
    Write-Output "[NG] サーバーの本体を確認できません（$exeProblem）。"
    Write-Output "次にすること: 「$($local.version)」フォルダーをサーバーの neoheart-seo/updates/ にアップロードしてください。"
    if ($isPublished) { Write-Output '注意: release.json が先に公開されています。本体がそろうまで各PCの更新は失敗します。' }
    exit 1
}
Write-Output '[OK] 本体は正しく配置されています。'
if (!$isPublished) {
    if ($published) { Write-Output "[未完了] サーバーの release.json は別の版（$($published.version)）です。" }
    else { Write-Output "[未完了] サーバーの release.json を確認できません（$manifestProblem）。" }
    Write-Output '次にすること: release.json をサーバーの neoheart-seo/updates/ に上書きしてください。'
    exit 1
}
Write-Output '[OK] 配置は完了しています。各PCは次の起動時に更新されます。'
exit 0
