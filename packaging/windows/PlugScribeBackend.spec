"""PyInstaller one-directory x64 backend for the Windows beta package."""
from pathlib import Path

ROOT = Path(SPEC).resolve().parents[2]

a = Analysis(
    [str(Path(SPEC).with_name("backend_entry.py"))],
    pathex=[str(ROOT)],
    datas=[(str(ROOT / "plugscribe" / "static"), "plugscribe/static")],
    hiddenimports=["plugscribe"],
    excludes=["plugscribe.local_runtime", "whisper", "whisper_timestamped", "faster_whisper", "torch", "cuda", "cudnn"],
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, name="PlugScribeBackend", console=False)
COLLECT(exe, a.binaries, a.datas, name="backend")
