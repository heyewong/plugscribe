# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller one-directory x64 console executable for MCP stdio clients."""
from pathlib import Path

ROOT = Path(SPEC).resolve().parents[2]

a = Analysis(
    [str(Path(SPEC).with_name("mcp_entry.py"))],
    pathex=[str(ROOT)],
    hiddenimports=["plugscribe.mcp_server"],
    excludes=["plugscribe.local_runtime", "whisper", "whisper_timestamped", "faster_whisper", "torch", "cuda", "cudnn"],
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    name="PlugScribeMCP",
    console=True,
    icon=str(Path(SPEC).with_name("PlugScribe.ico")),
)
COLLECT(exe, a.binaries, a.datas, name="mcp")
