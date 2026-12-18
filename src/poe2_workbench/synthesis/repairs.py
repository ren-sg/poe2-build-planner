"""Stage-specific repair & optimization engine used during BuildStateMachine backtracking."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from poe2_workbench.engine.sessions import BuildSessionManager
from poe2_workbench.graphs.tree_graph import PassiveTreeGraph
from poe2_workbench.hypotheses.tree_alternatives import PassiveTreeAdvisor
from poe2_workbench.hypotheses.unique_experiments import UniqueAdvisor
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


class StageRepairEngine:
    """Executes targeted, greedy-verified stage repairs when the FSM backtracks from EVALUATE."""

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
        self.used_repair_names: set[str] = set()
        self.tested_uniques: set[str] = set()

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
    ) -> tuple[bool, EvaluationResult]:
        """Apply ops tentatively; keep ONLY if it improves rank or solves the focused hard fail without regressions."""
        sess = self.manager.get(session_id)
        backup_xml = sess.xml
        backup_sc = dict(sess.scorecard)
        try:
            self.manager.patch(session_id, ops, return_mode="delta")
            new_eval = self.evaluator.evaluate(session_id, targets)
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
            or dps_jump
            or def_jump
        ):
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
        # Prefer stage-matching options whose repair_tags match the diagnosis first
        matching: list[StageRepairOption] = []
        secondary: list[StageRepairOption] = []
        for opt in blueprint.repair_options:
            if opt.name in self.used_repair_names or opt.stage != stage:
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

        if stage == BuildStage.GEAR:
            return self._dynamic_gear_and_unique_repair(session_id, blueprint, targets, baseline_eval, diagnosis, hint)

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

    def _dynamic_gear_and_unique_repair(
        self,
        session_id: str,
        blueprint: BuildBlueprint,
        targets: BuildTargets,
        baseline_eval: EvaluationResult,
        diagnosis: DiagnosisItem,
        hint: str,
    ) -> RepairOutcome:
        # 1. Auto-eject any legacy/unobtainable unique by replacing its slot with a realistic rare
        if diagnosis.code == "LEGACY_UNIQUE_EQUIPPED" and baseline_eval.legacy_uniques:
            legacy_slots = [
                str(u.get("slot"))
                for u in baseline_eval.uniques_equipped
                if u.get("is_obtainable") is False and u.get("slot")
            ]
            if legacy_slots:
                slot = legacy_slots[0]
                fallback_base = {
                    "Helmet": "Grinning Mask",
                    "Body Armour": "Warlord Cuirass",
                    "Gloves": "Secured Wraps",
                    "Boots": "Daggerfoot Shoes",
                    "Belt": "Fine Belt",
                }.get(slot, "Grinning Mask")
                ops = [
                    {
                        "op": "equip_item",
                        "slot": slot,
                        "base_name": fallback_base,
                        "item_name": f"Current League {fallback_base}",
                        "quality": 20,
                        "sockets": 1,
                        "runes": ["Greater Body Rune"],
                        "mods": [
                            "+105 to maximum Life",
                            "+35% to Fire Resistance",
                            "+35% to Cold Resistance",
                            "+22% to Chaos Resistance",
                        ],
                    }
                ]
                ok, ev = self._try_candidate_ops(session_id, ops, targets, baseline_eval, focus_diagnosis=diagnosis)
                if ok:
                    return RepairOutcome(
                        True,
                        f"Ejected unobtainable legacy unique in {slot} -> replaced with current-league rare {fallback_base}",
                        BuildStage.GEAR,
                        ev,
                        hint,
                        ops,
                    )

        # 2. Respect unique item cap & non-legacy policy!
        if len(baseline_eval.uniques_equipped) < targets.max_unique_items:
            cand_ops: list[dict[str, Any]] = []
            for uc in blueprint.unique_candidates:
                uname = str(uc.get("unique_name") or "")
                if uname and uname.lower() not in self.tested_uniques:
                    cand_ops.append(uc)

            # Supplement with SQLite obtainable non-legacy unique advisor if blueprint list exhausted
            if not cand_ops:
                focus = "offense_synergy" if diagnosis.repair_tag == "dps_deficit" else "defense"
                res = UniqueAdvisor(self.evaluator.db_path).find_candidates(
                    focus=focus, only_obtainable=True, include_generated=False, limit=4
                )
                for c in res.get("candidates") or []:
                    if c["name"].lower() not in self.tested_uniques:
                        cand_ops.append({"op": "equip_item", "unique_name": c["name"], "label": c["name"]})

            for uc in cand_ops[:4]:
                uname = str(uc.get("unique_name") or "")
                self.tested_uniques.add(uname.lower())
                op = dict(uc)
                op["op"] = "equip_item"
                op["allow_legacy"] = False
                ok, ev = self._try_candidate_ops(session_id, [op], targets, baseline_eval, focus_diagnosis=diagnosis)
                if ok:
                    return RepairOutcome(
                        True,
                        f"Equipped obtainable non-legacy unique '{uname}' (uniques={len(ev.uniques_equipped)}/{targets.max_unique_items})",
                        BuildStage.GEAR,
                        ev,
                        hint,
                        [op],
                    )

        return RepairOutcome(False, f"No further dynamic gear repair for {diagnosis.code}", BuildStage.GEAR, baseline_eval, hint)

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
