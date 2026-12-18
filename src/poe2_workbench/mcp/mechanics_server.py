"""poe2-mechanics-mcp: Token-budgeted FastMCP server delegating to MechanicsService & LedgerAndHypothesisService."""

from __future__ import annotations

from typing import Any

from fastmcp import FastMCP

from poe2_workbench.config import Settings, get_settings
from poe2_workbench.mcp.ledger_service import LedgerAndHypothesisService
from poe2_workbench.mcp.mechanics_service import MechanicsService

mcp = FastMCP(
    "poe2-mechanics-mcp",
    instructions=(
        "First-principles Path of Exile 2 mechanics research server. "
        "Use compact searches, mechanics graph synergy queries, red-mod audits, "
        "passive tree planning, patch diffs, and research_ledger memory."
    ),
)


def _cfg() -> Settings:
    return get_settings()


_mechanics = MechanicsService(settings_provider=lambda: _cfg())
_cache_state = _mechanics.cache_state
_ledger = LedgerAndHypothesisService(_mechanics)


@mcp.tool()
def search_entities(
    query: str,
    mode: str = "hybrid",
    entity_types: list[str] | None = None,
    slot: str | None = None,
    support_filter: str | None = None,
    tags: list[str] | None = None,
    only_obtainable: bool = True,
    league: str | None = None,
    limit: int = 12,
) -> dict[str, Any]:
    """Hybrid RU/EN search over PoE2 entities (Qdrant dense + SQLite FTS5 RRF) with obtainability/league filters."""
    return _mechanics.search_entities(
        query,
        mode=mode,
        entity_types=entity_types,
        slot=slot,
        support_filter=support_filter,
        tags=tags,
        only_obtainable=only_obtainable,
        league=league,
        limit=limit,
    )


@mcp.tool()
def get_entity_detail(
    entity_id: str,
    include_parsed_mods: bool = True,
    include_scaling: bool = False,
) -> dict[str, Any]:
    """Get full structured details for one entity, including per-mod PoB2 support status (red mods)."""
    return _mechanics.get_entity_detail(
        entity_id, include_parsed_mods=include_parsed_mods, include_scaling=include_scaling
    )


@mcp.tool()
def query_mechanics_graph(
    action: str = "synergies",
    concept: str | None = None,
    concepts: list[str] | None = None,
    relation: str | None = None,
    entity_types: list[str] | None = None,
    include_unsupported: bool = True,
    limit: int = 15,
) -> dict[str, Any]:
    """Query the first-principles PoE2 Mechanics Interaction Graph (including red/unsupported mods)."""
    return _mechanics.query_mechanics_graph(
        action=action,
        concept=concept,
        concepts=concepts,
        relation=relation,
        entity_types=entity_types,
        include_unsupported=include_unsupported,
        limit=limit,
    )


@mcp.tool()
def audit_unsupported_mods(
    entity_ids: list[str] | None = None,
    entity_type: str | None = None,
    slot: str | None = None,
    limit: int = 25,
) -> dict[str, Any]:
    """Audit PoB2 ModParser blind spots (UNSUPPORTED / PARTIAL red mods) before trusting calculations."""
    return _mechanics.audit_unsupported_mods(
        entity_ids=entity_ids, entity_type=entity_type, slot=slot, limit=limit
    )


@mcp.tool()
def tree_plan(
    action: str,
    start: str | None = None,
    target: str | None = None,
    targets: list[str] | None = None,
    shared_targets: list[str] | None = None,
    set1_targets: list[str] | None = None,
    set2_targets: list[str] | None = None,
    socket_ref: str | None = None,
    radius: str = "large",
    query: str = "",
    limit: int = 20,
    point_budget: int = 115,
    goals: list[str] | None = None,
    required_targets: list[str] | None = None,
    exclude_keywords: list[str] | None = None,
    allocated_node_ids: list[int] | None = None,
    min_jewel_sockets: int = 2,
    max_jewel_sockets: int = 4,
) -> dict[str, Any]:
    """Passive skill tree planner (NetworkX): optimize (reward/penalty PCST), prune (break dead-ends & loops), shortest_path, steiner, weapon_set_split, jewel_radius, anoints."""
    return _mechanics.tree_plan(
        action=action, start=start, target=target, targets=targets,
        shared_targets=shared_targets, set1_targets=set1_targets, set2_targets=set2_targets,
        socket_ref=socket_ref, radius=radius, query=query, limit=limit,
        point_budget=point_budget, goals=goals, required_targets=required_targets,
        exclude_keywords=exclude_keywords, allocated_node_ids=allocated_node_ids,
        min_jewel_sockets=min_jewel_sockets, max_jewel_sockets=max_jewel_sockets,
    )


