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

# One version, one source: the tag for a release, the newest reachable tag for
# a push build. No lane writes a version into a script.
VERSION=$("$PYTHON" packaging/release_version.py)

"$PYTHON" -m unittest discover -v
npm --prefix frontend ci
npm --prefix frontend run lint
npm --prefix frontend run build

WORK_ROOT=${PLUGSCRIBE_WORK_ROOT:-"$HOME/plugscribe-work"}
BUILD_DEPS_ROOT=${PLUGSCRIBE_BUILD_DEPS:-"$WORK_ROOT/cache/build-deps"}
DIARIZATION_ARCHIVE=${PLUGSCRIBE_DIARIZATION_ARCHIVE:-"$BUILD_DEPS_ROOT/sherpa-onnx-v1.13.8-osx-universal2-shared-no-tts.tar.bz2"}

build_release() {
  arch=$1
  case "$arch" in
    arm64)
      builder=$PYTHON
      runtime=build/macos/local-runtime-candidate
      framework=""
      ;;
    x86_64)
      builder=$PYTHON_UNIVERSAL
      runtime=build/macos/local-runtime-candidate-x86_64
      framework=$PYTHON_FRAMEWORK
      ;;
  esac
  "$PYTHON" packaging/macos/prepare_dependencies.py --architecture "$arch"
  "$PYTHON" packaging/macos/prepare_diarization_runtime.py --archive "$DIARIZATION_ARCHIVE" --runtime "$runtime"
  # The universal framework is only needed for the Intel lane; passing an empty
  # argument list keeps one invocation shape for both architectures.
  if [[ -n "$framework" ]]; then set -- --python-framework "$framework"; else set --; fi
  "$builder" packaging/macos/release_self_use.py \
    --version "$VERSION" \
    --force \
    --architecture "$arch" \
    "$@" \
    --local-runtime "$runtime"
}

for arch in arm64 x86_64; do
  build_release "$arch"
done

COMMIT_LOWER=$(printf '%s' "$COMMIT" | tr '[:upper:]' '[:lower:]')
ARTIFACT_ROOT=${PLUGSCRIBE_CI_ARTIFACTS:-"$WORK_ROOT/ci-artifacts"}
ARTIFACT_DIR="$ARTIFACT_ROOT/macos/${PIPELINE}-${COMMIT_LOWER}"

# Staging re-runs the release gate with --verify-dmg, cross-checks the manifest
# and checksum file against the bytes on disk, then writes RELEASE-CANDIDATE.json.
"$PYTHON" packaging/macos/stage_candidate.py \
  --version "$VERSION" \
  --architecture arm64 \
  --architecture x86_64 \
  --release-root "$ROOT/release" \
  --artifact-dir "$ARTIFACT_DIR" \
  --pipeline "$PIPELINE" \
  --commit "$COMMIT" \
  --event "${CI_PIPELINE_EVENT:-}" \
  --tag "${CI_COMMIT_TAG:-}"

# Publishing is a separate, tag-only pipeline step: the release token is a
# protected secret and referencing it here would make every push pipeline fail
# before it starts.
echo "macOS candidate staged at $ARTIFACT_DIR; publishing runs in the tag-only publish step."
