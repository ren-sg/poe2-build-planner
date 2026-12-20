"""CLI entry point for PoE2 Research Workbench."""

from __future__ import annotations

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


@app.command("index-qdrant")
def index_qdrant(
    recreate: bool = typer.Option(
        False, "--recreate", help="Drop & recreate the Qdrant collection from scratch."
    ),
    template: str = typer.Option("structured", "--template", help="Document template: structured | raw"),
    batch_size: int | None = typer.Option(None, "--batch-size", help="Override embedding batch size."),
    all_collections: bool = typer.Option(
        True,
        "--all-collections/--entities-only",
        help="Also bootstrap `poe2_build_states` and seed `poe2_repair_patterns` collections for State Machine backtracking.",
    ),
) -> None:
    """Incrementally embed eligible PoE2 entities & FSM knowledge collections into Qdrant."""
    from poe2_workbench.search.collections import QdrantKnowledgeStore
    from poe2_workbench.search.qdrant_index import EntityVectorIndexer

    cfg = get_settings()
    stats = EntityVectorIndexer(cfg).index(
        template=template,
        recreate=recreate,
        batch_size=batch_size,
    )
    table = Table(title=f"Qdrant Indexing ({stats.collection})")
    table.add_column("Metric", style="bold")
    table.add_column("Value")
    table.add_row("Total eligible", str(stats.total_eligible))
    table.add_row("Embedded now", str(stats.embedded_now))
    table.add_row("Skipped (cached)", str(stats.skipped_cached))
    table.add_row("Deleted stale", str(stats.deleted_stale))
    table.add_row("Vector dim", str(stats.vector_dim))
    table.add_row("Elapsed / Speed", f"{stats.elapsed_seconds:.2f}s ({stats.docs_per_second:.1f} docs/s)")
    table.add_row("WSL2 RAM used", f"{stats.wsl_ram_used_pct:.1f}%")
    console.print(table)
    for w in stats.warnings:
        console.print(f"[yellow]WARNING: {w}[/yellow]")

    if all_collections:
        with QdrantKnowledgeStore(cfg) as ks:
            col_status = ks.ensure_collections(vector_dim=stats.vector_dim or None)
            seeded = ks.seed_default_repair_patterns()
            col_stats = ks.collection_stats()
        console.print(
            f"[green]FSM Qdrant collections ready:[/green] {col_status} | "
            f"seeded {seeded} repair patterns | stats={col_stats}"
        )


@app.command("qdrant-stats")
def qdrant_stats() -> None:
    """Show all Qdrant collections and point counts."""
    from poe2_workbench.search.collections import QdrantKnowledgeStore

    cfg = get_settings()
    with QdrantKnowledgeStore(cfg) as ks:
        stats = ks.collection_stats()
    table = Table(title=f"Qdrant Collections ({cfg.qdrant_url})")
    table.add_column("Collection", style="bold")
    table.add_column("Points", justify="right")
    table.add_column("Status")
    for name, info in sorted(stats.items()):
        table.add_row(name, str(info["points_count"]), info["status"])
    console.print(table)


@app.command("qdrant-clean")
def qdrant_clean(
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview stale/broken points without deleting."),
) -> None:
    """Purge deprecated/broken/duplicate points across Qdrant knowledge collections."""
    import sqlite3

    from poe2_workbench.search.collections import QdrantKnowledgeStore

    cfg = get_settings()
    cur_commit = ""
    unobtainable: set[str] = set()
    if cfg.sqlite_path.is_file():
        con = sqlite3.connect(str(cfg.sqlite_path))
        row = con.execute("SELECT value FROM meta WHERE key = 'pob2_commit'").fetchone()
        if row:
            cur_commit = str(row[0])
        unobtainable = {
            str(r[0]).lower()
            for r in con.execute("SELECT name FROM entities WHERE entity_type = 'unique' AND is_obtainable = 0")
        }
        con.close()

    with QdrantKnowledgeStore(cfg) as ks:
        rep = ks.cleanup_knowledge_collections(
            current_commit=cur_commit or None,
            unobtainable_names=unobtainable or None,
            dry_run=dry_run,
        )
        stats = ks.collection_stats()
    console.print(f"[green]Qdrant cleanup ({'dry-run' if dry_run else 'applied'}):[/green] {rep}")
    console.print(f"[bold]Updated stats:[/bold] {stats}")


