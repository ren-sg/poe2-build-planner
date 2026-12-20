"""OOP service backing pob2-engine-mcp (sessions, sweeps, probes, and BuildStateMachine synthesis)."""

from __future__ import annotations

from typing import Any

from poe2_workbench.config import Settings, get_settings
from poe2_workbench.engine.sessions import BuildSessionManager, compute_scorecard_delta
from poe2_workbench.engine.worker_pool import PoB2WorkerPool
from poe2_workbench.search.collections import QdrantKnowledgeStore
from poe2_workbench.synthesis.archetypes import ArchetypeCatalog
from poe2_workbench.synthesis.models import BuildTargets
from poe2_workbench.synthesis.state_machine import BuildStateMachine


class EngineService:
    """Stateful OOP service managing PoB2 LuaJIT workers, sessions, and BuildStateMachine runs."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings
        self._manager: BuildSessionManager | None = None
        self._knowledge_store: QdrantKnowledgeStore | None = None

    @property
    def cfg(self) -> Settings:
        return self._settings or get_settings()

    def get_manager(self) -> BuildSessionManager:
        if self._manager is None:
            cfg = self.cfg
            pool = PoB2WorkerPool(settings=cfg)
            self._manager = BuildSessionManager(pool=pool, settings=cfg)
        return self._manager

    def get_knowledge_store(self) -> QdrantKnowledgeStore:
        if self._knowledge_store is None:
            self._knowledge_store = QdrantKnowledgeStore(settings=self.cfg)
        return self._knowledge_store

    def probe_mechanic(
        self,
        setup_ops: list[dict[str, Any]],
        cases: list[dict[str, Any]],
        inspect_stats: list[str] | None = None,
    ) -> dict[str, Any]:
        mgr = self.get_manager()
        raw = mgr.pool.call(
            "probe_mechanic",
            {"setup_ops": setup_ops, "cases": cases, "inspect_stats": inspect_stats or []},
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

        out: dict[str, Any] = {"baseline": base_sc, "cases": compact_cases}
        if raw["baseline"].get("breakdowns"):
            out["baseline_breakdowns"] = raw["baseline"]["breakdowns"]
        return out

    def build_session(
        self,
        *,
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
        mgr = self.get_manager()
        if action == "create":
            sess = mgr.create(
                name=name, level=level, class_name=class_name,
                ascendancy_name=ascendancy_name, ops=ops, session_id=session_id,
            )
            return {"session_id": sess.session_id, "name": sess.name, "scorecard": sess.scorecard}
        if action == "load":
            if not xml_or_code:
                return {"error": "Provide `xml_or_code` (PoB2 XML, share code, or URL like https://poe.ninja/poe2/pob/... or https://pobb.in/...)"}
            sess = mgr.load(xml_or_code=xml_or_code, name=name, session_id=session_id)
            return {"session_id": sess.session_id, "name": sess.name, "scorecard": sess.scorecard}
        if action == "list_quest_rewards":
            return mgr.pool.call("list_quest_rewards", {})
        if action == "get_config":
            if not session_id:
                return {"error": "Provide `session_id` to inspect Configuration Tab options"}
            return mgr.get_config(session_id, only_shown=only_shown, only_non_default=only_non_default, sections=sections)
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
                session_id, to_windows_pob2=to_windows_pob2, filename=filename,
                include_share_code=include_share_code, save_local_xml=save_local_xml,
                notes=notes,
            )
        if action == "set_notes":
            if not session_id or notes is None:
                return {"error": "Provide `session_id` and `notes` for action='set_notes'"}
            return mgr.patch(session_id, [{"op": "set_notes", "text": notes, "append": False}], return_mode="delta")
        if action == "plan_respec":
            if not session_id or not target_session_id:
                return {"error": "Provide both `session_id` (current build) and `target_session_id` (target build) for action='plan_respec'"}
            return mgr.plan_respec(session_id, target_session_id)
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
                "validate_skills, extract_patterns, audit_gear, set_notes, plan_respec, export, list, or close."
            )
        }

    def synthesize_build(
        self,
        *,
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
        """Run the backtracking BuildStateMachine (UNIQUE_GEAR -> RARE_GEAR) with budget, value rewards & combo passes."""
        mgr = self.get_manager()
        bp = ArchetypeCatalog.get(archetype)
        if poeninja_reference_url:
            try:
                bp.benchmark = ArchetypeCatalog.calibrate_from_poeninja(mgr, poeninja_reference_url)
            except Exception as exc:
                bp.notes = f"{bp.notes} | poe.ninja calibration skipped: {exc}"

        overrides: dict[str, Any] = {
            "combo_search_passes_per_iter": max(1, combo_search_passes_per_iter),
            "live_trade_mode": live_trade_mode or self.cfg.trade2_live_mode,
            "league": league or self.cfg.economy_league,
        }
        if min_full_dps is not None:
            overrides["min_full_dps"] = min_full_dps
        if target_full_dps is not None:
            overrides["target_full_dps"] = target_full_dps
        if min_ehp is not None:
            overrides["min_ehp"] = min_ehp
        if min_phys_max_hit is not None:
            overrides["min_phys_max_hit"] = min_phys_max_hit
        if max_unique_items is not None:
            overrides["max_unique_items"] = max_unique_items
        if max_build_budget_divines is not None:
            overrides["max_build_budget_divines"] = max_build_budget_divines
        if require_chaos_res is not None:
            overrides["require_chaos_res"] = require_chaos_res
        if min_chaos_res is not None:
            overrides["min_chaos_res"] = min_chaos_res
        if max_triad_concession is not None:
            overrides["max_triad_concession"] = max_triad_concession
        if triad_weights is not None:
            overrides["triad_weights"] = triad_weights

        targets = BuildTargets.for_stage(stage, **overrides)
        fsm = BuildStateMachine(
            mgr,
            db_path=self.cfg.sqlite_path,
            knowledge_store=self.get_knowledge_store(),
            max_iterations=max_iterations,
            max_backtracks_per_stage=max_backtracks_per_stage,
            stagnation_limit=stagnation_limit,
        )
        res = fsm.run(bp, targets=targets, export_build=export_build, to_windows_pob2=to_windows_pob2)
        return res.to_compact_dict()

    def tree_efficiency(
        self,
        *,
        session_id: str,
        action: str = "audit",
        stage: str = "comfort",
        triad_weights: dict[str, float] | None = None,
        point_budget: int | None = None,
        required_targets: list[int | str] | None = None,
        max_iterations: int = 5,
        max_travel_points: int = 5,
        candidate_batch_size: int = 40,
        exploration_ratio: float = 0.30,
        persist_strategy: bool = True,
        compact: bool = True,
    ) -> dict[str, Any]:
        """Live PoB2 passive tree auditor, global Steiner optimizer, & first-principles context builder."""
        from poe2_workbench.engine.tree_efficiency import TreeEfficiencyEngine

        eng = TreeEfficiencyEngine(
            self.get_manager(),
            db_path=self.cfg.sqlite_path,
            knowledge_store=self.get_knowledge_store(),
            settings=self.cfg,
        )
        if action == "audit":
            return eng.audit(session_id, triad_weights=triad_weights, stage=stage)
        if action == "build":
            return eng.build(
                session_id,
                triad_weights=triad_weights,
                stage=stage,
                point_budget=point_budget,
                required_targets=required_targets,
                candidate_batch_size=max(candidate_batch_size, 56),
                exploration_ratio=exploration_ratio,
                polish_iterations=min(max_iterations, 1),
                persist_strategy=persist_strategy,
                compact=compact,
            )
        if action == "optimize":
            return eng.optimize(
                session_id,
                triad_weights=triad_weights,
                stage=stage,
                max_iterations=max_iterations,
                max_travel_points=max_travel_points,
                candidate_batch_size=candidate_batch_size,
                exploration_ratio=exploration_ratio,
                persist_strategy=persist_strategy,
                compact=compact,
            )
        return {"error": f"Unknown tree_efficiency action {action!r}. Use 'audit', 'optimize', or 'build'."}

    def synergy_lab(
        self,
        *,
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
        """Lightweight synergy prober, Qdrant `poe2_synergies` seeder, YAML rig registrar, hint recall, and revalidator."""
        from poe2_workbench.synergies import SynergyLab

        needs_engine = action in {"probe_combo", "sweep_pairs"} or (action == "save_rig" and validate_in_pob2)
        lab = SynergyLab(
            self.cfg,
            manager=self.get_manager() if needs_engine else None,
            knowledge_store=self.get_knowledge_store(),
        )
        if action == "list_rigs":
            return lab.list_rigs(archetype=archetype)
        if action == "save_rig":
            if not rig_spec:
                return {"error": "Provide `rig_spec` dict for synergy_lab(action='save_rig')."}
            return lab.save_rig(rig_spec, validate_in_pob2=validate_in_pob2)
        if action == "stats":
            return lab.stats()
        if action == "clean":
            import sqlite3

            cur_commit = ""
            unobt: set[str] = set()
            if self.cfg.sqlite_path.is_file():
                con = sqlite3.connect(str(self.cfg.sqlite_path))
                r = con.execute("SELECT value FROM meta WHERE key = 'pob2_commit'").fetchone()
                if r:
                    cur_commit = str(r[0])
                unobt = {
                    str(x[0]).lower()
                    for x in con.execute("SELECT name FROM entities WHERE entity_type = 'unique' AND is_obtainable = 0")
                }
                con.close()
            return self.get_knowledge_store().cleanup_knowledge_collections(
                current_commit=cur_commit or None,
                unobtainable_names=unobt or None,
            )
        if action == "probe_combo":
            return lab.probe_combo(
                rig_name=rig_name,
                title=title or "Unnamed Synergy",
                components=components or [],
                role=role or "offense_core",
                archetype=archetype,
                entities=entities,
                unique_names=unique_names,
                extra_cost_divines=extra_cost_divines,
                decompose_components=decompose_components,
                custom_setup_ops=custom_setup_ops,
                extra_setup_ops=extra_setup_ops,
            )
        if action == "sweep_pairs":
            return lab.sweep_pairs(
                rig_name=rig_name,
                candidates=candidates or [],
                archetype=archetype,
                custom_setup_ops=custom_setup_ops,
                extra_setup_ops=extra_setup_ops,
                max_candidates=max_candidates,
            )
        if action == "commit":
            return lab.commit(entries or [], sync_to_ledger=sync_to_ledger)
        if action == "query":
            if not query:
                return {"error": "Provide `query` for synergy_lab(action='query')."}
            return lab.query(
                query=query,
                archetype=archetype,
                rig_name=rig_name if rig_name != "melee_quarterstaff" else None,
                role=role,
                max_divines=max_divines,
                include_rejected=include_rejected,
                limit=limit,
            )
        if action == "revalidate":
            if not synergy_id:
                return {"error": "Provide `synergy_id` for synergy_lab(action='revalidate')."}
            return lab.revalidate(
                synergy_id=synergy_id,
                observed_delta_dps_pct=observed_delta_dps_pct,
                observed_delta_ehp_pct=observed_delta_ehp_pct,
                observed_cost_divines=observed_cost_divines,
                tested_archetype=tested_archetype or archetype,
                broken=broken,
                superseded_by=superseded_by,
                note=note,
            )
        return {
            "error": f"Unknown synergy_lab action {action!r}. Use list_rigs, save_rig, stats, probe_combo, sweep_pairs, commit, query, or revalidate."
        }
