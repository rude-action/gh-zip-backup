"""GitHub REST API client with retries for rate limits and transient failures."""

from __future__ import annotations

import random
import time
from typing import Callable, List, Optional

import requests

DEFAULT_BASE_URL = "https://api.github.com"
PER_PAGE = 100
API_VERSION = "2022-11-28"

SERVER_ERROR_STATUS = {500, 502, 503, 504}
RATE_LIMIT_STATUS = {403, 429}
SECONDARY_LIMIT_MARKERS = ("secondary rate limit", "abuse detection")
MAX_RETRY_WAIT_SECONDS = 300.0


class GitHubError(RuntimeError):
    """Base class for every failure raised by the GitHub client."""


class GitHubAPIError(GitHubError):
    """A request failed permanently, or retries were exhausted."""

    def __init__(self, status_code: int, message: str, url: str = ""):
        super().__init__(message)
        self.status_code = status_code
        self.url = url


class AccountNotFound(GitHubAPIError):
    """The requested account or resource does not exist (HTTP 404)."""


class RateLimitExceeded(GitHubError):
    """The primary rate limit is exhausted; wait until the reset time."""


class GitHubClient:
    """Thin wrapper over the GitHub REST API with retry/backoff handling."""

    def __init__(
        self,
        token: Optional[str] = None,
        base_url: str = DEFAULT_BASE_URL,
        session=None,
        max_retries: int = 5,
        backoff_base: float = 1.0,
        backoff_cap: float = 60.0,
        timeout: float = 30.0,
        sleep: Callable[[float], None] = time.sleep,
        log: Optional[Callable[[str], None]] = None,
    ):
        self.token = token
        self.base_url = base_url.rstrip("/")
        self.max_retries = max(0, int(max_retries))
        self.backoff_base = backoff_base
        self.backoff_cap = backoff_cap
        self.timeout = timeout
        self._sleep = sleep
        self._log = log
        self.session = session if session is not None else requests.Session()
        headers = {
            "Accept": "application/vnd.github+json",
            "User-Agent": "gh-zip-backup",
            "X-GitHub-Api-Version": API_VERSION,
        }
        if token:
            headers["Authorization"] = f"Bearer {token}"
        self.session.headers.update(headers)

    # -- retry plumbing --------------------------------------------------

    def _backoff(self, attempt: int) -> float:
        wait = min(self.backoff_base * (2 ** attempt), self.backoff_cap)
        return wait * (0.5 + random.random() / 2)

    def _wait(self, seconds: float, reason: str) -> None:
        seconds = min(seconds, MAX_RETRY_WAIT_SECONDS)
        if self._log:
            self._log(f"  waiting {seconds:.0f}s ({reason})")
        self._sleep(seconds)

    @staticmethod
    def _retry_after(resp) -> Optional[float]:
        value = resp.headers.get("Retry-After")
        if value is None:
            return None
        try:
            return float(value)
        except (TypeError, ValueError):
            return None

    @classmethod
    def _is_secondary_limit(cls, resp) -> bool:
        if resp.status_code == 429:
            return True
        if cls._retry_after(resp) is not None:
            return True
        try:
            text = resp.text.lower()
        except Exception:
            return False
        return any(marker in text for marker in SECONDARY_LIMIT_MARKERS)

    def _request(self, method: str, url: str, **kwargs):
        """Issue a request, retrying transient failures. Returns the response for
        definitive statuses (success, or 4xx other than rate limits)."""
        last_resp = None
        attempts = self.max_retries + 1
        for attempt in range(attempts):
            try:
                resp = self.session.request(method, url, timeout=self.timeout, **kwargs)
            except requests.RequestException as exc:
                if attempt == attempts - 1:
                    raise GitHubError(
                        f"network error after {attempt + 1} attempts: {exc}"
                    ) from exc
                self._wait(self._backoff(attempt), f"network error ({exc.__class__.__name__})")
                continue

            last_resp = resp

            if resp.status_code == 403 and resp.headers.get("X-RateLimit-Remaining") == "0":
                reset = resp.headers.get("X-RateLimit-Reset")
                detail = ""
                if reset:
                    try:
                        detail = ", resets at " + time.strftime(
                            "%Y-%m-%d %H:%M:%S UTC", time.gmtime(int(reset))
                        )
                    except (ValueError, OverflowError, OSError):
                        pass
                raise RateLimitExceeded(f"primary rate limit exhausted{detail}")

            if resp.status_code in RATE_LIMIT_STATUS and self._is_secondary_limit(resp):
                if attempt == attempts - 1:
                    break
                wait = self._retry_after(resp)
                if wait is None:
                    wait = self._backoff(attempt)
                self._wait(wait, f"HTTP {resp.status_code} (secondary rate limit)")
                continue

            if resp.status_code in SERVER_ERROR_STATUS:
                if attempt == attempts - 1:
                    break
                self._wait(self._backoff(attempt), f"HTTP {resp.status_code} (server error)")
                continue

            return resp

        status = last_resp.status_code if last_resp is not None else 0
        raise GitHubAPIError(
            status,
            f"request to {url} failed after {attempts} attempts (last HTTP status: {status})",
            url,
        )

    # -- high level API ---------------------------------------------------

    def get_json(self, path: str, **params):
        url = path if path.startswith("http") else f"{self.base_url}{path}"
        resp = self._request("GET", url, params=params or None)
        if not resp.ok:
            raise self._error_for(resp, url)
        return resp.json()

    def _error_for(self, resp, url: str) -> GitHubAPIError:
        message = ""
        try:
            message = (resp.json() or {}).get("message", "")
        except ValueError:
            pass
        if not message:
            message = f"HTTP {resp.status_code}"
        if resp.status_code == 404:
            return AccountNotFound(404, f"not found: {url} ({message})", url)
        return GitHubAPIError(resp.status_code, f"HTTP {resp.status_code} for {url}: {message}", url)

    def resolve_account(self, account: str) -> dict:
        info = self.get_json(f"/users/{account}")
        if not isinstance(info, dict) or not info.get("type"):
            raise GitHubError(f"unexpected API response while resolving account {account!r}")
        return info

    def list_repos(self, account: str, include_private: bool = False) -> List[dict]:
        if include_private and not self.token:
            raise GitHubError("--include-private requires a token (--token or GITHUB_TOKEN)")
        info = self.resolve_account(account)
        if info.get("type") == "Organization":
            return self._paginate(f"/orgs/{account}/repos")
        if include_private:
            login = (self.get_json("/user") or {}).get("login", "")
            if login.lower() != account.lower():
                raise GitHubError(
                    f"the token belongs to {login!r}; "
                    "--include-private only works for the token's own account"
                )
            return self._paginate("/user/repos", type="owner")
        return self._paginate(f"/users/{account}/repos")

    def _paginate(self, url: str, **extra) -> List[dict]:
        repos: List[dict] = []
        page = 1
        while True:
            batch = self.get_json(url, per_page=PER_PAGE, page=page, **extra)
            if not isinstance(batch, list):
                raise GitHubError(f"expected a JSON list from {url}")
            repos.extend(batch)
            if len(batch) < PER_PAGE:
                return repos
            page += 1

    def tarball_url(self, full_name: str, ref: Optional[str] = None) -> str:
        url = f"{self.base_url}/repos/{full_name}/tarball"
        return f"{url}/{ref}" if ref else url

    def download_to_fileobj(self, url: str, fileobj):
        """Download `url` into a seekable binary file object, retrying the whole
        download on transient failures. Returns the final response for definitive
        statuses so callers can treat 404/409 (empty repository) specially;
        raises GitHubError when retries on network failures are exhausted."""
        attempts = self.max_retries + 1
        for attempt in range(attempts):
            try:
                resp = self.session.request("GET", url, stream=True, timeout=self.timeout)
            except requests.RequestException as exc:
                if attempt == attempts - 1:
                    raise GitHubError(
                        f"network error after {attempt + 1} attempts: {exc}"
                    ) from exc
                self._wait(self._backoff(attempt), f"network error ({exc.__class__.__name__})")
                continue

            retryable = resp.status_code in SERVER_ERROR_STATUS or (
                resp.status_code in RATE_LIMIT_STATUS and self._is_secondary_limit(resp)
            )
            if retryable:
                resp.close()
                if attempt == attempts - 1:
                    return resp
                wait = self._retry_after(resp) or self._backoff(attempt)
                self._wait(wait, f"HTTP {resp.status_code} while downloading")
                continue

            if not resp.ok:
                return resp

            try:
                fileobj.seek(0)
                fileobj.truncate()
                for chunk in resp.iter_content(chunk_size=1 << 16):
                    if chunk:
                        fileobj.write(chunk)
            except requests.RequestException as exc:
                resp.close()
                if attempt == attempts - 1:
                    raise GitHubError(
                        f"download interrupted after {attempt + 1} attempts: {exc}"
                    ) from exc
                self._wait(self._backoff(attempt), f"download interrupted ({exc.__class__.__name__})")
                continue

            return resp

        raise GitHubAPIError(0, f"download loop for {url} ended unexpectedly", url)
