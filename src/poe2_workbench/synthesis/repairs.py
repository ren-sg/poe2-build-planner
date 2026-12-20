"""Stage-specific repair & optimization engine used during BuildStateMachine backtracking."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from poe2_workbench.economy.combo_explorer import ComboPassResult, GearComboExplorer
from poe2_workbench.engine.sessions import BuildSessionManager
from poe2_workbench.graphs.tree_graph import PassiveTreeGraph
from poe2_workbench.hypotheses.tree_alternatives import PassiveTreeAdvisor
from poe2_workbench.search.collections import QdrantKnowledgeStore
from poe2_workbench.synthesis.evaluator import WeightedBuildEvaluator
from poe2_workbench.synthesis.models import (
    BuildBlueprint,
    BuildStage,
    BuildTargets,
    DiagnosisItem,
    EvaluationResult,
    StageRepairOption,
)


@dataclass
class RepairOutcome:
    applied: bool
    description: str
    stage: BuildStage
    new_evaluation: EvaluationResult
    qdrant_hint: str = ""
    ops_applied: list[dict[str, Any]] | None = None
    cheap_discovery: bool = False


class StageRepairEngine:
    """Executes targeted, value-aware greedy-verified stage repairs when the FSM backtracks from EVALUATE."""

    def __init__(
        self,
        manager: BuildSessionManager,
        evaluator: WeightedBuildEvaluator,
        *,
        knowledge_store: QdrantKnowledgeStore | None = None,
    ) -> None:
        self.manager = manager
        self.evaluator = evaluator
        self.knowledge_store = knowledge_store
        self.combo_explorer = GearComboExplorer(manager, evaluator.valuator, knowledge_store=knowledge_store)
        self.used_repair_names: set[str] = set()
        self.tested_uniques: set[str] = self.combo_explorer.tested_uniques

    def _query_qdrant_hint(self, diagnosis: DiagnosisItem, archetype: str) -> str:
        if self.knowledge_store is None:
            return ""
        try:
            cur_commit = ""
            try:
                import sqlite3

                con = sqlite3.connect(str(self.evaluator.db_path))
                row = con.execute("SELECT value FROM meta WHERE key = 'pob2_commit'").fetchone()
                con.close()
                if row:
                    cur_commit = str(row[0])
            except Exception:
                pass
            hits = self.knowledge_store.query_repair_patterns(
                f"{archetype} {diagnosis.code} {diagnosis.message}",
                deficit_kind=diagnosis.repair_tag,
                current_commit=cur_commit or None,
                diversify=True,
                limit=2,
            )
            if hits:
                top = hits[0]
                stale_tag = " [STALE_PATCH]" if top.get("is_stale_commit") else ""
                return f"[{top.get('pattern_id')}]{stale_tag} {top.get('action_summary', '')[:160]}"
        except Exception:
            return ""
        return ""

    def _try_candidate_ops(
        self,
        session_id: str,
        ops: list[dict[str, Any]],
        targets: BuildTargets,
        baseline_eval: EvaluationResult,
        *,
        focus_diagnosis: DiagnosisItem,
        allow_value_concession: bool = True,
        bonus_discovery: bool = False,
    ) -> tuple[bool, EvaluationResult]:
        """Apply ops tentatively; keep if it improves rank, solves focus, or yields a valuable cheaper combo."""
        sess = self.manager.get(session_id)
        backup_xml = sess.xml
        backup_sc = dict(sess.scorecard)
        try:
            self.manager.patch(session_id, ops, return_mode="delta")
            cand_disc = self.combo_explorer.cheap_discoveries + (1 if bonus_discovery else 0)
            new_eval = self.evaluator.evaluate(session_id, targets, cheap_combo_discoveries=cand_disc)
        except Exception:
            sess.xml = backup_xml
            sess.scorecard = backup_sc
            return False, baseline_eval

        reduced_hard_fails = new_eval.hard_fail_count < baseline_eval.hard_fail_count
        improved_rank = new_eval.objective_rank > baseline_eval.objective_rank
        solved_focus = not any(d.code == focus_diagnosis.code for d in new_eval.diagnoses)
        no_new_hard_fails = new_eval.hard_fail_count <= baseline_eval.hard_fail_count
        no_triad_crash = new_eval.triad_score >= baseline_eval.triad_score - 0.5
        triad_improved = new_eval.triad_score > baseline_eval.triad_score + 0.15

        # Value trade-off acceptance: allow controlled Triad/DPS/Defense dip (<= max_triad_concession)
        # when compensated by meaningfully cheaper/realistic items while staying above hard floors!
        cost_before = max(baseline_eval.estimated_total_divines, 0.01)
        cost_after = new_eval.estimated_total_divines
        cost_drop_pct = (cost_before - cost_after) / cost_before
        value_concession_ok = (
            allow_value_concession
            and no_new_hard_fails
            and cost_drop_pct >= 0.20
            and new_eval.triad_score >= baseline_eval.triad_score - targets.max_triad_concession
            and new_eval.value_adjusted_score >= baseline_eval.value_adjusted_score - 0.10
        )

        dps_jump = (
            focus_diagnosis.repair_tag == "dps_deficit"
            and new_eval.full_dps > baseline_eval.full_dps * 1.04
            and no_new_hard_fails
            and no_triad_crash
        )
        def_jump = (
            focus_diagnosis.repair_tag in {"ehp_deficit", "phys_max_hit", "res_deficit"}
            and (
                new_eval.total_ehp > baseline_eval.total_ehp * 1.04
                or new_eval.phys_max_hit > baseline_eval.phys_max_hit * 1.04
                or new_eval.defense_score > baseline_eval.defense_score + 0.5
            )
            and no_new_hard_fails
            and no_triad_crash
        )

        if (
            (reduced_hard_fails and new_eval.triad_score >= baseline_eval.triad_score - 8.0)
            or (improved_rank and no_triad_crash)
            or (solved_focus and no_new_hard_fails and no_triad_crash)
            or (triad_improved and no_new_hard_fails)
            or value_concession_ok
            or dps_jump
            or def_jump
        ):
            if bonus_discovery and cost_after <= cost_before:
                self.combo_explorer.cheap_discoveries += 1
            return True, new_eval

        sess.xml = backup_xml
        sess.scorecard = backup_sc
        return False, baseline_eval

    def _find_blueprint_repairs(
        self,
        blueprint: BuildBlueprint,
        stage: BuildStage,
        diagnosis: DiagnosisItem,
    ) -> list[StageRepairOption]:
        # Prefer stage-matching options (with backwards-compatible mapping for legacy BuildStage.GEAR)
        matching: list[StageRepairOption] = []
        secondary: list[StageRepairOption] = []
        for opt in blueprint.repair_options:
            if opt.name in self.used_repair_names:
                continue
            has_unique_op = any(bool(op.get("unique_name")) for op in opt.ops)
            stage_ok = opt.stage == stage or (
                opt.stage == BuildStage.GEAR
                and ((stage == BuildStage.UNIQUE_GEAR and has_unique_op) or (stage == BuildStage.RARE_GEAR and not has_unique_op))
            )
            if not stage_ok:
                continue
            if diagnosis.repair_tag in opt.repair_tags or "any" in opt.repair_tags:
                matching.append(opt)
            else:
                secondary.append(opt)
        return matching + secondary

    def repair(
        self,
        session_id: str,
        stage: BuildStage,
        diagnosis: DiagnosisItem,
        blueprint: BuildBlueprint,
        targets: BuildTargets,
        baseline_eval: EvaluationResult,
    ) -> RepairOutcome:
        hint = self._query_qdrant_hint(diagnosis, blueprint.archetype)

        # 1. Try deterministic stage-specific automatic fixes first for structural hard fails
        if stage == BuildStage.PASSIVE_TREE and diagnosis.code in {"TREE_DEAD_ENDS", "TREE_REDUNDANT_CYCLE"}:
            patterns = self.manager.extract_patterns(session_id, include_allocated_ids=True)
            alloc_ids = [int(n) for n in (patterns.get("allocated_node_ids") or [])]
            if alloc_ids:
                from poe2_workbench.graphs.tree_optimizer import PassiveTreeOptimizer

                pr = PassiveTreeOptimizer(self.evaluator.tree_graph).prune_tree(alloc_ids)
                to_drop = sorted(set(pr.get("dead_ends_removed") or []) | set(pr.get("cycle_nodes_removed") or []))
                if to_drop:
                    ops = [{"op": "deallocate_nodes", "nodes": to_drop}]
                    ok, ev = self._try_candidate_ops(session_id, ops, targets, baseline_eval, focus_diagnosis=diagnosis)
                    if ok:
                        return RepairOutcome(
                            True,
                            f"Pruned {len(to_drop)} wasted passive node(s) (dead-ends={len(pr.get('dead_ends_removed') or [])}, cycles={len(pr.get('cycle_nodes_removed') or [])})",
                            stage,
                            ev,
                            hint,
                            ops,
                        )

        if stage == BuildStage.PASSIVE_TREE and diagnosis.code == "ATTR_DEFICIT":
            deficits = baseline_eval.invariants.get("attr_deficits") or {}
            needed_cycle = [
                k.capitalize()
                for k, v in sorted(deficits.items(), key=lambda kv: -float(kv[1]))
                if float(v) > 0
            ]
            if needed_cycle:
                attr_map = {"Str": "Strength", "Dex": "Dexterity", "Int": "Intelligence"}
                full_cycle = [attr_map.get(a, a) for a in needed_cycle]
                patterns = self.manager.extract_patterns(session_id, include_allocated_ids=True)
                alloc_ids = list(patterns.get("allocated_node_ids") or [])
                if alloc_ids:
                    ops = [{"op": "allocate_nodes", "nodes": alloc_ids, "attribute_cycle": full_cycle}]
                    ok, ev = self._try_candidate_ops(session_id, ops, targets, baseline_eval, focus_diagnosis=diagnosis)
                    if ok:
                        return RepairOutcome(True, f"Retuned attribute travel nodes toward {full_cycle}", stage, ev, hint, ops)

        if stage == BuildStage.SKILLS and diagnosis.code == "INVALID_SKILLS":
            outcome = self._auto_fix_invalid_skills(session_id, blueprint, targets, baseline_eval, diagnosis, hint)
            if outcome.applied:
                return outcome

        # 2. Try curated blueprint repair ladder options for this stage
        for opt in self._find_blueprint_repairs(blueprint, stage, diagnosis):
            self.used_repair_names.add(opt.name)
            ok, ev = self._try_candidate_ops(session_id, opt.ops, targets, baseline_eval, focus_diagnosis=diagnosis)
            if ok:
                return RepairOutcome(True, f"{opt.name}: {opt.description or 'applied stage upgrade'}", stage, ev, hint, opt.ops)

        # 3. Dynamic first-principles exploration per stage
        if stage == BuildStage.SKILLS:
            return self._dynamic_skills_sweep(session_id, blueprint, targets, baseline_eval, diagnosis, hint)

        if stage == BuildStage.PASSIVE_TREE:
            return self._dynamic_tree_pivot(session_id, targets, baseline_eval, diagnosis, hint)

        if stage == BuildStage.UNIQUE_GEAR:
            return self._dynamic_unique_gear_repair(session_id, blueprint, targets, baseline_eval, diagnosis, hint)

        if stage in {BuildStage.RARE_GEAR, BuildStage.GEAR}:
            return self._dynamic_rare_gear_repair(session_id, blueprint, targets, baseline_eval, diagnosis, hint)

        if stage == BuildStage.BUFFS_CONFIG:
            return self._dynamic_buffs_repair(session_id, targets, baseline_eval, diagnosis, hint)

        return RepairOutcome(False, f"No improving repair found for {stage.value}", stage, baseline_eval, hint)

    def _auto_fix_invalid_skills(
        self,
        session_id: str,
        blueprint: BuildBlueprint,
        targets: BuildTargets,
        baseline_eval: EvaluationResult,
        diagnosis: DiagnosisItem,
        hint: str,
    ) -> RepairOutcome:
        bad_supports = {
            str(iss.get("support", "")).lower()
            for iss in (baseline_eval.skill_audit.get("issues") or [])
            if iss.get("type") == "incompatible_support"
        }
        if not bad_supports or not blueprint.main_skill_op:
            return RepairOutcome(False, "No auto-removable incompatible supports", BuildStage.SKILLS, baseline_eval, hint)
        cleaned_main = dict(blueprint.main_skill_op)
        cleaned_main["supports"] = [
            s for s in (cleaned_main.get("supports") or [])
            if (s.get("name", "") if isinstance(s, dict) else str(s)).lower() not in bad_supports
        ]
        ok, ev = self._try_candidate_ops(session_id, [cleaned_main], targets, baseline_eval, focus_diagnosis=diagnosis)
        if ok:
            return RepairOutcome(True, f"Removed incompatible support(s): {sorted(bad_supports)}", BuildStage.SKILLS, ev, hint, [cleaned_main])
        return RepairOutcome(False, "Could not clean incompatible supports", BuildStage.SKILLS, baseline_eval, hint)

    def _dynamic_skills_sweep(
        self,
        session_id: str,
        blueprint: BuildBlueprint,
        targets: BuildTargets,
        baseline_eval: EvaluationResult,
        diagnosis: DiagnosisItem,
        hint: str,
    ) -> RepairOutcome:
        if not blueprint.support_sweep_pool:
            return RepairOutcome(False, "Empty support sweep pool", BuildStage.SKILLS, baseline_eval, hint)
        patterns = self.manager.extract_patterns(session_id)
        main_skills = [s for s in (patterns.get("skills") or []) if s.get("index") == 1]
        existing_low = {s.lower() for s in (main_skills[0].get("supports") or [])} if main_skills else set()
        candidates = [c for c in blueprint.support_sweep_pool if c.lower() not in existing_low]
        if not candidates:
            return RepairOutcome(False, "All support candidates already equipped", BuildStage.SKILLS, baseline_eval, hint)

        sweep = self.manager.sweep(
            session_id,
            category="support",
            candidates=candidates[:10],
            metric="offence.full_dps",
            top_k=5,
        )
        for row in sweep.get("ranked") or []:
            cand_name = str(row.get("candidate") or "")
            if not cand_name or float(row.get("delta_metric", 0.0)) <= 0:
                continue
            # Build updated main skill op with top support added (keeping max 5 supports)
            cur_supports = list((main_skills[0].get("supports") or []) if main_skills else [])
            if len(cur_supports) >= 5:
                cur_supports = cur_supports[:4] + [cand_name]
            else:
                cur_supports.append(cand_name)
            patched_op = dict(blueprint.main_skill_op)
            patched_op["supports"] = cur_supports
            ok, ev = self._try_candidate_ops(session_id, [patched_op], targets, baseline_eval, focus_diagnosis=diagnosis)
            if ok:
                return RepairOutcome(
                    True,
                    f"Swapped/added support '{cand_name}' via PoB2 sweep (+{row.get('delta_metric', 0):,.0f} DPS)",
                    BuildStage.SKILLS,
                    ev,
                    hint,
                    [patched_op],
                )
        return RepairOutcome(False, "Support sweep yielded no net-positive upgrade", BuildStage.SKILLS, baseline_eval, hint)

    def _dynamic_tree_pivot(
        self,
        session_id: str,
        targets: BuildTargets,
        baseline_eval: EvaluationResult,
        diagnosis: DiagnosisItem,
        hint: str,
    ) -> RepairOutcome:
        # When backed by a live PoB2 worker pool, run full context-aware TreeEfficiencyEngine (even if unspent == 0!)
        if hasattr(self.manager, "pool"):
            from poe2_workbench.engine.tree_efficiency import TreeEfficiencyEngine

            sess = self.manager.get(session_id)
            b_xml, b_sc = sess.xml, dict(sess.scorecard)
            try:
                eng = TreeEfficiencyEngine(
                    self.manager,
                    db_path=self.evaluator.db_path,
                    tree_graph=self.evaluator.tree_graph,
                    knowledge_store=self.knowledge_store,
                )
                res = eng.optimize(
                    session_id,
                    triad_weights=targets.triad_weights,
                    stage=targets.stage_preset,
                    max_iterations=3,
                    persist_strategy=True,
                    compact=True,
                )
                new_ev = self.evaluator.evaluate(session_id, targets, cheap_combo_discoveries=self.combo_explorer.cheap_discoveries)
                if (
                    new_ev.hard_fail_count < baseline_eval.hard_fail_count
                    or new_ev.objective_rank > baseline_eval.objective_rank
                    or new_ev.triad_score > baseline_eval.triad_score + 0.15
                ):
                    acts = "; ".join((res.get("actions_log") or [])[:2]) or "context tree optimize"
                    return RepairOutcome(True, f"Context tree optimize: {acts}", BuildStage.PASSIVE_TREE, new_ev, hint)
            except Exception:
                pass
            sess.xml, sess.scorecard = b_xml, b_sc

        patterns = self.manager.extract_patterns(session_id, include_allocated_ids=True)
        alloc_ids = [int(n) for n in (patterns.get("allocated_node_ids") or [])]
        unspent = int(baseline_eval.invariants.get("unspent_passive_points", 0))
        if not alloc_ids or unspent < 1:
            return RepairOutcome(False, "No unspent passive points available for tree pivot", BuildStage.PASSIVE_TREE, baseline_eval, hint)

        goal_map = {
            "dps_deficit": ["offense_pivot"],
            "ehp_deficit": ["phys_mitigation", "chaos_dot", "stun_ailment"],
            "phys_max_hit": ["phys_mitigation"],
            "res_deficit": ["chaos_dot"],
            "mana_sustain": ["mana_spirit"],
            "unspent_points": ["offense_pivot", "phys_mitigation", "mana_spirit", "comfort_mobility"],
            "tree_efficiency": ["offense_pivot", "phys_mitigation", "mana_spirit"],
        }
        goals = goal_map.get(diagnosis.repair_tag, ["phys_mitigation", "offense_pivot"])
        tg: PassiveTreeGraph = self.evaluator.tree_graph
        advisor = PassiveTreeAdvisor(self.evaluator.db_path, tree=tg)
        alts = advisor.find_alternatives(
            allocated_node_ids=alloc_ids,
            goals=goals,
            max_travel_points=min(5, unspent),
            include_anoints=False,
            limit=8,
        )
        cands = [
            {"label": c["name"], "ops": [{"op": "allocate_nodes", "nodes": c["path_node_ids"]}]}
            for c in (alts.get("nearby_alternatives") or [])
            if c.get("path_node_ids") and len(c["path_node_ids"]) <= unspent
        ]
        if not cands:
            return RepairOutcome(False, f"No reachable tree notables within {unspent} pts for {goals}", BuildStage.PASSIVE_TREE, baseline_eval, hint)

        metric = "offence.full_dps" if diagnosis.repair_tag == "dps_deficit" else "defence.total_ehp"
        sweep = self.manager.sweep(session_id, category="ops", candidates=cands[:6], metric=metric, top_k=3)
        by_label = {c["label"]: c["ops"] for c in cands}
        for row in sweep.get("ranked") or []:
            lbl = str(row.get("candidate") or "")
            ops = by_label.get(lbl)
            if not ops:
                continue
            ok, ev = self._try_candidate_ops(session_id, ops, targets, baseline_eval, focus_diagnosis=diagnosis)
            if ok:
                return RepairOutcome(
                    True,
                    f"Allocated nearby notable '{lbl}' ({len(ops[0]['nodes'])} pts) for {goals}",
                    BuildStage.PASSIVE_TREE,
                    ev,
                    hint,
                    ops,
                )
        return RepairOutcome(False, "Tree pivot sweep found no net-positive allocation", BuildStage.PASSIVE_TREE, baseline_eval, hint)

    def _dynamic_unique_gear_repair(
        self,
        session_id: str,
        blueprint: BuildBlueprint,
        targets: BuildTargets,
        baseline_eval: EvaluationResult,
        diagnosis: DiagnosisItem,
        hint: str,
    ) -> RepairOutcome:
        """Stage 4a UNIQUE_GEAR repair: eject legacy/over-budget uniques or equip budget mechanic-enablers."""
        # 1. Eject unobtainable legacy uniques or over-budget uniques into realistic rare fallback
        eject_slots: list[tuple[str, str]] = []
        if diagnosis.code == "LEGACY_UNIQUE_EQUIPPED" and baseline_eval.legacy_uniques:
            for u in baseline_eval.uniques_equipped:
                if u.get("is_obtainable") is False and u.get("slot"):
                    eject_slots.append((str(u["slot"]), f"legacy unique '{u.get('name')}'"))
        elif diagnosis.code == "UNIQUE_OVER_BUDGET":
            for ou in (baseline_eval.economy_audit.get("over_budget_uniques") or []):
                if ou.get("slot"):
                    eject_slots.append((str(ou["slot"]), f"over-budget unique '{ou.get('name')}' ({ou.get('estimated_divines')} Div)"))
        elif diagnosis.code == "TOO_MANY_UNIQUES" and baseline_eval.uniques_equipped:
            last_u = baseline_eval.uniques_equipped[-1]
            if last_u.get("slot"):
                eject_slots.append((str(last_u["slot"]), f"excess unique '{last_u.get('name')}'"))

        for slot, reason in eject_slots[:2]:
            alts = self.combo_explorer.build_budget_rare_alternatives(
                slot, stage=targets.stage_preset, is_caster=("spell" in blueprint.archetype.lower())
            )
            for alt in alts[:2]:
                ops = [alt["op"]]
                ok, ev = self._try_candidate_ops(
                    session_id, ops, targets, baseline_eval, focus_diagnosis=diagnosis, bonus_discovery=True
                )
                if ok:
                    self.combo_explorer.set_slot_cooldown(slot, turns=2)
                    return RepairOutcome(
                        True,
                        f"Ejected {reason} in {slot} -> {alt['label']}",
                        BuildStage.UNIQUE_GEAR,
                        ev,
                        hint,
                        ops,
                        cheap_discovery=True,
                    )

        # 2. Explore mechanic-enabling, obtainable, budget-fitting uniques (low resist weight!)
        if len(baseline_eval.uniques_equipped) < targets.max_unique_items:
            cand_ops: list[dict[str, Any]] = []
            for uc in blueprint.unique_candidates:
                uname = str(uc.get("unique_name") or "")
                if not uname or uname.lower() in self.tested_uniques:
                    continue
                val = self.evaluator.valuator.valuate_unique_item(
                    {"name": uname, "slot": str(uc.get("slot") or ""), "rarity": "UNIQUE"},
                    stage=targets.stage_preset,
                    league=targets.league,
                )
                if val.estimated_divines <= targets.max_unique_price_divines:
                    cand_ops.append({**uc, "_est_div": val.estimated_divines})

            if not cand_ops:
                kws = [tok for tok in blueprint.archetype.replace("_", " ").split() if len(tok) > 3]
                discovered = self.combo_explorer.discover_mechanic_uniques(
                    archetype_keywords=kws,
                    stage=targets.stage_preset,
                    league=targets.league,
                    max_unique_div=targets.max_unique_price_divines,
                    limit=4,
                )
                for c in discovered:
                    cand_ops.append(
                        {"op": "equip_item", "unique_name": c["name"], "label": c["name"], "_est_div": c["estimated_divines"]}
                    )

            for uc in cand_ops[:4]:
                uname = str(uc.get("unique_name") or "")
                est_div = float(uc.get("_est_div", 0.5))
                self.tested_uniques.add(uname.lower())
                op = {k: v for k, v in uc.items() if not k.startswith("_")}
                op["op"] = "equip_item"
                op["allow_legacy"] = False
                ok, ev = self._try_candidate_ops(
                    session_id, [op], targets, baseline_eval, focus_diagnosis=diagnosis, bonus_discovery=(est_div <= targets.max_unique_price_divines * 0.5)
                )
                if ok:
                    dps_pct = ((ev.full_dps - baseline_eval.full_dps) / max(baseline_eval.full_dps, 1.0)) * 100.0
                    ehp_pct = ((ev.total_ehp - baseline_eval.total_ehp) / max(baseline_eval.total_ehp, 1.0)) * 100.0
                    self.combo_explorer.record_discovery_to_qdrant(
                        item_kind="unique_synergy",
                        slot=str(op.get("slot") or "Unique"),
                        base_category="unique",
                        stage_preset=targets.stage_preset,
                        archetype=blueprint.archetype,
                        league=targets.league,
                        affix_tags=[],
                        mod_lines=[],
                        unique_name=uname,
                        estimated_divines=est_div,
                        price_source="economy_valuator",
                        delta_dps_pct=dps_pct,
                        delta_ehp_pct=ehp_pct,
                        notes=f"Mechanic unique synergy ({diagnosis.code})",
                    )
                    return RepairOutcome(
                        True,
                        f"Equipped mechanic unique '{uname}' (~{est_div:.2f} Div, uniques={len(ev.uniques_equipped)}/{targets.max_unique_items})",
                        BuildStage.UNIQUE_GEAR,
                        ev,
                        hint,
                        [op],
                        cheap_discovery=(est_div <= targets.max_unique_price_divines * 0.5),
                    )

        return RepairOutcome(False, f"No improving UNIQUE_GEAR repair for {diagnosis.code}", BuildStage.UNIQUE_GEAR, baseline_eval, hint)

    def _dynamic_rare_gear_repair(
        self,
        session_id: str,
        blueprint: BuildBlueprint,
        targets: BuildTargets,
        baseline_eval: EvaluationResult,
        diagnosis: DiagnosisItem,
        hint: str,
    ) -> RepairOutcome:
        """Stage 4b RARE_GEAR repair: replace forbidden/over-budget rare combos & patch resist/mana/pool holes."""
        is_caster = any(k in blueprint.archetype.lower() for k in ("spell", "witch", "sorceress", "lich", "stormweaver", "infernalist", "bloodmage", "chronomancer"))
        sc = self.manager.get(session_id).scorecard
        dfn = sc.get("defence") or {}
        need_fire = float(dfn.get("fire_res", 75)) < targets.min_ele_res
        need_cold = float(dfn.get("cold_res", 75)) < targets.min_ele_res
        need_light = float(dfn.get("lightning_res", 75)) < targets.min_ele_res
        need_chaos = (targets.require_chaos_res and float(dfn.get("chaos_res", 0)) < targets.min_chaos_res) or (
            diagnosis.code in {"CHAOS_RES_LOW", "CHAOS_RES_OPTIONAL_LOW"}
        )
        need_mana = diagnosis.code == "MANA_UNSUSTAINABLE"

        target_slots: list[str] = []
        if diagnosis.code == "UNREALISTIC_AFFIX_COMBO":
            target_slots = [str(s["slot"]) for s in (baseline_eval.economy_audit.get("forbidden_combo_slots") or []) if s.get("slot")]
        elif diagnosis.code in {"ITEM_OVER_BUDGET", "BUILD_OVER_BUDGET"}:
            per_slot = sorted(
                [p for p in (baseline_eval.economy_audit.get("per_slot") or []) if p.get("rarity") != "UNIQUE"],
                key=lambda x: -float(x.get("divines", 0.0)),
            )
            target_slots = [str(p["slot"]) for p in per_slot[:3] if p.get("slot")]
        elif diagnosis.code in {"ELE_RES_UNCAP", "CHAOS_RES_LOW", "CHAOS_RES_OPTIONAL_LOW", "MANA_UNSUSTAINABLE"}:
            unique_slots = {str(u.get("slot") or "").lower() for u in baseline_eval.uniques_equipped}
            target_slots = [s for s in ("Ring 2", "Ring 1", "Belt", "Boots", "Helmet") if s.lower() not in unique_slots]
        else:
            unique_slots = {str(u.get("slot") or "").lower() for u in baseline_eval.uniques_equipped}
            target_slots = [s for s in ("Weapon 1", "Body Armour", "Amulet") if s.lower() not in unique_slots]

        for slot in target_slots[:3]:
            if self.combo_explorer.is_slot_on_cooldown(slot) and diagnosis.code not in {"UNREALISTIC_AFFIX_COMBO", "ITEM_OVER_BUDGET"}:
                continue
            alts = self.combo_explorer.build_budget_rare_alternatives(
                slot,
                stage=targets.stage_preset,
                is_caster=is_caster,
                need_fire=need_fire,
                need_cold=need_cold,
                need_light=need_light,
                need_chaos=need_chaos,
                need_mana=need_mana,
            )
            for alt in alts[: targets.max_combo_candidates_per_pass]:
                mods = list(alt["op"].get("mods") or [])
                sig = self.combo_explorer._sig(slot, alt["label"], mods)
                if sig in self.combo_explorer.tested_signatures:
                    continue
                self.combo_explorer.tested_signatures.add(sig)
                ok, ev = self._try_candidate_ops(
                    session_id,
                    [alt["op"]],
                    targets,
                    baseline_eval,
                    focus_diagnosis=diagnosis,
                    allow_value_concession=True,
                    bonus_discovery=True,
                )
                if ok:
                    self.combo_explorer.set_slot_cooldown(slot, turns=2)
                    dps_pct = ((ev.full_dps - baseline_eval.full_dps) / max(baseline_eval.full_dps, 1.0)) * 100.0
                    ehp_pct = ((ev.total_ehp - baseline_eval.total_ehp) / max(baseline_eval.total_ehp, 1.0)) * 100.0
                    self.combo_explorer.record_discovery_to_qdrant(
                        item_kind="rare_combo",
                        slot=slot,
                        base_category=str(alt["op"].get("base_name") or slot),
                        stage_preset=targets.stage_preset,
                        archetype=blueprint.archetype,
                        league=targets.league,
                        affix_tags=[],
                        mod_lines=mods,
                        unique_name="",
                        estimated_divines=ev.estimated_total_divines,
                        price_source="analytical_weightval",
                        delta_dps_pct=dps_pct,
                        delta_ehp_pct=ehp_pct,
                        notes=f"Budget rare combo: {alt['label']}",
                    )
                    return RepairOutcome(
                        True,
                        f"Rare combo '{alt['label']}' in {slot} (cost {baseline_eval.estimated_total_divines:.2f} -> {ev.estimated_total_divines:.2f} Div)",
                        BuildStage.RARE_GEAR,
                        ev,
                        hint,
                        [alt["op"]],
                        cheap_discovery=(ev.estimated_total_divines < baseline_eval.estimated_total_divines),
                    )

        return RepairOutcome(False, f"No further dynamic RARE_GEAR repair for {diagnosis.code}", BuildStage.RARE_GEAR, baseline_eval, hint)

    def run_mandatory_combo_price_pass(
        self,
        session_id: str,
        blueprint: BuildBlueprint,
        targets: BuildTargets,
        baseline_eval: EvaluationResult,
    ) -> tuple[ComboPassResult, EvaluationResult]:
        """Guaranteed bounded combo+price discovery pass run on every synthesis iteration (anti-looped)."""
        self.combo_explorer.tick_cooldowns()
        cost_before = baseline_eval.estimated_total_divines
        is_caster = any(k in blueprint.archetype.lower() for k in ("spell", "witch", "sorceress", "lich", "stormweaver", "infernalist"))
        evaluated = 0

        # Prioritize forbidden combo slots or highest-cost non-cooldown rare slot
        forbidden = list(baseline_eval.economy_audit.get("forbidden_combo_slots") or [])
        per_slot = list(baseline_eval.economy_audit.get("per_slot") or [])
        candidate_slots: list[str] = [str(f["slot"]) for f in forbidden if f.get("slot")]
        for row in sorted(per_slot, key=lambda r: -float(r.get("divines", 0.0))):
            sl = str(row.get("slot") or "")
            if sl and row.get("rarity") != "UNIQUE" and sl not in candidate_slots and not self.combo_explorer.is_slot_on_cooldown(sl):
                candidate_slots.append(sl)

        synthetic_diag = DiagnosisItem(
            code="COMBO_PRICE_DISCOVERY",
            severity=baseline_eval.diagnoses[0].severity if baseline_eval.diagnoses else DiagnosisItem.__annotations__,  # type: ignore[arg-type]
            message="Mandatory combo & price efficiency pass",
            current_value=cost_before,
            target_value=targets.max_build_budget_divines,
            deficit_ratio=0.2,
            target_stage=BuildStage.RARE_GEAR,
            repair_tag="rare_budget",
        )
        # Ensure clean DiagnosisSeverity enum value even when diagnoses is empty
        from poe2_workbench.synthesis.models import DiagnosisSeverity

        synthetic_diag.severity = DiagnosisSeverity.SOFT_TARGET

        for slot in candidate_slots[:2]:
            alts = self.combo_explorer.build_budget_rare_alternatives(
                slot, stage=targets.stage_preset, is_caster=is_caster
            )
            for alt in alts[: max(1, min(3, targets.max_combo_candidates_per_pass))]:
                mods = list(alt["op"].get("mods") or [])
                sig = self.combo_explorer._sig(slot, alt["label"], mods)
                if sig in self.combo_explorer.tested_signatures:
                    continue
                self.combo_explorer.tested_signatures.add(sig)
                evaluated += 1
                ok, new_ev = self._try_candidate_ops(
                    session_id,
                    [alt["op"]],
                    targets,
                    baseline_eval,
                    focus_diagnosis=synthetic_diag,
                    allow_value_concession=True,
                    bonus_discovery=True,
                )
                if ok and (new_ev.estimated_total_divines < cost_before or new_ev.value_adjusted_score > baseline_eval.value_adjusted_score):
                    self.combo_explorer.set_slot_cooldown(slot, turns=2)
                    return (
                        ComboPassResult(
                            applied=True,
                            kind="cheap_downgrade" if new_ev.estimated_total_divines < cost_before else "rare_budget_combo",
                            slot=slot,
                            description=f"Combo+Price pass: {alt['label']} ({cost_before:.2f} -> {new_ev.estimated_total_divines:.2f} Div)",
                            cost_div_before=cost_before,
                            cost_div_after=new_ev.estimated_total_divines,
                            price_weight_after=new_ev.total_price_weight,
                            cheap_discovery=(new_ev.estimated_total_divines < cost_before),
                            ops_applied=[alt["op"]],
                            candidates_evaluated=evaluated,
                        ),
                        new_ev,
                    )

        return (
            ComboPassResult(
                applied=False,
                kind="noop",
                slot=candidate_slots[0] if candidate_slots else "",
                description=f"Combo+Price pass checked {evaluated} candidate(s); current setup optimal for budget ({cost_before:.2f} Div)",
                cost_div_before=cost_before,
                cost_div_after=cost_before,
                price_weight_after=baseline_eval.total_price_weight,
                candidates_evaluated=evaluated,
            ),
            baseline_eval,
        )

    def _dynamic_buffs_repair(
        self,
        session_id: str,
        targets: BuildTargets,
        baseline_eval: EvaluationResult,
        diagnosis: DiagnosisItem,
        hint: str,
    ) -> RepairOutcome:
        if diagnosis.code == "SPIRIT_DEFICIT":
            # Add Spirit on Body Armour / Amulet or disable last optional buff if available
            ops = [{"op": "set_config", "values": {"enemyIsBoss": "Pinnacle"}}]
            ok, ev = self._try_candidate_ops(session_id, ops, targets, baseline_eval, focus_diagnosis=diagnosis)
            if ok:
                return RepairOutcome(True, "Rebalanced buff config", BuildStage.BUFFS_CONFIG, ev, hint, ops)
        return RepairOutcome(False, f"No further dynamic buffs repair for {diagnosis.code}", BuildStage.BUFFS_CONFIG, baseline_eval, hint)
