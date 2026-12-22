"""Offline audit for the beta.3 Windows package; never executes package files."""
from pathlib import Path
import argparse

FORBIDDEN = ("whisper", "whisper-cli", "faster-whisper", "torch", "cuda", "cudnn")
FORBIDDEN_EXTENSIONS = {".py"}
RECORDING_EXTENSIONS = {".wav", ".mp3", ".m4a", ".flac", ".aac", ".ogg", ".opus"}
REQUIRED = ("ffmpeg.exe", "ffprobe.exe", "LICENSES.txt")

def audit(root: Path) -> list[str]:
    failures: list[str] = []
    files = [p for p in root.rglob("*") if p.is_file()]
    for path in files:
        rel = path.relative_to(root).as_posix().lower()
        name = path.name.lower()
        if any(token in rel for token in FORBIDDEN): failures.append(f"forbidden name: {rel}")
        if path.suffix.lower() in FORBIDDEN_EXTENSIONS: failures.append(f"python source: {rel}")
        if name in {"key", "config", "config.json"} or "secret" in name: failures.append(f"secret/config file: {rel}")
        if path.suffix.lower() in RECORDING_EXTENSIONS: failures.append(f"recording in package: {rel}")
    for required in REQUIRED:
        if not any(p.name.lower() == required.lower() for p in files): failures.append(f"missing: {required}")
    if not any("backend" in p.parts for p in files): failures.append("missing: backend")
    if not any("shell" in p.parts for p in files): failures.append("missing: shell")
    if not any(p.name.lower() == "plugscribemcp.exe" for p in files): failures.append("missing: PlugScribeMCP.exe")
    return sorted(set(failures))

if __name__ == "__main__":
    parser = argparse.ArgumentParser(); parser.add_argument("root", type=Path)
    errors = audit(parser.parse_args().root)
    if errors: print("\n".join(errors)); raise SystemExit(1)
    print("Windows beta.3 package audit passed")
