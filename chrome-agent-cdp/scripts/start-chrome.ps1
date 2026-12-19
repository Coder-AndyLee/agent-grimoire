param(
  [switch]$Wait,
  [Parameter(ValueFromRemainingArguments = $true)]
  [string[]]$ExtraArgs
)

$ErrorActionPreference = 'Stop'

$port = if ($env:CHROME_AGENT_PORT) { [int]$env:CHROME_AGENT_PORT } else { 9222 }
$profileDir = if ($env:CHROME_AGENT_PROFILE) { $env:CHROME_AGENT_PROFILE } else { Join-Path $env:USERPROFILE '.chrome-agent-profile' }

if ($port -lt 1024 -or $port -gt 65535) {
  Write-Error "Invalid CHROME_AGENT_PORT: $port"
  exit 1
}

$chromeCandidates = @(
  'C:\Program Files\Google\Chrome\Application\chrome.exe',
  'C:\Program Files (x86)\Google\Chrome\Application\chrome.exe',
  (Join-Path $env:LOCALAPPDATA 'Google\Chrome\Application\chrome.exe')
)
$chromeBin = $chromeCandidates | Where-Object { $_ -and (Test-Path $_) } | Select-Object -First 1

if (-not $chromeBin) {
  Write-Error "Google Chrome not found in standard Windows paths."
  exit 1
}

$versionUrl = "http://127.0.0.1:$port/json/version"

function Test-ChromeCdp {
  try {
    return Invoke-RestMethod -Uri $versionUrl -TimeoutSec 1
  } catch {
    return $null
  }
}

$existing = Test-ChromeCdp
if ($existing) {
  $browserName = if ($existing.Browser) { $existing.Browser } else { 'Chrome' }
  Write-Output "Chrome 分身已在运行: http://127.0.0.1:$port ($browserName)"
  Write-Output "档案目录: $profileDir"
  exit 0
}

New-Item -ItemType Directory -Force -Path $profileDir | Out-Null

$chromeArgs = @(
  "--user-data-dir=`"$profileDir`"",
  "--remote-debugging-address=127.0.0.1",
  "--remote-debugging-port=$port",
  "--no-first-run",
  "--no-default-browser-check",
  "--mute-audio"
)

if ($ExtraArgs) {
  $chromeArgs += $ExtraArgs
}

$proc = Start-Process -FilePath $chromeBin -ArgumentList $chromeArgs -PassThru

for ($i = 0; $i -lt 25; $i++) {
  $ready = Test-ChromeCdp
  if ($ready) {
    $browserName = if ($ready.Browser) { $ready.Browser } else { 'Chrome' }
    Write-Output "Chrome 分身已启动: http://127.0.0.1:$port ($browserName)"
    Write-Output "档案目录: $profileDir"
    if ($Wait) {
      $proc.WaitForExit()
    }
    exit 0
  }
  Start-Sleep -Milliseconds 200
}

Write-Error "启动超时：未能连接到 http://127.0.0.1:$port，请检查端口占用或 Chrome 状态。"
exit 1