@app.command("synthesize")
def synthesize_cmd(
    archetype: str = typer.Argument(
        "invoker_ice_strike",
        help="Build archetype: invoker_ice_strike | deadeye_lightning_arrow",
    ),
    stage: str = typer.Option("endgame", "--stage", "-s", help="Target stage: budget | comfort | endgame"),
    min_dps: float | None = typer.Option(None, "--min-dps", help="Override hard floor Full DPS (e.g. 1000000)."),
    target_dps: float | None = typer.Option(None, "--target-dps", help="Override target Full DPS (e.g. 5500000)."),
    min_ehp: float | None = typer.Option(None, "--min-ehp", help="Override minimum Total EHP."),
    max_uniques: int | None = typer.Option(None, "--max-uniques", help="Override max equipped unique items."),
    budget_div: float | None = typer.Option(None, "--budget-div", help="Override total Divine budget cap (default: 10 budget / 25 comfort / 150 endgame)."),
    require_chaos_res: bool | None = typer.Option(None, "--require-chaos-res/--optional-chaos-res", help="Enforce Chaos Res as a hard gate or keep optional."),
    min_chaos_res: float | None = typer.Option(None, "--min-chaos-res", help="Override minimum Chaos Resistance %."),
    max_iterations: int = typer.Option(12, "--max-iter", help="Max FSM evaluation/backtrack iterations."),
    max_backtracks: int = typer.Option(4, "--max-backtracks", help="Max backtracks per individual stage."),
    stagnation_limit: int = typer.Option(3, "--stagnation-limit", help="Stop after N non-improving backtracks."),
    combo_passes: int = typer.Option(1, "--combo-passes", min=1, max=5, help="Minimum combo+price discovery passes per iteration."),
    max_concession: float | None = typer.Option(None, "--max-concession", help="Max Triad score dip allowed for major item cost savings."),
    trade_mode: str | None = typer.Option(None, "--trade-mode", help="Rare live trade mode: off | cache_only | guarded_live (defaults to .env TRADE2_LIVE_MODE)."),
    league: str | None = typer.Option(None, "--league", help="PoE2 economy league name or 'auto' (defaults to .env ECONOMY_LEAGUE)."),
    poeninja_url: str | None = typer.Option(None, "--poeninja-url", help="Optional poe.ninja PoB URL to calibrate against."),
    export: bool = typer.Option(False, "--export", help="Export final build XML + share code into builds/."),
    report_out: Path | None = typer.Option(None, "--report-out", "-o", help="Optional Markdown report path."),
) -> None:
    """Run the backtracking BuildStateMachine (UNIQUE_GEAR -> RARE_GEAR) with budget & combo/price discovery."""
    from poe2_workbench.engine.sessions import BuildSessionManager
    from poe2_workbench.engine.worker_pool import PoB2WorkerPool
    from poe2_workbench.search.collections import QdrantKnowledgeStore
    from poe2_workbench.synthesis import ArchetypeCatalog, BuildStateMachine, BuildTargets

    cfg = get_settings()
    bp = ArchetypeCatalog.get(archetype)
    overrides: dict[str, object] = {
        "combo_search_passes_per_iter": combo_passes,
        "live_trade_mode": trade_mode or cfg.trade2_live_mode,
        "league": league or cfg.economy_league,
    }
    if min_dps is not None:
        overrides["min_full_dps"] = min_dps
    if target_dps is not None:
        overrides["target_full_dps"] = target_dps
    if min_ehp is not None:
        overrides["min_ehp"] = min_ehp
    if max_uniques is not None:
        overrides["max_unique_items"] = max_uniques
    if budget_div is not None:
        overrides["max_build_budget_divines"] = budget_div
    if require_chaos_res is not None:
        overrides["require_chaos_res"] = require_chaos_res
    if min_chaos_res is not None:
        overrides["min_chaos_res"] = min_chaos_res
    if max_concession is not None:
        overrides["max_triad_concession"] = max_concession
    targets = BuildTargets.for_stage(stage, **overrides)

    pool = PoB2WorkerPool(settings=cfg)
    mgr = BuildSessionManager(pool=pool, settings=cfg)
    try:
        if poeninja_url:
            bp.benchmark = ArchetypeCatalog.calibrate_from_poeninja(mgr, poeninja_url)
        with QdrantKnowledgeStore(cfg) as ks:
            fsm = BuildStateMachine(
                mgr,
                db_path=cfg.sqlite_path,
                knowledge_store=ks,
                max_iterations=max_iterations,
                max_backtracks_per_stage=max_backtracks,
                stagnation_limit=stagnation_limit,
            )
            result = fsm.run(bp, targets=targets, export_build=export)
    finally:
        pool.close()

    console.print(result.report_markdown)
    if report_out:
        report_out.parent.mkdir(parents=True, exist_ok=True)
        report_out.write_text(result.report_markdown, encoding="utf-8")
        console.print(f"[green]Report saved to {report_out}[/green]")


