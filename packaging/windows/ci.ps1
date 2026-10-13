$ErrorActionPreference = 'Stop'
function Run-Checked([scriptblock]$Command, [string]$Name) { & $Command; if ($LASTEXITCODE -ne 0) { throw "$Name failed ($LASTEXITCODE)" } }
Run-Checked { uv venv --clear --python 3.12 .ci-venv } 'uv venv'
Run-Checked { uv pip install --python .ci-venv/Scripts/python.exe pyinstaller==6.22.3 } 'uv pip'
$env:PLUGSCRIBE_BUILD_PYTHON = (Resolve-Path .ci-venv/Scripts/python.exe).Path
Run-Checked { powershell -NoProfile -ExecutionPolicy Bypass -File packaging/windows/prepare_dependencies.ps1 } 'dependency preparation'
Run-Checked { & $env:PLUGSCRIBE_BUILD_PYTHON -m unittest discover -s tests -p 'test_windows*.py' -v } 'unittest'
Run-Checked { powershell -NoProfile -ExecutionPolicy Bypass -File packaging/windows/build.ps1 } 'Windows build'

$Installer = Get-ChildItem build/windows-beta3/installer/PlugScribe-v*-windows-x64.exe | Select-Object -First 1
if (-not $Installer) { throw 'installer missing after build' }
$Version = $Installer.BaseName -replace '^PlugScribe-v', '' -replace '-windows-x64$', ''
$UpdateBaseUrl = if ($env:PLUGSCRIBE_UPDATE_BASE_URL) { $env:PLUGSCRIBE_UPDATE_BASE_URL } else { "https://0ma.ai/plugscribe/downloads/$Version" }
Run-Checked { & $env:PLUGSCRIBE_BUILD_PYTHON packaging/release/update_manifest.py render --version $Version --base-url $UpdateBaseUrl --artifact "platform=windows,arch=x64,file=$($Installer.FullName),min_os=10" --output (Join-Path $Installer.DirectoryName 'update-manifest-windows.json') } 'update manifest'
