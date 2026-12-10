#!/usr/bin/env bash
set -euo pipefail

# Publish the macOS packages staged by ci.sh. The token is supplied only by a
# protected Woodpecker secret; it must never be committed or printed.
: "${FORGEJO_RELEASE_TOKEN:?FORGEJO_RELEASE_TOKEN is required}"
: "${CI_COMMIT_SHA:=$(git rev-parse HEAD)}"
: "${CI_PIPELINE_NUMBER:?CI_PIPELINE_NUMBER is required}"

TAG=${CI_COMMIT_TAG:-${PLUGSCRIBE_RELEASE_TAG:-}}
if [[ ! "$TAG" =~ ^v[0-9]+\.[0-9]+\.[0-9]+(-[A-Za-z]+\.[0-9]+)?$ ]]; then
  echo "A release tag is required (CI_COMMIT_TAG or PLUGSCRIBE_RELEASE_TAG)." >&2
  exit 1
fi

COMMIT=$(printf '%s' "$CI_COMMIT_SHA" | tr '[:upper:]' '[:lower:]')
VERSION=${TAG#v}
if [[ "$VERSION" == *-* ]]; then
  PRERELEASE=true
  CHANNEL=${VERSION#*-}
  CHANNEL=${CHANNEL%%.*}
else
  PRERELEASE=false
  CHANNEL=stable
fi
WORK_ROOT=${PLUGSCRIBE_WORK_ROOT:-"$HOME/plugscribe-work"}
ARTIFACT_ROOT=${PLUGSCRIBE_CI_ARTIFACTS:-"$WORK_ROOT/ci-artifacts"}
ARTIFACT_DIR="$ARTIFACT_ROOT/macos/${CI_PIPELINE_NUMBER}-${COMMIT}"

# Assets come from the command line, then PLUGSCRIBE_RELEASE_ASSETS (space
# separated), then the default arm64 DMG. This lets one release carry the
# Apple Silicon and Intel DMGs from the same macOS pipeline.
ASSETS=("$@")
if [[ ${#ASSETS[@]} -eq 0 && -n "${PLUGSCRIBE_RELEASE_ASSETS:-}" ]]; then
  read -r -a ASSETS <<<"$PLUGSCRIBE_RELEASE_ASSETS"
fi
if [[ ${#ASSETS[@]} -eq 0 ]]; then
  ASSETS=(
    "$ARTIFACT_DIR/PlugScribe-${VERSION}-macos-arm64.dmg"
    "$ARTIFACT_DIR/PlugScribe-${VERSION}-macos-intel.dmg"
  )
fi
for asset in "${ASSETS[@]}"; do
  [[ -f "$asset" ]] || { echo "release asset is missing: $asset" >&2; exit 1; }
done

API_ROOT=${FORGEJO_API_ROOT:?FORGEJO_API_ROOT is required}
REPOSITORY=${FORGEJO_REPOSITORY:?FORGEJO_REPOSITORY is required}
RELEASE_BODY="Windows x64 and macOS (Apple Silicon and Intel) ${CHANNEL} release. Installers are unsigned; the operating system may require a manual confirmation before opening."

request() {
  curl --fail --silent --show-error \
    --header "Authorization: token ${FORGEJO_RELEASE_TOKEN}" \
    --header 'Accept: application/json' \
    "$@"
}

release_json=$(request "$API_ROOT/repos/$REPOSITORY/releases/tags/$TAG" 2>/dev/null || true)
if [[ -z "$release_json" ]]; then
  create_payload=$(python3 - "$TAG" "$CI_COMMIT_SHA" "$RELEASE_BODY" "$PRERELEASE" <<'PY'
import json
import sys

print(json.dumps({
    "tag_name": sys.argv[1],
    "target_commitish": sys.argv[2],
    "name": f"PlugScribe {sys.argv[1]}",
    "body": sys.argv[3],
    "prerelease": sys.argv[4].lower() == "true",
}))
PY
)
  release_json=$(request --request POST --header 'Content-Type: application/json' --data "$create_payload" "$API_ROOT/repos/$REPOSITORY/releases")
else
  release_id=$(python3 -c 'import json,sys; print(json.load(sys.stdin)["id"])' <<<"$release_json")
  update_payload=$(python3 - "$RELEASE_BODY" "$PRERELEASE" <<'PY'
import json
import sys

print(json.dumps({"body": sys.argv[1], "prerelease": sys.argv[2].lower() == "true"}))
PY
)
  release_json=$(request --request PATCH --header 'Content-Type: application/json' --data "$update_payload" "$API_ROOT/repos/$REPOSITORY/releases/$release_id")
fi

release_id=$(python3 -c 'import json,sys; print(json.load(sys.stdin)["id"])' <<<"$release_json")

content_type() {
  case "$1" in
    *.dmg) echo 'application/x-apple-diskimage' ;;
    *.exe) echo 'application/octet-stream' ;;
    *) echo 'application/octet-stream' ;;
  esac
}

for asset in "${ASSETS[@]}"; do
  asset_name=$(basename "$asset")
  if RELEASE_JSON="$release_json" python3 - "$asset_name" <<'PY'
import json
import os
import sys

name = sys.argv[1]
release = json.loads(os.environ["RELEASE_JSON"])
raise SystemExit(0 if any(item.get("name") == name for item in release.get("assets", [])) else 1)
PY
  then
    echo "release asset already present: $asset_name"
    continue
  fi

  request --request POST \
    --form "attachment=@${asset};type=$(content_type "$asset")" \
    "$API_ROOT/repos/$REPOSITORY/releases/$release_id/assets?name=$asset_name" >/dev/null

  verified=$(request "$API_ROOT/repos/$REPOSITORY/releases/$release_id")
  RELEASE_JSON="$verified" python3 - "$asset_name" "$(stat -f '%z' "$asset")" <<'PY'
import json
import os
import sys

name, expected_size = sys.argv[1], int(sys.argv[2])
for asset in json.loads(os.environ["RELEASE_JSON"]).get("assets", []):
    if asset.get("name") == name and asset.get("size") == expected_size:
        print(f"release asset published: {name}")
        raise SystemExit(0)
raise SystemExit("release asset upload could not be verified")
PY
done
