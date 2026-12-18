"""OOP service backing research_ledger, filter_manager, and hypothesis_lab MCP tools."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from poe2_workbench.db.schema import WorkbenchDatabase
from poe2_workbench.engine.gear_realism import GearRealismAuditor
from poe2_workbench.filters import (
    BuildOverlayDrafter,
    FilterOverlaySpec,
    NeverSinkRepository,
    OverlayCompiler,
    OverlayValidator,
)
from poe2_workbench.hypotheses import HypothesisRegistry, PassiveTreeAdvisor, UniqueAdvisor
from poe2_workbench.mcp.mechanics_service import MechanicsService


class LedgerAndHypothesisService:
    """Manages persistent research_ledger, comfort weights, NeverSink filter overlays, and Hypothesis Lab."""

    def __init__(self, mechanics: MechanicsService) -> None:
        self.mechanics = mechanics

    @property
    def cfg(self):
        return self.mechanics.cfg

    def research_ledger(
        self,
        *,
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
        db = WorkbenchDatabase(self.cfg.sqlite_path)
        db.ensure_schema()
        now = datetime.now(timezone.utc).isoformat()
        max_summary_chars = 900

        with db as con:
            if action == "save":
                if not topic or not verdict or not summary:
                    return {"error": "Provide `topic`, `verdict`, and `summary` for action='save'"}
                cat = (category or "mechanic").strip().lower()
                compact_summary = summary.strip()
                truncated = len(compact_summary) > max_summary_chars
                if truncated:
                    compact_summary = compact_summary[: max_summary_chars - 3].rstrip() + "..."
                meta_row = con.execute("SELECT value FROM meta WHERE key = 'pob2_commit'").fetchone()
                commit = meta_row["value"] if meta_row else "unknown"
                cur = con.execute(
                    """
                    INSERT INTO research_ledger
                        (topic, category, tags_json, entity_ids_json, verdict, summary, details_json, pob2_commit, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        topic, cat, json.dumps(tags or [], ensure_ascii=False),
                        json.dumps(entity_ids or [], ensure_ascii=False), verdict,
                        compact_summary, json.dumps(details or {}, ensure_ascii=False), commit, now, now,
                    ),
                )
                out_save: dict[str, Any] = {
                    "saved_id": int(cur.lastrowid), "topic": topic, "category": cat,
                    "verdict": verdict, "pob2_commit": commit,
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
                        "id": r["id"], "topic": r["topic"], "category": r["category"],
                        "tags": json.loads(r["tags_json"] or "[]"),
                        "entity_ids": json.loads(r["entity_ids_json"] or "[]"),
                        "verdict": r["verdict"], "summary": r["summary"],
                        "pob2_commit": r["pob2_commit"], "is_stale": bool(r["is_stale"]),
                        "updated_at": r["updated_at"],
                    }
                    for r in con.execute(sql, params).fetchall()
                ]
                return {"entries": rows}

            if action == "comfort_feedback":
                if not target_type or not target_id or not note:
                    return {"error": "Provide `target_type`, `target_id`, and `note` for comfort_feedback"}
                cur = con.execute(
                    "INSERT INTO user_feedback (target_type, target_id, rating, tags_json, note, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                    (target_type, target_id, rating, json.dumps(tags or [], ensure_ascii=False), note, now),
                )
                return {"feedback_id": int(cur.lastrowid), "target_type": target_type, "target_id": target_id, "rating": rating}

            if action == "set_weights":
                prof = con.execute("SELECT weights_json, constraints_json FROM comfort_profiles WHERE name = 'default'").fetchone()
                weights = json.loads(prof["weights_json"]) if prof else {}
                constraints = json.loads(prof["constraints_json"]) if prof else {}
                payload = details or {}
                if isinstance(payload.get("comfort_weights"), dict):
                    weights.update(payload["comfort_weights"])
                if isinstance(payload.get("triad_weights"), dict):
                    constraints["triad_weights"] = payload["triad_weights"]
                for k in ("min_full_dps", "target_full_dps", "target_ehp", "target_phys_max_hit", "target_ele_max_hit", "max_active_buttons", "min_chaos_res", "max_unique_items"):
                    if k in payload:
                        constraints[k] = payload[k]
                con.execute(
                    "INSERT OR REPLACE INTO comfort_profiles (name, weights_json, constraints_json, updated_at) VALUES ('default', ?, ?, ?)",
                    (json.dumps(weights), json.dumps(constraints), now),
                )
                return {"updated": True, "comfort_weights": weights, "constraints": constraints}

            if action == "get_comfort_profile":
                prof = con.execute("SELECT * FROM comfort_profiles WHERE name = 'default'").fetchone()
                fb = [
                    dict(r)
                    for r in con.execute(
                        "SELECT id, target_type, target_id, rating, tags_json, note, created_at FROM user_feedback ORDER BY id DESC LIMIT 10"
                    ).fetchall()
                ]
                return {
                    "weights": json.loads(prof["weights_json"]) if prof else {},
                    "constraints": json.loads(prof["constraints_json"]) if prof else {},
                    "recent_feedback": fb,
                }

        return {"error": f"Unknown action {action!r}. Use list, search, save, comfort_feedback, set_weights, or get_comfort_profile."}

    def filter_manager(
        self,
        *,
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
        ns_repo = NeverSinkRepository(self.cfg.neversink_repo_dir)
        validator = OverlayValidator(sqlite_path=self.cfg.sqlite_path, neversink_repo_dir=self.cfg.neversink_repo_dir)
        compiler = OverlayCompiler(sqlite_path=self.cfg.sqlite_path, neversink_repo_dir=self.cfg.neversink_repo_dir)

        if action == "catalog":
            return ns_repo.list_catalog()
        if action == "sync":
            return ns_repo.sync(pull=pull).to_dict()
        if action == "draft_from_build":
            if not build_xml_path:
                return {"error": "Provide `build_xml_path` (path to `_share_code.txt`, `.xml`, or a PoB2 URL/Share Code)"}
            raw_input = build_xml_path
            src_path = Path(build_xml_path)
            default_dir, default_name = Path("filters/out"), "WorkbenchBuild"
            if src_path.is_file():
                raw_input = src_path.read_text(encoding="utf-8", errors="replace")
                default_dir = src_path.parent
                default_name = src_path.stem.removesuffix("_share_code")
            valid_stages = ("campaign", "budget", "early_maps", "comfort", "mid_maps", "endgame", "uber_endgame")
            norm_stage = stage if stage in valid_stages else "endgame"
            spec = BuildOverlayDrafter(self.cfg.sqlite_path).draft(
                raw_input,
                build_name=build_name or default_name,
                stage=norm_stage,  # type: ignore[arg-type]
                strictness=strictness,
                style=style,
            )
            validation = validator.validate(spec)
            out: dict[str, Any] = {"draft_overlay": spec.model_dump(exclude_none=True), "validation": validation.to_dict()}
            if compile_after_draft and validation.valid:
                target_dir = Path(output_dir) if output_dir else default_dir
                out["compiled"] = compiler.compile(
                    spec, output_dir=target_dir, export_to_poe2=export_to_poe2, poe2_win_filter_dir=self.cfg.poe2_win_filter_dir
                ).to_dict()
            return out

        if action in ("validate", "compile", "build_overlay"):
            if overlay is not None:
                spec = FilterOverlaySpec.model_validate(overlay)
            elif yaml_path:
                spec = OverlayCompiler.load_yaml(Path(yaml_path))
            else:
                return {"error": "Provide either `overlay` dict or `yaml_path` to a filter_overlay.yaml"}
            if action == "validate":
                return validator.validate(spec).to_dict()
            target_dir = Path(output_dir) if output_dir else Path("filters/out")
            return compiler.compile(
                spec, output_dir=target_dir, export_to_poe2=export_to_poe2, poe2_win_filter_dir=self.cfg.poe2_win_filter_dir
            ).to_dict()

        return {"error": f"Unknown action {action!r}. Use catalog, sync, validate, compile, build_overlay, or draft_from_build."}

    def hypothesis_lab(
        self,
        *,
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
        reg = HypothesisRegistry(self.cfg.sqlite_path)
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
                    "disabled": True, "module": "tree_alternatives",
                    "hint": "Enable via hypothesis_lab(action='toggle_module', module_name='tree_alternatives', enabled=True) or pass force=True.",
                }
            return PassiveTreeAdvisor(self.cfg.sqlite_path, tree=self.mechanics.get_tree_graph()).find_alternatives(
                allocated_node_ids=allocated_node_ids,
                goals=goals,
                max_travel_points=max_travel_points,
                include_anoints=include_anoints,
                limit=clamped,
            )

        if action == "audit_tree":
            if not allocated_node_ids:
                return {"error": "Provide `allocated_node_ids` (from extract_patterns(include_allocated_ids=True)) for action='audit_tree'"}
            return PassiveTreeAdvisor(self.cfg.sqlite_path, tree=self.mechanics.get_tree_graph()).audit_tree(
                allocated_node_ids=allocated_node_ids,
                goals=goals,
                max_travel_points=min(max_travel_points, 4),
                limit=clamped,
            )

        if action == "unique_candidates":
            if not force and not reg.is_enabled("unique_experiments"):
                return {
                    "disabled": True, "module": "unique_experiments",
                    "hint": "Enable via hypothesis_lab(action='toggle_module', module_name='unique_experiments', enabled=True) or pass force=True.",
                }
            return UniqueAdvisor(self.cfg.sqlite_path).find_candidates(
                focus=focus, slot=slot, keywords=keywords,
                include_unsupported=include_unsupported,
                include_generated=include_generated,
                only_obtainable=only_obtainable,
                league=league,
                limit=clamped,
            )

        if action == "suggest_affix":
            if not force and not reg.is_enabled("gear_realism_guard"):
                return {
                    "disabled": True, "module": "gear_realism_guard",
                    "hint": "Enable via hypothesis_lab(action='toggle_module', module_name='gear_realism_guard', enabled=True) or pass force=True.",
                }
            if not query:
                return {"error": "Provide `query` (e.g. 'maximum Life', 'increased Physical Damage', 'Cold Resistance')"}
            return {
                "query": query, "stage": stage, "slot": slot, "is_jewel": is_jewel,
                "suggestions": GearRealismAuditor(self.cfg.sqlite_path).suggest_affix(
                    query, stage=stage, slot=slot, is_jewel=is_jewel, limit=clamped
                ),
            }

        if action == "economy_prices":
            from poe2_workbench.economy import EconomyRepository, RareMarketCalibrator, Trade2LiveProvider

            repo = EconomyRepository(self.cfg.sqlite_path, settings=self.cfg)
            eff_league = league or self.cfg.economy_league
            if query in {"sync", "sync_all"}:
                sync_res = repo.sync_prices(source="auto", league=eff_league)
                out: dict[str, Any] = {"synced": True, **sync_res}
                if query == "sync_all":
                    cal = RareMarketCalibrator(repo, settings=self.cfg)
                    out["rare_calibration"] = cal.calibrate_anchors(league=sync_res["league"], max_anchors=16, persist_to_qdrant=False)
                return out
            if query == "calibrate_rares":
                cal = RareMarketCalibrator(repo, settings=self.cfg)
                return cal.calibrate_anchors(league=eff_league, max_anchors=16, persist_to_qdrant=False)
            rows = repo.list_unique_prices(
                league=league,
                slot=slot,
                tier=focus if focus in {"budget", "comfort_low", "comfort", "mid_endgame", "high_endgame", "chase_meta"} else "all",
                limit=clamped,
            )
            rates = repo.get_currency_rates(league)
            t2 = Trade2LiveProvider(repo.governor, repo.weights, settings=self.cfg)
            return {
                "league": rates.league,
                "anchor_divines": repo.weights.anchor_divines,
                "currency_rates_per_divine": rates.per_divine,
                "rare_slot_market_multipliers": repo.get_slot_market_multipliers(rates.league),
                "trade2_auth": t2.auth_configured(),
                "rate_limit_state": repo.governor.get_status(),
                "unique_prices": rows,
            }

        if action == "economy_weights":
            from poe2_workbench.economy import EconomyWeightsManager

            wm = EconomyWeightsManager(self.cfg.sqlite_path, self.cfg.economy_weights_path)
            return {
                "weights_file": str(self.cfg.economy_weights_path),
                "anchor_divines": wm.anchor_divines,
                "league_phase": wm.league_phase,
                "league_phase_multiplier": wm.league_phase_multiplier,
                "stage_budget": wm.stage_budget(stage),
                "sorted_affix_weights": wm.get_sorted_affix_weights(slot=slot)[:clamped],
                "sorted_combo_rules": wm.get_sorted_combo_rules(slot=slot, stage=stage)[:clamped],
            }

        if action == "rank_node_combos":
            from poe2_workbench.hypotheses.dynamic_weights import DynamicBuildWeightProfile

            profile = DynamicBuildWeightProfile(
                archetype_signature=focus or "generic",
                stat_weights={k.lower(): 3.0 for k in (keywords or ["spell damage", "critical hit chance", "maximum energy shield", "maximum life"])},
            )
            return profile.rank_strong_node_combos(
                self.mechanics.get_tree_graph(),
                allocated_ids=allocated_node_ids,
                gear_pressure=goals,
                limit=clamped,
            )

        return {"error": f"Unknown action {action!r}. Use list_modules, toggle_module, tree_alternatives, audit_tree, unique_candidates, suggest_affix, economy_prices, economy_weights, or rank_node_combos."}
