#!/bin/sh
set -eu

RUNTIME="${1:?usage: verify_local_runtime.sh RUNTIME_DIR}"
for tool in whisper-cli ffmpeg ffprobe; do
  file="$RUNTIME/$tool"
  test -x "$file" || { echo "missing executable: $file" >&2; exit 2; }
  arch=$(lipo -archs "$file" 2>/dev/null || true)
  echo "$tool architectures: $arch"
  echo "$arch" | tr ' ' '\n' | grep -qx arm64 || { echo "$tool is not arm64" >&2; exit 3; }
  otool -L "$file" | tail -n +2 | while read -r dep _; do
    case "$dep" in
      /System/Library/*|/usr/lib/*|@rpath/*|@loader_path/*|@executable_path/*) ;;
      *) echo "$tool has non-relocatable dependency: $dep" >&2; exit 4;;
    esac
  done
done
test -s "$RUNTIME/LICENSES.txt" || { echo "missing LICENSES.txt" >&2; exit 5; }
echo "local runtime verified for arm64"
