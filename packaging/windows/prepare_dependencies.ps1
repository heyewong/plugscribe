$ErrorActionPreference = 'Stop'
$Root = (Resolve-Path (Join-Path $PSScriptRoot '../..')).Path
$WorkRoot = if ($env:PLUGSCRIBE_WORK_ROOT) { $env:PLUGSCRIBE_WORK_ROOT } else { Join-Path $env:USERPROFILE 'plugscribe-work' }
$Cache = if ($env:PLUGSCRIBE_BUILD_DEPS) { $env:PLUGSCRIBE_BUILD_DEPS } else { Join-Path $WorkRoot 'cache/build-deps' }
$Manifest = Get-Content (Join-Path $PSScriptRoot 'dependency_manifest.json') | ConvertFrom-Json
$Ffmpeg = Join-Path $Root 'third_party/ffmpeg'; $WebView = Join-Path $Root 'third_party/webview2'
New-Item -ItemType Directory -Force $Ffmpeg, $WebView | Out-Null
foreach ($name in @('ffmpeg.exe','ffprobe.exe','LICENSES.txt')) {
  $source = Join-Path (Join-Path $Cache 'ffmpeg') $name
  if (-not (Test-Path $source)) { throw "Missing cached dependency: $source" }
  $expected = $Manifest.files.$name.ToUpperInvariant()
  $actual = (Get-FileHash $source -Algorithm SHA256).Hash.ToUpperInvariant()
  if ($actual -ne $expected) { throw "SHA256 mismatch for $name" }
  Copy-Item $source (Join-Path $Ffmpeg $name) -Force
}
$name = 'MicrosoftEdgeWebView2RuntimeInstallerX64.exe'
$source = Join-Path (Join-Path $Cache 'webview2') $name
if (-not (Test-Path $source)) { throw "Missing cached dependency: $source" }
$expected = $Manifest.files.$name.ToUpperInvariant()
$actual = (Get-FileHash $source -Algorithm SHA256).Hash.ToUpperInvariant()
if ($actual -ne $expected) { throw "SHA256 mismatch for $name" }
Copy-Item $source (Join-Path $WebView $name) -Force
Write-Host "Verified and staged Windows build dependencies from $Cache"
