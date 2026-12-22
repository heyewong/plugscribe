param([string]$Version = '')
$ErrorActionPreference = 'Stop'
$Root = (Resolve-Path (Join-Path $PSScriptRoot '../..')).Path
$Frontend = Join-Path $Root 'frontend'
$Build = Join-Path $Root 'build/windows-beta3'
$Work = Join-Path $Root 'build/windows-beta3-work'
$PyInstallerDist = Join-Path $Work 'pyinstaller-dist'
$PyInstallerWork = Join-Path $Work 'pyinstaller-work'
$External = Join-Path $Root 'third_party/ffmpeg'
$WebView2Runtime = Join-Path $Root 'third_party/webview2/MicrosoftEdgeWebView2RuntimeInstallerX64.exe'
$ShellProject = Join-Path $Root 'packaging/windows/PlugScribe.Shell/PlugScribe.Shell.csproj'
$Python = $env:PLUGSCRIBE_BUILD_PYTHON
if ($Python -and -not (Test-Path $Python)) { throw "PLUGSCRIBE_BUILD_PYTHON does not exist: $Python" }
if (-not $Python) { $Python = (Get-Command python.exe -ErrorAction SilentlyContinue).Source }
if (-not $Python) { $Python = (& uv python find 3.12).Trim() }
if (-not $Python) { throw 'Python 3.12 or uv is required' }

# The release version is never written into this script; callers pass -Version
# or it is resolved from the tag by the shared resolver.
if (-not $Version) {
  $Version = (& $Python (Join-Path $Root 'packaging/release_version.py') | Out-String).Trim()
  if ($LASTEXITCODE -ne 0 -or -not $Version) { throw 'release version resolution failed' }
}
$Version = (& $Python (Join-Path $Root 'packaging/release_version.py') --version $Version | Out-String).Trim()
if ($LASTEXITCODE -ne 0 -or -not $Version) { throw "Invalid release version: $Version" }
$Npm = (Get-Command npm.cmd -ErrorAction SilentlyContinue).Source
if (-not $Npm) { throw 'npm.cmd is required' }
$Dotnet = (Get-Command dotnet.exe -ErrorAction SilentlyContinue).Source
if (-not $Dotnet) { $Dotnet = Join-Path $env:LOCALAPPDATA 'Microsoft/dotnet/dotnet.exe' }
if (-not (Test-Path $Dotnet)) { throw 'dotnet.exe is required' }
if (-not (Test-Path $WebView2Runtime)) { throw "Missing externally supplied $WebView2Runtime" }

if (Test-Path $Build) { Remove-Item $Build -Recurse -Force }
if (Test-Path $Work) { Remove-Item $Work -Recurse -Force }
New-Item -ItemType Directory -Force (Join-Path $Build 'backend/runtime') | Out-Null
Push-Location $Frontend
& $Npm ci
if ($LASTEXITCODE -ne 0) { throw 'npm ci failed' }
& $Npm run build
if ($LASTEXITCODE -ne 0) { throw 'npm build failed' }
& $Npm run lint
if ($LASTEXITCODE -ne 0) { throw 'npm lint failed' }
Pop-Location
& $Python -m PyInstaller --clean --noconfirm --distpath $PyInstallerDist --workpath $PyInstallerWork (Join-Path $PSScriptRoot 'PlugScribeBackend.spec')
if ($LASTEXITCODE -ne 0) { throw 'PyInstaller failed' }
Copy-Item (Join-Path $PyInstallerDist 'backend/*') (Join-Path $Build 'backend') -Recurse -Force
& $Python -m PyInstaller --clean --noconfirm --distpath $PyInstallerDist --workpath $PyInstallerWork (Join-Path $PSScriptRoot 'PlugScribeMCP.spec')
if ($LASTEXITCODE -ne 0) { throw 'PyInstaller failed' }
New-Item -ItemType Directory -Force (Join-Path $Build 'backend/mcp') | Out-Null
Copy-Item (Join-Path $PyInstallerDist 'mcp/*') (Join-Path $Build 'backend/mcp') -Recurse -Force
@{ version = $Version } | ConvertTo-Json | Set-Content -Encoding utf8 (Join-Path $Build 'backend/_internal/plugscribe/release.json')
Remove-Item $Work -Recurse -Force
foreach ($name in @('ffmpeg.exe','ffprobe.exe','LICENSES.txt')) {
  $source = Join-Path $External $name
  if (-not (Test-Path $source)) { throw "Missing externally supplied $source" }
  Copy-Item $source (Join-Path $Build 'backend/runtime') -Force
}
& $Dotnet publish $ShellProject --configuration Release --runtime win-x64 --self-contained true --output (Join-Path $Build 'shell')
if ($LASTEXITCODE -ne 0) { throw 'dotnet publish failed' }
$Iscc = Get-Command ISCC.exe -ErrorAction SilentlyContinue
if (-not $Iscc) { $Iscc = Get-Command 'C:/Program Files (x86)/Inno Setup 6/ISCC.exe' -ErrorAction SilentlyContinue }
if (-not $Iscc) { throw 'Inno Setup (ISCC.exe) is required on the Windows runner' }
& $Iscc.Source "/DAppVersion=$Version" (Join-Path $PSScriptRoot 'installer.iss')
if ($LASTEXITCODE -ne 0) { throw 'Inno Setup failed' }
& $Python (Join-Path $PSScriptRoot 'audit_release.py') $Build
if ($LASTEXITCODE -ne 0) { throw 'package audit failed' }

# The installer and its manifest are written as a pair, so the staging step can
# verify the exact bytes the audit passed instead of only that a file exists.
$InstallerDir = Join-Path $Build 'installer'
$Installer = Join-Path $InstallerDir "PlugScribe-$Version-windows-x64.exe"
if (-not (Test-Path $Installer)) { throw "installer is missing: $Installer" }
$Installer = Get-Item $Installer
$Digest = (Get-FileHash $Installer.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
$Manifest = [ordered]@{
  product = 'PlugScribe'
  version = $Version
  platform = 'Windows'
  architecture = 'x64'
  signed = $false
  artifacts = [ordered]@{
    installer = $Installer.Name
    installer_sha256 = $Digest
    installer_bytes = $Installer.Length
    sha256sums = $Installer.Name + '.sha256'
  }
  build_command = 'packaging/windows/build.ps1'
  built_at_utc = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ')
}
$ManifestPath = Join-Path $InstallerDir 'RELEASE_MANIFEST.json'
[System.IO.File]::WriteAllText(
  $ManifestPath,
  (($Manifest | ConvertTo-Json -Depth 5) + "`n"),
  (New-Object System.Text.UTF8Encoding($false))
)
