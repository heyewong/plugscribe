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

VERSION="0.1.0-beta.5"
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
"$PYTHON" packaging/macos/prepare_dependencies.py
DIARIZATION_ARCHIVE=${PLUGSCRIBE_DIARIZATION_ARCHIVE:-"$HOME/plugscribe-build-deps/sherpa-onnx-v1.13.8-osx-universal2-shared-no-tts.tar.bz2"}
"$PYTHON" packaging/macos/prepare_diarization_runtime.py --archive "$DIARIZATION_ARCHIVE" --runtime build/macos/local-runtime-candidate
"$PYTHON" packaging/macos/release_self_use.py \
  --version "$VERSION" \
  --force \
  --local-runtime build/macos/local-runtime-candidate

RELEASE_DIR="release/PlugScribe-v${VERSION}-macos-arm64"
DMG="$RELEASE_DIR/PlugScribe-unsigned-arm64.dmg"
[[ -f "$DMG" ]]
"$PYTHON" packaging/macos/audit_release.py \
  "$RELEASE_DIR/PlugScribe.app" \
  --dmg "$DMG" \
  --verify-dmg

COMMIT_LOWER=$(printf '%s' "$COMMIT" | tr '[:upper:]' '[:lower:]')
ARTIFACT_ROOT=${PLUGSCRIBE_CI_ARTIFACTS:-"$HOME/plugscribe-ci-artifacts"}
ARTIFACT_DIR="$ARTIFACT_ROOT/macos/${PIPELINE}-${COMMIT_LOWER}"
mkdir -p "$ARTIFACT_DIR"
cp "$DMG" "$RELEASE_DIR/SHA256SUMS.txt" "$RELEASE_DIR/RELEASE_MANIFEST.json" \
  "$RELEASE_DIR/README.txt" "$RELEASE_DIR/THIRD_PARTY_NOTICES.txt" "$ARTIFACT_DIR/"
DMG_NAME=$(basename "$DMG")
DMG_SHA256=$(shasum -a 256 "$DMG" | awk '{print $1}')
DMG_BYTES=$(stat -f '%z' "$DMG")
export ARTIFACT_DIR DMG_NAME DMG_SHA256 DMG_BYTES VERSION COMMIT PIPELINE
"$PYTHON" - <<'PY'
import json
import os
from pathlib import Path

report = {
    "artifact": os.environ["DMG_NAME"],
    "sha256": os.environ["DMG_SHA256"],
    "bytes": int(os.environ["DMG_BYTES"]),
    "audit": "passed",
    "commit": os.environ["COMMIT"],
    "pipeline": os.environ["PIPELINE"],
    "event": os.environ.get("CI_PIPELINE_EVENT", ""),
    "tag": os.environ.get("CI_COMMIT_TAG", ""),
    "platform": "darwin/arm64",
    "version": os.environ["VERSION"],
}
target = Path(os.environ["ARTIFACT_DIR"]) / "RELEASE-CANDIDATE.json"
target.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
PY

if [[ -n "${CI_COMMIT_TAG:-}${PLUGSCRIBE_RELEASE_TAG:-}" ]]; then
  PLUGSCRIBE_RELEASE_ASSET="$DMG" bash packaging/macos/publish_forgejo_release.sh
else
  echo "macOS candidate staged at $ARTIFACT_DIR; publishing is disabled."
fi
