"""End-to-end `workbench sync` orchestrator: vendor pull -> LuaJIT export -> SQLite -> audit & diff."""

from __future__ import annotations

import shutil
import sqlite3
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from poe2_workbench.config import Settings, get_settings
from poe2_workbench.etl.diff import PatchDiffReport, diff_sqlite_snapshots
from poe2_workbench.etl.loader import (
    LoadStats,
    generate_modparser_audit_markdown,
    load_export_into_sqlite,
)


@dataclass
class SyncResult:
    pob2_commit: str
    lua_seconds: float
    load_stats: LoadStats
    audit_report_path: Path
    snapshot_path: Path | None
    diff_report_path: Path | None
    diff_report: PatchDiffReport | None
    total_seconds: float


def _git_short_commit(repo_dir: Path) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo_dir), "rev-parse", "--short", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.stdout.strip() if proc.returncode == 0 and proc.stdout.strip() else "unknown"


def _git_pull_ff(repo_dir: Path) -> None:
    if not (repo_dir / ".git").exists():
        return
    subprocess.run(
        ["git", "-C", str(repo_dir), "pull", "--ff-only"],
        check=True,
    )


def _read_existing_meta(db_path: Path) -> dict[str, str]:
    if not db_path.is_file():
        return {}
    try:
        con = sqlite3.connect(str(db_path))
        rows = con.execute("SELECT key, value FROM meta").fetchall()
        con.close()
        return {str(k): str(v) for k, v in rows}
    except Exception:
        return {}


def _run_lua_export(raw_dir_in_container: str = "/data/raw_export") -> float:
    t0 = time.perf_counter()
    subprocess.run(
        [
            "docker",
            "compose",
            "--profile",
            "etl",
            "run",
            "--rm",
            "-e",
            "CI=true",
            "pob2-worker",
            "luajit",
            "/bridge/export_data.lua",
            raw_dir_in_container,
        ],
        check=True,
    )
    return time.perf_counter() - t0


def run_sync(
    settings: Settings | None = None,
    pull_vendor: bool = False,
    skip_lua: bool = False,
) -> SyncResult:
    """Run full reproducible sync of PoB2 game data into SQLite + ModParser audit + optional diff."""
    t_total = time.perf_counter()
    cfg = settings or get_settings()

    if pull_vendor:
        _git_pull_ff(cfg.pob2_repo_dir)
        _git_pull_ff(cfg.neversink_repo_dir)

    pob2_commit = _git_short_commit(cfg.pob2_repo_dir)

    # Archive previous DB snapshot if commit changed
    snapshot_path: Path | None = None
    prev_meta = _read_existing_meta(cfg.sqlite_path)
    prev_commit = prev_meta.get("pob2_commit")
    if prev_commit and prev_commit != pob2_commit and cfg.sqlite_path.is_file():
        prev_tree = prev_meta.get("pob2_tree_version", "unknown")
        snap_dir = cfg.sqlite_path.parent / "snapshots"
        snap_dir.mkdir(parents=True, exist_ok=True)
        snapshot_path = snap_dir / f"poe2_{prev_tree}_{prev_commit}.db"
        shutil.copy2(cfg.sqlite_path, snapshot_path)

    raw_dir = cfg.sqlite_path.parent / "raw_export"
    lua_seconds = 0.0
    if not skip_lua:
        lua_seconds = _run_lua_export("/data/raw_export")

    load_stats = load_export_into_sqlite(
        raw_dir=raw_dir,
        db_path=cfg.sqlite_path,
        pob2_commit=pob2_commit,
    )

    audit_path = cfg.sqlite_path.parent / "modparser_audit.md"
    generate_modparser_audit_markdown(cfg.sqlite_path, audit_path)

    diff_report: PatchDiffReport | None = None
    diff_path: Path | None = None
    if snapshot_path and snapshot_path.is_file():
        diff_report = diff_sqlite_snapshots(snapshot_path, cfg.sqlite_path, mark_stale_in_new=True)
        diff_dir = cfg.sqlite_path.parent / "diffs"
        diff_dir.mkdir(parents=True, exist_ok=True)
        diff_path = diff_dir / f"diff_{prev_commit}_to_{pob2_commit}.md"
        diff_path.write_text(diff_report.to_markdown(), encoding="utf-8")

    return SyncResult(
        pob2_commit=pob2_commit,
        lua_seconds=lua_seconds,
        load_stats=load_stats,
        audit_report_path=audit_path,
        snapshot_path=snapshot_path,
        diff_report_path=diff_path,
        diff_report=diff_report,
        total_seconds=time.perf_counter() - t_total,
    )
