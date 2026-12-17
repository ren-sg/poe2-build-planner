"""Upstream NeverSink-Filter-for-PoE2 sync, changelog parsing, and vocabulary extraction."""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

STRICTNESS_ORDER = [
    "0-SOFT", "1-REGULAR", "2-SEMI-STRICT", "3-STRICT",
    "4-VERY-STRICT", "5-UBER-STRICT", "6-UBER-PLUS-STRICT",
]

STRICTNESS_ALIASES: dict[str, str] = {
    "0": "0-SOFT", "soft": "0-SOFT", "0-soft": "0-SOFT",
    "1": "1-REGULAR", "regular": "1-REGULAR", "1-regular": "1-REGULAR",
    "2": "2-SEMI-STRICT", "semi": "2-SEMI-STRICT", "semi-strict": "2-SEMI-STRICT", "2-semi-strict": "2-SEMI-STRICT",
    "3": "3-STRICT", "strict": "3-STRICT", "3-strict": "3-STRICT",
    "4": "4-VERY-STRICT", "very-strict": "4-VERY-STRICT", "4-very-strict": "4-VERY-STRICT",
    "5": "5-UBER-STRICT", "uber": "5-UBER-STRICT", "uber-strict": "5-UBER-STRICT", "5-uber-strict": "5-UBER-STRICT",
    "6": "6-UBER-PLUS-STRICT", "uber-plus": "6-UBER-PLUS-STRICT", "uber-plus-strict": "6-UBER-PLUS-STRICT", "6-uber-plus-strict": "6-UBER-PLUS-STRICT",
}


@dataclass
class ChangelogRelease:
    version: str
    title: str
    changes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {"version": self.version, "title": self.title, "changes": self.changes}


@dataclass
class NeverSinkSyncResult:
    repo_dir: str
    old_commit: str
    new_commit: str
    updated: bool
    pull_output: str
    latest_version: str
    new_releases: list[ChangelogRelease]
    changed_files: list[str]
    available_strictness: list[str]
    available_styles: list[str]

    def to_dict(self) -> dict[str, Any]:
        return {
            "repo_dir": self.repo_dir,
            "old_commit": self.old_commit,
            "new_commit": self.new_commit,
            "updated": self.updated,
            "pull_output": self.pull_output,
            "latest_version": self.latest_version,
            "new_releases": [r.to_dict() for r in self.new_releases],
            "changed_files": self.changed_files,
            "available_strictness": self.available_strictness,
            "available_styles": self.available_styles,
        }


