import unittest

from gh_zip_backup.filters import filter_repos


def repo(**kw):
    base = {
        "name": "r",
        "full_name": "owner/r",
        "fork": False,
        "archived": False,
        "language": "Python",
    }
    base.update(kw)
    return base


class FilterReposTests(unittest.TestCase):
    def test_skip_forks_and_archived(self):
        repos = [repo(), repo(name="f", fork=True), repo(name="a", archived=True)]
        kept = filter_repos(repos, skip_forks=True, skip_archived=True)
        self.assertEqual([r["name"] for r in kept], ["r"])

    def test_language_filter_is_case_insensitive(self):
        repos = [repo(), repo(name="j", language="JavaScript"), repo(name="n", language=None)]
        kept = filter_repos(repos, language="PYTHON")
        self.assertEqual([r["name"] for r in kept], ["r"])

    def test_exclude_by_name_is_case_insensitive(self):
        repos = [repo(name="Keep"), repo(name="drop-me")]
        kept = filter_repos(repos, exclude=["DROP-ME"])
        self.assertEqual([r["name"] for r in kept], ["Keep"])
