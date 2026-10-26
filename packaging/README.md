# Packaging

Two lanes build the installers; both resolve their release version from the
same place and stage their own candidate directory.

| Lane | Entry | Output |
| --- | --- | --- |
| macOS (arm64 + x86_64) | `packaging/macos/ci.sh` | `release/PlugScribe-v<version>-macos-<arch>/` → staged DMGs |
| Windows (x64) | `packaging/windows/ci.ps1` | `build/windows-beta3/installer/` → staged installer |

Each lane ends by staging its own candidate: it verifies the payload it just
built, copies it with its checksum, and writes `RELEASE-CANDIDATE.json`. The
workflow steps only run the lane; publishing is a separate tag-gated step that
reads the staged directory.

## Release version

`packaging/release_version.py` is the only place that decides it:

1. `--version` / `PLUGSCRIBE_VERSION`
2. `CI_COMMIT_TAG`
3. the newest reachable `vX.Y.Z` tag

Nothing under `packaging/` keeps a version constant, so a release needs a tag
and nothing else. Locally, run `git fetch --tags` first: a build is labelled
with the newest tag your clone can see, and the resolver fails rather than
inventing a version when there is none.

`release_self_use.py` with no `--version` uses the same resolver, so a local
candidate carries the same label a push pipeline would give it.

## macOS staging

`packaging/macos/stage_candidate.py` is the only place that decides whether a
build is publishable. For each architecture it re-runs `audit_release.py` with
`--verify-dmg`, checks `RELEASE_MANIFEST.json` and `SHA256SUMS.txt` against the
bytes on disk, then copies the DMGs to the artifact root and the metadata to
per-architecture subdirectories before writing `RELEASE-CANDIDATE.json`.
