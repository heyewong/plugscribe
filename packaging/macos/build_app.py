#!/usr/bin/env python3
"""Build an unsigned PlugScribe macOS app and DMG.

This builder intentionally uses only tools already present on a developer
Mac: the system Command Line Tools, ``hdiutil``, the selected CPython
framework, and the supplied SVG icon converters.  It does not install
dependencies, sign, notarize, upload, or read user data.
"""

from __future__ import annotations

import argparse
import json
import os
import plistlib
import py_compile
import shutil
import struct
import subprocess
import sys
import sysconfig
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
PACKAGING_DIR = Path(__file__).resolve().parent
if str(PACKAGING_DIR) not in sys.path:
    sys.path.insert(0, str(PACKAGING_DIR))

from plugscribe import versioning  # noqa: E402
from tray_icons import TRAY_ICON_SIZES, TRAY_STATES  # noqa: E402

DEFAULT_OUTPUT = ROOT / "build" / "macos"
APP_NAME = "PlugScribe.app"
FRAMEWORK_VERSION = f"{sys.version_info.major}.{sys.version_info.minor}"


def command(name: str) -> str:
    path = shutil.which(name)
    if not path:
        raise SystemExit(f"缺少构建工具：{name}")
    return path


def run(args: list[str]) -> None:
    print("+", " ".join(args))
    subprocess.run(args, check=True)


def clean_tree(path: Path) -> None:
    if path.exists() or path.is_symlink():
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        else:
            path.unlink()


def copy_source_package(resources: Path) -> None:
    target = resources / "app" / "plugscribe"
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(
        ROOT / "plugscribe",
        target,
        symlinks=True,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"),
    )
    # The release is an application package, not a source distribution.  The
    # interpreted PlugScribe modules are compiled into adjacent sourceless
    # bytecode; relative ``dfile`` values avoid embedding the developer's
    # checkout path in tracebacks or bytecode constants.
    for source in sorted(target.rglob("*.py")):
        compiled = source.with_suffix(".pyc")
        py_compile.compile(
            str(source), cfile=str(compiled),
            dfile=source.relative_to(target).as_posix(), doraise=True,
        )
        source.unlink()


def write_mcp_launcher(resources: Path) -> Path:
    """Write a relocatable stdio MCP command for installed-app users."""
    target = resources / "bin" / "plugscribe-mcp"
    target.parent.mkdir(parents=True, exist_ok=True)
    script = (
        "#!/bin/sh\n"
        "set -eu\n"
        "RESOURCES=$(CDPATH= cd -- \"$(dirname -- \"$0\")/..\" && pwd)\n"
        "export PYTHONPATH=\"$RESOURCES/app\"\n"
        "export PYTHONNOUSERSITE=1\n"
        "export PYTHONDONTWRITEBYTECODE=1\n"
        "CONFIG=\"${PLUGSCRIBE_CONFIG:-$HOME/Library/Application Support/PlugScribe/config.json}\"\n"
        f"exec \"$RESOURCES/../Frameworks/Python.framework/Versions/{FRAMEWORK_VERSION}/bin/python3\" "
        "-m plugscribe.mcp_server --config \"$CONFIG\" \"$@\"\n"
    )
    target.write_text(script, encoding="utf-8")
    target.chmod(0o755)
    return target


def bundle_local_runtime(resources: Path, runtime_source: Path | None) -> None:
    """Copy audited arm64 whisper.cpp/FFmpeg tools into app resources."""
    if runtime_source is None:
        print("警告：未提供 --local-runtime；本包不宣称本机 Whisper 开箱可用")
        return
    required = ("whisper-cli", "ffmpeg", "ffprobe")
    target = resources / "local-runtime"
    target.mkdir(parents=True, exist_ok=True)
    for name in required:
        source = runtime_source / name
        if not source.is_file() or not os.access(source, os.X_OK):
            raise SystemExit(f"本机运行时缺少可执行文件：{source}")
        run([command("file"), str(source)])
        shutil.copy2(source, target / name)
        (target / name).chmod(0o755)
    license_file = runtime_source / "LICENSES.txt"
    if not license_file.is_file():
        raise SystemExit(f"本机运行时缺少许可清单：{license_file}")
    shutil.copy2(license_file, target / "LICENSES.txt")
    diarization = runtime_source / "diarization"
    if diarization.is_dir():
        shutil.copytree(diarization, target / "diarization", symlinks=True)
    notice_file = runtime_source / "RUNTIME_NOTICE.txt"
    if notice_file.is_file():
        shutil.copy2(notice_file, target / notice_file.name)


