#!/usr/bin/env python3
"""Create a local, unsigned PlugScribe self-use release.

The release is intentionally local-only: it does not commit, tag, upload, or
sign anything.  A release directory contains the app, DMG, SHA256SUMS.txt,
RELEASE_MANIFEST.json, and a short README.txt for the person installing it.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
RELEASE_ROOT = ROOT / "release"
APP_NAME = "PlugScribe.app"
DEFAULT_LOCAL_RUNTIME = ROOT / "build" / "macos" / "local-runtime-candidate"


def default_version() -> str:
    """The newest reachable release tag, so a local build carries a real label."""
    tools = str(Path(__file__).resolve().parents[1])
    if tools not in sys.path:
        sys.path.insert(0, tools)
    from release_version import resolve

    return resolve()


def release_name(version: str, architecture: str = "arm64") -> str:
    if not re.fullmatch(r"\d+\.\d+\.\d+(?:-[A-Za-z]+\.\d+)?", version):
        raise ValueError(f"版本必须形如 X.Y.Z 或 X.Y.Z-beta.N：{version}")
    return f"PlugScribe-v{version}-macos-{architecture}"


def dmg_name(version: str, architecture: str = "arm64") -> str:
    """Public installer name: version, platform, and user-facing architecture."""
    return f"PlugScribe-{version}-macos-{'intel' if architecture == 'x86_64' else 'arm64'}.dmg"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def render_readme(version: str, *, local_runtime: bool = False, architecture: str = "arm64") -> str:
    runtime_note = (
        f"- 应用内置经过验收的 {architecture} whisper-cli、ffmpeg 和 ffprobe；首次使用本机转录时，按设置页提示下载并校验约 142 MiB 的 Whisper base 模型。"
        if local_runtime else
        "- 本包未内置本机转录工具；转录仍需要用户另行提供 ffmpeg、ffprobe、whisper-cli 和本地 Whisper 模型，或配置远程转录服务。"
    )
    return f"""PlugScribe {version} · macOS {architecture} 本地候选版

安装
1. 双击 {dmg_name(version, architecture)}。
2. 将 PlugScribe.app 拖到 Applications。
3. 首次打开若 macOS 提示未验证开发者：右键应用，选择“打开”。

升级
- 先退出旧版，再用本包替换 Applications 中的 PlugScribe.app。
- 不要删除 ~/Library/Application Support/PlugScribe；这里保存配置、数据库、录音副本和转录结果。
- 升级不会自动搬迁源码版 config.json。安装包不包含迁移工具；如需迁移旧源码版配置，请联系内测维护者，确认后再按指导导入，避免覆盖现有数据。

依赖与边界
- 面向 {"Intel Mac（x86_64）" if architecture == "x86_64" else "Apple Silicon（arm64）"}，建议 macOS 13 或更新版本。
{runtime_note}
- 应用不会删除录音设备上的原文件，也不会因为设备再次插入而重复导入同一内容。
- API Key 不放入安装包、DMG 或日志；标题服务凭据使用 PlugScribe 专属 Keychain 配置。

运行目录
- 数据：~/Library/Application Support/PlugScribe/
- 日志：~/Library/Logs/PlugScribe/
- 缓存：~/Library/Caches/PlugScribe/

