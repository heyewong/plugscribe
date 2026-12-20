#!/usr/bin/env python3
"""Publish one tagged PlugScribe release to both the Forgejo and GitHub Releases.

The macOS and Windows workflows each build their own installers and upload
them to the Forgejo Release for the tag. This script is the fan-in step that
runs only after both of them succeeded for the same tag:

* download the three installers from the Forgejo Release and hash them;
* write one global ``SHA256SUMS.txt`` (``<sha256>  <filename>`` per line);
* upload that file to the Forgejo Release;
* mirror the exact same bytes (three installers + ``SHA256SUMS.txt``) to the
  GitHub Release, creating the release when it does not exist yet;
* verify that both remotes carry the same four assets with matching size and
  SHA-256.

An asset that already exists is accepted only when its bytes match. Anything
that does not match is a hard failure: a release is never silently re-uploaded
or overwritten.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

TAG_PATTERN = re.compile(r"^v([0-9]+\.[0-9]+\.[0-9]+(?:-[A-Za-z]+\.[0-9]+)?)$")
CHECKSUM_NAME = "SHA256SUMS.txt"
GITHUB_API = "https://api.github.com"
GITHUB_UPLOADS = "https://uploads.github.com"
GITHUB_API_VERSION = "2022-11-28"
RELEASE_BODY = (
    "Windows x64 and macOS (Apple Silicon and Intel) {channel} release. "
    "Installers are unsigned; the operating system may require a manual confirmation before opening."
)


class ReleasePublishError(RuntimeError):
    """Raised when a release cannot be published or verified."""


def installer_names(version: str) -> tuple[str, ...]:
    """The three installer filenames a release of ``version`` must carry."""

    return (
        f"PlugScribe-{version}-macos-arm64.dmg",
        f"PlugScribe-{version}-macos-intel.dmg",
        f"PlugScribe-{version}-windows-x64.exe",
    )


def release_channel(tag: str) -> str:
    """Return the release channel named by a tag (``stable`` or prerelease)."""

    suffix = tag.partition("-")[2]
    return suffix.split(".")[0] if suffix else "stable"


def release_body(tag: str) -> str:
    return RELEASE_BODY.format(channel=release_channel(tag))


def checksum_text(records: dict[str, tuple[int, str]], names: tuple[str, ...]) -> str:
    """Build the combined ``SHA256SUMS.txt`` contents in a stable order."""

    return "".join(f"{records[name][1]}  {name}\n" for name in names)


def _json(payload: bytes) -> dict:
    try:
        value = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ReleasePublishError("remote returned invalid JSON") from exc
    if not isinstance(value, dict):
        raise ReleasePublishError("remote returned an unexpected JSON payload")
    return value


def _download(opener, request: urllib.request.Request, dest: Path) -> tuple[int, str]:
    """Stream one response body into ``dest``; return its size and SHA-256."""

    try:
        response = opener(request, timeout=600)
    except urllib.error.HTTPError as exc:
        raise ReleasePublishError(f"download failed: HTTP {exc.code} for {request.full_url}") from exc
    except urllib.error.URLError as exc:
        raise ReleasePublishError(f"download failed: {exc.reason}") from exc
    with response:
        status = getattr(response, "status", 200)
        if status != 200:
            raise ReleasePublishError(f"download failed: HTTP {status} for {request.full_url}")
        digest = hashlib.sha256()
        size = 0
        with dest.open("wb") as handle:
            while True:
                chunk = response.read(1 << 20)
                if not chunk:
                    break
                handle.write(chunk)
                digest.update(chunk)
                size += len(chunk)
    return size, digest.hexdigest()


class ForgejoReleaseClient:
    """Minimal Forgejo release API client (token header, JSON)."""

    def __init__(self, api_root: str, repository: str, token: str, opener=None):
        if not api_root or not repository or not token:
            raise ReleasePublishError(
                "FORGEJO_API_ROOT, FORGEJO_REPOSITORY and FORGEJO_RELEASE_TOKEN are required"
            )
        self.api_root = api_root.rstrip("/")
        self.repository = repository
        self.token = token
        if opener is None:
            # The Forgejo API is on the internal network. Python's proxy bypass
            # does not understand CIDR no_proxy entries, so use a direct opener
            # rather than sending this request through the HTTP proxy that the
            # GitHub side needs.
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({})).open
        self.opener = opener

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"token {self.token}", "Accept": "application/json"}

    def get_release_by_tag(self, tag: str) -> dict | None:
        url = f"{self.api_root}/repos/{self.repository}/releases/tags/{urllib.parse.quote(tag)}"
        request = urllib.request.Request(url, headers=self._headers())
        try:
            with self.opener(request, timeout=120) as response:
                return _json(response.read())
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return None
            raise ReleasePublishError(f"Forgejo release lookup failed with HTTP {exc.code}") from exc
        except urllib.error.URLError as exc:
            raise ReleasePublishError(f"Forgejo release lookup failed: {exc.reason}") from exc

    def download_asset(self, asset: dict, dest: Path) -> tuple[int, str]:
        url = asset.get("browser_download_url")
        if not isinstance(url, str) or not url:
            raise ReleasePublishError(f"Forgejo asset {asset.get('name')!r} has no download URL")
        # A public repository serves its Release assets anonymously; try that
        # first. A private repository answers 401 and the token is retried.
        try:
            return _download(self.opener, urllib.request.Request(url), dest)
        except ReleasePublishError as first:
            request = urllib.request.Request(url, headers={"Authorization": f"token {self.token}"})
            try:
                return _download(self.opener, request, dest)
            except ReleasePublishError:
                raise first from None

    def upload_asset(self, release_id: int, path: Path, name: str) -> None:
        boundary = "----plugscribe-release-" + secrets.token_hex(16)
        body = (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="attachment"; filename="{name}"\r\n'
            "Content-Type: text/plain; charset=utf-8\r\n\r\n"
        ).encode("utf-8") + path.read_bytes() + f"\r\n--{boundary}--\r\n".encode("utf-8")
        url = (
            f"{self.api_root}/repos/{self.repository}/releases/{release_id}"
            f"/assets?name={urllib.parse.quote(name)}"
        )
        request = urllib.request.Request(
            url,
            data=body,
            method="POST",
            headers={
                **self._headers(),
                "Content-Type": f"multipart/form-data; boundary={boundary}",
                "Content-Length": str(len(body)),
            },
        )
        try:
            with self.opener(request, timeout=120) as response:
                response.read()
        except urllib.error.HTTPError as exc:
            raise ReleasePublishError(
                f"Forgejo upload of {name} failed with HTTP {exc.code}"
            ) from exc
        except urllib.error.URLError as exc:
            raise ReleasePublishError(f"Forgejo upload of {name} failed: {exc.reason}") from exc


class GithubReleaseClient:
    """Minimal GitHub Release API client (JSON + asset upload)."""

    def __init__(
        self,
        repository: str,
        token: str,
        opener=None,
        api_base: str = GITHUB_API,
        uploads_base: str = GITHUB_UPLOADS,
    ):
        if not repository or not token:
            raise ReleasePublishError("PLUGSCRIBE_GITHUB_REPOSITORY and GITHUB_RELEASE_TOKEN are required")
        self.repository = repository
        self.token = token
        self.opener = opener or urllib.request.urlopen
        self.api_base = api_base.rstrip("/")
        self.uploads_base = uploads_base.rstrip("/")

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": GITHUB_API_VERSION,
        }

    def get_release_by_tag(self, tag: str) -> dict | None:
        url = f"{self.api_base}/repos/{self.repository}/releases/tags/{urllib.parse.quote(tag)}"
        request = urllib.request.Request(url, headers=self._headers())
        try:
            with self.opener(request, timeout=120) as response:
                return _json(response.read())
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return None
            raise ReleasePublishError(f"GitHub release lookup failed with HTTP {exc.code}") from exc
        except urllib.error.URLError as exc:
            raise ReleasePublishError(f"GitHub release lookup failed: {exc.reason}") from exc

    def create_release(
        self, *, tag: str, commit: str, name: str, body: str, prerelease: bool, draft: bool = False
    ) -> dict:
        payload = json.dumps(
            {
                "tag_name": tag,
                "target_commitish": commit,
                "name": name,
                "body": body,
                "draft": draft,
                "prerelease": prerelease,
            }
        ).encode("utf-8")
        request = urllib.request.Request(
            f"{self.api_base}/repos/{self.repository}/releases",
            data=payload,
            method="POST",
            headers={**self._headers(), "Content-Type": "application/json"},
        )
        try:
            with self.opener(request, timeout=120) as response:
                return _json(response.read())
        except urllib.error.HTTPError as exc:
            raise ReleasePublishError(f"GitHub release creation failed with HTTP {exc.code}") from exc
        except urllib.error.URLError as exc:
            raise ReleasePublishError(f"GitHub release creation failed: {exc.reason}") from exc

    def get_release(self, release_id: int) -> dict | None:
        url = f"{self.api_base}/repos/{self.repository}/releases/{release_id}"
        request = urllib.request.Request(url, headers=self._headers())
        try:
            with self.opener(request, timeout=120) as response:
                return _json(response.read())
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return None
            raise ReleasePublishError(f"GitHub release lookup failed with HTTP {exc.code}") from exc
        except urllib.error.URLError as exc:
            raise ReleasePublishError(f"GitHub release lookup failed: {exc.reason}") from exc

    def publish_release(self, release_id: int) -> dict:
        """Flip a draft release to published (draft=false) after its assets are complete."""

        payload = json.dumps({"draft": False}).encode("utf-8")
        request = urllib.request.Request(
            f"{self.api_base}/repos/{self.repository}/releases/{release_id}",
            data=payload,
            method="PATCH",
            headers={**self._headers(), "Content-Type": "application/json"},
        )
        try:
            with self.opener(request, timeout=120) as response:
                return _json(response.read())
        except urllib.error.HTTPError as exc:
            raise ReleasePublishError(
                f"GitHub release publication failed with HTTP {exc.code}"
            ) from exc
        except urllib.error.URLError as exc:
            raise ReleasePublishError(f"GitHub release publication failed: {exc.reason}") from exc

    def upload_asset(self, release: dict, path: Path, name: str) -> dict:
        template = release.get("upload_url") or (
            f"{self.uploads_base}/repos/{self.repository}/releases/{release['id']}/assets{{?name,label}}"
        )
        url = template.split("{", 1)[0] + "?name=" + urllib.parse.quote(name)
        headers = {
            **self._headers(),
            "Content-Type": "application/octet-stream",
            "Content-Length": str(path.stat().st_size),
        }
        with path.open("rb") as handle:
            request = urllib.request.Request(url, data=handle, method="POST", headers=headers)
            try:
                with self.opener(request, timeout=600) as response:
                    return _json(response.read())
            except urllib.error.HTTPError as exc:
                raise ReleasePublishError(
                    f"GitHub upload of {name} failed with HTTP {exc.code}"
                ) from exc
            except urllib.error.URLError as exc:
                raise ReleasePublishError(f"GitHub upload of {name} failed: {exc.reason}") from exc


def _github_asset_digest(asset: dict) -> str | None:
    value = asset.get("digest")
    if isinstance(value, str) and value.startswith("sha256:"):
        return value[len("sha256:") :]
    return None


def publish_release(*, tag: str, commit: str, forgejo, github, workdir: Path) -> dict:
    """Aggregate both remotes for one tag. Returns the verified asset summary."""

    match = TAG_PATTERN.fullmatch(tag or "")
    if match is None:
        raise ReleasePublishError(f"a release tag is required, got {tag!r}")
    if not re.fullmatch(r"[0-9a-fA-F]{40}", commit or ""):
        raise ReleasePublishError("CI_COMMIT_SHA must be 40 hexadecimal characters")
    version = match.group(1)
    names = installer_names(version)
    expected_names = (*names, CHECKSUM_NAME)

    forgejo_release = forgejo.get_release_by_tag(tag)
    if forgejo_release is None:
        raise ReleasePublishError(
            f"Forgejo Release for {tag} not found: the macOS and Windows workflows must "
            "upload their installers before the release workflow runs"
        )
    forgejo_assets = {asset["name"]: asset for asset in forgejo_release.get("assets", [])}
    for name in names:
        if name not in forgejo_assets:
            raise ReleasePublishError(f"Forgejo Release {tag} is missing installer {name}")

    records: dict[str, tuple[int, str]] = {}
    for name in names:
        dest = workdir / name
        size, digest = forgejo.download_asset(forgejo_assets[name], dest)
        declared = forgejo_assets[name].get("size")
        if declared is not None and int(declared) != size:
            raise ReleasePublishError(
                f"Forgejo asset {name} is {size} bytes but its metadata says {declared}"
            )
        records[name] = (size, digest)

    checksum_bytes = checksum_text(records, names).encode("utf-8")
    checksum_digest = hashlib.sha256(checksum_bytes).hexdigest()
    checksum_path = workdir / CHECKSUM_NAME
    checksum_path.write_bytes(checksum_bytes)

    existing_checksum = forgejo_assets.get(CHECKSUM_NAME)
    if existing_checksum is None:
        forgejo.upload_asset(forgejo_release["id"], checksum_path, CHECKSUM_NAME)
    else:
        _, existing_digest = forgejo.download_asset(existing_checksum, workdir / "existing-SHA256SUMS.txt")
        if existing_digest != checksum_digest:
            raise ReleasePublishError(
                f"Forgejo Release {tag} already has a different {CHECKSUM_NAME}; refusing to overwrite it"
            )

    prerelease = "-" in version
    gh_release = github.get_release_by_tag(tag)
    created_draft = False
    if gh_release is None:
        # Draft first: a release is only visible once every asset has been
        # uploaded and verified. This also covers the window where the tag
        # already reached GitHub through the push mirror while the installers
        # are still being built.
        gh_release = github.create_release(
            tag=tag,
            commit=commit,
            name=f"PlugScribe {tag}",
            body=release_body(tag),
            prerelease=prerelease,
            draft=True,
        )
        created_draft = True

    gh_assets = {asset["name"]: asset for asset in gh_release.get("assets", [])}
    for name in expected_names:
        if name == CHECKSUM_NAME:
            digest = checksum_digest
            size = len(checksum_bytes)
        else:
            digest = records[name][1]
            size = records[name][0]
        existing = gh_assets.get(name)
        if existing is not None:
            if existing.get("size") != size or _github_asset_digest(existing) != digest:
                raise ReleasePublishError(
                    f"GitHub Release {tag} already has {name} with different bytes; refusing to overwrite it"
                )
            continue
        uploaded = github.upload_asset(gh_release, workdir / name, name)
        if uploaded.get("name") not in (None, name):
            raise ReleasePublishError(f"GitHub returned an unexpected name for {name}")
        if uploaded.get("size") is not None and uploaded.get("size") != size:
            raise ReleasePublishError(f"GitHub upload of {name} reported the wrong size")
        uploaded_digest = _github_asset_digest(uploaded)
        if uploaded_digest is not None and uploaded_digest != digest:
            raise ReleasePublishError(f"GitHub upload of {name} reported the wrong digest")

    # Re-list both releases so the published state is verified, not assumed.
    expected_digests = {name: records[name][1] for name in names}
    expected_digests[CHECKSUM_NAME] = checksum_digest
    expected_sizes = {name: records[name][0] for name in names}
    expected_sizes[CHECKSUM_NAME] = len(checksum_bytes)
    github_after = github.get_release(gh_release["id"])
    forgejo_after = forgejo.get_release_by_tag(tag)
    for label, release in (("GitHub", github_after), ("Forgejo", forgejo_after)):
        if release is None:
            raise ReleasePublishError(f"{label} Release for {tag} disappeared during verification")
        by_name = {asset["name"]: asset for asset in release.get("assets", [])}
        if set(by_name) != set(expected_names):
            raise ReleasePublishError(
                f"{label} Release {tag} asset set is {sorted(by_name)}; expected {sorted(expected_names)}"
            )
        for name in expected_names:
            asset = by_name[name]
            if asset.get("size") != expected_sizes[name]:
                raise ReleasePublishError(
                    f"{label} Release {tag} asset {name} has size {asset.get('size')}, "
                    f"expected {expected_sizes[name]}"
                )
            if label == "GitHub" and _github_asset_digest(asset) != expected_digests[name]:
                raise ReleasePublishError(
                    f"GitHub Release {tag} asset {name} does not have the expected SHA-256"
                )

    if created_draft:
        github.publish_release(gh_release["id"])
        published = github.get_release_by_tag(tag)
        if published is None or published.get("draft"):
            raise ReleasePublishError(f"GitHub Release {tag} was not published")

    return {
        "tag": tag,
        "version": version,
        "channel": release_channel(tag),
        "prerelease": prerelease,
        "assets": [
            {"name": name, "size": expected_sizes[name], "sha256": expected_digests[name]}
            for name in expected_names
        ],
    }


def _env(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise ReleasePublishError(f"{name} is required")
    return value


def main(argv: list[str] | None = None) -> int:
    del argv  # no command line flags: everything comes from the CI environment
    try:
        tag = _env("CI_COMMIT_TAG")
        commit = _env("CI_COMMIT_SHA")
        forgejo = ForgejoReleaseClient(
            _env("FORGEJO_API_ROOT"), _env("FORGEJO_REPOSITORY"), _env("FORGEJO_RELEASE_TOKEN")
        )
        github = GithubReleaseClient(
            os.environ.get("PLUGSCRIBE_GITHUB_REPOSITORY", "heyewong/plugscribe").strip(),
            _env("GITHUB_RELEASE_TOKEN"),
        )
        with tempfile.TemporaryDirectory(prefix="plugscribe-release-") as directory:
            result = publish_release(
                tag=tag, commit=commit, forgejo=forgejo, github=github, workdir=Path(directory)
            )
        print(json.dumps(result, ensure_ascii=False, sort_keys=True))
        return 0
    except ReleasePublishError as exc:
        print(f"release publish failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
