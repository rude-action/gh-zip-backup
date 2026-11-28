import unittest

import requests

from gh_zip_backup.github import (
    AccountNotFound,
    GitHubAPIError,
    GitHubClient,
    GitHubError,
    RateLimitExceeded,
)
from .fakes import FakeResponse, FakeSession

API = "https://api.github.com"

REPO = {
    "name": "repo-a",
    "full_name": "octocat/repo-a",
    "default_branch": "main",
    "fork": False,
    "archived": False,
    "language": "Python",
    "size": 1,
}

ACCOUNT_ROUTE = {
    f"{API}/users/octocat": FakeResponse(json_data={"login": "octocat", "type": "User"}),
}


def client(session, **kwargs):
    kwargs.setdefault("max_retries", 3)
    kwargs.setdefault("sleep", lambda seconds: None)
    return GitHubClient(session=session, **kwargs)


class ListReposTests(unittest.TestCase):
    def test_paginates_until_a_short_page(self):
        def repos_route(params=None, **kwargs):
            page = (params or {}).get("page", 1)
            if page == 1:
                return FakeResponse(json_data=[dict(REPO, name=f"repo-{i}") for i in range(100)])
            return FakeResponse(json_data=[dict(REPO, name="repo-last")])

        routes = {**ACCOUNT_ROUTE, f"{API}/users/octocat/repos": repos_route}
        session = FakeSession(routes)
        repos = client(session).list_repos("octocat")
        self.assertEqual(len(repos), 101)
        listing = next(call for call in session.calls if call["url"].endswith("/repos"))
        self.assertEqual(listing["params"]["per_page"], 100)

    def test_organizations_are_listed_from_the_orgs_endpoint(self):
        routes = {
            f"{API}/users/my-org": FakeResponse(json_data={"login": "my-org", "type": "Organization"}),
            f"{API}/orgs/my-org/repos": FakeResponse(json_data=[REPO]),
        }
        session = FakeSession(routes)
        repos = client(session).list_repos("my-org")
        self.assertEqual(len(repos), 1)
        self.assertTrue(any(call["url"] == f"{API}/orgs/my-org/repos" for call in session.calls))

    def test_unknown_account_raises_account_not_found(self):
        with self.assertRaises(AccountNotFound):
            client(FakeSession()).list_repos("ghost")

    def test_include_private_without_token_is_rejected(self):
        with self.assertRaises(GitHubError):
            client(FakeSession()).list_repos("octocat", include_private=True)

    def test_include_private_for_a_user_requires_the_accounts_own_token(self):
        routes = {
            f"{API}/users/alice": FakeResponse(json_data={"login": "alice", "type": "User"}),
            f"{API}/user": FakeResponse(json_data={"login": "bob", "type": "User"}),
        }
        session = FakeSession(routes)
        with self.assertRaises(GitHubError):
            client(session, token="t").list_repos("alice", include_private=True)

    def test_include_private_lists_the_authenticated_users_own_repos(self):
        routes = {
            f"{API}/users/alice": FakeResponse(json_data={"login": "alice", "type": "User"}),
            f"{API}/user": FakeResponse(json_data={"login": "alice", "type": "User"}),
            f"{API}/user/repos": FakeResponse(json_data=[REPO]),
        }
        session = FakeSession(routes)
        repos = client(session, token="t").list_repos("alice", include_private=True)
        self.assertEqual(len(repos), 1)
        self.assertEqual(session.calls[-1]["params"]["type"], "owner")


class RetryTests(unittest.TestCase):
    def test_secondary_rate_limit_with_retry_after_is_honored(self):
        waits = []
        route = [
            FakeResponse(429, json_data={"message": "rate limited"}, headers={"Retry-After": "2"}),
            FakeResponse(json_data=[REPO]),
        ]
        session = FakeSession({**ACCOUNT_ROUTE, f"{API}/users/octocat/repos": route})
        got = client(session, sleep=waits.append).list_repos("octocat")
        self.assertEqual(len(got), 1)
        self.assertEqual(waits, [2.0])
        self.assertEqual(len(session.calls), 3)  # resolve + 429 + successful retry

    def test_secondary_rate_limit_without_header_falls_back_to_backoff(self):
        waits = []
        route = [
            FakeResponse(403, json_data={"message": "You have exceeded a secondary rate limit"}),
            FakeResponse(json_data=[REPO]),
        ]
        session = FakeSession({**ACCOUNT_ROUTE, f"{API}/users/octocat/repos": route})
        got = client(session, sleep=waits.append).list_repos("octocat")
        self.assertEqual(len(got), 1)
        self.assertEqual(len(waits), 1)
        self.assertGreater(waits[0], 0)

    def test_retries_are_exhausted_with_github_api_error(self):
        route = FakeResponse(429, json_data={"message": "slow down"}, headers={"Retry-After": "0"})
        session = FakeSession({**ACCOUNT_ROUTE, f"{API}/users/octocat/repos": route})
        with self.assertRaises(GitHubAPIError):
            client(session).list_repos("octocat")
        self.assertEqual(len(session.calls), 4 + 1)  # resolve + 4 repo-list attempts

    def test_primary_rate_limit_raises_immediately(self):
        route = FakeResponse(
            403,
            json_data={"message": "API rate limit exceeded"},
            headers={"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "1700000000"},
        )
        session = FakeSession({f"{API}/users/octocat": route})
        with self.assertRaises(RateLimitExceeded):
            client(session).list_repos("octocat")
        self.assertEqual(len(session.calls), 1)

    def test_definitive_client_errors_are_not_retried(self):
        route = FakeResponse(403, json_data={"message": "Forbidden"})
        session = FakeSession({**ACCOUNT_ROUTE, f"{API}/users/octocat/repos": route})
        with self.assertRaises(GitHubAPIError) as ctx:
            client(session).list_repos("octocat")
        self.assertEqual(ctx.exception.status_code, 403)
        self.assertEqual(len(session.calls), 2)  # resolve succeeds, listing fails once

    def test_network_errors_are_retried(self):
        counter = {"attempts": 0}

        def flaky(**kwargs):
            counter["attempts"] += 1
            if counter["attempts"] < 3:
                raise requests.ConnectionError("connection reset")
            return FakeResponse(json_data={"login": "octocat", "type": "User"})

        session = FakeSession({f"{API}/users/octocat": flaky})
        info = client(session).resolve_account("octocat")
        self.assertEqual(info["type"], "User")
        self.assertEqual(counter["attempts"], 3)
