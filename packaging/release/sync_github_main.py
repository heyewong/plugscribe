#!/usr/bin/env python3
"""Bring GitHub's main back into the internal Forgejo main.

Forgejo is the source of truth and its push mirror pushes main to GitHub.
GitHub pull requests are still allowed, so after a PR is merged on GitHub its
main advances by a commit that Forgejo has not seen. GitHub-hosted runners
cannot reach the internal Forgejo, so this reverse direction runs from the
internal Woodpecker cron workflow (``sync-github-main``):

* fetch GitHub's main;
* if GitHub main is the same or behind Forgejo main, do nothing;
* if Forgejo main is an ancestor of GitHub main, fast-forward it;
* if both moved, merge GitHub main into Forgejo main (a conflict fails the
  job and someone resolves it by hand);
* push main to Forgejo. The Forgejo → GitHub push mirror then mirrors the
  result back, which is a no-op because GitHub already has those commits.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

class SyncError(RuntimeError):
    """Raised when the GitHub main cannot be brought back to Forgejo main."""


def classify(*, github_main: str, local_main: str, is_ancestor) -> str:
    """Return how the two mains relate.

    ``is_ancestor(a, b)`` is true when commit ``a`` is an ancestor of ``b``.
    """

    if github_main == local_main:
        return "in-sync"
    if is_ancestor(github_main, local_main):
        return "forgejo-ahead"
    if is_ancestor(local_main, github_main):
        return "github-ahead"
    return "diverged"


def _git(args: list[str], *, cwd: Path, env: dict[str, str] | None = None, check: bool = True):
    completed = subprocess.run(
        ["git", *args], cwd=cwd, env=env, capture_output=True, text=True
    )
    if check and completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "").strip().splitlines()
        tail = detail[-1] if detail else f"exit {completed.returncode}"
        raise SyncError(f"git {args[0]} failed: {tail}")
    return completed


def _is_ancestor(ancestor: str, descendant: str, *, cwd: Path) -> bool:
    result = _git(["merge-base", "--is-ancestor", ancestor, descendant], cwd=cwd, check=False)
    if result.returncode == 0:
        return True
    if result.returncode == 1:
        return False
    raise SyncError("git merge-base --is-ancestor failed")


def _credential_args() -> list[str]:
    """Git arguments that feed the Forgejo token to the credential helper.

    The token is read from the environment only; it never appears in an argv
    or in the command's output.
    """

    if not os.environ.get("FORGEJO_SYNC_USERNAME") or not os.environ.get("FORGEJO_SYNC_TOKEN"):
        return []
    helper = (
        '!f() { echo "username=$FORGEJO_SYNC_USERNAME"; '
        'echo "password=$FORGEJO_SYNC_TOKEN"; }; f'
    )
    return ["-c", "credential.helper=", "-c", f"credential.helper={helper}"]


def sync_github_main(
    *,
    repo: Path,
    github_url: str,
    forgejo_remote: str,
    env: dict[str, str] | None = None,
) -> str:
    """Sync GitHub main into the current Forgejo checkout. Returns a summary."""

    ref = "refs/remotes/github-sync/main"
    _git(["fetch", "--no-tags", "--force", github_url, f"main:{ref}"], cwd=repo, env=env)
    github_main = _git(["rev-parse", ref], cwd=repo, env=env).stdout.strip()
    local_main = _git(["rev-parse", "HEAD"], cwd=repo, env=env).stdout.strip()

    relation = classify(
        github_main=github_main,
        local_main=local_main,
        is_ancestor=lambda a, b: _is_ancestor(a, b, cwd=repo),
    )
    if relation == "in-sync":
        return "GitHub main and Forgejo main are the same commit; nothing to sync"
    if relation == "forgejo-ahead":
        return "Forgejo main already contains GitHub main; nothing to sync"

    if relation == "github-ahead":
        _git(["merge", "--ff-only", github_main], cwd=repo, env=env)
    else:
        _git(
            ["merge", "--no-edit", "-m", "Merge GitHub main into Forgejo main", github_main],
            cwd=repo,
            env=env,
        )

    _git([*_credential_args(), "push", forgejo_remote, "HEAD:refs/heads/main"], cwd=repo, env=env)
    if relation == "github-ahead":
        return f"fast-forwarded Forgejo main to GitHub main {github_main[:12]}"
    return f"merged GitHub main {github_main[:12]} into Forgejo main"


def main() -> int:
    try:
        summary = sync_github_main(
            repo=Path.cwd(),
            github_url=os.environ.get("GITHUB_MAIN_URL", "https://github.com/heyewong/plugscribe.git"),
            forgejo_remote=os.environ.get(
                "FORGEJO_PUSH_REMOTE", "http://192.168.0.111:3010/huanghe/plugscribe.git"
            ),
        )
    except SyncError as exc:
        print(f"github main sync failed: {exc}", file=sys.stderr)
        return 1
    print(summary)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
