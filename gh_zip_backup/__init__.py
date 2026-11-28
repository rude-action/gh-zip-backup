"""gh-zip-backup - archive every repository of a GitHub account into one zip file."""

from .archiver import write_archive
from .filters import filter_repos
from .github import (
    AccountNotFound,
    GitHubAPIError,
    GitHubClient,
    GitHubError,
    RateLimitExceeded,
)

__version__ = "0.1.0"

__all__ = [
    "AccountNotFound",
    "GitHubAPIError",
    "GitHubClient",
    "GitHubError",
    "RateLimitExceeded",
    "filter_repos",
    "write_archive",
    "__version__",
]