@app.command("prices-sync")
def prices_sync_cmd(
    league: str | None = typer.Option(None, "--league", "-l", help="League name or 'auto' (defaults to .env ECONOMY_LEAGUE)."),
    source: str = typer.Option("auto", "--source", "-s", help="Provider: auto | poeninja | poe2scout | baseline."),
    calibrate_rares: bool = typer.Option(False, "--calibrate-rares", help="Also run guarded GGG Trade2 calibration on stale rare anchors from config/economy_anchors.yaml."),
    all_anchors: bool = typer.Option(False, "--all-anchors", help="Safely pace across rate windows to calibrate ALL stale anchors (melee 1H/2H, caster, armour, jewellery, jewels)."),
    refresh_stats: bool = typer.Option(False, "--refresh-stats", help="Force-refresh the 7-day Trade2 /data/stats cache immediately (e.g. after a PoE2 patch)."),
    max_anchors: int = typer.Option(8, "--max-anchors", min=1, max=30, help="Max stale rare market anchors per quick batch (skips fresh <12h anchors automatically)."),
) -> None:
    """Bulk-sync PoE2 currency rates & unique item prices (with continuous price_weight) + optional rare anchor calibration."""
    from poe2_workbench.economy import EconomyRepository, RareMarketCalibrator
    from poe2_workbench.search.collections import QdrantKnowledgeStore

    cfg = get_settings()
    repo = EconomyRepository(cfg.sqlite_path, settings=cfg)
    res = repo.sync_prices(source=source, league=league or cfg.economy_league)
    table = Table(title=f"PoE2 Economy Sync ({res['league']} via {res['source']})")
    table.add_column("Metric", style="bold")
    table.add_column("Value")
    table.add_row("Snapshot ID", str(res["snapshot_id"]))
    table.add_row("Sources", f"uniques={res['source']}, currency={res.get('rates_source', res['source'])}")
    table.add_row("Items synced", f"{res['items_synced']} (live: {res['live_items']}, baseline-filled: {res['baseline_filled']})")
    if res.get("category_status"):
        cat_str = ", ".join(f"{k}: {v}" for k, v in res["category_status"].items())
        table.add_row("Categories", cat_str)
    table.add_row("Divine rates", f"1 Div = {res['divine_to_exalt']:.1f} Ex | {res['divine_to_chaos']:.1f} Chaos")
    table.add_row("Price weight anchor", f"{res['anchor_divines']:.1f} Divine = 100.0 weight")
    console.print(table)

    if calibrate_rares or refresh_stats or all_anchors:
        ks = None
        try:
            ks = QdrantKnowledgeStore(cfg)
        except Exception:
            ks = None
        try:
            cal = RareMarketCalibrator(repo, settings=cfg, knowledge_store=ks)
            cal_res = cal.calibrate_anchors(
                league=res["league"],
                max_anchors=max_anchors,
                calibrate_all=all_anchors,
                persist_to_qdrant=(ks is not None),
                force_refresh_stats=refresh_stats,
            )
        finally:
            if ks is not None:
                ks.close()

        t_cal = Table(title=f"Rare Market Anchor Calibration ({cal_res.get('league')}, ok={cal_res.get('calibrated', 0)})")
        t_cal.add_column("Anchor", style="bold")
        t_cal.add_column("Category")
        t_cal.add_column("Status")
        t_cal.add_column("Live Med (Div)", justify="right")
        t_cal.add_column("Model (Div)", justify="right")
        t_cal.add_column("Ratio", justify="right")
        for a in cal_res.get("anchors") or []:
            t_cal.add_row(
                str(a.get("anchor")),
                str(a.get("slot_category", "")),
                str(a.get("status")),
                f"{float(a['live_median_div']):.2f}" if "live_median_div" in a else "-",
                f"{float(a['analytical_div']):.2f}" if "analytical_div" in a else "-",
                f"{float(a['market_ratio']):.2f}x" if "market_ratio" in a else "-",
            )
        console.print(t_cal)
        if cal_res.get("slot_market_multipliers"):
            console.print(f"[bold]Calibrated Slot Multipliers:[/bold] {cal_res['slot_market_multipliers']}")
        if cal_res.get("skipped_reason"):
            console.print(f"[yellow]Skipped: {cal_res['skipped_reason']}[/yellow]")


