$ErrorActionPreference = 'Stop'
function Run-Checked([scriptblock]$Command, [string]$Name) { & $Command; if ($LASTEXITCODE -ne 0) { throw "$Name failed ($LASTEXITCODE)" } }
Run-Checked { uv venv --clear --python 3.12 .ci-venv } 'uv venv'
Run-Checked { uv pip install --python .ci-venv/Scripts/python.exe pyinstaller==6.22.3 } 'uv pip'
$env:PLUGSCRIBE_BUILD_PYTHON = (Resolve-Path .ci-venv/Scripts/python.exe).Path
Run-Checked { powershell -NoProfile -ExecutionPolicy Bypass -File packaging/windows/prepare_dependencies.ps1 } 'dependency preparation'
Run-Checked { & $env:PLUGSCRIBE_BUILD_PYTHON -m unittest discover -s tests -p 'test_windows*.py' -v } 'unittest'
# One version, one source: packaging/release_version.py reads the tag for a
# release build and the newest reachable tag for a push build. No lane keeps a
# version string of its own.
$Version = (& $env:PLUGSCRIBE_BUILD_PYTHON packaging/release_version.py | Out-String).Trim()
if ($LASTEXITCODE -ne 0 -or -not $Version) { throw 'release version resolution failed' }
Write-Host "building Windows installer for $Version"
Run-Checked { powershell -NoProfile -ExecutionPolicy Bypass -File packaging/windows/build.ps1 -Version $Version } 'Windows build'

# Staging is this step's job, not the workflow's: verify the installer that the
# build just produced, copy it beside its checksum, and write the candidate
# report. Publishing is a separate tag-gated step that only reads this directory.
$Commit = $env:CI_COMMIT_SHA
$Pipeline = $env:CI_PIPELINE_NUMBER
if ($Commit -notmatch '^[0-9a-fA-F]{40}$') { throw 'CI_COMMIT_SHA must be 40 hex characters' }
if ($Pipeline -notmatch '^[0-9]+$') { throw 'CI_PIPELINE_NUMBER must be numeric' }

$InstallerDir = (Resolve-Path 'build/windows-beta3/installer').Path
$Installer = Join-Path $InstallerDir "PlugScribe-$Version-windows-x64.exe"
if (-not (Test-Path $Installer)) { throw "candidate installer is missing: $Installer" }
$Installer = Get-Item $Installer
$Hash = (Get-FileHash $Installer.FullName -Algorithm SHA256).Hash.ToLowerInvariant()

# Verify the manifest the build wrote beside the installer: version,
# architecture, name, size and digest must match the bytes on disk, the same way
# the macOS staging step checks its release manifest.
$ManifestPath = Join-Path $InstallerDir 'RELEASE_MANIFEST.json'
if (-not (Test-Path $ManifestPath)) { throw "release manifest is missing: $ManifestPath" }
$Manifest = Get-Content $ManifestPath -Raw | ConvertFrom-Json
$Checks = [ordered]@{
  version = @($Manifest.version, $Version)
  architecture = @($Manifest.architecture, 'x64')
  installer = @($Manifest.artifacts.installer, $Installer.Name)
  installer_sha256 = @($Manifest.artifacts.installer_sha256, $Hash)
  installer_bytes = @($Manifest.artifacts.installer_bytes, $Installer.Length)
}
foreach ($field in $Checks.Keys) {
  $actual, $expected = $Checks[$field]
  if ($actual -ne $expected) { throw "$($Installer.Name): manifest $field is '$actual', expected '$expected'" }
}

$WorkRoot = if ($env:PLUGSCRIBE_WORK_ROOT) { $env:PLUGSCRIBE_WORK_ROOT } else { Join-Path $env:USERPROFILE 'plugscribe-work' }
$ArtifactRoot = if ($env:PLUGSCRIBE_CI_ARTIFACTS) { $env:PLUGSCRIBE_CI_ARTIFACTS } else { Join-Path $WorkRoot 'ci-artifacts' }
$ArtifactDir = Join-Path $ArtifactRoot ("windows/{0}-{1}" -f $Pipeline, $Commit.ToLowerInvariant())
New-Item -ItemType Directory -Force $ArtifactDir | Out-Null
Copy-Item $Installer.FullName (Join-Path $ArtifactDir $Installer.Name) -Force
Copy-Item $ManifestPath (Join-Path $ArtifactDir 'RELEASE_MANIFEST.json') -Force
Set-Content (Join-Path $ArtifactDir ($Installer.Name + '.sha256')) ("{0}  {1}" -f $Hash, $Installer.Name) -Encoding ASCII

$Report = [ordered]@{
  artifacts = @([ordered]@{
    name = $Installer.Name
    sha256 = $Hash
    bytes = $Installer.Length
    platform = 'windows/x64'
  })
  artifact = $Installer.Name
  sha256 = $Hash
  bytes = $Installer.Length
  audit = 'passed'
  commit = $Commit
  pipeline = $Pipeline
  event = $env:CI_PIPELINE_EVENT
  tag = $env:CI_COMMIT_TAG
  version = $Version
}
$Report | ConvertTo-Json -Depth 5 | Set-Content (Join-Path $ArtifactDir 'RELEASE-CANDIDATE.json') -Encoding UTF8

Write-Host "Windows candidate staged at $ArtifactDir; publishing runs in the tag-only publish step."
