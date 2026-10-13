#!/usr/bin/env bash
set -euo pipefail

# Publish the macOS package staged by ci.sh. The token is supplied only by a
# protected Woodpecker secret; it must never be committed or printed.
: "${FORGEJO_RELEASE_TOKEN:?FORGEJO_RELEASE_TOKEN is required}"
: "${CI_COMMIT_SHA:?CI_COMMIT_SHA is required}"
: "${CI_PIPELINE_NUMBER:?CI_PIPELINE_NUMBER is required}"

TAG=${CI_COMMIT_TAG:-${PLUGSCRIBE_RELEASE_TAG:-}}
if [[ ! "$TAG" =~ ^v[0-9]+\.[0-9]+\.[0-9]+(-[A-Za-z]+\.[0-9]+)?$ ]]; then
  echo "A release tag is required (CI_COMMIT_TAG or PLUGSCRIBE_RELEASE_TAG)." >&2
  exit 1
fi

COMMIT=$(printf '%s' "$CI_COMMIT_SHA" | tr '[:upper:]' '[:lower:]')
ARTIFACT_ROOT=${PLUGSCRIBE_CI_ARTIFACTS:-"$HOME/plugscribe-ci-artifacts"}
ARTIFACT_DIR="$ARTIFACT_ROOT/macos/${CI_PIPELINE_NUMBER}-${COMMIT}"
ASSET=${PLUGSCRIBE_RELEASE_ASSET:-"$ARTIFACT_DIR/PlugScribe-unsigned-arm64.dmg"}
[[ -f "$ASSET" ]]

API_ROOT=${FORGEJO_API_ROOT:-http://192.168.0.111:3010/api/v1}
REPOSITORY=${FORGEJO_REPOSITORY:-huanghe/plugscribe}
RELEASE_BODY='Windows x64 and macOS (Apple Silicon and Intel) beta release. Installers are unsigned; the operating system may require a manual confirmation before opening.'

request() {
  curl --fail --silent --show-error \
    --header "Authorization: token ${FORGEJO_RELEASE_TOKEN}" \
    --header 'Accept: application/json' \
    "$@"
}

release_json=$(request "$API_ROOT/repos/$REPOSITORY/releases/tags/$TAG" 2>/dev/null || true)
if [[ -z "$release_json" ]]; then
  create_payload=$(python3 - "$TAG" "$CI_COMMIT_SHA" "$RELEASE_BODY" <<'PY'
import json
import sys

print(json.dumps({
    "tag_name": sys.argv[1],
    "target_commitish": sys.argv[2],
    "name": f"PlugScribe {sys.argv[1]}",
    "body": sys.argv[3],
    "prerelease": True,
}))
PY
)
  release_json=$(request --request POST --header 'Content-Type: application/json' --data "$create_payload" "$API_ROOT/repos/$REPOSITORY/releases")
else
  release_id=$(python3 -c 'import json,sys; print(json.load(sys.stdin)["id"])' <<<"$release_json")
  update_payload=$(python3 - "$RELEASE_BODY" <<'PY'
import json
import sys

print(json.dumps({"body": sys.argv[1], "prerelease": True}))
PY
)
  release_json=$(request --request PATCH --header 'Content-Type: application/json' --data "$update_payload" "$API_ROOT/repos/$REPOSITORY/releases/$release_id")
fi

release_id=$(python3 -c 'import json,sys; print(json.load(sys.stdin)["id"])' <<<"$release_json")
asset_name=$(basename "$ASSET")
if RELEASE_JSON="$release_json" python3 - "$asset_name" <<'PY'
import json
import os
import sys

name = sys.argv[1]
release = json.loads(os.environ["RELEASE_JSON"])
raise SystemExit(0 if any(asset.get("name") == name for asset in release.get("assets", [])) else 1)
PY
then
  echo "macOS release asset already present: $asset_name"
  exit 0
fi

request --request POST \
  --form "attachment=@${ASSET};type=application/x-apple-diskimage" \
  "$API_ROOT/repos/$REPOSITORY/releases/$release_id/assets?name=$asset_name" >/dev/null

verified=$(request "$API_ROOT/repos/$REPOSITORY/releases/$release_id")
RELEASE_JSON="$verified" python3 - "$asset_name" "$(stat -f '%z' "$ASSET")" <<'PY'
import json
import os
import sys

name, expected_size = sys.argv[1], int(sys.argv[2])
for asset in json.loads(os.environ["RELEASE_JSON"]).get("assets", []):
    if asset.get("name") == name and asset.get("size") == expected_size:
        print(f"macOS release asset published: {name}")
        raise SystemExit(0)
raise SystemExit("macOS release asset upload could not be verified")
PY
