$ErrorActionPreference = 'Stop'
function Run-Checked([scriptblock]$Command, [string]$Name) { & $Command; if ($LASTEXITCODE -ne 0) { throw "$Name failed ($LASTEXITCODE)" } }
Run-Checked { uv venv --clear --python 3.12 .ci-venv } 'uv venv'
Run-Checked { uv pip install --python .ci-venv/Scripts/python.exe pyinstaller==6.22.3 } 'uv pip'
$env:PLUGSCRIBE_BUILD_PYTHON = (Resolve-Path .ci-venv/Scripts/python.exe).Path
Run-Checked { powershell -NoProfile -ExecutionPolicy Bypass -File packaging/windows/prepare_dependencies.ps1 } 'dependency preparation'
Run-Checked { & $env:PLUGSCRIBE_BUILD_PYTHON -m unittest discover -s tests -p 'test_windows*.py' -v } 'unittest'
Run-Checked { powershell -NoProfile -ExecutionPolicy Bypass -File packaging/windows/build.ps1 } 'Windows build'
