"""Finite State Machine orchestrator for iterative PoE2 build synthesis with backtracking & Qdrant memory."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from poe2_workbench.db.schema import WorkbenchDatabase
from poe2_workbench.engine.sessions import BuildSessionManager
from poe2_workbench.graphs.tree_graph import PassiveTreeGraph
from poe2_workbench.search.collections import (
    BuildStateRecord,
    QdrantKnowledgeStore,
    RepairPatternRecord,
)
from poe2_workbench.synthesis.evaluator import WeightedBuildEvaluator
from poe2_workbench.synthesis.models import (
    BuildBlueprint,
    BuildStage,
    BuildTargets,
    DiagnosisItem,
    EvaluationResult,
    StageSnapshot,
    SynthesisResult,
    TransitionRecord,
)
from poe2_workbench.synthesis.repairs import StageRepairEngine


class BuildStateMachine:
    """Explicit backtracking State Machine for synthesizing balanced, budget-realistic PoE2 builds.

    Lifecycle:
      INIT -> CONCEPT -> SKILLS -> PASSIVE_TREE -> UNIQUE_GEAR -> RARE_GEAR -> BUFFS_CONFIG -> EVALUATE
      EVALUATE -> FINALIZE (when all hard gates & weighted value-adjusted targets pass)
      EVALUATE -> BACKTRACK -> {SKILLS | UNIQUE_GEAR | RARE_GEAR | PASSIVE_TREE | BUFFS_CONFIG} -> EVALUATE

    Key invariants:
      - Stage 4a `UNIQUE_GEAR` equips budget-compliant mechanic-enabling uniques FIRST (low resist weight).
      - Stage 4b `RARE_GEAR` fills remaining slots & patches holes (resists, mana, attributes, optional chaos res).
      - Every build iteration executes >= `targets.combo_search_passes_per_iter` bounded combo+price passes.
      - Anti-loop protection: `max_iterations`, `max_backtracks_per_stage`, `stagnation_limit`,
        `slot_cooldowns`, `tested_signatures`, `failed_pairs`, and monotonic `best_snapshot`.
    """

    BACKTRACK_STAGES = (
        BuildStage.SKILLS,
        BuildStage.UNIQUE_GEAR,
        BuildStage.RARE_GEAR,
        BuildStage.PASSIVE_TREE,
        BuildStage.BUFFS_CONFIG,
    )

    def __init__(
        self,
        manager: BuildSessionManager,
        *,
        db_path: Path | None = None,
        tree_graph: PassiveTreeGraph | None = None,
        knowledge_store: QdrantKnowledgeStore | None = None,
        max_iterations: int = 12,
        max_backtracks_per_stage: int = 4,
        stagnation_limit: int = 3,
    ) -> None:
        self.manager = manager
        self.db_path = db_path or manager.settings.sqlite_path
        self.tree_graph = tree_graph or PassiveTreeGraph(self.db_path)
        self.knowledge_store = knowledge_store
        self.evaluator = WeightedBuildEvaluator(
            manager, db_path=self.db_path, tree_graph=self.tree_graph, knowledge_store=knowledge_store
        )
        self.max_iterations = max_iterations
        self.max_backtracks_per_stage = max_backtracks_per_stage
        self.stagnation_limit = stagnation_limit

    def run(
        self,
        blueprint: BuildBlueprint,
        *,
        targets: BuildTargets | None = None,
        persist_to_db: bool = True,
        persist_to_qdrant: bool = True,
        export_build: bool = False,
        to_windows_pob2: bool = False,
    ) -> SynthesisResult:
        eff_targets = targets or BuildTargets.for_stage("endgame")
        run_id = f"fsm_{uuid.uuid4().hex[:8]}"
        repair_engine = StageRepairEngine(
            self.manager, self.evaluator, knowledge_store=self.knowledge_store if persist_to_qdrant else None
        )

        transitions: list[TransitionRecord] = []
        snapshots: list[StageSnapshot] = []
        qdrant_hints: list[str] = []
        stage_backtrack_counts: dict[BuildStage, int] = {s: 0 for s in self.BACKTRACK_STAGES}

        # --- Stage 1: INIT -> CONCEPT ---
        sess = self.manager.create(
            name=blueprint.name,
            level=blueprint.level,
            class_name=blueprint.class_name,
            ascendancy_name=blueprint.ascendancy_name,
            ops=[
                {"op": "set_quest_rewards", "preset": "endgame_balanced", "choices": blueprint.quest_choices},
                {"op": "set_config", "preset": blueprint.config_preset},
            ],
        )
        sid = sess.session_id
        transitions.append(TransitionRecord(0, BuildStage.INIT, BuildStage.CONCEPT, f"Created {blueprint.class_name}/{blueprint.ascendancy_name} lvl {blueprint.level}"))
        snapshots.append(StageSnapshot(0, BuildStage.CONCEPT, sess.xml, dict(sess.scorecard), note="Initial character + quest rewards"))

        # --- Stage 2: SKILLS ---
        skill_ops = [{"op": "clear_skills"}]
        if blueprint.main_skill_op:
            skill_ops.append(blueprint.main_skill_op)
        skill_ops.extend(blueprint.secondary_skill_ops)
        self.manager.patch(sid, skill_ops, return_mode="delta")
        transitions.append(TransitionRecord(0, BuildStage.CONCEPT, BuildStage.SKILLS, "Equipped primary & secondary skill groups"))
        snapshots.append(StageSnapshot(0, BuildStage.SKILLS, sess.xml, dict(sess.scorecard), note="Base skills"))

        # --- Stage 3: PASSIVE_TREE ---
        tree_ops, alloc_socket_count = self._build_initial_tree_ops(blueprint)
        if tree_ops:
            self.manager.patch(sid, tree_ops, return_mode="delta")
            # Auto-prune any dangling Steiner travel stubs so Stage 3 leaves a clean tree
            pat_tree = self.manager.extract_patterns(sid, include_allocated_ids=True)
            alloc_ids = [int(n) for n in (pat_tree.get("allocated_node_ids") or [])]
            if alloc_ids:
                from poe2_workbench.hypotheses.tree_alternatives import PassiveTreeAdvisor

                t_audit = PassiveTreeAdvisor(self.db_path, tree=self.tree_graph).audit_tree(alloc_ids, limit=4)
                stubs = [int(s["node_id"]) for s in (t_audit.get("dead_end_stubs") or [])]
                if stubs:
                    self.manager.patch(sid, [{"op": "deallocate_nodes", "nodes": stubs}], return_mode="delta")
        transitions.append(TransitionRecord(0, BuildStage.SKILLS, BuildStage.PASSIVE_TREE, f"Allocated Steiner tree ({len(blueprint.tree_targets)} targets + ascendancy, {alloc_socket_count} jewel sockets)"))
        snapshots.append(StageSnapshot(0, BuildStage.PASSIVE_TREE, sess.xml, dict(sess.scorecard), note="Base passive tree"))

        # --- Stage 4a: UNIQUE_GEAR (Mechanic-enabling, budget-fitting obtainable uniques FIRST!) ---
        equipped_unique_slots: set[str] = set()
        initial_unique_ops: list[dict[str, Any]] = []
        unique_names_equipped: list[str] = []
        if eff_targets.max_unique_items > 0:
            # Prefer affordable blueprint mechanic uniques first; reserve budget headroom for rares
            u_budget_pool = eff_targets.max_build_budget_divines * 0.55
            spent_u = 0.0
            for uc in blueprint.unique_candidates:
                if len(initial_unique_ops) >= min(eff_targets.max_unique_items, 2):
                    break
                uname = str(uc.get("unique_name") or "")
                uslot = str(uc.get("slot") or "")
                if not uname:
                    continue
                val = self.evaluator.valuator.valuate_unique_item(
                    {"name": uname, "slot": uslot, "rarity": "UNIQUE"},
                    stage=eff_targets.stage_preset,
                    league=eff_targets.league,
                )
                if val.estimated_divines <= eff_targets.max_unique_price_divines and (spent_u + val.estimated_divines) <= u_budget_pool:
                    op = dict(uc)
                    op["op"] = "equip_item"
                    op["allow_legacy"] = False
                    initial_unique_ops.append(op)
                    unique_names_equipped.append(f"{uname} (~{val.estimated_divines:.2f} Div)")
                    spent_u += val.estimated_divines
                    repair_engine.tested_uniques.add(uname.lower())
                    if uslot:
                        equipped_unique_slots.add(uslot.lower())
            if initial_unique_ops:
                self.manager.patch(sid, initial_unique_ops, return_mode="delta")

        transitions.append(
            TransitionRecord(
                0,
                BuildStage.PASSIVE_TREE,
                BuildStage.UNIQUE_GEAR,
                f"Mechanic uniques first ({len(initial_unique_ops)}/{eff_targets.max_unique_items}): {', '.join(unique_names_equipped) or 'None within stage unique budget'}",
            )
        )
        snapshots.append(StageSnapshot(0, BuildStage.UNIQUE_GEAR, sess.xml, dict(sess.scorecard), note="Mechanic-enabling uniques"))

        # --- Stage 4b: RARE_GEAR (Patch holes on remaining slots + Jewels + Flasks/Charms) ---
        safe_jewels = list(blueprint.jewel_ops)[:alloc_socket_count] if alloc_socket_count > 0 else []
        rare_ops_filtered = [
            op for op in blueprint.gear_ops
            if str(op.get("slot") or "").lower() not in equipped_unique_slots
        ]
        gear_and_jewel_ops = rare_ops_filtered + safe_jewels
        if gear_and_jewel_ops:
            self.manager.patch(sid, gear_and_jewel_ops, return_mode="delta")
        transitions.append(
            TransitionRecord(
                0,
                BuildStage.UNIQUE_GEAR,
                BuildStage.RARE_GEAR,
                f"Patched {len(rare_ops_filtered)} rare/utility slots (+{len(safe_jewels)} jewels) around mechanic uniques",
            )
        )
        snapshots.append(StageSnapshot(0, BuildStage.RARE_GEAR, sess.xml, dict(sess.scorecard), note="Hole-patching rare gear & jewels"))

        # --- Stage 5: BUFFS_CONFIG ---
        buff_ops = list(blueprint.buff_skill_ops)
        if blueprint.config_values:
            buff_ops.append({"op": "set_config", "preset": blueprint.config_preset, "values": blueprint.config_values})
        if buff_ops:
            self.manager.patch(sid, buff_ops, return_mode="delta")
        transitions.append(TransitionRecord(0, BuildStage.RARE_GEAR, BuildStage.BUFFS_CONFIG, "Configured Spirit buffs, debuff kit, and combat flags"))
        snapshots.append(StageSnapshot(0, BuildStage.BUFFS_CONFIG, sess.xml, dict(sess.scorecard), note="Base buffs & config"))

        # --- Stage 6..N: EVALUATE <-> BACKTRACK Loop (with Mandatory Combo+Price Pass per iteration) ---
        current_eval = self.evaluator.evaluate(sid, eff_targets, cheap_combo_discoveries=repair_engine.combo_explorer.cheap_discoveries)
        # Mandatory initial Combo+Price Pass (iteration 1)
        combo_summary = ""
        for _ in range(max(1, eff_targets.combo_search_passes_per_iter)):
            cp_res, current_eval = repair_engine.run_mandatory_combo_price_pass(sid, blueprint, eff_targets, current_eval)
            combo_summary = cp_res.description
            if cp_res.applied:
                break

        best_snapshot = StageSnapshot(1, BuildStage.EVALUATE, sess.xml, dict(sess.scorecard), current_eval, note="Initial full evaluation + combo/price pass")
        snapshots.append(best_snapshot)
        transitions.append(
            TransitionRecord(
                1,
                BuildStage.BUFFS_CONFIG,
                BuildStage.EVALUATE,
                f"Initial eval: Triad={current_eval.triad_score} (ValAdj={current_eval.value_adjusted_score}), Cost={current_eval.estimated_total_divines:.2f}/{eff_targets.max_build_budget_divines:.0f} Div, DPS={current_eval.full_dps:,.0f}, EHP={current_eval.total_ehp:,.0f}, HardFails={current_eval.hard_fail_count}",
                triad_after=current_eval.triad_score,
                dps_after=current_eval.full_dps,
                ehp_after=current_eval.total_ehp,
                cost_div_after=current_eval.estimated_total_divines,
                combo_pass_summary=combo_summary,
            )
        )

        iteration = 1
        backtracks = 0
        stagnation = 0
        final_status = "CONVERGED"
        failed_pairs: set[tuple[BuildStage, str]] = set()

        while not (current_eval.passed_hard_gates and current_eval.passed_all_targets):
            if iteration >= self.max_iterations:
                final_status = "BEST_EFFORT_BUDGET_EXHAUSTED"
                break
            if stagnation >= self.stagnation_limit:
                final_status = "BEST_EFFORT_STAGNATED"
                break

            chosen = self._select_backtrack_target(current_eval.diagnoses, stage_backtrack_counts, failed_pairs)
            if chosen is None:
                final_status = "BEST_EFFORT_BUDGET_EXHAUSTED"
                break

            target_stage, diag = chosen
            iteration += 1
            backtracks += 1
            stage_backtrack_counts[target_stage] += 1

            triad_before = current_eval.triad_score
            dps_before = current_eval.full_dps
            ehp_before = current_eval.total_ehp
            cost_before = current_eval.estimated_total_divines

            transitions.append(
                TransitionRecord(
                    iteration,
                    BuildStage.EVALUATE,
                    BuildStage.BACKTRACK,
                    f"Failed {diag.code}: {diag.message} -> routing back to {target_stage.value}",
                    triad_before=triad_before,
                    dps_before=dps_before,
                    ehp_before=ehp_before,
                    cost_div_before=cost_before,
                )
            )

            outcome = repair_engine.repair(sid, target_stage, diag, blueprint, eff_targets, current_eval)
            if outcome.qdrant_hint:
                qdrant_hints.append(outcome.qdrant_hint)
            if not outcome.applied:
                failed_pairs.add((target_stage, diag.code))

            current_eval = outcome.new_evaluation

            # Guarantee >= 1 combo & price search pass on EVERY synthesis iteration (bounded & anti-looped)
            iter_combo_summary = ""
            if target_stage not in {BuildStage.RARE_GEAR, BuildStage.UNIQUE_GEAR} or not outcome.applied:
                for _ in range(max(1, eff_targets.combo_search_passes_per_iter)):
                    cp_res, current_eval = repair_engine.run_mandatory_combo_price_pass(sid, blueprint, eff_targets, current_eval)
                    iter_combo_summary = cp_res.description
                    if cp_res.applied:
                        outcome.applied = True
                        outcome.description = f"{outcome.description} | {cp_res.description}"
                        break
            else:
                iter_combo_summary = f"Stage {target_stage.value} executed combo/price search directly"

            transitions.append(
                TransitionRecord(
                    iteration,
                    target_stage,
                    BuildStage.EVALUATE,
                    f"{'Applied' if outcome.applied else 'No-op'}: {outcome.description}",
                    repair_applied=outcome.description if outcome.applied else "",
                    triad_before=triad_before,
                    triad_after=current_eval.triad_score,
                    dps_before=dps_before,
                    dps_after=current_eval.full_dps,
                    ehp_before=ehp_before,
                    ehp_after=current_eval.total_ehp,
                    cost_div_before=cost_before,
                    cost_div_after=current_eval.estimated_total_divines,
                    combo_pass_summary=iter_combo_summary,
                )
            )

            snap = StageSnapshot(iteration, target_stage, sess.xml, dict(sess.scorecard), current_eval, note=outcome.description)
            snapshots.append(snap)

            if outcome.applied:
                stagnation = 0
                if current_eval.objective_rank > best_snapshot.evaluation.objective_rank:  # type: ignore[union-attr]
                    best_snapshot = snap
                    if persist_to_qdrant and self.knowledge_store is not None:
                        self._record_learned_repair(blueprint, diag, target_stage, outcome.description, triad_before, dps_before, ehp_before, current_eval)
            else:
                stagnation += 1

        # --- FINALIZE: Restore globally best state ---
        sess.xml = best_snapshot.xml
        sess.scorecard = best_snapshot.scorecard
        final_eval = best_snapshot.evaluation or self.evaluator.evaluate(sid, eff_targets)
        if final_eval.passed_hard_gates and final_eval.passed_all_targets:
            final_status = "CONVERGED"

        transitions.append(
            TransitionRecord(
                iteration + 1,
                BuildStage.EVALUATE,
                BuildStage.FINALIZE,
                f"Finalized ({final_status}): Triad={final_eval.triad_score}, DPS={final_eval.full_dps:,.0f}, EHP={final_eval.total_ehp:,.0f}",
                triad_after=final_eval.triad_score,
                dps_after=final_eval.full_dps,
                ehp_after=final_eval.total_ehp,
            )
        )

        benchmark_cmp = self._compare_benchmark(blueprint, final_eval)
        pob2_notes = self._format_pob2_notes(blueprint, eff_targets, final_status, final_eval)
        try:
            self.manager.patch(sid, [{"op": "set_notes", "text": pob2_notes, "append": False}], return_mode="delta")
        except Exception:
            pass
        exported_files: dict[str, Any] = {}
        if export_build:
            exported_files = self.manager.export(sid, to_windows_pob2=to_windows_pob2, save_local_xml=True)

        report_md = self._format_report_markdown(
            run_id, blueprint, eff_targets, final_status, iteration, backtracks, final_eval, transitions, qdrant_hints, benchmark_cmp
        )

        if persist_to_db:
            self._persist_run_to_sqlite(run_id, blueprint, eff_targets, final_status, iteration, backtracks, final_eval, snapshots)
        if persist_to_qdrant and self.knowledge_store is not None:
            self._persist_state_to_qdrant(run_id, blueprint, eff_targets, final_eval)

        return SynthesisResult(
            run_id=run_id,
            build_name=blueprint.name,
            archetype=blueprint.archetype,
            status=final_status,
            session_id=sid,
            iterations=iteration,
            backtracks_count=backtracks,
            final_evaluation=final_eval,
            transitions=transitions,
            qdrant_hints_used=qdrant_hints,
            benchmark_comparison=benchmark_cmp,
            exported_files=exported_files,
            report_markdown=report_md,
        )

    def _build_initial_tree_ops(self, blueprint: BuildBlueprint) -> tuple[list[dict[str, Any]], int]:
        nodes_to_alloc: list[int] = []
        seen: set[int] = set()

        def _add_ids(ids: list[int]) -> None:
            for nid in ids:
                if nid not in seen:
                    seen.add(nid)
                    nodes_to_alloc.append(nid)

        if blueprint.tree_start and blueprint.tree_targets:
            plan = self.tree_graph.plan_steiner(blueprint.tree_start, blueprint.tree_targets)
            _add_ids([int(n) for n in (plan.get("allocated_node_ids") or plan.get("node_ids") or [])])

        # Connect Ascendancy Start -> every target ascendancy notable so 8/8 points are genuinely active
        if blueprint.ascendancy_nodes and blueprint.ascendancy_name:
            asc_start = next(
                (
                    nid
                    for nid, nd in self.tree_graph.nodes_by_id.items()
                    if nd.get("node_type") == "ascendancy_start"
                    and str(nd.get("ascendancy_name") or "").lower() == blueprint.ascendancy_name.lower()
                ),
                None,
            )
            if asc_start is not None:
                _add_ids([int(asc_start)])
                for target_name in blueprint.ascendancy_nodes:
                    target_id = next(
                        (
                            nid
                            for nid, nd in self.tree_graph.nodes_by_id.items()
                            if str(nd.get("ascendancy_name") or "").lower() == blueprint.ascendancy_name.lower()
                            and str(nd.get("name") or "").lower() == target_name.lower()
                        ),
                        None,
                    )
                    if target_id is not None:
                        sp = self.tree_graph.shortest_path(asc_start, target_id)
                        _add_ids([int(n) for n in (sp.get("node_ids") or [])])
        if not nodes_to_alloc:
            return [], 0
        socket_count = sum(
            1 for nid in nodes_to_alloc if self.tree_graph.nodes_by_id.get(nid, {}).get("node_type") == "jewel_socket"
        )
        return (
            [
                {
                    "op": "allocate_nodes",
                    "nodes": nodes_to_alloc,
                    "attribute_cycle": blueprint.attribute_cycle,
                }
            ],
            socket_count,
        )

    def _select_backtrack_target(
        self,
        diagnoses: list[DiagnosisItem],
        stage_counts: dict[BuildStage, int],
        failed_pairs: set[tuple[BuildStage, str]],
    ) -> tuple[BuildStage, DiagnosisItem] | None:
        fallback_map: dict[str, list[BuildStage]] = {
            "dps_deficit": [BuildStage.SKILLS, BuildStage.UNIQUE_GEAR, BuildStage.RARE_GEAR, BuildStage.PASSIVE_TREE, BuildStage.BUFFS_CONFIG],
            "ehp_deficit": [BuildStage.UNIQUE_GEAR, BuildStage.RARE_GEAR, BuildStage.PASSIVE_TREE, BuildStage.BUFFS_CONFIG],
            "phys_max_hit": [BuildStage.UNIQUE_GEAR, BuildStage.RARE_GEAR, BuildStage.PASSIVE_TREE, BuildStage.BUFFS_CONFIG],
            "res_deficit": [BuildStage.RARE_GEAR, BuildStage.PASSIVE_TREE],
            "mana_sustain": [BuildStage.RARE_GEAR, BuildStage.PASSIVE_TREE, BuildStage.SKILLS],
            "attr_deficit": [BuildStage.PASSIVE_TREE, BuildStage.RARE_GEAR],
            "spirit_deficit": [BuildStage.BUFFS_CONFIG, BuildStage.RARE_GEAR, BuildStage.UNIQUE_GEAR],
            "skill_invalid": [BuildStage.SKILLS],
            "full_dps_honesty": [BuildStage.SKILLS],
            "tree_dead_ends": [BuildStage.PASSIVE_TREE],
            "tree_redundant_cycle": [BuildStage.PASSIVE_TREE],
            "unspent_points": [BuildStage.PASSIVE_TREE],
            "tree_efficiency": [BuildStage.PASSIVE_TREE],
            "unique_policy": [BuildStage.UNIQUE_GEAR],
            "unique_budget": [BuildStage.UNIQUE_GEAR, BuildStage.RARE_GEAR],
            "affix_combo_realism": [BuildStage.RARE_GEAR, BuildStage.PASSIVE_TREE],
            "rare_budget": [BuildStage.RARE_GEAR, BuildStage.UNIQUE_GEAR, BuildStage.PASSIVE_TREE],
            "gear_realism": [BuildStage.RARE_GEAR, BuildStage.UNIQUE_GEAR],
            "button_economy": [BuildStage.BUFFS_CONFIG],
            "life_regen": [BuildStage.BUFFS_CONFIG, BuildStage.RARE_GEAR, BuildStage.PASSIVE_TREE],
        }
        for diag in diagnoses:
            primary = BuildStage.RARE_GEAR if diag.target_stage == BuildStage.GEAR else diag.target_stage
            candidates = [primary] + [
                s for s in fallback_map.get(diag.repair_tag, list(self.BACKTRACK_STAGES)) if s != primary
            ]
            for st in candidates:
                if (st, diag.code) in failed_pairs:
                    continue
                if stage_counts.get(st, 0) < self.max_backtracks_per_stage:
                    return st, diag
        return None

    def _compare_benchmark(self, blueprint: BuildBlueprint, ev: EvaluationResult) -> dict[str, Any] | None:
        ref = blueprint.benchmark
        if ref is None:
            return None
        return {
            "reference_label": ref.label,
            "source_url": ref.source_url,
            "dps_ratio_vs_ref": round(ev.full_dps / max(ref.full_dps, 1.0), 2) if ref.full_dps > 0 else None,
            "ehp_ratio_vs_ref": round(ev.total_ehp / max(ref.total_ehp, 1.0), 2) if ref.total_ehp > 0 else None,
            "phys_mh_ratio_vs_ref": round(ev.phys_max_hit / max(ref.phys_max_hit, 1.0), 2) if ref.phys_max_hit > 0 else None,
            "ref_full_dps": ref.full_dps,
            "ref_total_ehp": ref.total_ehp,
            "ref_phys_max_hit": ref.phys_max_hit,
            "notes": ref.notes,
        }

    @staticmethod
    def _format_pob2_notes(
        blueprint: BuildBlueprint,
        targets: BuildTargets,
        status: str,
        ev: EvaluationResult,
    ) -> str:
        """Build a clean, color-coded PoB2 Notes tab summary (metrics, mechanics, gear/stat priorities)."""
        uniques_str = ", ".join(str(u.get("name", "")) for u in ev.uniques_equipped) or "None (All Rares)"
        open_diags = ", ".join(d.code for d in ev.diagnoses) or "None"
        lines = [
            f"^xFFCC00=== {blueprint.name} ({blueprint.class_name} / {blueprint.ascendancy_name}) ===^7",
            f"Stage: {targets.stage_preset} | Status: {status} | Triad: {ev.triad_score:.1f}/100",
            f"Budget: {ev.estimated_total_divines:.2f} / {targets.max_build_budget_divines:.0f} Div (PriceWt={ev.total_price_weight:.2f}, EconScore={ev.economy_score:.1f})",
            "",
            "^xFFCC00[Metrics — Pinnacle Boss lvl 82, -60% Res]^7",
            f"- Full DPS: {ev.full_dps:,.0f} (Combined: {ev.combined_dps:,.0f})",
            f"- Total EHP: {ev.total_ehp:,.0f} | Phys Max Hit: {ev.phys_max_hit:,.0f} | Ele Max Hit: {ev.ele_max_hit:,.0f}",
            f"- Economy / Open Diagnoses: {open_diags}",
            "",
            "^xFFCC00[Key Mechanics & Uniques]^7",
            f"- Equipped Uniques ({len(ev.uniques_equipped)}/{targets.max_unique_items}): {uniques_str}",
            f"- Notes: {blueprint.notes or 'First-principles synthesized build.'}",
            "",
            "^xFFCC00[Stat & Gear Priority]^7",
            "- 1. Weapon DPS / core scaling stats (local Accuracy/Crit/Phys/Skill Levels).",
            "- 2. Cap Fire/Cold/Lightning Res >= 75%, meet all STR/DEX/INT & Spirit requirements.",
            f"- 3. Chaos Res target: {targets.target_chaos_res:.0f}% (min {targets.min_chaos_res:.0f}%).",
            "- 4. Sustain: keep boss-viable Mana/Life sustain and non-negative Net Life Regen.",
        ]
        return "\n".join(lines)

    def _persist_run_to_sqlite(
        self,
        run_id: str,
        blueprint: BuildBlueprint,
        targets: BuildTargets,
        status: str,
        iterations: int,
        backtracks: int,
        ev: EvaluationResult,
        snapshots: list[StageSnapshot],
    ) -> None:
        db = WorkbenchDatabase(self.db_path)
        db.ensure_schema()
        now = datetime.now(timezone.utc).isoformat()
        with db as con:
            con.execute(
                """
                INSERT OR REPLACE INTO synthesis_runs
                    (run_id, build_name, archetype, stage_preset, status, final_stage, iterations, backtracks,
                     triad_score, full_dps, total_ehp, phys_max_hit, summary_json, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id, blueprint.name, blueprint.archetype, targets.stage_preset, status,
                    BuildStage.FINALIZE.value, iterations, backtracks,
                    ev.triad_score, ev.full_dps, ev.total_ehp, ev.phys_max_hit,
                    json.dumps(ev.to_compact_dict(), ensure_ascii=False), now, now,
                ),
            )
            for s in snapshots:
                se = s.evaluation
                con.execute(
                    """
                    INSERT INTO synthesis_checkpoints
                        (run_id, iteration, stage, triad_score, full_dps, total_ehp, passed_hard_gates, snapshot_json, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id, s.iteration, s.stage.value,
                        se.triad_score if se else 0.0,
                        se.full_dps if se else 0.0,
                        se.total_ehp if se else 0.0,
                        1 if (se and se.passed_hard_gates) else 0,
                        json.dumps({"note": s.note}, ensure_ascii=False), now,
                    ),
                )

    def _persist_state_to_qdrant(
        self,
        run_id: str,
        blueprint: BuildBlueprint,
        targets: BuildTargets,
        ev: EvaluationResult,
    ) -> None:
        if self.knowledge_store is None:
            return
        try:
            rec = BuildStateRecord(
                state_id=f"{run_id}:final",
                run_id=run_id,
                build_name=blueprint.name,
                archetype=blueprint.archetype,
                stage=BuildStage.FINALIZE.value,
                stage_preset=targets.stage_preset,
                class_name=blueprint.class_name,
                ascendancy_name=blueprint.ascendancy_name,
                main_skill=str(blueprint.main_skill_op.get("active_skill", "")),
                triad_score=ev.triad_score,
                dps_score=ev.dps_score,
                defense_score=ev.defense_score,
                comfort_score=ev.comfort_score,
                full_dps=ev.full_dps,
                total_ehp=ev.total_ehp,
                phys_max_hit=ev.phys_max_hit,
                passed_hard_gates=ev.passed_hard_gates,
                unique_count=len(ev.uniques_equipped),
                uniques=[str(u.get("name", "")) for u in ev.uniques_equipped],
                weaknesses=[d.code for d in ev.diagnoses],
                notes=blueprint.notes,
            )
            self.knowledge_store.upsert_build_state(rec)
        except Exception:
            pass

    def _get_current_pob2_commit(self) -> str:
        try:
            db = WorkbenchDatabase(self.db_path)
            with db as con:
                row = con.execute("SELECT value FROM meta WHERE key = 'pob2_commit'").fetchone()
                return str(row["value"]) if row else ""
        except Exception:
            return ""

    def _record_learned_repair(
        self,
        blueprint: BuildBlueprint,
        diag: DiagnosisItem,
        stage: BuildStage,
        desc: str,
        triad_before: float,
        dps_before: float,
        ehp_before: float,
        ev: EvaluationResult,
    ) -> None:
        if self.knowledge_store is None:
            return
        try:
            import hashlib

            dps_pct = ((ev.full_dps - dps_before) / max(dps_before, 1.0)) * 100.0
            ehp_pct = ((ev.total_ehp - ehp_before) / max(ehp_before, 1.0)) * 100.0
            # Deterministic pattern_id per (archetype, stage, code, action) so updates refresh in-place instead of spamming duplicates
            action_sig = hashlib.sha1(desc.strip().lower().encode("utf-8")).hexdigest()[:8]
            rec = RepairPatternRecord(
                pattern_id=f"learned:{blueprint.archetype}:{stage.value}:{diag.code}:{action_sig}",
                deficit_kind=diag.repair_tag,
                target_stage=stage.value,
                archetype=blueprint.archetype,
                symptom=diag.message,
                action_summary=desc,
                source="fsm_verified",
                pob2_commit=self._get_current_pob2_commit(),
                delta_dps_pct=round(dps_pct, 1),
                delta_ehp_pct=round(ehp_pct, 1),
                delta_triad=round(ev.triad_score - triad_before, 1),
                tags=[blueprint.archetype, stage.value.lower(), diag.repair_tag],
            )
            self.knowledge_store.upsert_repair_pattern(rec)
        except Exception:
            pass

    @staticmethod
    def _format_report_markdown(
        run_id: str,
        bp: BuildBlueprint,
        targets: BuildTargets,
        status: str,
        iterations: int,
        backtracks: int,
        ev: EvaluationResult,
        transitions: list[TransitionRecord],
        hints: list[str],
        benchmark_cmp: dict[str, Any] | None,
    ) -> str:
        arch = ev.defense_architecture
        lines = [
            f"# Build Synthesis State Machine Report — {bp.name}",
            "",
            f"- **Run ID:** `{run_id}` | **Status:** `{status}` | **Stage Preset:** `{targets.stage_preset}`",
            f"- **Class / Ascendancy:** `{bp.class_name}` / `{bp.ascendancy_name}` (Level {bp.level})",
            f"- **Iterations:** `{iterations}` | **Backtracks:** `{backtracks}`",
            f"- **Triad Score:** **{ev.triad_score:.1f}** (DPS `{ev.dps_score:.1f}` × Defense `{ev.defense_score:.1f}` × Comfort `{ev.comfort_score:.1f}`) | **Value-Adjusted Score:** **{ev.value_adjusted_score or ev.triad_score:.1f}**",
            f"- **Economy & Budget:** `{ev.estimated_total_divines:.2f} / {ev.budget_cap_divines:.1f} Div` (Price Weight `{ev.total_price_weight:.2f}` @ 100 Div = 100.0 | Economy Score `{ev.economy_score:.1f}` | Cheap Combo Reward `+{ev.cheap_combo_reward:.1f}`)",
            f"- **Offence:** Full DPS = `{ev.full_dps:,.0f}` (Floor `{targets.min_full_dps:,.0f}`, Target `{targets.target_full_dps:,.0f}`)",
            f"- **Defence:** EHP = `{ev.total_ehp:,.0f}` | Phys Max Hit = `{ev.phys_max_hit:,.0f}` | Ele Max Hit = `{ev.ele_max_hit:,.0f}` | Chaos Max Hit = `{ev.chaos_max_hit:,.0f}`",
            f"- **Uniques ({len(ev.uniques_equipped)}/{targets.max_unique_items}):** {', '.join(str(u.get('name')) for u in ev.uniques_equipped) or 'None'} | Legacy unobtainable: `{len(ev.legacy_uniques)}`",
            "",
            "## Defense Architecture & EHP Caveats",
            f"- **Layers:** {', '.join(arch.get('primary_layers') or []) or 'Base Pool'}",
            f"- **Pool:** Life `{arch['pool']['life']:.0f}` + ES `{arch['pool']['energy_shield']:.0f}` (Total `{arch['pool']['total_pool']:.0f}`)",
            f"- **Mitigation:** Armour `{arch['mitigation']['armour']:.0f}`, PDR `{arch['mitigation']['phys_dr']:.1f}%`, Min Ele Res `{arch['mitigation']['ele_min_res']:.0f}%`, Chaos Res `{arch['mitigation']['chaos_res']:.0f}%`",
            f"- **Avoidance:** Evasion `{arch['avoidance']['evade_chance']:.1f}%`, Deflect `{arch['avoidance']['deflect_chance']:.1f}%`, Block `{arch['avoidance']['block_chance']:.1f}%`",
            f"- **Recovery:** Net Life Regen `{arch['recovery']['life_regen_net']:.1f}/s`, Leech `{arch['recovery']['life_leech_rate']:.1f}/s`, Mana Net `{arch['recovery']['mana_net_sustain']:+.1f}/s`",
        ]
        for cav in arch.get("ehp_caveats") or []:
            lines.append(f"  - *Caveat:* {cav}")

        if benchmark_cmp:
            lines.extend([
                "",
                f"## Benchmark Comparison ({benchmark_cmp['reference_label']})",
                f"- Reference DPS: `{benchmark_cmp['ref_full_dps']:,.0f}` (Ratio: `{benchmark_cmp['dps_ratio_vs_ref']}x`)",
                f"- Reference EHP: `{benchmark_cmp['ref_total_ehp']:,.0f}` (Ratio: `{benchmark_cmp['ehp_ratio_vs_ref']}x`)",
                f"- Reference Phys Max Hit: `{benchmark_cmp['ref_phys_max_hit']:,.0f}` (Ratio: `{benchmark_cmp['phys_mh_ratio_vs_ref']}x`)",
            ])

        per_slot = (ev.economy_audit or {}).get("per_slot") or []
        if per_slot:
            lines.extend(["", "## Economy & Slot Price Breakdown", "", "| Slot | Item | Rarity | Est. Divines | Price Weight | Source | Flag |", "|---|---|---|---:|---:|---|---|"])
            for p in per_slot:
                flag = ", ".join(p.get("forbidden_combos") or []) or ("OVER_BUDGET" if p.get("over_budget") else "OK")
                lines.append(
                    f"| {p.get('slot')} | {p.get('name')} | {p.get('rarity')} | {float(p.get('divines', 0)):.2f} | {float(p.get('price_weight', 0)):.3f} | {p.get('source')} | {flag} |"
                )

        lines.extend(["", "## State Machine Transition Log", "", "| Iter | Transition | Reason / Repair | Triad | Cost (Div) | Full DPS | EHP |", "|---:|---|---|---:|---:|---:|---:|"])
        for t in transitions:
            txt = (t.repair_applied or t.reason).replace("|", "\\|")
            lines.append(f"| {t.iteration} | `{t.from_stage.value} → {t.to_stage.value}` | {txt} | {t.triad_after:.1f} | {t.cost_div_after:.2f} | {t.dps_after:,.0f} | {t.ehp_after:,.0f} |")

        if ev.diagnoses:
            lines.extend(["", "## Remaining Open Diagnoses"])
            for d in ev.diagnoses:
                lines.append(f"- **[{d.severity.value}] `{d.code}`** ({d.target_stage.value}): {d.message}")

        if hints:
            lines.extend(["", "## Qdrant Repair Hints Consulted"])
            for h in hints[:6]:
                lines.append(f"- {h}")

        return "\n".join(lines) + "\n"
