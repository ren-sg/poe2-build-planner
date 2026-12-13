"""pob2-engine-mcp: Headless PathOfBuilding-PoE2 LuaJIT simulation & sweep MCP server."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastmcp import FastMCP

from poe2_workbench.config import Settings, get_settings
from poe2_workbench.engine.sessions import BuildSessionManager, compute_scorecard_delta
from poe2_workbench.engine.worker_pool import PoB2WorkerPool

mcp = FastMCP(
    "pob2-engine-mcp",
    instructions=(
        "Headless PathOfBuilding-PoE2 calculation engine. "
        "Use `probe_mechanic` for isolated first-principles tests, stateful `build_session` + "
        "`build_patch` (delta-only) for edits, and `sweep_candidates` for parallel batch ranking."
    ),
)

_runtime: dict[str, Any] = {"manager": None}


def _get_manager() -> BuildSessionManager:
    if _runtime["manager"] is None:
        cfg: Settings = get_settings()
        pool = PoB2WorkerPool(settings=cfg)
        _runtime["manager"] = BuildSessionManager(pool=pool, settings=cfg)
    return _runtime["manager"]


@mcp.tool()
def probe_mechanic(
    setup_ops: list[dict[str, Any]],
    cases: list[dict[str, Any]],
    inspect_stats: list[str] | None = None,
) -> dict[str, Any]:
    """Run an isolated first-principles lab test on a clean character in headless PoB2.

    Returns compact baseline scorecard + delta-only diff for each case (plus optional CalcBreakdown).
    """
    mgr = _get_manager()
    raw = mgr.pool.call(
        "probe_mechanic",
        {
            "setup_ops": setup_ops,
            "cases": cases,
            "inspect_stats": inspect_stats or [],
        },
    )
    base_sc = raw["baseline"]["scorecard"]
    compact_cases = []
    for c in raw.get("cases") or []:
        entry: dict[str, Any] = {
            "label": c["label"],
            "delta_vs_baseline": compute_scorecard_delta(base_sc, c["scorecard"]),
            "combined_dps": c["scorecard"]["offence"]["combined_dps"],
            "total_ehp": c["scorecard"]["defence"]["total_ehp"],
            "spirit_unreserved": c["scorecard"]["resources"]["spirit_unreserved"],
            "unparsed_mod_count": c["scorecard"]["unparsed_mod_count"],
        }
        if c.get("breakdowns"):
            entry["breakdowns"] = c["breakdowns"]
        compact_cases.append(entry)

    out: dict[str, Any] = {
        "baseline": base_sc,
        "cases": compact_cases,
    }
    if raw["baseline"].get("breakdowns"):
        out["baseline_breakdowns"] = raw["baseline"]["breakdowns"]
    return out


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
    to_windows_pob2: bool = False,
    filename: str | None = None,
    include_share_code: bool = True,
    save_local_xml: bool = False,
    only_shown: bool = True,
    only_non_default: bool = False,
    sections: list[str] | None = None,
    stage: str = "comfort",
    include_allocated_ids: bool = False,
) -> dict[str, Any]:
    """Manage stateful PoB2 build sessions: create, load, clone, get_config, list_quest_rewards, validate_skills, extract_patterns, audit_gear, export, list, or close."""
    mgr = _get_manager()
    if action == "create":
        sess = mgr.create(
            name=name,
            level=level,
            class_name=class_name,
            ascendancy_name=ascendancy_name,
            ops=ops,
            session_id=session_id,
        )
        return {"session_id": sess.session_id, "name": sess.name, "scorecard": sess.scorecard}
    if action == "load":
        if not xml_or_code:
            return {
                "error": "Provide `xml_or_code` (PoB2 XML, share code, or URL like https://poe.ninja/poe2/pob/... or https://pobb.in/...)"
            }
        sess = mgr.load(xml_or_code=xml_or_code, name=name, session_id=session_id)
        return {"session_id": sess.session_id, "name": sess.name, "scorecard": sess.scorecard}
    if action == "list_quest_rewards":
        return mgr.pool.call("list_quest_rewards", {})
    if action == "get_config":
        if not session_id:
            return {"error": "Provide `session_id` to inspect Configuration Tab options"}
        return mgr.get_config(
            session_id,
            only_shown=only_shown,
            only_non_default=only_non_default,
            sections=sections,
        )
    if action == "validate_skills":
        if not session_id:
            return {"error": "Provide `session_id` to validate skill tags and weapon compatibility"}
        return mgr.validate_skills(session_id)
    if action == "extract_patterns":
        if not session_id:
            return {"error": "Provide `session_id` to extract compact build patterns"}
        return mgr.extract_patterns(session_id, include_allocated_ids=include_allocated_ids)
    if action == "audit_gear":
        if not session_id:
            return {"error": "Provide `session_id` to audit rare gear realism"}
        return mgr.audit_gear(session_id, stage=stage)
    if action == "clone":
        if not session_id:
            return {"error": "Provide `session_id` to clone"}
        cloned = mgr.clone(session_id, new_name=name if name != "WorkbenchBuild" else None)
        return {"session_id": cloned.session_id, "name": cloned.name}
    if action == "export":
        if not session_id:
            return {"error": "Provide `session_id` to export"}
        return mgr.export(
            session_id,
            to_windows_pob2=to_windows_pob2,
            filename=filename,
            include_share_code=include_share_code,
            save_local_xml=save_local_xml,
        )
    if action == "list":
        return {
            "sessions": [
                {
                    "session_id": s.session_id,
                    "name": s.name,
                    "class": s.scorecard["character"]["class_name"],
                    "main_skill": s.scorecard["character"]["main_skill"],
                    "combined_dps": s.scorecard["offence"]["combined_dps"],
                    "total_ehp": s.scorecard["defence"]["total_ehp"],
                }
                for s in mgr.sessions.values()
            ]
        }
    if action == "close":
        if not session_id:
            return {"error": "Provide `session_id` to close"}
        return {"closed": mgr.close_session(session_id), "session_id": session_id}
    return {
        "error": (
            f"Unknown action {action!r}. Use create, load, clone, get_config, list_quest_rewards, "
            "validate_skills, extract_patterns, audit_gear, export, list, or close."
        )
    }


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
    """Evaluate 10-100 supports, uniques, keystones, notables, or custom mods in parallel LuaJIT workers.

    Categories: `support`, `unique`, `node`, `keystone`, `notable`, `custom_mod`, `ops`.
    """
    clamped_k = max(1, min(top_k, 30))
    return _get_manager().sweep(
        session_id=session_id,
        category=category,
        candidates=candidates,
        metric=metric,
        top_k=clamped_k,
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
    """Compare build sessions using configurable Defense × DPS × Comfort triad weights, Full DPS calibration, and optional skill/gear audits."""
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


def main() -> None:
    """Run pob2-engine-mcp over stdio."""
    # Ensure relative paths resolve from project root
    _ = Path.cwd()
    mcp.run()


if __name__ == "__main__":
    main()
