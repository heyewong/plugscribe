# Packaging

Two lanes build the installers; both resolve their release version from the
same place and stage their own candidate directory.

| Lane | Entry | Output |
| --- | --- | --- |
| macOS (arm64 + x86_64) | `packaging/macos/ci.sh` | ephemeral `release/PlugScribe-v<version>-macos-<arch>/` → staged DMGs in `PLUGSCRIBE_WORK_ROOT/ci-artifacts/` |
| Windows (x64) | `packaging/windows/ci.ps1` | ephemeral `build/windows-beta3/installer/` → staged installer in `PLUGSCRIBE_WORK_ROOT/ci-artifacts/` |

Both lanes also ship the read-only MCP stdio entrypoint: macOS
`Contents/Resources/bin/plugscribe-mcp`, Windows
`backend/mcp/PlugScribeMCP.exe`. The in-app MCP settings page generates the
matching `mcpServers` command for the current installation.

Each lane ends by staging its own candidate: it verifies the payload it just
built, copies it with its checksum, and writes `RELEASE-CANDIDATE.json`. The
workflow steps only run the lane; publishing is a separate tag-gated step that
reads the staged directory.

`PLUGSCRIBE_WORK_ROOT` defaults to `~/plugscribe-work` on macOS and
`%USERPROFILE%\plugscribe-work` on Windows. Developer-machine dependency caches
default to `<work-root>/cache/build-deps`. The in-repo `build/` and `release/`
trees are transient and must be removed or moved into the work root when the
task ends.

## Release version

`packaging/release_version.py` is the only place that decides it:

1. `--version` / `PLUGSCRIBE_VERSION`
2. `CI_COMMIT_TAG`
3. the newest reachable `vX.Y.Z` tag

Nothing under `packaging/` keeps a version constant, so a release needs a tag
and nothing else. Locally, run `git fetch --tags` first: a build is labelled
with the newest tag your clone can see, and the resolver fails rather than
inventing a version when there is none.

A push build therefore carries the *previous* release's version string, so a
candidate file can have the same name as a published installer while holding
different bytes (measured: a candidate labelled `0.1.0-beta.11` differs from the
published `0.1.0-beta.11` DMG by 26 bytes). Candidates live only in the CI
artifact directory and publishing is tag-gated; never swap a candidate into a
release or compare installers by filename.

`release_self_use.py` with no `--version` uses the same resolver, so a local
candidate carries the same label a push pipeline would give it.

## macOS staging

`packaging/macos/stage_candidate.py` is the only place that decides whether a
build is publishable. For each architecture it re-runs `audit_release.py` with
`--verify-dmg`, checks `RELEASE_MANIFEST.json` and `SHA256SUMS.txt` against the
bytes on disk, then copies the DMGs to the artifact root and the metadata to
per-architecture subdirectories before writing `RELEASE-CANDIDATE.json`.
