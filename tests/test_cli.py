import contextlib
import io
import os
import tempfile
import unittest
import zipfile

from gh_zip_backup.cli import main
from .fakes import FakeResponse, FakeSession, make_tar_gz

API = "https://api.github.com"


def repo(name, **kw):
    base = {
        "name": name,
        "full_name": f"octocat/{name}",
        "default_branch": "main",
        "fork": False,
        "archived": False,
        "language": "Python",
        "size": 1,
    }
    base.update(kw)
    return base


class CliTests(unittest.TestCase):
    def _routes(self):
        tarball_a = make_tar_gz("octocat-repo-a-sha", {"main.py": (b"print('hi')\n", 0o644)})
        tarball_forked = make_tar_gz("octocat-forked-sha", {"readme.md": (b"fork\n", 0o644)})
        return {
            f"{API}/users/octocat": FakeResponse(json_data={"login": "octocat", "type": "User"}),
            f"{API}/users/octocat/repos": FakeResponse(
                json_data=[repo("repo-a"), repo("forked", fork=True)]
            ),
            f"{API}/repos/octocat/repo-a/tarball/main": FakeResponse(content=tarball_a),
            f"{API}/repos/octocat/forked/tarball/main": FakeResponse(content=tarball_forked),
        }

    def test_end_to_end_creates_zip_and_skips_forks(self):
        session = FakeSession(self._routes())
        with tempfile.TemporaryDirectory() as tmpdir:
            out = os.path.join(tmpdir, "out.zip")
            code = main(["octocat", "-o", out, "--skip-forks", "-q"], session=session)
            self.assertEqual(code, 0)
            with zipfile.ZipFile(out) as zf:
                self.assertIn("repo-a/main.py", zf.namelist())
                self.assertNotIn("forked/main.py", zf.namelist())

        downloaded = [call["url"] for call in session.calls]
        self.assertNotIn(f"{API}/repos/octocat/forked/tarball/main", downloaded)

    def test_unknown_account_returns_exit_code_1(self):
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            code = main(["ghost", "-q"], session=FakeSession())
        self.assertEqual(code, 1)
        self.assertIn("error:", stderr.getvalue())

    def test_nothing_to_archive_after_filters(self):
        routes = {
            f"{API}/users/octocat": FakeResponse(json_data={"login": "octocat", "type": "User"}),
            f"{API}/users/octocat/repos": FakeResponse(json_data=[repo("forked", fork=True)]),
        }
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            code = main(["octocat", "--skip-forks"], session=FakeSession(routes))
        self.assertEqual(code, 0)
        self.assertIn("nothing to archive", stderr.getvalue())

    def test_exclude_option_is_applied(self):
        session = FakeSession(self._routes())
        with tempfile.TemporaryDirectory() as tmpdir:
            out = os.path.join(tmpdir, "out.zip")
            code = main(["octocat", "-o", out, "--exclude", "repo-a", "-q"], session=session)
            self.assertEqual(code, 0)
            # only the manifest should be present: every repo was filtered out
            with zipfile.ZipFile(out) as zf:
                self.assertNotIn("repo-a/main.py", zf.namelist())
