"""OOP service backing poe2-mechanics-mcp search, graphs, mod audits, tree planning, and patch diffs."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import Any

from poe2_workbench.config import Settings, get_settings
from poe2_workbench.db.schema import WorkbenchDatabase
from poe2_workbench.doctor import WorkbenchDoctor
from poe2_workbench.etl.diff import SnapshotDiffer
from poe2_workbench.etl.patch_notes import PatchNotesIngestor
from poe2_workbench.graphs.mechanics_graph import MechanicsGraph
from poe2_workbench.graphs.tree_graph import PassiveTreeGraph
from poe2_workbench.search.hybrid import HybridSearcher


class MechanicsService:
    """Stateful, mtime-aware service for entity search, graph queries, tree routing, and patch diffs."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        settings_provider: Callable[[], Settings] | None = None,
    ) -> None:
        self._settings = settings
        self._settings_provider = settings_provider
        self.cache_state: dict[str, Any] = {
            "db_mtime": None,
            "tree_graph": None,
            "mech_graph": None,
            "searcher": None,
            "searcher_db_path": None,
        }

    @property
    def cfg(self) -> Settings:
        if self._settings is not None:
            return self._settings
        if self._settings_provider is not None:
            return self._settings_provider()
        return get_settings()

    def _ensure_fresh(self) -> None:
        p = self.cfg.sqlite_path
        mtime = p.stat().st_mtime if p.is_file() else None
        if self.cache_state["db_mtime"] != mtime:
            self.cache_state["tree_graph"] = None
            self.cache_state["mech_graph"] = None
            self.cache_state["db_mtime"] = mtime

    def get_tree_graph(self) -> PassiveTreeGraph:
        self._ensure_fresh()
        if self.cache_state["tree_graph"] is None:
            self.cache_state["tree_graph"] = PassiveTreeGraph(self.cfg.sqlite_path)
        return self.cache_state["tree_graph"]

    def get_mech_graph(self) -> MechanicsGraph:
        self._ensure_fresh()
        if self.cache_state["mech_graph"] is None:
            self.cache_state["mech_graph"] = MechanicsGraph(self.cfg.sqlite_path)
        return self.cache_state["mech_graph"]

    def get_searcher(self) -> HybridSearcher:
        cur_cfg = self.cfg
        if self.cache_state["searcher"] is None or self.cache_state.get("searcher_db_path") != cur_cfg.sqlite_path:
            self.cache_state["searcher"] = HybridSearcher(cur_cfg)
            self.cache_state["searcher_db_path"] = cur_cfg.sqlite_path
        return self.cache_state["searcher"]

    def search_entities(
        self,
        query: str,
        *,
        mode: str = "hybrid",
        entity_types: list[str] | None = None,
        slot: str | None = None,
        support_filter: str | None = None,
        tags: list[str] | None = None,
        only_obtainable: bool = True,
        league: str | None = None,
        limit: int = 12,
    ) -> dict[str, Any]:
        clamped = max(1, min(limit, 30))
        hits, meta = self.get_searcher().search(
            query,
            mode=mode,
            entity_types=entity_types,
            slot=slot,
            support_filter=support_filter,
            tags=tags,
            only_obtainable=only_obtainable,
            league=league,
            limit=clamped,
        )
        return {"meta": meta, "count": len(hits), "hits": [h.to_compact_dict() for h in hits]}

    def get_entity_detail(
        self,
        entity_id: str,
        *,
        include_parsed_mods: bool = True,
        include_scaling: bool = False,
    ) -> dict[str, Any]:
        con = sqlite3.connect(str(self.cfg.sqlite_path))
        con.row_factory = sqlite3.Row
        try:
            row = con.execute("SELECT * FROM entities WHERE id = ?", (entity_id,)).fetchone()
            if not row:
                row = con.execute("SELECT * FROM entities WHERE LOWER(name) = LOWER(?) LIMIT 1", (entity_id,)).fetchone()
            if not row:
                return {"error": f"Entity not found: {entity_id!r}"}

            eid = str(row["id"])
            mod_rows = con.execute(
                "SELECT section, text, support_status, unparsed_extra, parsed_mods_json FROM entity_mods WHERE entity_id = ? ORDER BY line_index",
                (eid,),
            ).fetchall()
        finally:
            con.close()

        data = json.loads(row["data_json"] or "{}")
        if not include_scaling and "scaling_summary" in data:
            data.pop("scaling_summary", None)

        mods_out: list[dict[str, Any]] = []
        for m in mod_rows:
            entry: dict[str, Any] = {"section": m["section"], "text": m["text"], "support": m["support_status"]}
            if m["unparsed_extra"]:
                entry["unparsed_extra"] = m["unparsed_extra"]
            if include_parsed_mods:
                ast = json.loads(m["parsed_mods_json"] or "[]")
                if ast:
                    entry["parsed_ast"] = ast
            mods_out.append(entry)

        out: dict[str, Any] = {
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
        if "is_obtainable" in row.keys():
            out["is_obtainable"] = bool(row["is_obtainable"])
        if "league" in row.keys() and row["league"]:
            out["league"] = row["league"]
        return out

    def query_mechanics_graph(
        self,
        *,
        action: str = "synergies",
        concept: str | None = None,
        concepts: list[str] | None = None,
        relation: str | None = None,
        entity_types: list[str] | None = None,
        include_unsupported: bool = True,
        limit: int = 15,
    ) -> dict[str, Any]:
        mg = self.get_mech_graph()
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
            return mg.find_synergy_chains(c_list, include_unsupported=include_unsupported, limit=clamped)
        return {"error": f"Unknown action: {action!r}. Use 'concepts', 'concept', or 'synergies'."}

    def audit_unsupported_mods(
        self,
        *,
        entity_ids: list[str] | None = None,
        entity_type: str | None = None,
        slot: str | None = None,
        limit: int = 25,
    ) -> dict[str, Any]:
        con = sqlite3.connect(str(self.cfg.sqlite_path))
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
        try:
            rows = [dict(r) for r in con.execute(sql, params).fetchall()]
        finally:
            con.close()
        return {
            "red_or_partial_count": len(rows),
            "mods": rows,
            "protocol_note": "Never assume a red mod is weak because PoB2 outputs 0; tag any Custom Mod workaround as ESTIMATED.",
        }

    def tree_plan(
        self,
        *,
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
        tg = self.get_tree_graph()
        if action == "shortest_path":
            if not start or not target:
                return {"error": "Provide `start` and `target`"}
            return tg.shortest_path(start, target)
        if action == "steiner":
            if not start or not targets:
                return {"error": "Provide `start` and `targets` list"}
            return tg.plan_steiner(start, targets)
        if action == "optimize":
            if not start:
                return {"error": "Provide `start` (e.g., 'Witch', 'Monk', 'Ranger', 'Warrior')"}
            from poe2_workbench.graphs.tree_optimizer import PassiveTreeOptimizer

            return PassiveTreeOptimizer(tg).optimize_tree(
                start=start,
                point_budget=point_budget,
                goals=goals,
                required_targets=required_targets or targets,
                exclude_keywords=exclude_keywords,
                min_jewel_sockets=min_jewel_sockets,
                max_jewel_sockets=max_jewel_sockets,
            )
        if action == "prune":
            if not allocated_node_ids:
                return {"error": "Provide `allocated_node_ids` list to prune dead-ends & redundant travel cycles"}
            from poe2_workbench.graphs.tree_optimizer import PassiveTreeOptimizer

            return PassiveTreeOptimizer(tg).prune_tree(
                allocated_node_ids=allocated_node_ids,
                start=start,
                goals=goals,
            )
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
        return {"error": f"Unknown action {action!r}. Use shortest_path, steiner, optimize, prune, weapon_set_split, jewel_radius, or anoints."}

    def patch_diff(
        self,
        *,
        action: str = "alerts",
        old_db_path: str | None = None,
        source: str | None = None,
        version: str | None = None,
        title: str | None = None,
        limit: int = 25,
    ) -> dict[str, Any]:
        ingestor = PatchNotesIngestor(self.cfg.sqlite_path)
        if action == "alerts":
            return {"alerts": ingestor.get_alerts(version=version, limit=limit)}
        if action == "ingest_patch_notes":
            if not source or not version:
                return {"error": "Provide `source` (URL or file path) and `version`"}
            res = ingestor.ingest(source=source, version=version, title=title)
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
                snap_dir = self.cfg.sqlite_path.parent / "snapshots"
                snaps = sorted(snap_dir.glob("*.db")) if snap_dir.is_dir() else []
                if not snaps:
                    return {"error": "No snapshots found in data/snapshots/. Provide `old_db_path`."}
                old_path = snaps[-1]
            else:
                old_path = Path(old_db_path)
            rep = SnapshotDiffer(old_path, self.cfg.sqlite_path).diff(mark_stale_in_new=False)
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

    def workbench_status(self) -> dict[str, Any]:
        db = WorkbenchDatabase(self.cfg.sqlite_path)
        db.ensure_schema()
        with db as con:
            meta = {r["key"]: r["value"] for r in con.execute("SELECT key, value FROM meta")}
            stale_count = con.execute("SELECT COUNT(*) FROM research_ledger WHERE is_stale = 1").fetchone()[0]
            pending_pn = con.execute("SELECT COUNT(*) FROM patch_note_mentions WHERE status = 'PENDING_IN_POB2'").fetchone()[0]
            enabled_mods = [
                str(r["module_name"])
                for r in con.execute("SELECT module_name FROM hypothesis_flags WHERE enabled = 1 ORDER BY module_name")
            ]
        _tot, avail, pct = WorkbenchDoctor.read_meminfo_gib()
        proj = self.cfg.project_settings()
        syn_pol = self.cfg.synergy_policy()
        budgets = {
            k: v.get("max_build_div")
            for k, v in (proj.get("stage_budgets") or {}).items()
            if isinstance(v, dict)
        }
        return {
            "pob2_commit": meta.get("pob2_commit"),
            "pob2_tree_version": meta.get("pob2_tree_version"),
            "entities_count": int(meta.get("entities_count", 0)),
            "embed_eligible_count": int(meta.get("embed_eligible_count", 0)),
            "unobtainable_uniques_count": int(meta.get("unobtainable_uniques_count", 0)),
            "stale_research_notes": stale_count,
            "pending_patch_note_alerts": pending_pn,
            "enabled_hypothesis_modules": enabled_mods,
            "settings_yaml": {
                "league": (proj.get("league") or {}).get("active", "auto"),
                "stage_budgets_div": budgets,
                "synergy_recall_mode": syn_pol.get("recall_mode", "hints_only"),
                "require_live_recheck": syn_pol.get("require_live_recheck", True),
                "seeding_max_save_per_run": (syn_pol.get("seeding") or {}).get("max_save_per_run", 10),
            },
            "wsl2_ram_used_pct": round(pct, 1),
            "wsl2_ram_avail_gib": round(avail, 2),
        }