def build_icon(resources: Path) -> None:
    source = ROOT / "assets" / "PlugScribe-app-icon-macos.svg"
    menu_source = ROOT / "assets" / "PlugScribe-menu-icon.svg"
    iconset_source = ROOT / "assets" / "PlugScribe.iconset"
    if not source.is_file():
        raise SystemExit(f"缺少应用图标源文件：{source}")
    if not menu_source.is_file():
        raise SystemExit(f"缺少菜单栏图标源文件：{menu_source}")
    if not iconset_source.is_dir():
        raise SystemExit(f"缺少应用图标 iconset：{iconset_source}")
    rsvg = command("rsvg-convert")
    run([rsvg, "-w", "36", "-h", "36", "-o", str(resources / "PlugScribeMenu.png"), str(menu_source)])
    iconutil = command("iconutil")
    # The brand library ships the approved iconset, including the 16px frame
    # whose tightened spacing a scaled render of the master cannot reproduce.
    # Copy it verbatim so the bundle carries exactly the reviewed artwork.
    iconset = resources / "PlugScribe.iconset"
    shutil.copytree(iconset_source, iconset)
    # iconutil is the native path on a full macOS developer installation.
    # Some Command Line Tools images ship an iconutil that is present but
    # cannot consume iconsets; the PNG-backed ICNS container below keeps the
    # internal arm64 build usable without downloading another tool.
    output = resources / "PlugScribe.icns"
    try:
        run([iconutil, "-c", "icns", str(iconset), "-o", str(output)])
    except subprocess.CalledProcessError:
        print("警告：iconutil 无法读取当前 iconset，使用 PNG-backed ICNS fallback")
        _write_icns_from_pngs(iconset, output)
    finally:
        shutil.rmtree(iconset, ignore_errors=True)


def build_tray_icons(resources: Path) -> None:
    """Copy the menu bar state icons into the application bundle."""
    source = ROOT / "assets" / "tray" / "macos"
    target = resources / "PlugScribeTray"
    target.mkdir(parents=True, exist_ok=True)
    for state in TRAY_STATES:
        for size in TRAY_ICON_SIZES:
            name = f"{state}-{size}.png"
            icon = source / name
            if not icon.is_file():
                raise SystemExit(f"缺少菜单栏状态图标：{icon}")
            shutil.copy2(icon, target / name)


def _write_icns_from_pngs(iconset: Path, output: Path) -> None:
    """Write modern PNG ICNS entries when CLT iconutil is unavailable."""
    entries = (("ic07", "icon_128x128@2x.png"), ("ic08", "icon_256x256@2x.png"),
               ("ic09", "icon_512x512.png"), ("ic10", "icon_512x512@2x.png"))
    payload = bytearray()
    for type_code, filename in entries:
        data = (iconset / filename).read_bytes()
        payload.extend(struct.pack(">4sI", type_code.encode("ascii"), len(data) + 8))
        payload.extend(data)
    output.write_bytes(struct.pack(">4sI", b"icns", len(payload) + 8) + payload)


def bundle_framework(contents: Path, framework_source: Path) -> Path:
    if not framework_source.is_dir():
        raise SystemExit(f"Python.framework 不存在：{framework_source}")
    framework_target = contents / "Frameworks" / "Python.framework"
    framework_target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(framework_source, framework_target, symlinks=True)
    # This is intentionally an unsigned internal build.  Homebrew's copied
    # nested signatures become invalid as soon as install_name_tool rewrites
    # paths, so remove stale signature directories instead of shipping a
    # misleading partially signed framework.
    for signature in framework_target.rglob("_CodeSignature"):
        if signature.is_dir() and not signature.is_symlink():
            shutil.rmtree(signature)
    # Keep the runtime lean and avoid shipping CPython's development tests,
    # IDLE assets, certificate fixtures, and documentation.  PlugScribe only
    # needs the interpreter and standard-library modules used by the app.
    version_root = framework_target / "Versions" / FRAMEWORK_VERSION
    for relative in (
        f"lib/python{FRAMEWORK_VERSION}/test",
        f"lib/python{FRAMEWORK_VERSION}/site-packages",
        f"lib/python{FRAMEWORK_VERSION}/idlelib",
        f"lib/python{FRAMEWORK_VERSION}/ensurepip",
        f"lib/python{FRAMEWORK_VERSION}/tkinter",
        f"lib/python{FRAMEWORK_VERSION}/turtledemo",
        f"lib/python{FRAMEWORK_VERSION}/config-{FRAMEWORK_VERSION}-darwin",
        "share/doc",
        "share/man",
    ):
        clean_tree(version_root / relative)
    for extension in version_root.glob(f"lib/python{FRAMEWORK_VERSION}/lib-dynload/_tkinter*.so"):
        extension.unlink()
    python_binary = framework_target / "Versions" / FRAMEWORK_VERSION / "bin" / f"python{FRAMEWORK_VERSION}"
    if not python_binary.is_file():
        raise SystemExit(f"Python.framework 中缺少匹配版本解释器：{python_binary}")
    # Recent Homebrew framework builds ship only the versioned interpreter.
    # The native launcher and release audit invoke ``bin/python3``, so keep
    # that stable entry point inside the bundled runtime.
    python3_link = python_binary.with_name("python3")
    if python3_link.is_symlink() and not python3_link.exists():
        python3_link.unlink()
    if not python3_link.exists():
        python3_link.symlink_to(python_binary.name)
    # Homebrew's interpreter records the developer's absolute framework path.
    # Repoint only the copied executable; the framework itself remains
    # self-contained beside the app.
    otool = command("otool")
    lines = subprocess.check_output([otool, "-L", str(python_binary)], text=True).splitlines()
    original = next((line.strip().split(" ")[0] for line in lines[1:] if "/Python" in line and "Python.framework" in line), None)
    if original:
        run([command("install_name_tool"), "-change", original, "@executable_path/../Python", str(python_binary)])
    _bundle_homebrew_dependencies(framework_target, framework_source)
    return python_binary


