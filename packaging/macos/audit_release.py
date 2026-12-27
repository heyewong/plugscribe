#!/usr/bin/env python3
"""Read-only release gate for a PlugScribe macOS artifact.

The gate checks the things a new Mac can validate without changing user data:
bundle metadata, arm64 Mach-O linkage, absence of user assets/secrets, an
isolated Python import/CLI smoke test, and (optionally) DMG integrity.  Missing
ffmpeg/whisper binaries are warnings because the app intentionally supports a
remote transcription provider too; the installed app's preflight remains the
final provider-specific check.
"""

from __future__ import annotations

import argparse
import json
import os
import plistlib
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[2]
PACKAGING_DIR = Path(__file__).resolve().parent
if str(PACKAGING_DIR) not in sys.path:
    sys.path.insert(0, str(PACKAGING_DIR))

from tray_icons import TRAY_ICON_SIZES, TRAY_STATES  # noqa: E402

REQUIRED_EXTERNAL_TOOLS = ("ffmpeg", "ffprobe", "whisper-cli")
REQUIRED_BUNDLED_TOOLS = ("ffmpeg", "ffprobe", "whisper-cli")
FORBIDDEN_NAMES = {"config.json", "my_config.json"}
FORBIDDEN_SUFFIXES = (".wav", ".mp3", ".m4a", ".sqlite", ".sqlite3", ".db")


def is_macho(path: Path) -> bool:
    with path.open("rb") as handle:
        return handle.read(4) in (bytes.fromhex(value) for value in (
            "feedface", "cefaedfe", "feedfacf", "cffaedfe", "cafebabe", "bebafeca", "cafebabf", "bfbafeca"))


def _otool_dependencies(binary: Path) -> list[str]:
    try:
        result = subprocess.run(["otool", "-L", str(binary)], capture_output=True, text=True, check=False)
    except OSError:
        return []
    if result.returncode != 0:
        return []
    return [line.strip().split(" (", 1)[0] for line in result.stdout.splitlines()[1:] if line[:1].isspace() and line.strip().startswith("/")]


def forbidden_bundle_files(app: Path) -> list[str]:
    matches: list[str] = []
    for path in app.rglob("*"):
        if not path.is_file() or path.is_symlink():
            continue
        if path.name in FORBIDDEN_NAMES or path.suffix.lower() in FORBIDDEN_SUFFIXES or "voiceprints" in path.parts:
            matches.append(str(path.relative_to(app)))
    return sorted(matches)


def application_source_files(app: Path) -> list[str]:
    """Return readable PlugScribe source files that should not ship in beta."""
    source_root = app / "Contents/Resources/app"
    if not source_root.is_dir():
        return []
    return sorted(str(path.relative_to(app)) for path in source_root.rglob("*.py") if path.is_file())


def missing_brand_icons(app: Path) -> list[str]:
    """Return the brand resources the bundle must ship for Dock and menu bar."""
    resources = app / "Contents/Resources"
    missing: list[str] = []
    for name in ("PlugScribe.icns", "PlugScribeMenu.png"):
        if not (resources / name).is_file():
            missing.append(str(Path("Contents") / "Resources" / name))
    for state in TRAY_STATES:
        for size in TRAY_ICON_SIZES:
            name = f"{state}-{size}.png"
            if not (resources / "PlugScribeTray" / name).is_file():
                missing.append(str(Path("Contents") / "Resources" / "PlugScribeTray" / name))
    return missing


def bundled_runtime_files(app: Path) -> list[str]:
    """Return missing or non-executable local transcription runtime files."""
    root = app / "Contents/Resources/local-runtime"
    failures: list[str] = []
    for name in REQUIRED_BUNDLED_TOOLS:
        path = root / name
        if not path.is_file() or not os.access(path, os.X_OK):
            failures.append(str(path.relative_to(app)))
    if not (root / "LICENSES.txt").is_file():
        failures.append(str((root / "LICENSES.txt").relative_to(app)))
    return failures


def bundled_runtime_architectures(app: Path) -> dict[str, str]:
    """Read ``file`` output for bundled executables without executing them."""
    result: dict[str, str] = {}
    for name in REQUIRED_BUNDLED_TOOLS:
        path = app / "Contents/Resources/local-runtime" / name
        if not path.is_file():
            continue
        probe = subprocess.run(["file", str(path)], capture_output=True, text=True, check=False)
        result[name] = probe.stdout.strip() or probe.stderr.strip()
    return result