本包为公开测试版，不包含代码签名或公证；首次打开如被系统拦截，请右键应用并选择“打开”。
"""


def render_third_party_notices() -> str:
    """Produce a lightweight inventory for the binaries shipped in the app."""
    lines = [
        "PlugScribe third-party notices",
        "================================",
        "",
        "PlugScribe application code: Apache License 2.0 (see LICENSE and pyproject.toml in the source tree).",
        "CPython runtime: Python Software Foundation License 2.0.",
        "Bundled native runtime libraries:",
        "- OpenSSL 3: Apache License 2.0",
        "- SQLite: public domain",
        "- liblzma (XZ Utils): LGPL/GPL terms as distributed by XZ Utils",
        "- libzstd: BSD 3-Clause",
        "- libmpdec: BSD-style license",
        "",
        "JavaScript production/build dependency inventory (from frontend/package-lock.json):",
    ]
    lockfile = ROOT / "frontend/package-lock.json"
    if not lockfile.is_file():
        lines.append("- package-lock.json not present at build time; repeat the audit before distribution.")
    else:
        packages = json.loads(lockfile.read_text(encoding="utf-8")).get("packages", {})
        entries: set[tuple[str, str, str]] = set()
        for path, metadata in packages.items():
            if not path.startswith("node_modules/"):
                continue
            name = str(metadata.get("name") or path.rsplit("node_modules/", 1)[-1])
            version = str(metadata.get("version") or "unknown")
            license_name = str(metadata.get("license") or "SEE_UPSTREAM")
            entries.add((name, version, license_name))
        for name, version, license_name in sorted(entries):
            lines.append(f"- {name} {version} — {license_name}")
    lines.extend([
        "",
        "The ffmpeg, ffprobe, and whisper-cli binaries are bundled under",
        "Contents/Resources/local-runtime with their accompanying license inventory.",
        "The Whisper model and remote providers are not redistributed by this package.",
        "Observe each upstream license; this inventory is an engineering notice, not legal advice.",
    ])
    return "\n".join(lines) + "\n"


def _safe_release_target(version: str, architecture: str = "arm64") -> Path:
    target = (RELEASE_ROOT / release_name(version, architecture)).resolve()
    release_root = RELEASE_ROOT.resolve()
    if not target.is_relative_to(release_root) or target == release_root:
        raise SystemExit(f"非法 release 目标：{target}")
    return target


def build_release(*, version: str | None = None, force: bool = False, local_runtime: Path | None = None, architecture: str = "arm64", framework: Path | None = None) -> Path:
    version = version or default_version()
    if architecture not in {"arm64", "x86_64"}:
        raise ValueError("不支持的架构")
    artifact = dmg_name(version, architecture)
    target = _safe_release_target(version, architecture)
    if target.exists():
        if not force:
            raise SystemExit(f"release 已存在，为避免覆盖请使用 --force：{target}")
        shutil.rmtree(target)
    target.parent.mkdir(parents=True, exist_ok=True)

    builder = Path(__file__).with_name("build_app.py")
    runtime = (local_runtime or DEFAULT_LOCAL_RUNTIME).resolve()
    command = [sys.executable, str(builder), "--output", str(target), "--version", version,
               "--local-runtime", str(runtime), "--architecture", architecture]
    if framework:
        command.extend(["--python-framework", str(framework)])
    subprocess.run(command, check=True, cwd=ROOT)

    app = target / APP_NAME
    dmg = target / artifact
    if not app.is_dir() or not dmg.is_file():
        raise SystemExit("构建完成但缺少 .app 或 .dmg 产物")

    # Run the read-only release gate before publishing checksums or metadata.
    # The gate intentionally does not launch the worker or touch user data.
    audit_script = Path(__file__).with_name("audit_release.py")
    audit_result = subprocess.run(
        [sys.executable, str(audit_script), str(app), "--dmg", str(dmg), "--verify-dmg", "--architecture", architecture],
        cwd=ROOT, check=False,
    )
    if audit_result.returncode != 0:
        raise SystemExit("发行门槛审计失败；未生成可发布清单")

    digest = sha256_file(dmg)
    (target / "SHA256SUMS.txt").write_text(
        f"# Verify with: shasum -a 256 -c SHA256SUMS.txt\n{digest}  {artifact}\n",
        encoding="utf-8",
    )
    (target / "README.txt").write_text(render_readme(version, local_runtime=True, architecture=architecture), encoding="utf-8")
    (target / "THIRD_PARTY_NOTICES.txt").write_text(render_third_party_notices(), encoding="utf-8")
    manifest = {
        "product": "PlugScribe",
        "version": version,
        "platform": "macOS",
        "architecture": architecture,
        "bundle_id": "com.plugscribe.app",
        "signed": False,
        "artifacts": {
            "app": APP_NAME,
            "dmg": artifact,
            "readme": "README.txt",
            "third_party_notices": "THIRD_PARTY_NOTICES.txt",
            "sha256sums": "SHA256SUMS.txt",
            "dmg_sha256": digest,
            "dmg_bytes": dmg.stat().st_size,
        },
        "build_command": "python3 packaging/macos/release_self_use.py",
        "built_at_utc": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
    }
    (target / "RELEASE_MANIFEST.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps({
        "release": str(target),
        "app": str(app),
        "dmg": str(dmg),
        "dmg_sha256": digest,
    }, ensure_ascii=False, indent=2))
    return target


def main() -> int:
    parser = argparse.ArgumentParser(description="构建本地 PlugScribe 自用发行目录")
    parser.add_argument("--architecture", choices=("arm64", "x86_64"), default="arm64")
    parser.add_argument("--python-framework", type=Path)
    parser.add_argument("--version", default=None, help="发行标签；默认取克隆里最近可达的 vX.Y.Z 标签")
    parser.add_argument("--force", action="store_true", help="覆盖同版本本地 release 目录")
    parser.add_argument("--local-runtime", type=Path, default=None,
                        help="与目标架构匹配的 whisper-cli/ffmpeg/ffprobe 与许可清单目录；默认 build/macos/local-runtime-candidate")
    args = parser.parse_args()
    build_release(version=args.version, force=args.force, local_runtime=args.local_runtime, architecture=args.architecture, framework=args.python_framework)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
