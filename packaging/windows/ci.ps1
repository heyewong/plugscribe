$ErrorActionPreference = 'Stop'
function Run-Checked([scriptblock]$Command, [string]$Name) { & $Command; if ($LASTEXITCODE -ne 0) { throw "$Name failed ($LASTEXITCODE)" } }
Run-Checked { uv venv --clear --python 3.12 .ci-venv } 'uv venv'
Run-Checked { uv pip install --python .ci-venv/Scripts/python.exe pyinstaller==6.22.3 } 'uv pip'
$env:PLUGSCRIBE_BUILD_PYTHON = (Resolve-Path .ci-venv/Scripts/python.exe).Path
Run-Checked { powershell -NoProfile -ExecutionPolicy Bypass -File packaging/windows/prepare_dependencies.ps1 } 'dependency preparation'
Run-Checked { & $env:PLUGSCRIBE_BUILD_PYTHON -m unittest discover -s tests -p 'test_windows*.py' -v } 'unittest'
# The release version must come from the tag; the fallback only labels
# unpublished local or push builds. Keep it on the latest released version.
$Version = if ($env:CI_COMMIT_TAG) { $env:CI_COMMIT_TAG -replace '^v', '' } else { '0.1.0-beta.10' }
Write-Host "building Windows installer for $Version"
Run-Checked { powershell -NoProfile -ExecutionPolicy Bypass -File packaging/windows/build.ps1 -Version $Version } 'Windows build'
