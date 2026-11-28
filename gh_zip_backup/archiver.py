"""Build a single zip archive out of GitHub repository tarballs."""

from __future__ import annotations

import json
import tarfile
import tempfile
import time
import zipfile
from datetime import datetime, timezone
from typing import Callable, List, Optional

from .github import GitHubAPIError

ZIP_MIN_DATE = (1980, 1, 1, 0, 0, 0)


def _zip_date_time(mtime) -> tuple:
    try:
        stamp = time.gmtime(int(mtime))
    except (OverflowError, OSError, ValueError):
        return ZIP_MIN_DATE
    if stamp.tm_year < 1980:
        return ZIP_MIN_DATE
    return (stamp.tm_year, stamp.tm_mon, stamp.tm_mday, stamp.tm_hour, stamp.tm_min, stamp.tm_sec)


def _safe_rel_path(member_name: str) -> Optional[str]:
    parts = [part for part in member_name.replace("\\", "/").split("/") if part not in ("", ".")]
    if not parts:
        return None
    if any(part == ".." for part in parts) or any(":" in part for part in parts):
        return None
    return "/".join(parts)


def _strip_top_directory(member_name: str) -> str:
    normalized = member_name.replace("\\", "/").lstrip("/")
    _, separator, rest = normalized.partition("/")
    return rest if separator else normalized


def format_size(num_bytes: float) -> str:
    value = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return f"{value:,.0f} {unit}" if unit == "B" else f"{value:,.1f} {unit}"
        value /= 1024.0
    return f"{value:,.1f} TB"


def build_manifest(
    account: str,
    archived: List[dict],
    skipped: List[dict],
    started_at: str,
) -> dict:
    return {
        "tool": "gh-zip-backup",
        "account": account,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "started_at": started_at,
        "repository_count": len(archived),
        "skipped_count": len(skipped),
        "repositories": [
            {
                "name": repo.get("name"),
                "full_name": repo.get("full_name"),
                "default_branch": repo.get("default_branch"),
                "description": repo.get("description"),
                "language": repo.get("language"),
                "fork": bool(repo.get("fork")),
                "archived": bool(repo.get("archived")),
                "private": bool(repo.get("private")),
                "size_kb": repo.get("size"),
                "updated_at": repo.get("updated_at"),
                "url": repo.get("html_url"),
            }
            for repo in archived
        ],
        "skipped": skipped,
    }


def write_archive(
    client,
    repos: List[dict],
    out_path: str,
    *,
    account: str,
    log: Callable[[str], None] = print,
    delay: float = 0.0,
    compresslevel: int = 9,
    sleep: Callable[[float], None] = time.sleep,
) -> dict:
    """Download every repository's default-branch tarball and store the files
    in one zip archive. Returns {"archived": [...], "skipped": [...], "files": int}."""
    started_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    stats = {"archived": [], "skipped": [], "files": 0}
    total = len(repos)

    with zipfile.ZipFile(
        out_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=compresslevel
    ) as zf:
        for index, repo in enumerate(repos, 1):
            full_name = repo.get("full_name") or repo.get("name", "unknown")
            name = repo.get("name") or full_name.replace("/", "__")
            branch = repo.get("default_branch")
            size = format_size((repo.get("size") or 0) * 1024)
            log(f"[{index}/{total}] {full_name} (branch: {branch or 'default'}, {size})")

            if delay and index > 1:
                sleep(delay)

            url = client.tarball_url(full_name, branch)
            try:
                file_count = _add_repository(client, zf, name, url)
            except tarfile.TarError as exc:
                log(f"  skipped: unreadable tarball ({exc})")
                stats["skipped"].append(
                    {"full_name": full_name, "reason": f"unreadable tarball: {exc}"}
                )
                continue

            if file_count is None:
                log("  skipped: repository is empty or missing")
                stats["skipped"].append(
                    {"full_name": full_name, "reason": "repository is empty or missing (HTTP 404/409)"}
                )
                continue

            stats["archived"].append(repo)
            stats["files"] += file_count
            log(f"  {file_count} files added")

        zf.writestr(
            "manifest.json",
            json.dumps(
                build_manifest(account, stats["archived"], stats["skipped"], started_at),
                indent=2,
                ensure_ascii=False,
            ),
        )

    return stats


def _add_repository(client, zf, name: str, url: str) -> Optional[int]:
    """Add one repository's files to the zip. Returns the number of files added,
    or None when the repository is empty or missing (HTTP 404/409)."""
    with tempfile.TemporaryFile() as tmp:
        resp = client.download_to_fileobj(url, tmp)
        if resp.status_code in (404, 409):
            return None
        if not resp.ok:
            raise GitHubAPIError(
                resp.status_code, f"HTTP {resp.status_code} while downloading {url}", url
            )

        tmp.seek(0)
        file_count = 0
        with tarfile.open(fileobj=tmp, mode="r:gz") as tf:
            for member in tf:
                if not member.isfile():
                    continue
                rel_path = _safe_rel_path(_strip_top_directory(member.name))
                if rel_path is None:
                    continue
                src = tf.extractfile(member)
                if src is None:
                    continue
                info = zipfile.ZipInfo(f"{name}/{rel_path}", date_time=_zip_date_time(member.mtime))
                info.compress_type = zipfile.ZIP_DEFLATED
                info.create_system = 3  # Unix, so permission bits survive extraction
                info.external_attr = (member.mode & 0o7777) << 16
                zf.writestr(info, src.read(), compresslevel=zf.compresslevel)
                file_count += 1
        return file_count