@app.command("prices-list")
def prices_list_cmd(
    league: str | None = typer.Option(None, "--league", "-l", help="Filter by league."),
    slot: str | None = typer.Option(None, "--slot", help="Filter by item slot."),
    tier: str = typer.Option("all", "--tier", "-t", help="Tier: all | budget | comfort_low | comfort | mid_endgame | high_endgame | chase_meta."),
    max_div: float | None = typer.Option(None, "--max-div", help="Max Divine price filter."),
    sort_by: str = typer.Option("divine_value", "--sort", help="Sort column: divine_value | price_weight | listing_count | trend_7d_pct | name."),
    asc: bool = typer.Option(False, "--asc", help="Sort ascending (cheapest first)."),
    limit: int = typer.Option(25, "--limit", "-n", min=1, max=100),
) -> None:
    """Display the updated, sortable PoE2 unique price list with continuous price_weight & 7d trend."""
    from poe2_workbench.economy import EconomyRepository

    cfg = get_settings()
    repo = EconomyRepository(cfg.sqlite_path, settings=cfg)
    rows = repo.list_unique_prices(
        league=league, slot=slot, tier=tier, max_divines=max_div, sort_by=sort_by, descending=not asc, limit=limit
    )
    if not rows:
        console.print("[yellow]No unique prices cached yet. Run `workbench prices-sync` first.[/yellow]")
        return
    table = Table(title=f"PoE2 Unique Prices (top {len(rows)}, sort={sort_by})")
    table.add_column("Unique", style="bold")
    table.add_column("Slot")
    table.add_column("Divines", justify="right")
    table.add_column("Weight", justify="right")
    table.add_column("Chaos", justify="right")
    table.add_column("Tier")
    table.add_column("7d %", justify="right")
    table.add_column("Src")
    for r in rows:
        eff = r["manual_override_div"] if r["manual_override_div"] is not None else r["divine_value"]
        table.add_row(
            str(r["name"]), str(r["slot"]), f"{float(eff):.3f}", f"{float(r['price_weight']):.3f}",
            f"{float(r['chaos_value']):.1f}", str(r["price_tier"]), f"{float(r['trend_7d_pct']):+.1f}%", str(r["source"]),
        )
    console.print(table)


