import io
import json
import os
import tarfile
import tempfile
import unittest
import zipfile

from gh_zip_backup.archiver import format_size, write_archive
from gh_zip_backup.github import GitHubClient
from .fakes import FakeResponse, FakeSession, make_tar_gz

API = "https://api.github.com"

REPO_A = {
    "name": "repo-a",
    "full_name": "octocat/repo-a",
    "default_branch": "main",
    "fork": False,
    "archived": False,
    "language": "Python",
    "size": 1,
    "html_url": "https://github.com/octocat/repo-a",
}


def make_client(routes):
    return GitHubClient(session=FakeSession(routes), sleep=lambda seconds: None)


class WriteArchiveTests(unittest.TestCase):
    def test_builds_zip_with_clean_paths_permissions_and_manifest(self):
        payload = make_tar_gz(
            "octocat-repo-a-abc123",
            {
                "hello.txt": (b"hello world", 0o644),
                "scripts/run.sh": (b"#!/bin/sh\n", 0o755),
            },
        )
        routes = {f"{API}/repos/octocat/repo-a/tarball/main": FakeResponse(content=payload)}
        client = make_client(routes)

        with tempfile.TemporaryDirectory() as tmpdir:
            out = os.path.join(tmpdir, "backup.zip")
            stats = write_archive(client, [REPO_A], out, account="octocat", log=lambda msg: None)

            with zipfile.ZipFile(out) as zf:
                self.assertEqual(
                    sorted(zf.namelist()),
                    ["manifest.json", "repo-a/hello.txt", "repo-a/scripts/run.sh"],
                )
                self.assertEqual(zf.read("repo-a/hello.txt"), b"hello world")
                run_sh = zf.getinfo("repo-a/scripts/run.sh")
                self.assertEqual((run_sh.external_attr >> 16) & 0o777, 0o755)
                manifest = json.loads(zf.read("manifest.json"))
                self.assertEqual(manifest["account"], "octocat")
                self.assertEqual(manifest["repository_count"], 1)
                self.assertEqual(manifest["repositories"][0]["full_name"], "octocat/repo-a")

        self.assertEqual(len(stats["archived"]), 1)
        self.assertEqual(stats["files"], 2)
        self.assertEqual(stats["skipped"], [])

    def test_empty_repository_is_skipped_and_reported(self):
        routes = {
            f"{API}/repos/octocat/empty/tarball/main": FakeResponse(
                409, json_data={"message": "Repository is empty."}
            ),
        }
        client = make_client(routes)
        repo = {"name": "empty", "full_name": "octocat/empty", "default_branch": "main", "size": 0}

        with tempfile.TemporaryDirectory() as tmpdir:
            out = os.path.join(tmpdir, "backup.zip")
            stats = write_archive(client, [repo], out, account="octocat", log=lambda msg: None)
            with zipfile.ZipFile(out) as zf:
                self.assertEqual(zf.namelist(), ["manifest.json"])
                manifest = json.loads(zf.read("manifest.json"))
                self.assertEqual(manifest["repository_count"], 0)
                self.assertEqual(manifest["skipped_count"], 1)
                self.assertEqual(
                    manifest["skipped"][0]["reason"],
                    "repository is empty or missing (HTTP 404/409)",
                )

        self.assertEqual(stats["archived"], [])
        self.assertEqual(stats["skipped"][0]["full_name"], "octocat/empty")

    def test_corrupt_tarball_is_skipped(self):
        routes = {
            f"{API}/repos/octocat/broken/tarball/main": FakeResponse(content=b"definitely not a tarball")
        }
        client = make_client(routes)
        repo = {"name": "broken", "full_name": "octocat/broken", "default_branch": "main", "size": 1}
        with tempfile.TemporaryDirectory() as tmpdir:
            out = os.path.join(tmpdir, "backup.zip")
            stats = write_archive(client, [repo], out, account="octocat", log=lambda msg: None)
        self.assertEqual(len(stats["skipped"]), 1)
        self.assertIn("tarball", stats["skipped"][0]["reason"])

    def test_unsafe_member_paths_are_dropped(self):
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz") as tf:
            info = tarfile.TarInfo("octocat-evil-sha/../../../evil.txt")
            data = b"evil"
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))
        routes = {f"{API}/repos/octocat/evil/tarball/main": FakeResponse(content=buf.getvalue())}
        client = make_client(routes)
        repo = {"name": "evil", "full_name": "octocat/evil", "default_branch": "main", "size": 1}
        with tempfile.TemporaryDirectory() as tmpdir:
            out = os.path.join(tmpdir, "backup.zip")
            stats = write_archive(client, [repo], out, account="octocat", log=lambda msg: None)
            with zipfile.ZipFile(out) as zf:
                self.assertEqual(zf.namelist(), ["manifest.json"])
        self.assertEqual(stats["files"], 0)

    def test_format_size(self):
        self.assertEqual(format_size(512), "512 B")
        self.assertIn("KB", format_size(2048))
        self.assertIn("MB", format_size(5 * 1024 * 1024))