def _otool_dependencies(binary: Path) -> list[str]:
    """Return absolute dylib references from a Mach-O file, if applicable."""
    try:
        output = subprocess.check_output([command("otool"), "-L", str(binary)], text=True, stderr=subprocess.DEVNULL)
    except (subprocess.CalledProcessError, OSError):
        return []
    dependencies: list[str] = []
    for line in output.splitlines()[1:]:
        if not line[:1].isspace():
            continue
        candidate = line.strip().split(" (", 1)[0]
        if candidate.startswith("/"):
            dependencies.append(candidate)
    return dependencies


def _bundle_homebrew_dependencies(framework_target: Path, framework_source: Path | None = None) -> None:
    """Copy non-system dylibs used by Homebrew Python into the app.

    The framework's extension modules are otherwise linked to Homebrew's
    ``openssl``, ``sqlite``, ``xz``, ``zstd`` and ``mpdecimal`` prefixes.  A
    fresh Mac must not need those prefixes merely to import Python modules.
    Dependencies are placed beside the extension modules and rewritten to
    ``@loader_path``; system libraries remain system-provided.
    """
    version_root = framework_target / "Versions" / FRAMEWORK_VERSION
    destination = version_root / "lib" / f"python{FRAMEWORK_VERSION}" / "lib-dynload"
    destination.mkdir(parents=True, exist_ok=True)
    install_name_tool = command("install_name_tool")
    python_library = version_root / "Python"
    if python_library.is_file():
        # The copied framework library advertises the Homebrew install name
        # as its own identity.  Rewrite that identity before dependency
        # discovery so it is not mistaken for a second external dylib.
        run([install_name_tool, "-id", "@rpath/Python", str(python_library)])
        resource_python = version_root / "Resources/Python.app/Contents/MacOS/Python"
        if resource_python.is_file():
            for dependency in _otool_dependencies(resource_python):
                if dependency.endswith("/Python") and "/Python.framework/" in dependency:
                    relative = os.path.relpath(python_library, resource_python.parent)
                    run([install_name_tool, "-change", dependency, f"@loader_path/{relative}", str(resource_python)])
    queue = [path for path in version_root.rglob("*") if path.is_file()]
    seen: set[Path] = set()
    while queue:
        binary = queue.pop()
        if binary in seen or not is_macho(binary):
            continue
        seen.add(binary)
        if binary.suffix == ".dylib":
            run([install_name_tool, "-id", f"@loader_path/{binary.name}", str(binary)])
        for dependency in _otool_dependencies(binary):
            if dependency.startswith("/System/") or dependency.startswith("/usr/lib/"):
                continue
            source = Path(dependency)
            if framework_source is not None and source.is_relative_to(framework_source):
                internal = framework_target / source.relative_to(framework_source)
                if not internal.is_file():
                    raise SystemExit(f"复制的 Python.framework 缺少内部依赖：{internal}")
                relative = os.path.relpath(internal, binary.parent)
                run([install_name_tool, "-change", dependency, f"@loader_path/{relative}", str(binary)])
                continue
            if not source.exists():
                raise SystemExit(f"Python.framework 依赖不存在：{dependency}（无法生成自包含运行时）")
            if not dependency.startswith(("/opt/homebrew/", "/usr/local/")):
                raise SystemExit(f"Python.framework 含未处理的外部依赖：{dependency}")
            copied = destination / source.name
            if not copied.exists():
                shutil.copy2(source.resolve(), copied)
                copied.chmod(0o755)
                # Ensure future dependants can refer to the copied library by
                # its loader-relative install name.
                run([install_name_tool, "-id", f"@loader_path/{copied.name}", str(copied)])
                queue.append(copied)
            run([install_name_tool, "-change", dependency, f"@loader_path/{copied.name}", str(binary)])


