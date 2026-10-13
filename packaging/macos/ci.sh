#!/usr/bin/env bash
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/../.." && pwd)
cd "$ROOT"

if [[ -n "${PLUGSCRIBE_NODE_BIN_DIR:-}" ]]; then
  export PATH="$PLUGSCRIBE_NODE_BIN_DIR:$PATH"
fi
NODE_SUPPORTED=$(node -p "const [major, minor] = process.versions.node.split('.').map(Number); Number(major > 20 || (major === 20 && minor >= 19))")
if [[ "$NODE_SUPPORTED" != "1" ]]; then
  echo "Node.js 20.19 or newer is required" >&2
  exit 1
fi

COMMIT=${CI_COMMIT_SHA:-}
PIPELINE=${CI_PIPELINE_NUMBER:-}
if [[ ! "$COMMIT" =~ ^[0-9a-fA-F]{40}$ ]]; then
  echo "CI_COMMIT_SHA must be 40 hexadecimal characters" >&2
  exit 1
fi
if [[ ! "$PIPELINE" =~ ^[0-9]+$ ]]; then
  echo "CI_PIPELINE_NUMBER must be numeric" >&2
  exit 1
fi

PYTHON=""
for candidate in /opt/homebrew/bin/python3.14 /usr/local/bin/python3.14; do
  if [[ -x "$candidate" ]] && [[ "$(arch -arm64 "$candidate" -c 'import platform; print(platform.machine())')" == "arm64" ]]; then
    PYTHON="$candidate"
    break
  fi
done
if [[ -z "$PYTHON" ]]; then
  echo "an arm64 Homebrew Python 3.14 framework build is required" >&2
  exit 1
fi

# The Intel build runs the universal2 CPython 3.12 framework; the builder then
# thins the bundled runtime to x86_64 without needing Intel hardware.
PYTHON_UNIVERSAL="/Library/Frameworks/Python.framework/Versions/3.12/bin/python3.12"
PYTHON_FRAMEWORK="/Library/Frameworks/Python.framework"
if [[ ! -x "$PYTHON_UNIVERSAL" ]] || ! file "$PYTHON_UNIVERSAL" | grep -q x86_64; then
  echo "an x86_64-capable CPython 3.12 framework is required for the Intel build" >&2
  exit 1
fi

