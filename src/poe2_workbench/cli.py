"""CLI entry point for PoE2 Research Workbench."""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path

import typer
from rich.console import Console
from rich.table import Table

from poe2_workbench import __version__
from poe2_workbench.config import get_settings

console = Console()

app = typer.Typer(
    name="workbench",
    help="PoE2 First-Principles Mechanics Research Workbench CLI.",
    no_args_is_help=True,
)


@app.callback()
def main() -> None:
    """PoE2 First-Principles Mechanics Research Workbench."""


@app.command()
def version() -> None:
    """Print workbench version."""
    typer.echo(f"poe2-workbench {__version__}")


@app.command()
def doctor(
    probe_embedding: bool = typer.Option(
        True,
        "--probe-embedding/--no-probe-embedding",
        help="Send a tiny test request to the configured embedding server.",
    ),
) -> None:
    """Check Docker, Qdrant, WSL2 RAM, vendor repos, and embedding server health."""
    from poe2_workbench.doctor import run_doctor

    code = run_doctor(probe_embedding=probe_embedding)
    raise typer.Exit(code=code)


@app.command()
def sync(
    pull: bool = typer.Option(
        False,
        "--pull",
        help="Run git pull --ff-only on vendor PoB2 & NeverSink repos before exporting.",
    ),
    skip_lua: bool = typer.Option(
        False,
        "--skip-lua",
        help="Skip LuaJIT Docker export and reload from existing data/raw_export JSONL.",
    ),
) -> None:
    """Export PoB2 Lua data via LuaJIT, load into SQLite+FTS5, and generate ModParser audit."""
    from poe2_workbench.etl.sync import run_sync

    res = run_sync(pull_vendor=pull, skip_lua=skip_lua)
    st = res.load_stats

    table = Table(title=f"PoE2 Workbench Sync (PoB2@{res.pob2_commit})")
    table.add_column("Metric", style="bold")
    table.add_column("Value")
    table.add_row(
        "Total time",
        f"{res.total_seconds:.2f}s (Lua: {res.lua_seconds:.2f}s, SQLite: {st.elapsed_seconds:.2f}s)",
    )
    table.add_row("Entities loaded", f"{st.entities_loaded} (embed-eligible: {st.embed_eligible_count})")
    table.add_row("Mods audited", f"{st.mods_loaded} | {st.mod_status_counts}")
    table.add_row("Passive tree", f"{st.tree_nodes_loaded} nodes, {st.tree_edges_loaded} edges")
    table.add_row("Audit report", str(res.audit_report_path))
    if res.diff_report_path:
        table.add_row("Patch diff", str(res.diff_report_path))
    console.print(table)


@app.command()
def search(
    query: str = typer.Argument(..., help="FTS5 search query (e.g. 'quarterstaff freeze')."),
    entity_type: str | None = typer.Option(
        None,
        "--type",
        "-t",
        help="Filter by entity_type (unique, active_skill, support_gem, keystone, notable, ...).",
    ),
    support: str | None = typer.Option(
        None, "--support", "-s", help="Filter by support_status (SUPPORTED, PARTIAL, UNSUPPORTED)."
    ),
    limit: int = typer.Option(10, "--limit", "-n", min=1, max=50),
) -> None:
    """Fast compact FTS5 search over the SQLite game database."""
    cfg = get_settings()
    if not cfg.sqlite_path.is_file():
        console.print("[red]SQLite database not found. Run `workbench sync` first.[/red]")
        raise typer.Exit(code=1)

    t0 = time.perf_counter()
    con = sqlite3.connect(str(cfg.sqlite_path))
    con.row_factory = sqlite3.Row

    sql = """
        SELECT e.id, e.entity_type, e.name, e.slot, e.support_status, e.summary_mods, bm25(entities_fts) AS score
        FROM entities_fts
        JOIN entities e ON e.id = entities_fts.entity_id
        WHERE entities_fts MATCH ?
    """
    params: list[object] = [query]
    if entity_type:
        sql += " AND e.entity_type = ?"
        params.append(entity_type)
    if support:
        sql += " AND e.support_status = ?"
        params.append(support.upper())
    sql += " ORDER BY score LIMIT ?"
    params.append(limit)

    rows = con.execute(sql, params).fetchall()
    con.close()
    ms = (time.perf_counter() - t0) * 1000.0

    table = Table(title=f"FTS5 Search: '{query}' ({len(rows)} hits in {ms:.2f} ms)")
    table.add_column("ID", style="dim")
    table.add_column("Type")
    table.add_column("Name", style="bold")
    table.add_column("Support")
    table.add_column("Top Mods")
    for r in rows:
        preview = " | ".join(str(r["summary_mods"]).splitlines()[:2])[:110]
        table.add_row(r["id"], r["entity_type"], r["name"], r["support_status"], preview)
    console.print(table)


@app.command()
def audit(
    out: Path = typer.Option(Path("data/modparser_audit.md"), "--out", "-o"),
) -> None:
    """Regenerate the PoB2 ModParser coverage & red-mod Markdown report."""
    from poe2_workbench.etl.loader import generate_modparser_audit_markdown

    cfg = get_settings()
    if not cfg.sqlite_path.is_file():
        console.print("[red]SQLite database not found. Run `workbench sync` first.[/red]")
        raise typer.Exit(code=1)
    md = generate_modparser_audit_markdown(cfg.sqlite_path, out)
    console.print(f"[green]Audit written to {out}[/green]\n")
    console.print("\n".join(md.splitlines()[:25]))


@app.command()
def diff(
    old_db: Path = typer.Argument(..., exists=True, help="Older SQLite snapshot path."),
    new_db: Path = typer.Argument(..., exists=True, help="Newer SQLite snapshot path."),
    out: Path | None = typer.Option(None, "--out", "-o", help="Optional Markdown output path."),
) -> None:
    """Compare two SQLite snapshots and report entity & ModParser support transitions."""
    from poe2_workbench.etl.diff import diff_sqlite_snapshots

    report = diff_sqlite_snapshots(old_db, new_db, mark_stale_in_new=False)
    md = report.to_markdown()
    if out:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(md, encoding="utf-8")
        console.print(f"[green]Diff written to {out}[/green]")
    else:
        console.print(md)
