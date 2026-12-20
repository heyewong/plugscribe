#!/usr/bin/env python3
"""Tests for the GitHub main -> Forgejo main reverse sync."""

from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packaging" / "release"))

from sync_github_main import SyncError, classify, sync_github_main  # noqa: E402


def git(cwd: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", *args], cwd=cwd, capture_output=True, text=True, check=True
    )
    return done.stdout.strip()


def init_repos(base: Path):
    """Create a GitHub bare repo and a Forgejo bare repo sharing one seed commit."""

    seed = base / "seed"
    seed.mkdir()
    git(seed, "init", "-b", "main")
    git(seed, "config", "user.email", "test@example.invalid")
    git(seed, "config", "user.name", "test")
    (seed / "file.txt").write_text("seed\n")
    git(seed, "add", "file.txt")
    git(seed, "commit", "-m", "seed")

    github = base / "github.git"
    forgejo = base / "forgejo.git"
    git(base, "clone", "--bare", str(seed), str(github))
    git(base, "clone", "--bare", str(seed), str(forgejo))
    return seed, github, forgejo


def commit_on(cwd: Path, name: str, message: str) -> str:
    (cwd / name).write_text(message + "\n")
    git(cwd, "add", name)
    git(cwd, "commit", "-m", message)
    return git(cwd, "rev-parse", "HEAD")


class ClassifyTests(unittest.TestCase):
    def test_relations(self):
        edges = {("a", "b"), ("b", "c")}

        def ancestor(x, y):
            return x == y or x in {a for a, b in edges if b == y} or (x == "a" and y == "c")

        self.assertEqual(
            classify(github_main="b", local_main="b", is_ancestor=ancestor), "in-sync"
        )
        self.assertEqual(
            classify(github_main="a", local_main="c", is_ancestor=ancestor), "forgejo-ahead"
        )
        self.assertEqual(
            classify(github_main="c", local_main="a", is_ancestor=ancestor), "github-ahead"
        )
        self.assertEqual(
            classify(github_main="b", local_main="c", is_ancestor=ancestor), "forgejo-ahead"
        )

    def test_unrelated_histories_are_diverged(self):
        self.assertEqual(
            classify(github_main="x", local_main="y", is_ancestor=lambda a, b: False),
            "diverged",
        )


class SyncIntegrationTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        seed, self.github, self.forgejo = init_repos(self.base)
        self.work = self.base / "work"
        git(self.base, "clone", str(self.forgejo), str(self.work))
        git(self.work, "config", "user.email", "test@example.invalid")
        git(self.work, "config", "user.name", "test")
        self.ghwork = self.base / "ghwork"
        git(self.base, "clone", str(self.github), str(self.ghwork))
        git(self.ghwork, "config", "user.email", "test@example.invalid")
        git(self.ghwork, "config", "user.name", "test")

    def tearDown(self):
        self._tmp.cleanup()

    def sync(self):
        return sync_github_main(
            repo=self.work,
            github_url=str(self.github),
            forgejo_remote=str(self.forgejo),
        )

    def test_in_sync_is_a_noop(self):
        self.assertIn("nothing to sync", self.sync())
        self.assertEqual(
            git(self.forgejo, "rev-parse", "main"), git(self.work, "rev-parse", "HEAD")
        )

    def test_github_ahead_fast_forwards_forgejo_main(self):
        sha = commit_on(self.ghwork, "pr.txt", "github pr merge")
        git(self.ghwork, "push", "origin", "main")
        summary = self.sync()
        self.assertIn("fast-forwarded", summary)
        self.assertEqual(git(self.forgejo, "rev-parse", "main"), sha)

    def test_forgejo_ahead_is_left_alone(self):
        local = commit_on(self.work, "local.txt", "forgejo commit")
        git(self.work, "push", "origin", "main")
        self.assertIn("nothing to sync", self.sync())
        self.assertEqual(git(self.forgejo, "rev-parse", "main"), local)

    def test_diverged_histories_merge_github_main_into_forgejo_main(self):
        local = commit_on(self.work, "local.txt", "forgejo commit")
        git(self.work, "push", "origin", "main")
        github_sha = commit_on(self.ghwork, "pr.txt", "github pr merge")
        git(self.ghwork, "push", "origin", "main")

        summary = self.sync()
        self.assertIn("merged GitHub main", summary)
        merged = git(self.forgejo, "rev-parse", "main")
        self.assertNotEqual(merged, local)
        self.assertNotEqual(merged, github_sha)
        self.assertEqual(git(self.forgejo, "rev-list", "--parents", "-n", "1", "main").split()[1:], [local, github_sha])

    def test_conflicting_merge_fails_closed(self):
        commit_on(self.work, "file.txt", "forgejo side")
        git(self.work, "push", "origin", "main")
        commit_on(self.ghwork, "file.txt", "github side")
        git(self.ghwork, "push", "origin", "main")
        with self.assertRaises(SyncError):
            self.sync()


class SyncWorkflowShapeTests(unittest.TestCase):
    def test_workflow_only_runs_on_cron(self):
        workflow = (ROOT / ".woodpecker" / "sync-github-main.yml").read_text(encoding="utf-8")
        lines = workflow.splitlines()
        index = next(i for i, line in enumerate(lines) if line.strip() == "when:")
        self.assertEqual(lines[index + 1].strip(), "- event: [cron, manual]")
        self.assertIn("packaging/release/sync_github_main.py", workflow)
        self.assertIn("from_secret: plugscribe_forgejo_sync_token", workflow)
        self.assertIn("from_secret: plugscribe_clone_token", workflow)


if __name__ == "__main__":
    unittest.main()
