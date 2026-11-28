"""Repository filtering for the backup tool."""

from __future__ import annotations

from typing import Iterable, List, Optional, Sequence


def filter_repos(
    repos: Iterable[dict],
    skip_forks: bool = False,
    skip_archived: bool = False,
    language: Optional[str] = None,
    exclude: Sequence[str] = (),
) -> List[dict]:
    """Apply user-supplied filters to a list of repository metadata dicts."""
    wanted_language = language.strip().lower() if language else None
    excluded = {name.strip().lower() for name in exclude if name and name.strip()}
    kept: List[dict] = []
    for repo in repos:
        if skip_forks and repo.get("fork"):
            continue
        if skip_archived and repo.get("archived"):
            continue
        if wanted_language and (repo.get("language") or "").lower() != wanted_language:
            continue
        if (repo.get("name") or "").lower() in excluded:
            continue
        kept.append(repo)
    return kept
