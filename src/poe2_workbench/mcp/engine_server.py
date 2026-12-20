"""pob2-engine-mcp: Headless PathOfBuilding-PoE2 LuaJIT simulation, sweep, and State Machine MCP server."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastmcp import FastMCP

from poe2_workbench.engine.sessions import BuildSessionManager
from poe2_workbench.mcp.engine_service import EngineService

mcp = FastMCP(
    "pob2-engine-mcp",
    instructions=(
        "Headless PathOfBuilding-PoE2 calculation engine. "
        "Use `probe_mechanic` for isolated first-principles tests, stateful `build_session` + "
        "`build_patch` (delta-only) for edits, `sweep_candidates` for parallel batch ranking, "
        "and `synthesize_build` to run the backtracking BuildStateMachine."
    ),
)

_service = EngineService()
_runtime: dict[str, Any] = {"manager": None}


def _get_manager() -> BuildSessionManager:
    if _runtime["manager"] is not None:
        return _runtime["manager"]
    mgr = _service.get_manager()
    _runtime["manager"] = mgr
    return mgr


@mcp.tool()
def probe_mechanic(
    setup_ops: list[dict[str, Any]],
    cases: list[dict[str, Any]],
    inspect_stats: list[str] | None = None,
) -> dict[str, Any]:
    """Run an isolated first-principles lab test on a clean character in headless PoB2."""
    return _service.probe_mechanic(setup_ops=setup_ops, cases=cases, inspect_stats=inspect_stats)


@mcp.tool()
def build_session(
    action: str,
    session_id: str | None = None,
    name: str = "WorkbenchBuild",
    level: int = 80,
    class_name: str | None = None,
    ascendancy_name: str | None = None,
    ops: list[dict[str, Any]] | None = None,
    xml_or_code: str | None = None,
    to_windows_pob2: bool = True,
    filename: str | None = None,
    include_share_code: bool = True,
    save_local_xml: bool = True,
    only_shown: bool = True,
    only_non_default: bool = False,
    sections: list[str] | None = None,
    stage: str = "comfort",
    include_allocated_ids: bool = False,
    notes: str | None = None,
    target_session_id: str | None = None,
) -> dict[str, Any]:
    """Manage stateful PoB2 build sessions: create, load, clone, get_config, list_quest_rewards, validate_skills, extract_patterns, audit_gear, set_notes, plan_respec, export, list, or close."""
    return _service.build_session(
        action=action, session_id=session_id, name=name, level=level, class_name=class_name,
        ascendancy_name=ascendancy_name, ops=ops, xml_or_code=xml_or_code,
        to_windows_pob2=to_windows_pob2, filename=filename, include_share_code=include_share_code,
        save_local_xml=save_local_xml, only_shown=only_shown, only_non_default=only_non_default,
        sections=sections, stage=stage, include_allocated_ids=include_allocated_ids, notes=notes,
        target_session_id=target_session_id,
    )


@mcp.tool()
def build_patch(
    session_id: str,
    ops: list[dict[str, Any]],
    return_mode: str = "delta",
) -> dict[str, Any]:
    """Apply atomic edits to a build session and return delta-only metric changes (token-saving)."""
    return _get_manager().patch(session_id=session_id, ops=ops, return_mode=return_mode)


@mcp.tool()
def sweep_candidates(
    session_id: str,
    category: str,
    candidates: list[Any],
    metric: str = "offence.full_dps",
    top_k: int = 10,
) -> dict[str, Any]:
    """Evaluate 10-100 supports, uniques, keystones, notables, or custom mods in parallel LuaJIT workers."""
    clamped_k = max(1, min(top_k, 30))
    return _get_manager().sweep(
        session_id=session_id, category=category, candidates=candidates, metric=metric, top_k=clamped_k
    )


@mcp.tool()
def compare_builds(
    session_ids: list[str],
    triad_weights: dict[str, float] | None = None,
    comfort_weights: dict[str, float] | None = None,
    target_full_dps: float | None = None,
    include_audits: bool = False,
    stage: str = "comfort",
) -> dict[str, Any]:
    """Compare build sessions using configurable Defense × DPS × Comfort triad weights and optional audits."""
    return _get_manager().compare(
        session_ids,
        triad_weights=triad_weights,
        comfort_weights=comfort_weights,
        target_full_dps=target_full_dps,
        include_audits=include_audits,
        stage=stage,
    )


@mcp.tool()
def inspect_breakdown(session_id: str, stat_name: str) -> dict[str, Any]:
    """Drill down into ONE PoB2 CalcBreakdown formula (e.g., HitDamage, CritChance, Armour, Evasion, Spirit)."""
    mgr = _get_manager()
    sess = mgr.get(session_id)
    return mgr.pool.call("inspect_breakdown", {"base_xml": sess.xml, "stat_name": stat_name})


@mcp.tool()
def synthesize_build(
    archetype: str = "invoker_ice_strike",
    stage: str = "endgame",
    min_full_dps: float | None = None,
    target_full_dps: float | None = None,
    min_ehp: float | None = None,
    min_phys_max_hit: float | None = None,
    max_unique_items: int | None = None,
    max_build_budget_divines: float | None = None,
    require_chaos_res: bool | None = None,
    min_chaos_res: float | None = None,
    triad_weights: dict[str, float] | None = None,
    poeninja_reference_url: str | None = None,
    max_iterations: int = 12,
    max_backtracks_per_stage: int = 4,
    stagnation_limit: int = 3,
    combo_search_passes_per_iter: int = 1,
    max_triad_concession: float | None = None,
    live_trade_mode: str | None = None,
    league: str | None = None,
    export_build: bool = False,
    to_windows_pob2: bool = True,
) -> dict[str, Any]:
    """Run the backtracking BuildStateMachine (UNIQUE_GEAR -> RARE_GEAR) with Divine budget caps, value rewards, configurable iterations, and mandatory combo+price passes."""
    return _service.synthesize_build(
        archetype=archetype,
        stage=stage,
        min_full_dps=min_full_dps,
        target_full_dps=target_full_dps,
        min_ehp=min_ehp,
        min_phys_max_hit=min_phys_max_hit,
        max_unique_items=max_unique_items,
        max_build_budget_divines=max_build_budget_divines,
        require_chaos_res=require_chaos_res,
        min_chaos_res=min_chaos_res,
        triad_weights=triad_weights,
        poeninja_reference_url=poeninja_reference_url,
        max_iterations=max_iterations,
        max_backtracks_per_stage=max_backtracks_per_stage,
        stagnation_limit=stagnation_limit,
        combo_search_passes_per_iter=combo_search_passes_per_iter,
        max_triad_concession=max_triad_concession,
        live_trade_mode=live_trade_mode,
        league=league,
        export_build=export_build,
        to_windows_pob2=to_windows_pob2,
    )


@mcp.tool()
def tree_efficiency(
    session_id: str,
    action: str = "audit",
    stage: str = "comfort",
    triad_weights: dict[str, float] | None = None,
    point_budget: int | None = None,
    required_targets: list[str] | None = None,
    max_iterations: int = 5,
    max_travel_points: int = 5,
    candidate_batch_size: int = 40,
    exploration_ratio: float = 0.30,
    persist_strategy: bool = True,
    compact: bool = True,
) -> dict[str, Any]:
    """Live PoB2 passive tree tool (`build`, `optimize`, or `audit`): builds or optimizes trees from build+gear+comfort context, runs global Steiner rerouting + peninsula pruning + STR/DEX/INT solver in 1 fast call, and curates Qdrant practices."""
    return _service.tree_efficiency(
        session_id=session_id,
        action=action,
        stage=stage,
        triad_weights=triad_weights,
        point_budget=point_budget,
        required_targets=required_targets,
        max_iterations=max_iterations,
        max_travel_points=max_travel_points,
        candidate_batch_size=candidate_batch_size,
        exploration_ratio=exploration_ratio,
        persist_strategy=persist_strategy,
        compact=compact,
    )


@mcp.tool()
def synergy_lab(
    action: str = "stats",
    rig_name: str = "melee_quarterstaff",
    archetype: str | None = None,
    role: str | None = None,
    title: str | None = None,
    components: list[dict[str, Any]] | None = None,
    candidates: list[dict[str, Any]] | None = None,
    entries: list[dict[str, Any]] | None = None,
    query: str | None = None,
    synergy_id: str | None = None,
    entities: list[str] | None = None,
    unique_names: list[str] | None = None,
    extra_cost_divines: float = 0.0,
    decompose_components: bool = True,
    custom_setup_ops: list[dict[str, Any]] | None = None,
    extra_setup_ops: list[dict[str, Any]] | None = None,
    max_candidates: int | None = None,
    max_divines: float | None = None,
    include_rejected: bool = True,
    sync_to_ledger: bool = True,
    observed_delta_dps_pct: float | None = None,
    observed_delta_ehp_pct: float | None = None,
    observed_cost_divines: float | None = None,
    tested_archetype: str | None = None,
    broken: bool = False,
    superseded_by: str | None = None,
    note: str = "",
    rig_spec: dict[str, Any] | None = None,
    validate_in_pob2: bool = True,
    limit: int = 8,
) -> dict[str, Any]:
    """Lightweight SynergyLab (`list_rigs`, `save_rig`, `stats`, `probe_combo`, `sweep_pairs`, `commit`, `query`, `revalidate`): test PoE2 synergies on modular YAML rigs (`config/rigs/*.yaml`), register new validated rigs without editing Python, seed `poe2_synergies` Qdrant, recall non-binding hints, and revalidate after real-build checks."""
    return _service.synergy_lab(
        action=action,
        rig_name=rig_name,
        archetype=archetype,
        role=role,
        title=title,
        components=components,
        candidates=candidates,
        entries=entries,
        query=query,
        synergy_id=synergy_id,
        entities=entities,
        unique_names=unique_names,
        extra_cost_divines=extra_cost_divines,
        decompose_components=decompose_components,
        custom_setup_ops=custom_setup_ops,
        extra_setup_ops=extra_setup_ops,
        max_candidates=max_candidates,
        max_divines=max_divines,
        include_rejected=include_rejected,
        sync_to_ledger=sync_to_ledger,
        observed_delta_dps_pct=observed_delta_dps_pct,
        observed_delta_ehp_pct=observed_delta_ehp_pct,
        observed_cost_divines=observed_cost_divines,
        tested_archetype=tested_archetype,
        broken=broken,
        superseded_by=superseded_by,
        note=note,
        rig_spec=rig_spec,
        validate_in_pob2=validate_in_pob2,
        limit=limit,
    )


def main() -> None:
    """Run pob2-engine-mcp over stdio."""
    _ = Path.cwd()
    mcp.run()


if __name__ == "__main__":
    main()