class NeverSinkRepository:
    """Read-only interface to upstream NeverSink-Filter-for-PoE2 repository."""

    def __init__(self, repo_dir: Path) -> None:
        self.repo_dir = repo_dir

    @staticmethod
    def normalize_strictness(strictness: str) -> str:
        key = strictness.strip().lower()
        if key in STRICTNESS_ALIASES:
            return STRICTNESS_ALIASES[key]
        upper = strictness.strip().upper()
        if upper in STRICTNESS_ORDER:
            return upper
        raise ValueError(
            f"Unknown NeverSink strictness {strictness!r}. Choose one of: {', '.join(STRICTNESS_ORDER)}"
        )

    @staticmethod
    def parse_changelog(changelog_path: Path, max_releases: int = 10) -> list[ChangelogRelease]:
        if not changelog_path.is_file():
            return []
        text = changelog_path.read_text(encoding="utf-8", errors="replace")
        releases: list[ChangelogRelease] = []
        cur: ChangelogRelease | None = None
        ver_re = re.compile(r"^#\s*\*\*VERSION\s+([^*]+?)\*\*\s*(?:-\s*(.*))?$", re.IGNORECASE)
        for raw_line in text.splitlines():
            line = raw_line.strip()
            m = ver_re.match(line)
            if m:
                if cur is not None:
                    releases.append(cur)
                    if len(releases) >= max_releases:
                        return releases
                cur = ChangelogRelease(version=m.group(1).strip(), title=(m.group(2) or "").strip())
                continue
            if cur is not None and line.startswith(("-", "*")):
                bullet = line.lstrip("-* ").strip()
                if bullet:
                    cur.changes.append(bullet)
        if cur is not None and len(releases) < max_releases:
            releases.append(cur)
        return releases

    def _git_output(self, *args: str) -> tuple[int, str]:
        proc = subprocess.run(
            ["git", "-C", str(self.repo_dir), *args],
            capture_output=True,
            text=True,
            check=False,
        )
        out = (proc.stdout or "") + (("\n" + proc.stderr) if proc.stderr else "")
        return proc.returncode, out.strip()

    @staticmethod
    def _parse_header_version(filter_path: Path) -> str:
        if not filter_path.is_file():
            return "unknown"
        with filter_path.open("r", encoding="utf-8", errors="replace") as fh:
            for _ in range(25):
                ln = fh.readline()
                if not ln:
                    break
                m = re.match(r"^#\s*VERSION:\s*(.+)$", ln.strip(), re.IGNORECASE)
                if m:
                    return m.group(1).strip()
        return "unknown"

    def list_catalog(self) -> dict[str, Any]:
        if not self.repo_dir.is_dir():
            raise FileNotFoundError(f"NeverSink repo directory not found: {self.repo_dir}")
        strictness_found = [s for s in STRICTNESS_ORDER if list(self.repo_dir.glob(f"*{s}.filter"))]
        styles = ["DEFAULT"] + [
            child.name.removeprefix("(STYLE) ").strip()
            for child in sorted(self.repo_dir.iterdir())
            if child.is_dir() and child.name.startswith("(STYLE) ")
        ]
        _, commit = self._git_output("rev-parse", "--short", "HEAD")
        releases = self.parse_changelog(self.repo_dir / "CHANGELOG.md", max_releases=5)
        sample_filter = next(self.repo_dir.glob("*.filter"), None)
        header_ver = self._parse_header_version(sample_filter) if sample_filter else "unknown"
        return {
            "repo_dir": str(self.repo_dir),
            "commit": commit or "unknown",
            "header_version": header_ver,
            "changelog_latest": releases[0].to_dict() if releases else None,
            "available_strictness": strictness_found,
            "available_styles": styles,
        }

    def resolve_filter_path(self, strictness: str = "2-SEMI-STRICT", style: str = "DEFAULT") -> Path:
        norm_strict = self.normalize_strictness(strictness)
        norm_style = (style or "DEFAULT").strip().upper()
        if norm_style == "DEFAULT":
            search_dir = self.repo_dir
        else:
            search_dir = self.repo_dir / f"(STYLE) {norm_style}"
            if not search_dir.is_dir():
                avail = [
                    d.name.removeprefix("(STYLE) ")
                    for d in sorted(self.repo_dir.iterdir())
                    if d.is_dir() and d.name.startswith("(STYLE) ")
                ]
                raise FileNotFoundError(
                    f"NeverSink style {style!r} not found. Available: DEFAULT, {', '.join(avail)}"
                )
        matches = sorted(search_dir.glob(f"*{norm_strict}*.filter"))
        if not matches:
            raise FileNotFoundError(f"No NeverSink filter matching strictness {norm_strict!r} in {search_dir}")
        return matches[0]

    def sync(self, *, pull: bool = True) -> NeverSinkSyncResult:
        if not self.repo_dir.is_dir():
            raise FileNotFoundError(f"NeverSink repo directory not found: {self.repo_dir}")
        _, old_commit = self._git_output("rev-parse", "--short", "HEAD")
        old_releases = self.parse_changelog(self.repo_dir / "CHANGELOG.md", max_releases=5)
        old_top_ver = old_releases[0].version if old_releases else ""

        pull_output = "skipped (pull=False)"
        if pull:
            rc, pull_output = self._git_output("pull", "--ff-only")
            if rc != 0:
                raise RuntimeError(f"NeverSink git pull --ff-only failed (rc={rc}): {pull_output}")

        _, new_commit = self._git_output("rev-parse", "--short", "HEAD")
        updated = bool(old_commit and new_commit and old_commit != new_commit)

        new_releases_all = self.parse_changelog(self.repo_dir / "CHANGELOG.md", max_releases=8)
        new_releases: list[ChangelogRelease] = []
        if updated and old_top_ver:
            for rel in new_releases_all:
                if rel.version == old_top_ver:
                    break
                new_releases.append(rel)
        if not new_releases and new_releases_all:
            new_releases = [new_releases_all[0]]

        changed_files: list[str] = []
        if updated:
            _, diff_names = self._git_output("diff", "--name-only", f"{old_commit}..{new_commit}")
            changed_files = [ln.strip() for ln in diff_names.splitlines() if ln.strip()]

        catalog = self.list_catalog()
        latest_ver = catalog["header_version"]
        if latest_ver == "unknown" and new_releases_all:
            latest_ver = new_releases_all[0].version

        return NeverSinkSyncResult(
            repo_dir=str(self.repo_dir),
            old_commit=old_commit or "unknown",
            new_commit=new_commit or "unknown",
            updated=updated,
            pull_output=pull_output,
            latest_version=latest_ver,
            new_releases=new_releases,
            changed_files=changed_files,
            available_strictness=catalog["available_strictness"],
            available_styles=catalog["available_styles"],
        )

    @staticmethod
    def extract_vocabulary(filter_path: Path) -> tuple[set[str], set[str]]:
        classes: set[str] = set()
        base_types: set[str] = set()
        if not filter_path.is_file():
            return classes, base_types
        text = filter_path.read_text(encoding="utf-8", errors="replace")
        quoted_re = re.compile(r'"([^"]+)"')
        for raw in text.splitlines():
            line = raw.strip()
            if line.startswith("Class "):
                classes.update(quoted_re.findall(line))
            elif line.startswith("BaseType "):
                base_types.update(quoted_re.findall(line))
        return classes, base_types


def normalize_strictness(strictness: str) -> str:
    return NeverSinkRepository.normalize_strictness(strictness)


def parse_neversink_changelog(changelog_path: Path, max_releases: int = 10) -> list[ChangelogRelease]:
    return NeverSinkRepository.parse_changelog(changelog_path, max_releases=max_releases)


def list_neversink_catalog(repo_dir: Path) -> dict[str, Any]:
    return NeverSinkRepository(repo_dir).list_catalog()


def resolve_neversink_filter_path(
    repo_dir: Path, strictness: str = "2-SEMI-STRICT", style: str = "DEFAULT"
) -> Path:
    return NeverSinkRepository(repo_dir).resolve_filter_path(strictness=strictness, style=style)


def sync_neversink(repo_dir: Path, *, pull: bool = True) -> NeverSinkSyncResult:
    return NeverSinkRepository(repo_dir).sync(pull=pull)


def extract_neversink_vocabulary(filter_path: Path) -> tuple[set[str], set[str]]:
    return NeverSinkRepository.extract_vocabulary(filter_path)