def absolute_external_links(app: Path) -> list[dict[str, str]]:
    candidates: list[Path] = []
    for path in app.rglob("*"):
        if not path.is_file() or path.is_symlink():
            continue
        if path.suffix in {".so", ".dylib"} or path.name in {"PlugScribe", "Python", "python3.14"}:
            candidates.append(path)
    failures: list[dict[str, str]] = []
    for binary in candidates:
        for dependency in _otool_dependencies(binary):
            if dependency.startswith("/System/") or dependency.startswith("/usr/lib/"):
                continue
            failures.append({"file": str(binary.relative_to(app)), "dependency": dependency})
    return failures


def _python_smoke(app: Path, *, architecture: str = "arm64") -> dict[str, Any]:
    info = plistlib.loads((app / "Contents/Info.plist").read_bytes())
    version = str(info.get("PlugScribePythonVersion", "3.14"))
    bin_dir = app / "Contents/Frameworks/Python.framework/Versions" / version / "bin"
    python = bin_dir / "python3"
    if not python.is_file():
        python = bin_dir / f"python{version}"
    prefix = ["arch", f"-{architecture}"]
    source = app / "Contents/Resources/app"
    missing = []
    if not python.is_file():
        missing.append(f"Python {version} 解释器")
    if not source.is_dir():
        missing.append("PlugScribe 应用源码目录")
    if missing:
        return {"ok": False, "error": "应用包缺少：" + "、".join(missing)}
    environment = os.environ.copy()
    environment.update({
        "PYTHONPATH": str(source),
        "PYTHONNOUSERSITE": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
    })
    with tempfile.TemporaryDirectory(prefix="plugscribe-release-audit-") as directory:
        code = "import lzma, sqlite3, ssl, plugscribe; print(sqlite3.sqlite_version, ssl.OPENSSL_VERSION)"
        result = subprocess.run(
            prefix + [str(python), "-c", code], cwd=directory, env=environment,
            capture_output=True, text=True, check=False,
        )
        help_result = subprocess.run(
            prefix + [str(python), "-m", "plugscribe", "--help"], cwd=directory, env=environment,
            capture_output=True, text=True, check=False,
        )
        mcp_help_result = subprocess.run(
            prefix + [str(python), "-m", "plugscribe.mcp_server", "--help"], cwd=directory, env=environment,
            capture_output=True, text=True, check=False,
        )
    return {
        "ok": result.returncode == 0 and help_result.returncode == 0 and mcp_help_result.returncode == 0,
        "imports": result.stdout.strip(),
        "help_exit": help_result.returncode,
        "mcp_help_exit": mcp_help_result.returncode,
        "error": (result.stderr or help_result.stderr or mcp_help_result.stderr).strip()[:500],
    }