@app.command("prices-weights")
def prices_weights_cmd(
    slot: str | None = typer.Option(None, "--slot", help="Filter by slot (e.g. 'Weapon 1', 'Amulet', 'Boots')."),
    stage: str = typer.Option("comfort", "--stage", "-s", help="Stage context: budget | comfort | endgame."),
) -> None:
    """Show sorted editable rare affix demand weights & 2-3 affix combination rules."""
    from poe2_workbench.economy import EconomyWeightsManager

    cfg = get_settings()
    wm = EconomyWeightsManager(cfg.sqlite_path, cfg.economy_weights_path)
    console.print(
        f"[bold]Config:[/bold] {cfg.economy_weights_path} | "
        f"[bold]League Phase:[/bold] {wm.league_phase} ({wm.league_phase_multiplier:.2f}x) | "
        f"[bold]Anchor:[/bold] {wm.anchor_divines:.0f} Div = 100.0"
    )
    t1 = Table(title=f"Sorted Rare Affix Weights (slot={slot or 'all'})")
    t1.add_column("Affix Tag", style="bold")
    t1.add_column("Weight", justify="right")
    t1.add_column("Base Div", justify="right")
    t1.add_column("Price Wt", justify="right")
    t1.add_column("Slots")
    for r in wm.get_sorted_affix_weights(slot=slot):
        t1.add_row(r["tag"], f"{r['weight']:.1f}", f"{r['base_divines']:.2f}", f"{r['price_weight']:.3f}", ", ".join(r["slots"]))
    console.print(t1)

    t2 = Table(title=f"Sorted 2-3 Affix Combo Rules (stage={stage})")
    t2.add_column("Combo", style="bold")
    t2.add_column("Arity", justify="right")
    t2.add_column("Mult", justify="right")
    t2.add_column("Min Div", justify="right")
    t2.add_column(f"Allowed in {stage}")
    for c in wm.get_sorted_combo_rules(slot=slot, stage=stage):
        allowed = "[green]YES[/green]" if c["allowed_in_stage"] else "[red]FORBIDDEN[/red]"
        t2.add_row(c["label"], str(c["arity"]), f"{c['multiplier']:.1f}x", f"{c['min_divines']:.1f}", allowed)
    console.print(t2)


@app.command()
def search(
    query: str = typer.Argument(..., help="Search query in RU or EN (e.g. 'заморозка и смена оружия')."),
    mode: str = typer.Option("hybrid", "--mode", "-m", help="Search mode: hybrid | semantic | exact"),
    entity_type: str | None = typer.Option(
        None,
        "--type",
        "-t",
        help="Filter by entity_type (unique, active_skill, support_gem, keystone, notable, ...).",
    ),
    slot: str | None = typer.Option(None, "--slot", help="Filter by item slot/category."),
    support: str | None = typer.Option(
        None, "--support", "-s", help="Filter by support_status (SUPPORTED, PARTIAL, UNSUPPORTED)."
    ),
    limit: int = typer.Option(10, "--limit", "-n", min=1, max=50),
) -> None:
    """Fast compact search (hybrid Qdrant+FTS5, semantic, or exact FTS5)."""
    from poe2_workbench.search.hybrid import HybridSearcher

    cfg = get_settings()
    if not cfg.sqlite_path.is_file():
        console.print("[red]SQLite database not found. Run `workbench sync` first.[/red]")
        raise typer.Exit(code=1)

    with HybridSearcher(cfg) as searcher:
        hits, meta = searcher.search(
            query,
            mode=mode,
            entity_types=[entity_type] if entity_type else None,
            slot=slot,
            support_filter=support,
            limit=limit,
        )

    table = Table(title=f"Search [{meta['mode']}]: '{query}' ({len(hits)} hits in {meta['elapsed_ms']} ms)")
    table.add_column("ID", style="dim")
    table.add_column("Type")
    table.add_column("Name", style="bold")
    table.add_column("Support")
    table.add_column("Src")
    table.add_column("Top Mods")
    for h in hits:
        preview = " | ".join(h.top_mods[:2])[:100]
        table.add_row(h.id, h.entity_type, h.name, h.support_status, "+".join(h.sources), preview)
    console.print(table)
    if meta.get("warning"):
        console.print(f"[yellow]{meta['warning']}[/yellow]")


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


@app.command("graph")
def graph_cmd(
    concepts: list[str] = typer.Argument(
        ..., help="1 or more mechanic concepts (e.g. Freeze PowerCharge Quarterstaff)."
    ),
    limit: int = typer.Option(12, "--limit", "-n", min=1, max=40),
) -> None:
    """Query the first-principles Mechanics Interaction Graph for synergies & bridge entities."""
    from poe2_workbench.graphs.mechanics_graph import MechanicsGraph

    cfg = get_settings()
    mg = MechanicsGraph(cfg.sqlite_path)
    res = mg.find_synergy_chains(concepts, include_unsupported=True, limit=limit)
    if "error" in res:
        console.print(f"[red]{res['error']}[/red]")
        console.print("Available concepts:", ", ".join(res.get("available_concepts", [])))
        raise typer.Exit(code=1)

    table = Table(
        title=f"Mechanics Graph Synergies: {' + '.join(res['concepts'])} (bridges={res['bridge_entities_count']})"
    )
    table.add_column("ID", style="dim")
    table.add_column("Type")
    table.add_column("Name", style="bold")
    table.add_column("Support")
    table.add_column("Relations")
    for b in res["bridge_entities"]:
        rels = ", ".join(f"{k}:{'/'.join(v)}" for k, v in b["relations"].items())
        table.add_row(b["id"], b["type"], b["name"], b["support"], rels)
    console.print(table)


