"""poe2-mechanics-mcp: Token-budgeted FastMCP server for PoE2 first-principles research."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastmcp import FastMCP

from poe2_workbench.config import Settings, get_settings
from poe2_workbench.db.schema import connect_db, ensure_schema
from poe2_workbench.doctor import _read_meminfo_gib
from poe2_workbench.engine.gear_realism import suggest_realistic_affix_roll
from poe2_workbench.etl.diff import diff_sqlite_snapshots
from poe2_workbench.etl.patch_notes import get_patch_note_alerts, ingest_patch_notes
from poe2_workbench.filters import (
    FilterOverlaySpec,
    compile_filter_overlay,
    draft_overlay_from_build_xml,
    list_neversink_catalog,
    load_overlay_yaml,
    sync_neversink,
    validate_overlay,
)
from poe2_workbench.graphs.mechanics_graph import MechanicsGraph
from poe2_workbench.graphs.tree_graph import PassiveTreeGraph
from poe2_workbench.hypotheses import (
    HypothesisRegistry,
    find_alternative_nodes,
    find_unique_candidates,
)
from poe2_workbench.search.hybrid import HybridSearcher

mcp = FastMCP(
    "poe2-mechanics-mcp",
    instructions=(
        "First-principles Path of Exile 2 mechanics research server. "
        "Use compact searches, mechanics graph synergy queries, red-mod audits, "
        "passive tree planning, patch diffs, and research_ledger memory."
    ),
)

# Lazy process-wide caches (reloaded automatically if SQLite mtime changes)
_cache_state: dict[str, Any] = {
    "db_mtime": None,
    "tree_graph": None,
    "mech_graph": None,
    "searcher": None,
}


def _cfg() -> Settings:
    return get_settings()


def _ensure_fresh_caches(cfg: Settings) -> None:
    mtime = cfg.sqlite_path.stat().st_mtime if cfg.sqlite_path.is_file() else None
    if _cache_state["db_mtime"] != mtime:
        _cache_state["tree_graph"] = None
        _cache_state["mech_graph"] = None
        _cache_state["db_mtime"] = mtime


def _get_tree_graph() -> PassiveTreeGraph:
    cfg = _cfg()
    _ensure_fresh_caches(cfg)
    if _cache_state["tree_graph"] is None:
        _cache_state["tree_graph"] = PassiveTreeGraph(cfg.sqlite_path)
    return _cache_state["tree_graph"]


def _get_mech_graph() -> MechanicsGraph:
    cfg = _cfg()
    _ensure_fresh_caches(cfg)
    if _cache_state["mech_graph"] is None:
        _cache_state["mech_graph"] = MechanicsGraph(cfg.sqlite_path)
    return _cache_state["mech_graph"]


def _get_searcher() -> HybridSearcher:
    cfg = _cfg()
    if _cache_state["searcher"] is None:
        _cache_state["searcher"] = HybridSearcher(cfg)
    return _cache_state["searcher"]


@mcp.tool()
def search_entities(
    query: str,
    mode: str = "hybrid",
    entity_types: list[str] | None = None,
    slot: str | None = None,
    support_filter: str | None = None,
    tags: list[str] | None = None,
    limit: int = 12,
) -> dict[str, Any]:
    """Hybrid RU/EN search over PoE2 entities (Qdrant dense + SQLite FTS5 RRF).

    Returns compact entity projections to minimize token usage.
    """
    clamped = max(1, min(limit, 30))
    hits, meta = _get_searcher().search(
        query,
        mode=mode,
        entity_types=entity_types,
        slot=slot,
        support_filter=support_filter,
        tags=tags,
        limit=clamped,
    )
    return {
        "meta": meta,
        "count": len(hits),
        "hits": [h.to_compact_dict() for h in hits],
    }


@mcp.tool()
def get_entity_detail(
    entity_id: str,
    include_parsed_mods: bool = True,
    include_scaling: bool = False,
) -> dict[str, Any]:
    """Get full structured details for one entity, including per-mod PoB2 support status (red mods)."""
    cfg = _cfg()
    con = sqlite3.connect(str(cfg.sqlite_path))
    con.row_factory = sqlite3.Row
    row = con.execute("SELECT * FROM entities WHERE id = ?", (entity_id,)).fetchone()
    if not row:
        # Try case-insensitive name match fallback
        row = con.execute(
            "SELECT * FROM entities WHERE LOWER(name) = LOWER(?) LIMIT 1",
            (entity_id,),
        ).fetchone()
    if not row:
        con.close()
        return {"error": f"Entity not found: {entity_id!r}"}

    eid = str(row["id"])
    mod_rows = con.execute(
        """
        SELECT section, text, support_status, unparsed_extra, parsed_mods_json
        FROM entity_mods
        WHERE entity_id = ?
        ORDER BY line_index
        """,
        (eid,),
    ).fetchall()
    con.close()

    data = json.loads(row["data_json"] or "{}")
    if not include_scaling and "scaling_summary" in data:
        data.pop("scaling_summary", None)

    mods_out: list[dict[str, Any]] = []
    for m in mod_rows:
        entry: dict[str, Any] = {
            "section": m["section"],
            "text": m["text"],
            "support": m["support_status"],
        }
        if m["unparsed_extra"]:
            entry["unparsed_extra"] = m["unparsed_extra"]
        if include_parsed_mods:
            ast = json.loads(m["parsed_mods_json"] or "[]")
            if ast:
                entry["parsed_ast"] = ast
        mods_out.append(entry)

    return {
        "id": eid,
        "entity_type": row["entity_type"],
        "name": row["name"],
        "slot": row["slot"],
        "sub_type": row["sub_type"],
        "base_name": row["base_name"],
        "tags": json.loads(row["tags_json"] or "[]"),
        "support_summary": {
            "status": row["support_status"],
            "supported": row["supported_mod_count"],
            "partial": row["partial_mod_count"],
            "unsupported": row["unsupported_mod_count"],
        },
        "data": data,
        "mods": mods_out,
    }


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
    """Query the first-principles PoE2 Mechanics Interaction Graph (including red/unsupported mods).

    Actions:
    - `concepts`: list all tracked mechanic & defensive concepts with connected counts.
    - `concept`: list entities linked to one `concept` (optionally filtered by `relation` e.g. GENERATES/CONSUMES/TRIGGERS/DEFENDS_WITH).
    - `synergies`: find producer->consumer chains and multi-concept bridge entities across `concepts`.
    """
    mg = _get_mech_graph()
    clamped = max(1, min(limit, 40))
    if action == "concepts":
        return {"concepts": mg.list_concepts()}
    if action == "concept":
        if not concept:
            return {"error": "Provide `concept` for action='concept'"}
        return mg.query_concept(
            concept,
            relation=relation,
            entity_types=entity_types,
            include_unsupported=include_unsupported,
            limit=clamped,
        )
    if action == "synergies":
        c_list = concepts or ([concept] if concept else [])
        if not c_list:
            return {"error": "Provide `concepts` list for action='synergies'"}
        return mg.find_synergy_chains(
            c_list,
            include_unsupported=include_unsupported,
            limit=clamped,
        )
    return {"error": f"Unknown action: {action!r}. Use 'concepts', 'concept', or 'synergies'."}


@mcp.tool()
def audit_unsupported_mods(
    entity_ids: list[str] | None = None,
    entity_type: str | None = None,
    slot: str | None = None,
    limit: int = 25,
) -> dict[str, Any]:
    """Audit PoB2 ModParser blind spots (UNSUPPORTED / PARTIAL red mods) before trusting calculations."""
    cfg = _cfg()
    con = sqlite3.connect(str(cfg.sqlite_path))
    con.row_factory = sqlite3.Row
    clamped = max(1, min(limit, 60))

    sql = """
        SELECT e.id, e.entity_type, e.name, e.slot, m.section, m.text, m.support_status, m.unparsed_extra
        FROM entity_mods m
        JOIN entities e ON e.id = m.entity_id
        WHERE m.section != 'description'
          AND m.support_status IN ('UNSUPPORTED_UNPARSED', 'UNSUPPORTED_EXPLICIT', 'PARTIAL')
    """
    params: list[Any] = []
    if entity_ids:
        ph = ",".join("?" for _ in entity_ids)
        sql += f" AND e.id IN ({ph})"
        params.extend(entity_ids)
    if entity_type:
        sql += " AND e.entity_type = ?"
        params.append(entity_type)
    if slot:
        sql += " AND LOWER(e.slot) = LOWER(?)"
        params.append(slot)
    sql += " ORDER BY e.entity_type, e.name LIMIT ?"
    params.append(clamped)

    rows = [dict(r) for r in con.execute(sql, params).fetchall()]
    con.close()
    return {
        "red_or_partial_count": len(rows),
        "mods": rows,
        "protocol_note": "Never assume a red mod is weak because PoB2 outputs 0; tag any Custom Mod workaround as ESTIMATED.",
    }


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
) -> dict[str, Any]:
    """Passive skill tree planner (NetworkX): shortest_path, steiner, weapon_set_split, jewel_radius, anoints."""
    tg = _get_tree_graph()
    if action == "shortest_path":
        if not start or not target:
            return {"error": "Provide `start` and `target`"}
        return tg.shortest_path(start, target)
    if action == "steiner":
        if not start or not targets:
            return {"error": "Provide `start` and `targets` list"}
        return tg.plan_steiner(start, targets)
    if action == "weapon_set_split":
        if not start:
            return {"error": "Provide `start`"}
        return tg.plan_weapon_set_split(
            start,
            shared_targets=shared_targets or [],
            set1_targets=set1_targets or [],
            set2_targets=set2_targets or [],
        )
    if action == "jewel_radius":
        if not socket_ref:
            return {"error": "Provide `socket_ref` (node_id)"}
        return tg.nodes_in_jewel_radius(socket_ref, radius=radius, limit=limit)
    if action == "anoints":
        return {"anoints": tg.list_anoints(query=query, limit=limit)}
    return {
        "error": f"Unknown action {action!r}. Use shortest_path, steiner, weapon_set_split, jewel_radius, or anoints."
    }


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
    cfg = _cfg()
    if action == "alerts":
        return {"alerts": get_patch_note_alerts(cfg.sqlite_path, version=version, limit=limit)}
    if action == "ingest_patch_notes":
        if not source or not version:
            return {"error": "Provide `source` (URL or file path) and `version`"}
        res = ingest_patch_notes(source=source, version=version, db_path=cfg.sqlite_path, title=title)
        return {
            "patch_note_id": res.patch_note_id,
            "version": res.version,
            "bullets_parsed": res.bullets_parsed,
            "entity_mentions": res.entity_mentions,
            "unique_entities_affected": res.unique_entities_affected,
            "stale_ledger_ids": res.stale_ledger_ids,
        }
    if action == "diff_snapshots":
        if not old_db_path:
            snap_dir = cfg.sqlite_path.parent / "snapshots"
            snaps = sorted(snap_dir.glob("*.db")) if snap_dir.is_dir() else []
            if not snaps:
                return {"error": "No snapshots found in data/snapshots/. Provide `old_db_path`."}
            old_path = snaps[-1]
        else:
            old_path = Path(old_db_path)
        rep = diff_sqlite_snapshots(old_path, cfg.sqlite_path, mark_stale_in_new=False)
        return {
            "from": f"{rep.old_tree_version}@{rep.old_commit}",
            "to": f"{rep.new_tree_version}@{rep.new_commit}",
            "added_count": len(rep.added_entities),
            "removed_count": len(rep.removed_entities),
            "modified_count": len(rep.modified_entities),
            "red_to_green": [vars(x) for x in rep.red_to_green[:limit]],
            "green_to_red": [vars(x) for x in rep.green_to_red[:limit]],
            "markdown_preview": rep.to_markdown(max_items=15),
        }
    return {"error": f"Unknown action {action!r}. Use 'alerts', 'ingest_patch_notes', or 'diff_snapshots'."}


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
    """Persistent compact mechanics & tuning ledger + user Comfort Score feedback loop (Defense × DPS × Comfort).

    Categories: `mechanic`, `gear_pattern`, `buff_debuff_kit`, `defense_pattern`, `poeninja_insight`, `comfort_feedback`.
    """
    cfg = _cfg()
    con = connect_db(cfg.sqlite_path)
    ensure_schema(con)
    now = datetime.now(timezone.utc).isoformat()
    max_summary_chars = 900

    if action == "save":
        if not topic or not verdict or not summary:
            con.close()
            return {"error": "Provide `topic`, `verdict`, and `summary` for action='save'"}
        cat = (category or "mechanic").strip().lower()
        compact_summary = summary.strip()
        truncated = False
        if len(compact_summary) > max_summary_chars:
            compact_summary = compact_summary[: max_summary_chars - 3].rstrip() + "..."
            truncated = True
        meta_row = con.execute("SELECT value FROM meta WHERE key = 'pob2_commit'").fetchone()
        commit = meta_row["value"] if meta_row else "unknown"
        with con:
            cur = con.execute(
                """
                INSERT INTO research_ledger
                    (topic, category, tags_json, entity_ids_json, verdict, summary, details_json, pob2_commit, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    topic,
                    cat,
                    json.dumps(tags or [], ensure_ascii=False),
                    json.dumps(entity_ids or [], ensure_ascii=False),
                    verdict,
                    compact_summary,
                    json.dumps(details or {}, ensure_ascii=False),
                    commit,
                    now,
                    now,
                ),
            )
            rid = int(cur.lastrowid)
        con.close()
        out_save: dict[str, Any] = {
            "saved_id": rid,
            "topic": topic,
            "category": cat,
            "verdict": verdict,
            "pob2_commit": commit,
        }
        if truncated:
            out_save["warning"] = f"Summary truncated to {max_summary_chars} chars to preserve token budget."
        return out_save

    if action in {"list", "search"}:
        sql = "SELECT id, topic, category, tags_json, entity_ids_json, verdict, summary, pob2_commit, is_stale, updated_at FROM research_ledger"
        clauses: list[str] = []
        params: list[Any] = []
        if category:
            clauses.append("LOWER(category) = LOWER(?)")
            params.append(category.strip())
        if query:
            clauses.append("(topic LIKE ? OR summary LIKE ? OR tags_json LIKE ?)")
            like = f"%{query}%"
            params.extend([like, like, like])
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(limit)
        rows = [
            {
                "id": r["id"],
                "topic": r["topic"],
                "category": r["category"],
                "tags": json.loads(r["tags_json"] or "[]"),
                "entity_ids": json.loads(r["entity_ids_json"] or "[]"),
                "verdict": r["verdict"],
                "summary": r["summary"],
                "pob2_commit": r["pob2_commit"],
                "is_stale": bool(r["is_stale"]),
                "updated_at": r["updated_at"],
            }
            for r in con.execute(sql, params).fetchall()
        ]
        con.close()
        return {"entries": rows}

    if action == "comfort_feedback":
        if not target_type or not target_id or not note:
            con.close()
            return {"error": "Provide `target_type`, `target_id`, and `note` for comfort_feedback"}
        with con:
            cur = con.execute(
                """
                INSERT INTO user_feedback (target_type, target_id, rating, tags_json, note, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (target_type, target_id, rating, json.dumps(tags or [], ensure_ascii=False), note, now),
            )
            fid = int(cur.lastrowid)
        con.close()
        return {"feedback_id": fid, "target_type": target_type, "target_id": target_id, "rating": rating}

    if action == "set_weights":
        prof = con.execute(
            "SELECT weights_json, constraints_json FROM comfort_profiles WHERE name = 'default'"
        ).fetchone()
        weights = json.loads(prof["weights_json"]) if prof else {}
        constraints = json.loads(prof["constraints_json"]) if prof else {}
        payload = details or {}
        if "comfort_weights" in payload and isinstance(payload["comfort_weights"], dict):
            weights.update(payload["comfort_weights"])
        if "triad_weights" in payload and isinstance(payload["triad_weights"], dict):
            constraints["triad_weights"] = payload["triad_weights"]
        for k in (
            "target_full_dps",
            "target_phys_max_hit",
            "target_ele_max_hit",
            "max_active_buttons",
            "min_chaos_res",
        ):
            if k in payload:
                constraints[k] = payload[k]
        with con:
            con.execute(
                """
                INSERT OR REPLACE INTO comfort_profiles (name, weights_json, constraints_json, updated_at)
                VALUES ('default', ?, ?, ?)
                """,
                (json.dumps(weights), json.dumps(constraints), now),
            )
        con.close()
        return {"updated": True, "comfort_weights": weights, "constraints": constraints}

    if action == "get_comfort_profile":
        prof = con.execute("SELECT * FROM comfort_profiles WHERE name = 'default'").fetchone()
        fb = [
            dict(r)
            for r in con.execute(
                "SELECT id, target_type, target_id, rating, tags_json, note, created_at FROM user_feedback ORDER BY id DESC LIMIT 10"
            ).fetchall()
        ]
        con.close()
        return {
            "weights": json.loads(prof["weights_json"]) if prof else {},
            "constraints": json.loads(prof["constraints_json"]) if prof else {},
            "recent_feedback": fb,
        }

    con.close()
    return {
        "error": f"Unknown action {action!r}. Use list, search, save, comfort_feedback, or get_comfort_profile."
    }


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
    """Manage NeverSink PoE2 loot filter overlays (non-destructive on top of vendor NeverSink).

    Actions:
    - `catalog`: list available NeverSink strictness tiers, styles, version, and commit.
    - `sync`: git pull --ff-only on NeverSink upstream + structured CHANGELOG diff.
    - `validate`: validate an overlay dict or YAML file against SQLite BaseTypes, Uniques & NeverSink Classes.
    - `compile` / `build_overlay`: validate & compile `.filter` into `output_dir` (and optionally Windows PoE2 folder).
    - `draft_from_build`: inspect a PoB2 XML build file and auto-draft a stage-specific overlay (`budget|comfort|endgame`).
    """
    cfg = _cfg()
    if action == "catalog":
        return list_neversink_catalog(cfg.neversink_repo_dir)

    if action == "sync":
        return sync_neversink(cfg.neversink_repo_dir, pull=pull).to_dict()

    if action == "draft_from_build":
        if not build_xml_path:
            return {
                "error": "Provide `build_xml_path` (path to `_share_code.txt`, `.xml`, or a PoB2 URL/Share Code)"
            }
        raw_input = build_xml_path
        src_path = Path(build_xml_path)
        default_dir = Path("filters/out")
        default_name = "WorkbenchBuild"
        if src_path.is_file():
            raw_input = src_path.read_text(encoding="utf-8", errors="replace")
            default_dir = src_path.parent
            default_name = src_path.stem.removesuffix("_share_code")
        valid_stages = ("campaign", "budget", "early_maps", "comfort", "mid_maps", "endgame", "uber_endgame")
        norm_stage = stage if stage in valid_stages else "endgame"
        spec = draft_overlay_from_build_xml(
            raw_input,
            build_name=build_name or default_name,
            stage=norm_stage,  # type: ignore[arg-type]
            strictness=strictness,
            style=style,
            sqlite_path=cfg.sqlite_path,
        )
        validation = validate_overlay(
            spec,
            sqlite_path=cfg.sqlite_path,
            neversink_repo_dir=cfg.neversink_repo_dir,
        )
        out: dict[str, Any] = {
            "draft_overlay": spec.model_dump(exclude_none=True),
            "validation": validation.to_dict(),
        }
        if compile_after_draft and validation.valid:
            target_dir = Path(output_dir) if output_dir else default_dir
            compiled = compile_filter_overlay(
                spec,
                sqlite_path=cfg.sqlite_path,
                neversink_repo_dir=cfg.neversink_repo_dir,
                output_dir=target_dir,
                export_to_poe2=export_to_poe2,
                poe2_win_filter_dir=cfg.poe2_win_filter_dir,
            )
            out["compiled"] = compiled.to_dict()
        return out

    if action in ("validate", "compile", "build_overlay"):
        if overlay is not None:
            spec = FilterOverlaySpec.model_validate(overlay)
        elif yaml_path:
            spec = load_overlay_yaml(Path(yaml_path))
        else:
            return {"error": "Provide either `overlay` dict or `yaml_path` to a filter_overlay.yaml"}

        if action == "validate":
            return validate_overlay(
                spec,
                sqlite_path=cfg.sqlite_path,
                neversink_repo_dir=cfg.neversink_repo_dir,
            ).to_dict()

        target_dir = Path(output_dir) if output_dir else Path("filters/out")
        compiled = compile_filter_overlay(
            spec,
            sqlite_path=cfg.sqlite_path,
            neversink_repo_dir=cfg.neversink_repo_dir,
            output_dir=target_dir,
            export_to_poe2=export_to_poe2,
            poe2_win_filter_dir=cfg.poe2_win_filter_dir,
        )
        return compiled.to_dict()

    return {
        "error": (
            f"Unknown action {action!r}. Use catalog, sync, validate, compile, build_overlay, or draft_from_build."
        )
    }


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
    query: str | None = None,
    stage: str = "comfort",
    is_jewel: bool = False,
    force: bool = False,
    limit: int = 12,
) -> dict[str, Any]:
    """Isolated, toggleable Hypothesis Lab for testing experimental PoE2 build directions.

    Actions:
    - `list_modules`: show all toggleable hypothesis modules and their ON/OFF states.
    - `toggle_module`: enable or disable `module_name` (`tree_alternatives`, `unique_experiments`, `gear_realism_guard`, `poeninja_calibration`, `weapon_swap_combos`, or custom).
    - `tree_alternatives`: recommend nearby (1-5 travel pts) or anointable alternative passive nodes for defense/comfort/sustain.
    - `unique_candidates`: discover budget, optimal, and defense/comfort-boosting off-meta uniques (with red-mod status).
    - `suggest_affix`: return concrete realistic SQLite-backed affix mod rolls for a given stat query and stage (`budget|comfort|endgame`).
    """
    cfg = _cfg()
    reg = HypothesisRegistry(cfg.sqlite_path)
    clamped = max(1, min(limit, 25))

    if action == "list_modules":
        return {"modules": reg.list_modules()}

    if action == "toggle_module":
        if not module_name or enabled is None:
            return {"error": "Provide `module_name` and boolean `enabled` for action='toggle_module'"}
        return reg.set_enabled(module_name.strip(), bool(enabled), description=description)

    if action == "tree_alternatives":
        if not force and not reg.is_enabled("tree_alternatives"):
            return {
                "disabled": True,
                "module": "tree_alternatives",
                "hint": "Enable via hypothesis_lab(action='toggle_module', module_name='tree_alternatives', enabled=True) or pass force=True.",
            }
        return find_alternative_nodes(
            cfg.sqlite_path,
            allocated_node_ids=allocated_node_ids,
            goals=goals,
            max_travel_points=max_travel_points,
            include_anoints=include_anoints,
            limit=clamped,
            tree=_get_tree_graph(),
        )

    if action == "unique_candidates":
        if not force and not reg.is_enabled("unique_experiments"):
            return {
                "disabled": True,
                "module": "unique_experiments",
                "hint": "Enable via hypothesis_lab(action='toggle_module', module_name='unique_experiments', enabled=True) or pass force=True.",
            }
        return find_unique_candidates(
            cfg.sqlite_path,
            focus=focus,
            slot=slot,
            keywords=keywords,
            include_unsupported=include_unsupported,
            include_generated=include_generated,
            limit=clamped,
        )

    if action == "suggest_affix":
        if not force and not reg.is_enabled("gear_realism_guard"):
            return {
                "disabled": True,
                "module": "gear_realism_guard",
                "hint": "Enable via hypothesis_lab(action='toggle_module', module_name='gear_realism_guard', enabled=True) or pass force=True.",
            }
        if not query:
            return {"error": "Provide `query` (e.g. 'maximum Life', 'increased Physical Damage', 'Cold Resistance')"}
        return {
            "query": query,
            "stage": stage,
            "slot": slot,
            "is_jewel": is_jewel,
            "suggestions": suggest_realistic_affix_roll(
                query=query,
                stage=stage,
                slot=slot,
                is_jewel=is_jewel,
                limit=clamped,
                db_path=cfg.sqlite_path,
            ),
        }

    return {
        "error": (
            f"Unknown action {action!r}. Use list_modules, toggle_module, tree_alternatives, "
            "unique_candidates, or suggest_affix."
        )
    }


@mcp.tool()
def workbench_status() -> dict[str, Any]:
    """Compact telemetry: PoB2 version, entity counts, WSL2 RAM, stale research notes, and active Hypothesis Lab modules."""
    cfg = _cfg()
    con = connect_db(cfg.sqlite_path)
    ensure_schema(con)
    meta = {r["key"]: r["value"] for r in con.execute("SELECT key, value FROM meta")}
    stale_count = con.execute("SELECT COUNT(*) FROM research_ledger WHERE is_stale = 1").fetchone()[0]
    pending_pn = con.execute(
        "SELECT COUNT(*) FROM patch_note_mentions WHERE status = 'PENDING_IN_POB2'"
    ).fetchone()[0]
    enabled_mods = [
        str(r["module_name"])
        for r in con.execute("SELECT module_name FROM hypothesis_flags WHERE enabled = 1 ORDER BY module_name")
    ]
    con.close()
    tot, avail, pct = _read_meminfo_gib()
    return {
        "pob2_commit": meta.get("pob2_commit"),
        "pob2_tree_version": meta.get("pob2_tree_version"),
        "entities_count": int(meta.get("entities_count", 0)),
        "embed_eligible_count": int(meta.get("embed_eligible_count", 0)),
        "stale_research_notes": stale_count,
        "pending_patch_note_alerts": pending_pn,
        "enabled_hypothesis_modules": enabled_mods,
        "wsl2_ram_used_pct": round(pct, 1),
        "wsl2_ram_avail_gib": round(avail, 2),
    }


def main() -> None:
    """Run poe2-mechanics-mcp over stdio."""
    mcp.run()


if __name__ == "__main__":
    main()