def is_macho(path: Path) -> bool:
    with path.open("rb") as handle:
        return handle.read(4) in (bytes.fromhex(value) for value in (
            "feedface", "cefaedfe", "feedfacf", "cffaedfe", "cafebabe", "bebafeca", "cafebabf", "bfbafeca"))


def validate_macho_links(app: Path) -> None:
    """Reject absolute non-system dylib links left in the bundle."""
    for file in app.rglob("*"):
        if not file.is_file() or file.is_symlink() or not is_macho(file):
            continue
        for dependency in _otool_dependencies(file):
            if dependency.startswith("/System/") or dependency.startswith("/usr/lib/"):
                continue
            raise SystemExit(f"构建包含未重定位的外部 Mach-O 依赖 {dependency}：{file}")


def validate_macho_architecture(app: Path, architecture: str) -> None:
    """Reject any native executable/library missing the target slice."""
    for file in app.rglob("*"):
        if not file.is_file() or file.is_symlink():
            continue
        if not is_macho(file):
            continue
        slices = subprocess.check_output([command("lipo"), "-archs", str(file)], text=True).split()
        if architecture not in slices:
            raise SystemExit(f"包内文件缺少 {architecture} 架构：{file}")


def macos_bundle_versions(version: str) -> tuple[str, str]:
    """Map a SemVer release to macOS plist versions."""
    parsed = versioning.parse(version)
    if parsed is None:
        raise SystemExit(f"版本必须是合法的 SemVer：{version}")
    short = parsed.core
    numbers = [identifier for identifier in parsed.prerelease if identifier.isdigit()]
    bundle = f"{short}.{numbers[-1] if numbers else 0}" if parsed.prerelease else short
    return short, bundle


def write_info(contents: Path, version: str, architecture: str = "arm64") -> None:
    short_version, bundle_version = macos_bundle_versions(version)
    info = {
        "CFBundleDevelopmentRegion": "zh_CN",
        "CFBundleDisplayName": "PlugScribe for Mac",
        "CFBundleExecutable": "PlugScribe",
        "CFBundleIconFile": "PlugScribe.icns",
        "CFBundleIdentifier": "com.plugscribe.app",
        "CFBundleInfoDictionaryVersion": "6.0",
        "CFBundleName": "PlugScribe",
        "CFBundlePackageType": "APPL",
        "CFBundleShortVersionString": short_version,
        "CFBundleVersion": bundle_version,
        "PlugScribeReleaseVersion": version,
        "PlugScribePythonVersion": FRAMEWORK_VERSION,
        "PlugScribeArchitecture": architecture,
        "LSMinimumSystemVersion": "13.0",
        "NSHighResolutionCapable": True,
        "NSSupportsAutomaticGraphicsSwitching": True,
    }
    with (contents / "Info.plist").open("wb") as handle:
        plistlib.dump(info, handle, sort_keys=True)


def read_version() -> str:
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    for line in text.splitlines():
        if line.startswith("version ="):
            return line.split("=", 1)[1].strip().strip('"')
    return "0.1.0"