@app.command("patch-notes")
def patch_notes_cmd(
    source: str = typer.Argument(..., help="Patch notes URL or local Markdown/text file path."),
    version: str = typer.Option(..., "--version", "-v", help="Patch version label (e.g. 0.2.0)."),
    title: str | None = typer.Option(None, "--title", help="Optional patch notes title."),
) -> None:
    """Ingest official PoE2 patch notes, cross-reference SQLite entities, and flag stale ledger notes."""
    from poe2_workbench.etl.patch_notes import ingest_patch_notes

    cfg = get_settings()
    res = ingest_patch_notes(source=source, version=version, db_path=cfg.sqlite_path, title=title)
    console.print(
        f"[green]Ingested Patch {res.version}[/green] (id={res.patch_note_id}): "
        f"{res.bullets_parsed} bullets, {res.entity_mentions} mentions across "
        f"{res.unique_entities_affected} unique entities, "
        f"{len(res.stale_ledger_ids)} ledger entries flagged stale."
    )


@app.command("filter-sync")
def filter_sync_cmd(
    pull: bool = typer.Option(True, "--pull/--no-pull", help="Run git pull --ff-only on NeverSink upstream."),
) -> None:
    """Sync upstream NeverSink-Filter-for-PoE2 and display structured changelog diff."""
    from poe2_workbench.filters import sync_neversink

    cfg = get_settings()
    res = sync_neversink(cfg.neversink_repo_dir, pull=pull)
    table = Table(title=f"NeverSink Sync (v{res.latest_version} @ {res.new_commit})")
    table.add_column("Field", style="bold")
    table.add_column("Value")
    table.add_row("Commit", f"{res.old_commit} -> {res.new_commit} (updated={res.updated})")
    table.add_row("Strictness", ", ".join(res.available_strictness))
    table.add_row("Styles", ", ".join(res.available_styles))
    table.add_row("Changed files", str(len(res.changed_files)))
    console.print(table)
    for rel in res.new_releases[:2]:
        console.print(f"[bold cyan]Version {rel.version}[/bold cyan] {rel.title}")
        for ch in rel.changes[:8]:
            console.print(f"  - {ch}")


@app.command("filter-validate")
def filter_validate_cmd(
    overlay_yaml: Path = typer.Argument(..., exists=True, help="Path to filter_overlay.yaml"),
) -> None:
    """Validate a filter_overlay.yaml against SQLite PoB2 BaseTypes/Uniques and NeverSink Classes."""
    from poe2_workbench.filters import load_overlay_yaml, validate_overlay

    cfg = get_settings()
    spec = load_overlay_yaml(overlay_yaml)
    rep = validate_overlay(
        spec,
        sqlite_path=cfg.sqlite_path,
        neversink_repo_dir=cfg.neversink_repo_dir,
    )
    status = "[green]VALID[/green]" if rep.valid else "[red]INVALID[/red]"
    console.print(
        f"Overlay '{spec.name}' ({spec.stage}): {status} "
        f"(bases={rep.validated_base_types}, classes={rep.validated_classes}, uniques={len(rep.resolved_uniques)})"
    )
    for w in rep.warnings:
        console.print(f"[yellow]WARN: {w}[/yellow]")
    for e in rep.errors:
        console.print(f"[red]ERR: {e}[/red]")
    if not rep.valid:
        raise typer.Exit(code=1)