@mcp.tool()
def patch_diff(
    action: str = "alerts",
    old_db_path: str | None = None,
    source: str | None = None,
    version: str | None = None,
    title: str | None = None,
    limit: int = 25,
) -> dict[str, Any]:
    """Track game updates: diff SQLite snapshots, ingest official PoE2 patch notes URLs, or list pending alerts."""
    return _mechanics.patch_diff(
        action=action, old_db_path=old_db_path, source=source, version=version, title=title, limit=limit
    )


@mcp.tool()
def research_ledger(
    action: str = "list",
    topic: str | None = None,
    category: str | None = None,
    query: str | None = None,
    tags: list[str] | None = None,
    entity_ids: list[str] | None = None,
    verdict: str | None = None,
    summary: str | None = None,
    details: dict[str, Any] | None = None,
    target_type: str | None = None,
    target_id: str | None = None,
    rating: int | None = None,
    note: str | None = None,
    limit: int = 15,
) -> dict[str, Any]:
    """Persistent compact mechanics & tuning ledger + user Comfort Score feedback loop."""
    return _ledger.research_ledger(
        action=action, topic=topic, category=category, query=query, tags=tags, entity_ids=entity_ids,
        verdict=verdict, summary=summary, details=details, target_type=target_type, target_id=target_id,
        rating=rating, note=note, limit=limit,
    )


@mcp.tool()
def filter_manager(
    action: str,
    overlay: dict[str, Any] | None = None,
    yaml_path: str | None = None,
    build_xml_path: str | None = None,
    build_name: str | None = None,
    stage: str = "endgame",
    strictness: str | None = None,
    style: str = "DEFAULT",
    output_dir: str | None = None,
    export_to_poe2: bool = False,
    pull: bool = True,
    compile_after_draft: bool = False,
) -> dict[str, Any]:
    """Manage NeverSink PoE2 loot filter overlays (non-destructive on top of vendor NeverSink)."""
    return _ledger.filter_manager(
        action=action, overlay=overlay, yaml_path=yaml_path, build_xml_path=build_xml_path,
        build_name=build_name, stage=stage, strictness=strictness, style=style,
        output_dir=output_dir, export_to_poe2=export_to_poe2, pull=pull,
        compile_after_draft=compile_after_draft,
    )


@mcp.tool()
def hypothesis_lab(
    action: str = "list_modules",
    module_name: str | None = None,
    enabled: bool | None = None,
    description: str | None = None,
    allocated_node_ids: list[int] | None = None,
    goals: list[str] | None = None,
    max_travel_points: int = 5,
    include_anoints: bool = True,
    focus: str = "defense",
    slot: str | None = None,
    keywords: list[str] | None = None,
    include_unsupported: bool = True,
    include_generated: bool = False,
    only_obtainable: bool = True,
    league: str | None = None,
    query: str | None = None,
    stage: str = "comfort",
    is_jewel: bool = False,
    force: bool = False,
    limit: int = 12,
) -> dict[str, Any]:
    """Isolated, toggleable Hypothesis Lab for passive pivots, non-legacy uniques, and realistic affixes."""
    return _ledger.hypothesis_lab(
        action=action, module_name=module_name, enabled=enabled, description=description,
        allocated_node_ids=allocated_node_ids, goals=goals, max_travel_points=max_travel_points,
        include_anoints=include_anoints, focus=focus, slot=slot, keywords=keywords,
        include_unsupported=include_unsupported, include_generated=include_generated,
        only_obtainable=only_obtainable, league=league, query=query, stage=stage,
        is_jewel=is_jewel, force=force, limit=limit,
    )


@mcp.tool()
def workbench_status() -> dict[str, Any]:
    """Compact telemetry: PoB2 version, entity counts, WSL2 RAM, stale research notes, and active modules."""
    return _mechanics.workbench_status()


def main() -> None:
    """Run poe2-mechanics-mcp over stdio."""
    mcp.run()


if __name__ == "__main__":
    main()
