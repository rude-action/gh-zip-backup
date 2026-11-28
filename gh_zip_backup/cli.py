"""Command-line interface for gh-zip-backup."""

from __future__ import annotations

import argparse
import os
import sys
import time
from typing import Optional, Sequence

from .archiver import format_size, write_archive
from .filters import filter_repos
from .github import GitHubClient, GitHubError

COMPRESSLEVEL_MIN, COMPRESSLEVEL_MAX = 0, 9


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="gh-zip-backup",
        description=(
            "Download every repository of a GitHub user or organization "
            "into a single zip archive."
        ),
        epilog="example: gh-zip-backup octocat --skip-forks --skip-archived -o octocat.zip",
    )
    parser.add_argument("account", help="GitHub user or organization name")
    parser.add_argument(
        "-o", "--out", metavar="PATH",
        help="output zip path (default: <account>-backup.zip)",
    )
    parser.add_argument(
        "--token",
        default=os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN"),
        help="GitHub personal access token (default: GITHUB_TOKEN / GH_TOKEN env var)",
    )
    parser.add_argument(
        "--include-private", action="store_true",
        help=(
            "also include private repositories (needs a token; for user accounts "
            "it must be the account's own token)"
        ),
    )
    parser.add_argument("--skip-forks", action="store_true", help="exclude repositories that are forks")
    parser.add_argument("--skip-archived", action="store_true", help="exclude archived repositories")
    parser.add_argument(
        "--language", metavar="LANG",
        help="only keep repositories whose primary language matches (case-insensitive)",
    )
    parser.add_argument(
        "--exclude", action="append", default=[], metavar="NAME",
        help="exclude a repository by name (repeatable)",
    )
    parser.add_argument(
        "--max-retries", type=int, default=5, metavar="N",
        help="retry attempts per request (default: %(default)s)",
    )
    parser.add_argument(
        "--delay", type=float, default=0.0, metavar="SECONDS",
        help="pause between repository downloads (default: 0)",
    )
    parser.add_argument(
        "--compresslevel", type=int, default=9, metavar="0-9",
        help="zip compression level (default: %(default)s)",
    )
    parser.add_argument("-q", "--quiet", action="store_true", help="suppress progress output")
    return parser


def main(argv: Optional[Sequence[str]] = None, session=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    account = args.account.strip()
    quiet = args.quiet

    def log(message: str) -> None:
        if not quiet:
            print(message, file=sys.stderr)

    client = GitHubClient(token=args.token, session=session, max_retries=args.max_retries, log=log)

    try:
        repos = client.list_repos(account, include_private=args.include_private)
    except GitHubError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    total = len(repos)
    repos = filter_repos(
        repos,
        skip_forks=args.skip_forks,
        skip_archived=args.skip_archived,
        language=args.language,
        exclude=args.exclude,
    )
    log(f"{len(repos)} of {total} repositories to archive")
    if not repos:
        log("nothing to archive")
        return 0

    out_path = args.out or f"{account}-backup.zip"
    compresslevel = max(COMPRESSLEVEL_MIN, min(COMPRESSLEVEL_MAX, args.compresslevel))
    try:
        stats = write_archive(
            client,
            repos,
            out_path,
            account=account,
            log=log,
            delay=args.delay,
            compresslevel=compresslevel,
            sleep=time.sleep,
        )
    except GitHubError as exc:
        try:
            os.remove(out_path)
        except OSError:
            pass
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        try:
            os.remove(out_path)
        except OSError:
            pass
        print("interrupted (partial archive removed)", file=sys.stderr)
        return 130

    try:
        zip_size = os.path.getsize(out_path)
    except OSError:
        zip_size = 0
    log(
        f"done: {len(stats['archived'])} repositories, "
        f"{stats['files']:,} files, {format_size(zip_size)} -> {out_path}"
    )
    if stats["skipped"]:
        names = ", ".join(entry["full_name"] for entry in stats["skipped"])
        log(f"skipped: {names}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