@app.command("filter-compile")
def filter_compile_cmd(
    overlay_yaml: Path | None = typer.Option(None, "--overlay", "-f", help="Path to filter_overlay.yaml"),
    from_build: Path | None = typer.Option(
        None,
        "--from-build",
        "-b",
        help="Auto-draft & compile from a PoB2 `_share_code.txt` or `.xml` build file",
    ),
    stage: str = typer.Option(
        "endgame",
        "--stage",
        "-s",
        help="Game stage: campaign | budget | early_maps | comfort | mid_maps | endgame | uber_endgame",
    ),
    strictness: str | None = typer.Option(None, "--strictness", help="Override NeverSink strictness (e.g. 3-STRICT)"),
    style: str = typer.Option("DEFAULT", "--style", help="NeverSink style (DEFAULT, DARKMODE, VAAL, ...)"),
    out_dir: Path | None = typer.Option(None, "--out-dir", "-o", help="Output directory (defaults to build dir or filters/out)"),
    export_win: bool = typer.Option(False, "--export-win", help="Also copy compiled .filter to Windows PoE2 folder"),
) -> None:
    """Compile a validated, economy-safe NeverSink `.filter` overlay and print added/removed diff report."""
    from poe2_workbench.filters import (
        compile_filter_overlay,
        draft_overlay_from_build_xml,
        load_overlay_yaml,
    )

    cfg = get_settings()
    if overlay_yaml is not None:
        spec = load_overlay_yaml(overlay_yaml)
        if strictness:
            spec.strictness = strictness
        if style != "DEFAULT":
            spec.style = style
        target_dir = out_dir or Path("filters/out")
    elif from_build is not None:
        if not from_build.is_file():
            console.print(f"[red]Build file not found: {from_build}[/red]")
            raise typer.Exit(code=1)
        valid_stages = ("campaign", "budget", "early_maps", "comfort", "mid_maps", "endgame", "uber_endgame")
        norm_stage = stage if stage in valid_stages else "endgame"
        spec = draft_overlay_from_build_xml(
            from_build.read_text(encoding="utf-8", errors="replace"),
            build_name=from_build.stem.removesuffix("_share_code"),
            stage=norm_stage,  # type: ignore[arg-type]
            strictness=strictness,
            style=style,
            sqlite_path=cfg.sqlite_path,
        )
        target_dir = out_dir or from_build.parent
    else:
        console.print("[red]Provide either --overlay <yaml> or --from-build <share_code.txt|xml>[/red]")
        raise typer.Exit(code=1)

    res = compile_filter_overlay(
        spec,
        sqlite_path=cfg.sqlite_path,
        neversink_repo_dir=cfg.neversink_repo_dir,
        output_dir=target_dir,
        export_to_poe2=export_win,
        poe2_win_filter_dir=cfg.poe2_win_filter_dir,
    )
    console.print(res.report_markdown)
    console.print("\n[bold]Файлы:[/bold]")
    for wf in res.written_files:
        console.print(f"  - {wf}")
    for w in res.validation.warnings:
        console.print(f"[yellow]WARN: {w}[/yellow]")


@app.command("synergies-stats")
def synergies_stats_cmd() -> None:
    """Show `poe2_synergies` Qdrant coverage by archetype/role/verdict/price_tier and active `settings.yaml` policy."""
    from poe2_workbench.synergies import SynergyLab

    cfg = get_settings()
    lab = SynergyLab(cfg)
    st = lab.stats()
    pol = st.get("policy") or {}
    seed = pol.get("seeding") or {}

    t = Table(title=f"Qdrant Synergies ({st.get('collection')}) | League: {st.get('active_league')}")
    t.add_column("Metric", style="bold")
    t.add_column("Value")
    t.add_row("Total points", str(st.get("total", 0)))
    t.add_row("By archetype", str(st.get("by_archetype", {})))
    t.add_row("By role", str(st.get("by_role", {})))
    t.add_row("By verdict", str(st.get("by_verdict", {})))
    t.add_row("By price tier", str(st.get("by_price_tier", {})))
    t.add_row("By status", str(st.get("by_status", {})))
    t.add_row("Stale commit count", str(st.get("stale_commit_count", 0)))
    t.add_row(
        "Policy (settings.yaml)",
        f"recall_mode={pol.get('recall_mode')}, live_recheck={pol.get('require_live_recheck')}, "
        f"auto_update={pol.get('auto_update_on_recheck')}, max_cand={seed.get('max_candidates_per_run')}, "
        f"max_save={seed.get('max_save_per_run')}",
    )
    console.print(t)