def audit(app: Path, dmg: Path | None = None, *, verify_dmg: bool = False, architecture: str = "arm64") -> dict[str, Any]:
    app = app.expanduser().resolve()
    errors: list[str] = []
    warnings: list[str] = []
    checks: dict[str, Any] = {}
    info_path = app / "Contents/Info.plist"
    if not app.is_dir() or not info_path.is_file():
        errors.append(f"缺少应用包或 Info.plist：{app}")
        return {"ok": False, "errors": errors, "warnings": warnings, "checks": checks}
    with info_path.open("rb") as handle:
        info = plistlib.load(handle)
    checks["bundle"] = {
        "identifier": info.get("CFBundleIdentifier"),
        "executable": info.get("CFBundleExecutable"),
        "version": info.get("CFBundleShortVersionString"),
        "minimum_system": info.get("LSMinimumSystemVersion"),
    }
    if info.get("CFBundleIdentifier") != "com.plugscribe.app":
        errors.append("Bundle identifier 不符合 PlugScribe 正式命名空间")
    executable = app / "Contents/MacOS/PlugScribe"
    if not executable.is_file():
        errors.append("缺少原生启动入口 Contents/MacOS/PlugScribe")
    missing_icons = missing_brand_icons(app)
    checks["missing_brand_icons"] = missing_icons
    if missing_icons:
        errors.append("应用包缺少图标资源：" + ", ".join(missing_icons[:5]))

    forbidden = forbidden_bundle_files(app)
    checks["forbidden_files"] = forbidden
    if forbidden:
        errors.append("包内包含用户数据或配置文件：" + ", ".join(forbidden[:5]))
    source_files = application_source_files(app)
    checks["application_source_files"] = source_files
    if source_files:
        errors.append("PlugScribe 应用源码未编译为 sourceless bytecode")
    runtime_files = bundled_runtime_files(app)
    checks["bundled_runtime_files"] = runtime_files
    if runtime_files:
        errors.append("包内缺少可重定位的本机转录运行时或许可清单：" + ", ".join(runtime_files))
    runtime_architectures = bundled_runtime_architectures(app)
    checks["bundled_runtime_architectures"] = runtime_architectures
    non_arm64 = [name for name, description in runtime_architectures.items()
                  if architecture not in description.lower()]
    if non_arm64:
        errors.append("包内本机转录工具架构不符：" + ", ".join(non_arm64))
    native_architecture_failures = []
    for binary in app.rglob("*"):
        if not binary.is_file() or binary.is_symlink():
            continue
        if is_macho(binary):
            slices = subprocess.run(["lipo", "-archs", str(binary)], capture_output=True, text=True).stdout.split()
            if architecture not in slices:
                native_architecture_failures.append(str(binary.relative_to(app)))
    checks["native_architecture_failures"] = native_architecture_failures
    if native_architecture_failures:
        errors.append("包内原生文件缺少目标架构：" + ", ".join(native_architecture_failures[:5]))
    links = absolute_external_links(app)
    checks["external_macho_links"] = links
    if links:
        errors.append("包内存在未重定位的外部 Mach-O 依赖")

    smoke = _python_smoke(app, architecture=architecture)
    checks["python_smoke"] = smoke
    if not smoke["ok"]:
        errors.append("bundled Python 导入或 CLI smoke test 失败")
    mcp_launcher = app / "Contents/Resources/bin/plugscribe-mcp"
    checks["mcp_launcher"] = {
        "path": str(mcp_launcher.relative_to(app)),
        "executable": mcp_launcher.is_file() and os.access(mcp_launcher, os.X_OK),
    }
    if not checks["mcp_launcher"]["executable"]:
        errors.append("包内缺少可执行的 MCP stdio 启动器")

    external = {tool: shutil.which(tool) for tool in REQUIRED_EXTERNAL_TOOLS}
    checks["external_tools_on_audit_host"] = external
    missing = [tool for tool, path in external.items() if not path]
    if missing:
        warnings.append("当前验收机缺少外部工具（安装目标机需按 README 配置）：" + ", ".join(missing))
    checks["model_bundled"] = False
    warnings.append("本发行包不包含 Whisper 模型；首次使用本机转录时按应用提示下载并校验模型，或选择远程转录")
    keychain_cli = shutil.which("security")
    checks["macos_keychain_cli_on_audit_host"] = keychain_cli
    if not keychain_cli:
        warnings.append("验收机未找到 macOS security CLI；标题 API Key 无法使用系统 Keychain")

    if verify_dmg:
        if not dmg or not dmg.is_file():
            errors.append("要求验证 DMG，但文件不存在")
        else:
            result = subprocess.run(["hdiutil", "verify", str(dmg)], capture_output=True, text=True, check=False)
            checks["dmg_verify_exit"] = result.returncode
            if result.returncode != 0:
                errors.append("hdiutil verify 失败")
    return {"ok": not errors, "errors": errors, "warnings": warnings, "checks": checks}


def main() -> int:
    parser = argparse.ArgumentParser(description="只读审计 PlugScribe macOS 自用发行包")
    parser.add_argument("--architecture", choices=("arm64", "x86_64"), default="arm64")
    parser.add_argument("app", type=Path, help="PlugScribe.app 路径")
    parser.add_argument("--dmg", type=Path)
    parser.add_argument("--verify-dmg", action="store_true")
    args = parser.parse_args()
    report = audit(args.app, args.dmg, verify_dmg=args.verify_dmg, architecture=args.architecture)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