VERSION="0.1.0-beta.6"
if [[ -n "${CI_COMMIT_TAG:-}" ]]; then
  VERSION=${CI_COMMIT_TAG#v}
fi
if [[ ! "$VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+(-[A-Za-z]+\.[0-9]+)?$ ]]; then
  echo "unsupported release version: $VERSION" >&2
  exit 1
fi

"$PYTHON" -m unittest discover -v
npm --prefix frontend ci
npm --prefix frontend run lint
npm --prefix frontend run build

DIARIZATION_ARCHIVE=${PLUGSCRIBE_DIARIZATION_ARCHIVE:-"$HOME/plugscribe-build-deps/sherpa-onnx-v1.13.8-osx-universal2-shared-no-tts.tar.bz2"}

# Apple Silicon
"$PYTHON" packaging/macos/prepare_dependencies.py
"$PYTHON" packaging/macos/prepare_diarization_runtime.py --archive "$DIARIZATION_ARCHIVE" --runtime build/macos/local-runtime-candidate
"$PYTHON" packaging/macos/release_self_use.py \
  --version "$VERSION" \
  --force \
  --local-runtime build/macos/local-runtime-candidate
ARM_RELEASE="release/PlugScribe-v${VERSION}-macos-arm64"
DMG_ARM="$ARM_RELEASE/PlugScribe-unsigned-arm64.dmg"
[[ -f "$DMG_ARM" ]]
"$PYTHON" packaging/macos/audit_release.py \
  "$ARM_RELEASE/PlugScribe.app" \
  --dmg "$DMG_ARM" \
  --verify-dmg \
  --architecture arm64

# Intel Mac (x86_64)
"$PYTHON" packaging/macos/prepare_dependencies.py --architecture x86_64
"$PYTHON" packaging/macos/prepare_diarization_runtime.py --archive "$DIARIZATION_ARCHIVE" --runtime build/macos/local-runtime-candidate-x86_64
"$PYTHON_UNIVERSAL" packaging/macos/release_self_use.py \
  --version "$VERSION" \
  --force \
  --architecture x86_64 \
  --python-framework "$PYTHON_FRAMEWORK" \
  --local-runtime build/macos/local-runtime-candidate-x86_64
X86_RELEASE="release/PlugScribe-v${VERSION}-macos-x86_64"
DMG_X86="$X86_RELEASE/PlugScribe-unsigned-x86_64.dmg"
[[ -f "$DMG_X86" ]]
"$PYTHON" packaging/macos/audit_release.py \
  "$X86_RELEASE/PlugScribe.app" \
  --dmg "$DMG_X86" \
  --verify-dmg \
  --architecture x86_64

COMMIT_LOWER=$(printf '%s' "$COMMIT" | tr '[:upper:]' '[:lower:]')
ARTIFACT_ROOT=${PLUGSCRIBE_CI_ARTIFACTS:-"$HOME/plugscribe-ci-artifacts"}
ARTIFACT_DIR="$ARTIFACT_ROOT/macos/${PIPELINE}-${COMMIT_LOWER}"
mkdir -p "$ARTIFACT_DIR/arm64" "$ARTIFACT_DIR/x86_64"
cp "$DMG_ARM" "$DMG_X86" "$ARTIFACT_DIR/"
cp "$ARM_RELEASE/SHA256SUMS.txt" "$ARM_RELEASE/RELEASE_MANIFEST.json" \
  "$ARM_RELEASE/README.txt" "$ARM_RELEASE/THIRD_PARTY_NOTICES.txt" "$ARTIFACT_DIR/arm64/"
cp "$X86_RELEASE/SHA256SUMS.txt" "$X86_RELEASE/RELEASE_MANIFEST.json" \
  "$X86_RELEASE/README.txt" "$X86_RELEASE/THIRD_PARTY_NOTICES.txt" "$ARTIFACT_DIR/x86_64/"
export ARTIFACT_DIR DMG_ARM DMG_X86 VERSION COMMIT PIPELINE
"$PYTHON" - <<'PY'
import json
import os
from pathlib import Path

def describe(path: str, platform: str) -> dict:
    file = Path(path)
    import hashlib
    digest = hashlib.sha256(file.read_bytes()).hexdigest()
    return {"name": file.name, "sha256": digest, "bytes": file.stat().st_size, "platform": platform}

artifacts = [
    describe(os.environ["DMG_ARM"], "darwin/arm64"),
    describe(os.environ["DMG_X86"], "darwin/x86_64"),
]
report = {
    "artifacts": artifacts,
    "artifact": artifacts[0]["name"],
    "sha256": artifacts[0]["sha256"],
    "bytes": artifacts[0]["bytes"],
    "audit": "passed",
    "commit": os.environ["COMMIT"],
    "pipeline": os.environ["PIPELINE"],
    "event": os.environ.get("CI_PIPELINE_EVENT", ""),
    "tag": os.environ.get("CI_COMMIT_TAG", ""),
    "version": os.environ["VERSION"],
}
target = Path(os.environ["ARTIFACT_DIR"]) / "RELEASE-CANDIDATE.json"
target.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
PY

# Update manifest fragment for the self-hosted update entry. Hosting the feed
# is independent of open-sourcing the repository.
UPDATE_BASE_URL=${PLUGSCRIBE_UPDATE_BASE_URL:-"https://0ma.ai/plugscribe/downloads/${VERSION}"}
"$PYTHON" packaging/release/update_manifest.py render \
  --version "$VERSION" \
  --base-url "$UPDATE_BASE_URL" \
  --artifact "platform=macos,arch=arm64,file=$DMG_ARM,min_os=13.0" \
  --artifact "platform=macos,arch=x86_64,file=$DMG_X86,min_os=13.0" \
  --output "$ARTIFACT_DIR/update-manifest-macos.json"

if [[ -n "${CI_COMMIT_TAG:-}${PLUGSCRIBE_RELEASE_TAG:-}" ]]; then
  bash packaging/macos/publish_forgejo_release.sh "$DMG_ARM" "$DMG_X86"
else
  echo "macOS candidate staged at $ARTIFACT_DIR; publishing is disabled."
fi