def build(output: Path, *, framework: Path | None, skip_dmg: bool, version: str | None = None, local_runtime: Path | None = None, architecture: str = "arm64") -> tuple[Path, Path | None]:
    command("clang")
    command("hdiutil")
    if sys.platform != "darwin":
        raise SystemExit("PlugScribe macOS 打包只能在 macOS 上执行")
    if architecture not in {"arm64", "x86_64"}:
        raise SystemExit(f"不支持的 macOS 架构：{architecture}")
    version = version or read_version()
    framework_source = framework or Path(sysconfig.get_config_var("PYTHONFRAMEWORKPREFIX") or "") / "Python.framework"
    if not framework_source.is_dir():
        # Homebrew CPython exposes its framework through sys.prefix.
        framework_source = Path(sys.prefix).parents[1] / "Python.framework"

    output = output.resolve()
    allowed_roots = ((ROOT / "build").resolve(), (ROOT / "release").resolve())
    if not any(output.is_relative_to(root) for root in allowed_roots):
        raise SystemExit(f"为防止误删，--output 必须位于仓库 build/ 或 release/ 下：{output}")
    if output in allowed_roots:
        raise SystemExit("为防止误删，--output 不能是 build/ 或 release/ 根目录")
    clean_tree(output)
    output.mkdir(parents=True)
    app = output / APP_NAME
    contents = app / "Contents"
    resources = contents / "Resources"
    (contents / "MacOS").mkdir(parents=True)
    resources.mkdir(parents=True)
    copy_source_package(resources)
    bundle_local_runtime(resources, local_runtime)
    build_icon(resources)
    build_tray_icons(resources)
    python_binary = bundle_framework(contents, framework_source)
    write_mcp_launcher(resources)
    write_info(contents, version, architecture)

    launcher = contents / "MacOS" / "PlugScribe"
    # AppKit/WKWebView thin shell: the Python service is a child process and
    # the user-facing surface is a real macOS window, not an external browser.
    run([command("clang"), "-arch", architecture, "-mmacosx-version-min=13.0", "-fobjc-arc", "-O2", "-Wall", "-Wextra", "-framework", "AppKit", "-framework", "WebKit", "-o", str(launcher), str(ROOT / "packaging/macos/launcher.m")])
    launcher.chmod(0o755)
    validate_macho_links(app)
    validate_macho_architecture(app, architecture)

    # Fail the build if source-only or user-secret material accidentally
    # entered the bundle.  Generic source mentions of config/key APIs are not
    # sensitive; these checks target concrete developer/user artifacts.
    forbidden = ("deepseek-api-key", "/Users/")
    source_files = (resources / "app").rglob("*")
    for file in source_files:
        if not file.is_file() or file.is_symlink():
            continue
        if file.name in {"my_config.json", "config.json"}:
            raise SystemExit(f"构建包包含禁止配置文件：{file}")
        try:
            data = file.read_bytes()
        except OSError:
            continue
        for marker in forbidden:
            if marker.encode() in data:
                raise SystemExit(f"构建包包含禁止内容 {marker}：{file}")

    dmg: Path | None = None
    if not skip_dmg:
        dmg_root = output / ".dmg-root"
        label = "intel" if architecture == "x86_64" else "arm64"
        dmg = output / f"PlugScribe-{version}-macos-{label}.dmg"
        try:
            dmg_root.mkdir()
            shutil.copytree(app, dmg_root / APP_NAME, symlinks=True)
            (dmg_root / "Applications").symlink_to("/Applications")
            run([command("hdiutil"), "create", "-volname", "PlugScribe", "-srcfolder", str(dmg_root), "-ov", "-format", "UDZO", str(dmg)])
            # APFS image creation can leave its temporary device attached on
            # macOS. Verify needs exclusive access to this newly created image.
            images = plistlib.loads(subprocess.check_output([command("hdiutil"), "info", "-plist"]))
            for image in images.get("images", []):
                if Path(image.get("image-path", "")).resolve() != dmg.resolve():
                    continue
                for entity in image.get("system-entities", []):
                    if entity.get("content-hint") == "GUID_partition_scheme":
                        run([command("hdiutil"), "detach", entity["dev-entry"]])
            run([command("hdiutil"), "verify", str(dmg)])
        finally:
            shutil.rmtree(dmg_root, ignore_errors=True)
    print(json.dumps({"app": str(app), "dmg": str(dmg) if dmg else None, "python": str(python_binary)}, ensure_ascii=False, indent=2))
    return app, dmg


def main() -> int:
    parser = argparse.ArgumentParser(description="Build unsigned PlugScribe macOS app and DMG")
    parser.add_argument("--architecture", choices=("arm64", "x86_64"), default="arm64")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--python-framework", type=Path)
    parser.add_argument("--skip-dmg", action="store_true")
    parser.add_argument("--version", help="发行标签（例如 0.1.0-beta.1；Info.plist 使用兼容的数字版本）")
    parser.add_argument("--local-runtime", type=Path, help="已审计的 arm64 whisper-cli/ffmpeg/ffprobe 与 LICENSES.txt 目录")
    args = parser.parse_args()
    build(args.output.resolve(), framework=args.python_framework.resolve() if args.python_framework else None,
          skip_dmg=args.skip_dmg, version=args.version,
          local_runtime=args.local_runtime.resolve() if args.local_runtime else None, architecture=args.architecture)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
