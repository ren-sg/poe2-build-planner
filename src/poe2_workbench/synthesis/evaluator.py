"""Weighted build evaluator & root-cause diagnostician for the Build Synthesis State Machine."""

from __future__ import annotations

from pathlib import Path

from poe2_workbench.economy.valuator import ItemEconomyValuator
from poe2_workbench.engine.comfort import BuildComfortEvaluator
from poe2_workbench.engine.gear_realism import GearRealismAuditor
from poe2_workbench.engine.sessions import BuildSessionManager
from poe2_workbench.graphs.tree_graph import PassiveTreeGraph
from poe2_workbench.hypotheses.tree_alternatives import PassiveTreeAdvisor
from poe2_workbench.search.collections import QdrantKnowledgeStore
from poe2_workbench.synthesis.models import (
    BuildStage,
    BuildTargets,
    DiagnosisItem,
    DiagnosisSeverity,
    EvaluationResult,
)


class WeightedBuildEvaluator:
    """Evaluates a build session against weighted Triad scores, economy/combo realism, hard gates, and non-legacy unique rules."""

    def __init__(
        self,
        manager: BuildSessionManager,
        *,
        db_path: Path | None = None,
        tree_graph: PassiveTreeGraph | None = None,
        knowledge_store: QdrantKnowledgeStore | None = None,
    ) -> None:
        self.manager = manager
        self.db_path = db_path or manager.settings.sqlite_path
        self.comfort_eval = BuildComfortEvaluator(db_path=self.db_path)
        self.valuator = ItemEconomyValuator(db_path=self.db_path, settings=manager.settings, knowledge_store=knowledge_store)
        self.gear_auditor = GearRealismAuditor(db_path=self.db_path, valuator=self.valuator)
        self._tree_graph = tree_graph

    @property
    def tree_graph(self) -> PassiveTreeGraph:
        if self._tree_graph is None:
            self._tree_graph = PassiveTreeGraph(self.db_path)
        return self._tree_graph

    def evaluate(
        self,
        session_id: str,
        targets: BuildTargets,
        *,
        cheap_combo_discoveries: int = 0,
    ) -> EvaluationResult:
        sess = self.manager.get(session_id)
        sc = sess.scorecard
        patterns = self.manager.extract_patterns(session_id, include_allocated_ids=True)
        skill_audit = self.manager.validate_skills(session_id)
        gear_audit = self.gear_auditor.audit_build(patterns, stage=targets.stage_preset)
        econ_audit = self.valuator.audit_build_economy(
            patterns,
            stage=targets.stage_preset,
            league=targets.league,
            budget_cap_override=targets.max_build_budget_divines,
            cheap_combo_discoveries=cheap_combo_discoveries,
        )

        alloc_ids = [int(n) for n in (patterns.get("allocated_node_ids") or [])]
        tree_audit = (
            PassiveTreeAdvisor(self.db_path, tree=self.tree_graph).audit_tree(alloc_ids, limit=8)
            if alloc_ids
            else {"clean_tree": True, "dead_end_points": 0, "dead_end_stubs": [], "missed_adjacent_notables": []}
        )

        comfort = self.comfort_eval.evaluate(
            sc,
            triad_weights=targets.triad_weights,
            target_full_dps=targets.target_full_dps,
            target_ehp=targets.target_ehp,
            target_phys_max_hit=targets.target_phys_max_hit,
            target_ele_max_hit=targets.target_ele_max_hit,
        )

        off = sc.get("offence") or {}
        dfn = sc.get("defence") or {}
        res = sc.get("resources") or {}
        ch = sc.get("character") or {}
        inv = comfort["invariants"]
        tb = comfort["triad_breakdown"]

        full_dps = float(off.get("full_dps", 0.0) or 0.0)
        combined_dps = float(off.get("combined_dps", 0.0) or 0.0)
        eff_dps = max(full_dps, combined_dps)
        total_ehp = float(dfn.get("total_ehp", 0.0) or 0.0)
        phys_mh = float(dfn.get("phys_max_hit", 0.0) or 0.0)
        ele_mh = min(
            float(dfn.get("fire_max_hit", 0.0) or 0.0),
            float(dfn.get("cold_max_hit", 0.0) or 0.0),
            float(dfn.get("lightning_max_hit", 0.0) or 0.0),
        )
        chaos_mh = float(dfn.get("chaos_max_hit", 0.0) or 0.0)
        fire_res = float(dfn.get("fire_res", 0.0) or 0.0)
        cold_res = float(dfn.get("cold_res", 0.0) or 0.0)
        light_res = float(dfn.get("lightning_res", 0.0) or 0.0)
        chaos_res = float(dfn.get("chaos_res", 0.0) or 0.0)
        ele_min = min(fire_res, cold_res, light_res)

        uniques_equipped = list(patterns.get("uniques") or [])
        legacy_uniques = [str(u.get("name")) for u in uniques_equipped if u.get("is_obtainable") is False]

        diagnoses: list[DiagnosisItem] = []

        # --- HARD GATES ---
        if targets.require_valid_skills and not skill_audit.get("valid", True):
            diagnoses.append(
                DiagnosisItem(
                    code="INVALID_SKILLS",
                    severity=DiagnosisSeverity.HARD_FAIL,
                    message=f"{skill_audit.get('issue_count', 1)} invalid skill/support or weapon mismatch issue(s)",
                    current_value=int(skill_audit.get("issue_count", 1)),
                    target_value=0,
                    deficit_ratio=1.0,
                    target_stage=BuildStage.SKILLS,
                    repair_tag="skill_invalid",
                )
            )

        if targets.require_obtainable_uniques and legacy_uniques:
            diagnoses.append(
                DiagnosisItem(
                    code="LEGACY_UNIQUE_EQUIPPED",
                    severity=DiagnosisSeverity.HARD_FAIL,
                    message=f"Unobtainable legacy unique(s) equipped: {', '.join(legacy_uniques)}",
                    current_value=", ".join(legacy_uniques),
                    target_value="Obtainable current-league uniques only",
                    deficit_ratio=1.0,
                    target_stage=BuildStage.UNIQUE_GEAR,
                    repair_tag="unique_policy",
                )
            )

        if len(uniques_equipped) > targets.max_unique_items:
            diagnoses.append(
                DiagnosisItem(
                    code="TOO_MANY_UNIQUES",
                    severity=DiagnosisSeverity.HARD_FAIL,
                    message=f"{len(uniques_equipped)} uniques equipped exceeds cap ({targets.max_unique_items})",
                    current_value=len(uniques_equipped),
                    target_value=targets.max_unique_items,
                    deficit_ratio=(len(uniques_equipped) - targets.max_unique_items) / max(targets.max_unique_items, 1),
                    target_stage=BuildStage.UNIQUE_GEAR,
                    repair_tag="unique_policy",
                )
            )

        if econ_audit.over_budget_uniques:
            top_u = econ_audit.over_budget_uniques[0]
            diagnoses.append(
                DiagnosisItem(
                    code="UNIQUE_OVER_BUDGET",
                    severity=DiagnosisSeverity.HARD_FAIL,
                    message=f"Unique '{top_u['name']}' (~{top_u['estimated_divines']} Div, wt={top_u['price_weight']}) exceeds {targets.stage_preset} unique cap ({top_u['slot_cap_divines']} Div)",
                    current_value=float(top_u["estimated_divines"]),
                    target_value=float(top_u["slot_cap_divines"]),
                    deficit_ratio=min(1.0, (float(top_u["estimated_divines"]) - float(top_u["slot_cap_divines"])) / max(float(top_u["slot_cap_divines"]), 1.0)),
                    target_stage=BuildStage.UNIQUE_GEAR,
                    repair_tag="unique_budget",
                )
            )

        if ele_min < targets.min_ele_res:
            diagnoses.append(
                DiagnosisItem(
                    code="ELE_RES_UNCAP",
                    severity=DiagnosisSeverity.HARD_FAIL,
                    message=f"Minimum Elemental Resistance is {ele_min:.0f}% (Fire={fire_res:.0f}%, Cold={cold_res:.0f}%, Light={light_res:.0f}%; need {targets.min_ele_res:.0f}%)",
                    current_value=round(ele_min, 1),
                    target_value=targets.min_ele_res,
                    deficit_ratio=(targets.min_ele_res - ele_min) / max(targets.min_ele_res, 1.0),
                    target_stage=BuildStage.RARE_GEAR,
                    repair_tag="res_deficit",
                )
            )

        if targets.require_chaos_res and chaos_res < targets.min_chaos_res:
            diagnoses.append(
                DiagnosisItem(
                    code="CHAOS_RES_LOW",
                    severity=DiagnosisSeverity.HARD_FAIL,
                    message=f"Chaos Resistance {chaos_res:.0f}% is below {targets.stage_preset} floor ({targets.min_chaos_res:.0f}%)",
                    current_value=round(chaos_res, 1),
                    target_value=targets.min_chaos_res,
                    deficit_ratio=(targets.min_chaos_res - chaos_res) / 75.0,
                    target_stage=BuildStage.RARE_GEAR,
                    repair_tag="res_deficit",
                )
            )
        elif not targets.require_chaos_res and targets.target_chaos_res > 0 and chaos_res < targets.target_chaos_res:
            diagnoses.append(
                DiagnosisItem(
                    code="CHAOS_RES_OPTIONAL_LOW",
                    severity=DiagnosisSeverity.SOFT_TARGET,
                    message=f"Optional Chaos Resistance {chaos_res:.0f}% is below comfort target ({targets.target_chaos_res:.0f}%)",
                    current_value=round(chaos_res, 1),
                    target_value=targets.target_chaos_res,
                    deficit_ratio=max(0.05, (targets.target_chaos_res - chaos_res) / 75.0) * 0.4,
                    target_stage=BuildStage.RARE_GEAR,
                    repair_tag="res_deficit",
                )
            )

        if not inv.get("spirit_budget_ok", True):
            spirit_unres = float(res.get("spirit_unreserved", 0.0) or 0.0)
            diagnoses.append(
                DiagnosisItem(
                    code="SPIRIT_DEFICIT",
                    severity=DiagnosisSeverity.HARD_FAIL,
                    message=f"Spirit over-reserved ({spirit_unres:.0f} unreserved)",
                    current_value=round(spirit_unres, 1),
                    target_value=0.0,
                    deficit_ratio=abs(spirit_unres) / 100.0,
                    target_stage=BuildStage.BUFFS_CONFIG,
                    repair_tag="spirit_deficit",
                )
            )

        if not inv.get("attributes_ok", True):
            deficits = inv.get("attr_deficits") or {}
            total_def = sum(float(v) for v in deficits.values())
            diagnoses.append(
                DiagnosisItem(
                    code="ATTR_DEFICIT",
                    severity=DiagnosisSeverity.HARD_FAIL,
                    message=f"Attribute requirements unmet: {deficits}",
                    current_value=round(total_def, 1),
                    target_value=0.0,
                    deficit_ratio=min(1.0, total_def / 100.0),
                    target_stage=BuildStage.PASSIVE_TREE,
                    repair_tag="attr_deficit",
                )
            )

        if targets.require_mana_sustain and not inv.get("mana_sustainable", True):
            diagnoses.append(
                DiagnosisItem(
                    code="MANA_UNSUSTAINABLE",
                    severity=DiagnosisSeverity.HARD_FAIL,
                    message=f"Boss mana unsustainable: recovery {inv.get('mana_recovery_per_sec')}/s vs cost {inv.get('mana_cost_per_sec')}/s",
                    current_value=float(inv.get("mana_net_sustain", 0.0)),
                    target_value=0.0,
                    deficit_ratio=min(1.0, abs(float(inv.get("mana_net_sustain", 0.0))) / max(float(inv.get("mana_cost_per_sec", 1.0)), 1.0)),
                    target_stage=BuildStage.RARE_GEAR,
                    repair_tag="mana_sustain",
                )
            )

        if targets.require_non_negative_life_regen and not inv.get("life_regen_non_negative", True):
            diagnoses.append(
                DiagnosisItem(
                    code="NEGATIVE_LIFE_REGEN",
                    severity=DiagnosisSeverity.HARD_FAIL,
                    message=f"Net life regen is negative ({inv.get('life_regen_net')}/s)",
                    current_value=float(inv.get("life_regen_net", 0.0)),
                    target_value=0.0,
                    deficit_ratio=0.6,
                    target_stage=BuildStage.BUFFS_CONFIG,
                    repair_tag="life_regen",
                )
            )

        if targets.require_clean_tree and int(tree_audit.get("dead_end_points", 0)) > 0:
            dead_pts = int(tree_audit["dead_end_points"])
            diagnoses.append(
                DiagnosisItem(
                    code="TREE_DEAD_ENDS",
                    severity=DiagnosisSeverity.HARD_FAIL,
                    message=f"{dead_pts} dead-end passive travel stub(s) detected",
                    current_value=dead_pts,
                    target_value=0,
                    deficit_ratio=min(1.0, dead_pts / 10.0),
                    target_stage=BuildStage.PASSIVE_TREE,
                    repair_tag="tree_dead_ends",
                )
            )

        if targets.require_clean_tree and int(tree_audit.get("redundant_cycle_points", 0)) > 0:
            cyc_pts = int(tree_audit["redundant_cycle_points"])
            diagnoses.append(
                DiagnosisItem(
                    code="TREE_REDUNDANT_CYCLE",
                    severity=DiagnosisSeverity.HARD_FAIL,
                    message=f"{cyc_pts} redundant small travel node(s) forming unnecessary passive tree loop(s) — prune and reallocate into higher-ROI notables",
                    current_value=cyc_pts,
                    target_value=0,
                    deficit_ratio=min(1.0, cyc_pts / 8.0),
                    target_stage=BuildStage.PASSIVE_TREE,
                    repair_tag="tree_redundant_cycle",
                )
            )

        unspent_pts = int(inv.get("unspent_passive_points", 0) or 0)
        if targets.require_clean_tree and unspent_pts > 2:
            diagnoses.append(
                DiagnosisItem(
                    code="UNSPENT_PASSIVE_POINTS",
                    severity=DiagnosisSeverity.HARD_FAIL,
                    message=f"{unspent_pts} unspent passive skill point(s) left unused (max allowed: 2)",
                    current_value=unspent_pts,
                    target_value=0,
                    deficit_ratio=min(1.0, unspent_pts / 15.0),
                    target_stage=BuildStage.PASSIVE_TREE,
                    repair_tag="unspent_points",
                )
            )

        # Honest Full DPS check: forbid ticking >1 competing self-cast/self-attack skill in includeInFullDPS
        competing_full_dps = [
            str(s.get("active") or f"Group#{s.get('index')}")
            for s in (patterns.get("skills") or [])
            if s.get("include_in_full_dps") and not s.get("is_async_dps", False)
        ]
        if len(competing_full_dps) > 1:
            diagnoses.append(
                DiagnosisItem(
                    code="FULL_DPS_DOUBLE_COUNTING",
                    severity=DiagnosisSeverity.HARD_FAIL,
                    message=(
                        f"{len(competing_full_dps)} competing self-cast/attack skills are simultaneously ticked in Full DPS "
                        f"({', '.join(competing_full_dps)}): you cannot cast both at 100% uptime. Keep 1 primary skill "
                        f"in Full DPS (only async Totems/Minions/Triggers/Bells/Rods/Orbs may co-count)."
                    ),
                    current_value=", ".join(competing_full_dps),
                    target_value="1 primary active skill (+ optional async combo/triggers)",
                    deficit_ratio=1.0,
                    target_stage=BuildStage.SKILLS,
                    repair_tag="full_dps_honesty",
                )
            )

        if int(ch.get("active_buttons", 1)) > targets.max_active_buttons:
            btns = int(ch.get("active_buttons", 1))
            diagnoses.append(
                DiagnosisItem(
                    code="TOO_MANY_BUTTONS",
                    severity=DiagnosisSeverity.HARD_FAIL,
                    message=f"{btns} active buttons exceeds comfort cap ({targets.max_active_buttons})",
                    current_value=btns,
                    target_value=targets.max_active_buttons,
                    deficit_ratio=(btns - targets.max_active_buttons) / max(targets.max_active_buttons, 1),
                    target_stage=BuildStage.BUFFS_CONFIG,
                    repair_tag="button_economy",
                )
            )

        # Life-Cost Sustain Check (catches Lifetap / Atalui's Bloodletting / Blood Magic self-drain suicide!)
        life_cost_s = float(res.get("life_cost_per_sec", 0.0) or 0.0)
        life_recov_s = max(0.0, float(dfn.get("life_regen", 0.0) or 0.0)) + max(0.0, float(dfn.get("life_leech_rate", 0.0) or 0.0))
        if life_cost_s > 0.0 and life_recov_s < life_cost_s * 0.95:
            diagnoses.append(
                DiagnosisItem(
                    code="LIFE_COST_UNSUSTAINABLE",
                    severity=DiagnosisSeverity.HARD_FAIL,
                    message=(
                        f"Skill Life Cost ({life_cost_s:.1f}/s) exceeds Life Regen + Leech ({life_recov_s:.1f}/s) — "
                        f"net {life_recov_s - life_cost_s:+.1f} Life/s self-drain! Drop Bloodletting/Lifetap or add real Life Leech/Regen."
                    ),
                    current_value=round(life_recov_s - life_cost_s, 1),
                    target_value=0.0,
                    deficit_ratio=min(1.0, (life_cost_s - life_recov_s) / max(life_cost_s, 1.0)),
                    target_stage=BuildStage.SKILLS,
                    repair_tag="life_cost_sustain",
                )
            )

        # Defense Pool Policy Check (`settings.yaml -> defense_policy.pool_mode`: avoid uncontrolled Life+ES hybrid)
        from poe2_workbench.config import get_settings

        dpol = get_settings().defense_policy()
        pool_mode = str(targets.defense_pool_mode or dpol.get("pool_mode", "auto_no_hybrid")).strip().lower()
        if pool_mode != "hybrid":
            life_v = float(dfn.get("life", 0.0) or 0.0)
            es_v = float(dfn.get("energy_shield", 0.0) or 0.0)
            es_share = es_v / max(life_v + es_v, 1.0)
            lo_sh, hi_sh = dpol.get("hybrid_forbidden_es_share_range", [0.22, 0.72])
            uniques_blob = " ".join(str(u.get("name") or "") for u in uniques_equipped).lower()
            skills_blob = " ".join(str(s.get("active") or "") for s in (patterns.get("skills") or [])).lower()
            ks_blob = " ".join(str(k) for k in (patterns.get("keystones") or [])).lower()
            has_es_recov = (
                float(dfn.get("es_regen", 0.0) or 0.0) >= 80.0
                or float(dfn.get("es_leech_rate", 0.0) or 0.0) >= 15.0
                or "essentia sanguis" in uniques_blob
                or "soul tether" in uniques_blob
                or "eternal youth" in ks_blob
                or "zealot's oath" in ks_blob
                or "chaos inoculation" in ks_blob
            )
            if pool_mode == "pure_life" and es_share >= lo_sh:
                diagnoses.append(
                    DiagnosisItem(
                        code="UNCONTROLLED_HYBRID_POOL",
                        severity=DiagnosisSeverity.SOFT_TARGET,
                        message=f"pool_mode='pure_life' but ES is {es_share*100:.0f}% of pool ({es_v:.0f} ES / {life_v:.0f} Life) — consolidate into Pure Life.",
                        current_value=round(es_share * 100.0, 1),
                        target_value=round(lo_sh * 100.0, 1),
                        deficit_ratio=min(1.0, es_share),
                        target_stage=BuildStage.PASSIVE_TREE,
                        repair_tag="defense_pool_policy",
                    )
                )
            elif pool_mode == "auto_no_hybrid" and lo_sh <= es_share <= hi_sh and not has_es_recov:
                diagnoses.append(
                    DiagnosisItem(
                        code="UNCONTROLLED_HYBRID_POOL",
                        severity=DiagnosisSeverity.SOFT_TARGET,
                        message=(
                            f"Uncontrolled Life+ES hybrid ({life_v:.0f} Life + {es_v:.0f} ES, ES={es_share*100:.0f}%) with no active ES recovery "
                            f"(no ES Leech / Eternal Youth / ES Regen; Ghost Dance alone={('ghost dance' in skills_blob)}). "
                            f"Commit to Pure Life or Pure ES with active recovery."
                        ),
                        current_value=round(es_share * 100.0, 1),
                        target_value="Pure Life (<22% ES) or Pure ES (>72% ES + recovery)",
                        deficit_ratio=0.5,
                        target_stage=BuildStage.PASSIVE_TREE,
                        repair_tag="defense_pool_policy",
                    )
                )

        if targets.require_realistic_gear and econ_audit.forbidden_combo_slots:
            top_fc = econ_audit.forbidden_combo_slots[0]
            diagnoses.append(
                DiagnosisItem(
                    code="UNREALISTIC_AFFIX_COMBO",
                    severity=DiagnosisSeverity.HARD_FAIL,
                    message=f"{top_fc['slot']}: forbidden rare 2-3 affix jackpot ({'; '.join(top_fc['combos'])}, ~{top_fc['estimated_divines']} Div) for {targets.stage_preset} stage",
                    current_value=float(top_fc["estimated_divines"]),
                    target_value=targets.max_single_item_divines,
                    deficit_ratio=0.95,
                    target_stage=BuildStage.RARE_GEAR,
                    repair_tag="affix_combo_realism",
                )
            )

        if targets.require_realistic_gear and econ_audit.over_budget_slots:
            top_os = econ_audit.over_budget_slots[0]
            diagnoses.append(
                DiagnosisItem(
                    code="ITEM_OVER_BUDGET",
                    severity=DiagnosisSeverity.HARD_FAIL,
                    message=f"{top_os['slot']}: rare item (~{top_os['estimated_divines']} Div) exceeds {targets.stage_preset} slot cap ({top_os['slot_cap_divines']} Div)",
                    current_value=float(top_os["estimated_divines"]),
                    target_value=float(top_os["slot_cap_divines"]),
                    deficit_ratio=min(1.0, (float(top_os["estimated_divines"]) - float(top_os["slot_cap_divines"])) / max(float(top_os["slot_cap_divines"]), 1.0)),
                    target_stage=BuildStage.RARE_GEAR,
                    repair_tag="rare_budget",
                )
            )

        if targets.require_realistic_gear and econ_audit.estimated_total_divines > targets.max_build_budget_divines:
            diagnoses.append(
                DiagnosisItem(
                    code="BUILD_OVER_BUDGET",
                    severity=DiagnosisSeverity.HARD_FAIL,
                    message=f"Total build cost {econ_audit.estimated_total_divines:.1f} Div (wt={econ_audit.total_price_weight:.1f}) exceeds {targets.stage_preset} cap ({targets.max_build_budget_divines:.1f} Div)",
                    current_value=round(econ_audit.estimated_total_divines, 2),
                    target_value=targets.max_build_budget_divines,
                    deficit_ratio=min(1.0, (econ_audit.estimated_total_divines - targets.max_build_budget_divines) / max(targets.max_build_budget_divines, 1.0)),
                    target_stage=BuildStage.RARE_GEAR if not econ_audit.over_budget_uniques else BuildStage.UNIQUE_GEAR,
                    repair_tag="rare_budget",
                )
            )

        if targets.require_realistic_gear and gear_audit.get("overall_status") == "unrealistic_mirror" and not econ_audit.forbidden_combo_slots:
            diagnoses.append(
                DiagnosisItem(
                    code="UNREALISTIC_GEAR",
                    severity=DiagnosisSeverity.HARD_FAIL,
                    message=f"Gear realism audit flagged unrealistic_mirror (score={gear_audit.get('realism_score')}, violations={gear_audit.get('violation_count')})",
                    current_value=float(gear_audit.get("realism_score", 0.0)),
                    target_value=75.0,
                    deficit_ratio=0.8,
                    target_stage=BuildStage.RARE_GEAR,
                    repair_tag="gear_realism",
                )
            )

        if eff_dps < targets.min_full_dps:
            diagnoses.append(
                DiagnosisItem(
                    code="DPS_BELOW_FLOOR",
                    severity=DiagnosisSeverity.HARD_FAIL,
                    message=f"Full DPS {eff_dps:,.0f} is below hard floor {targets.min_full_dps:,.0f}",
                    current_value=round(eff_dps, 0),
                    target_value=targets.min_full_dps,
                    deficit_ratio=(targets.min_full_dps - eff_dps) / max(targets.min_full_dps, 1.0),
                    target_stage=BuildStage.RARE_GEAR,
                    repair_tag="dps_deficit",
                )
            )

        if total_ehp < targets.min_ehp:
            diagnoses.append(
                DiagnosisItem(
                    code="EHP_BELOW_FLOOR",
                    severity=DiagnosisSeverity.HARD_FAIL,
                    message=f"Total EHP {total_ehp:,.0f} is below floor {targets.min_ehp:,.0f}",
                    current_value=round(total_ehp, 0),
                    target_value=targets.min_ehp,
                    deficit_ratio=(targets.min_ehp - total_ehp) / max(targets.min_ehp, 1.0),
                    target_stage=BuildStage.RARE_GEAR,
                    repair_tag="ehp_deficit",
                )
            )

        if phys_mh < targets.min_phys_max_hit:
            diagnoses.append(
                DiagnosisItem(
                    code="PHYS_MAX_HIT_BELOW_FLOOR",
                    severity=DiagnosisSeverity.HARD_FAIL,
                    message=f"Phys Max Hit {phys_mh:,.0f} is below floor {targets.min_phys_max_hit:,.0f}",
                    current_value=round(phys_mh, 0),
                    target_value=targets.min_phys_max_hit,
                    deficit_ratio=(targets.min_phys_max_hit - phys_mh) / max(targets.min_phys_max_hit, 1.0),
                    target_stage=BuildStage.RARE_GEAR,
                    repair_tag="phys_max_hit",
                )
            )

        if ele_mh < targets.min_ele_max_hit:
            diagnoses.append(
                DiagnosisItem(
                    code="ELE_MAX_HIT_BELOW_FLOOR",
                    severity=DiagnosisSeverity.HARD_FAIL,
                    message=f"Ele Max Hit {ele_mh:,.0f} is below floor {targets.min_ele_max_hit:,.0f}",
                    current_value=round(ele_mh, 0),
                    target_value=targets.min_ele_max_hit,
                    deficit_ratio=(targets.min_ele_max_hit - ele_mh) / max(targets.min_ele_max_hit, 1.0),
                    target_stage=BuildStage.RARE_GEAR,
                    repair_tag="ehp_deficit",
                )
            )

        # --- SOFT WEIGHTED TARGETS (trigger optimization backtracks until satisfied or budget hit) ---
        if eff_dps < targets.target_full_dps:
            diagnoses.append(
                DiagnosisItem(
                    code="DPS_BELOW_TARGET",
                    severity=DiagnosisSeverity.SOFT_TARGET,
                    message=f"Full DPS {eff_dps:,.0f} below target sweet spot {targets.target_full_dps:,.0f}",
                    current_value=round(eff_dps, 0),
                    target_value=targets.target_full_dps,
                    deficit_ratio=(targets.target_full_dps - eff_dps) / max(targets.target_full_dps, 1.0),
                    target_stage=BuildStage.SKILLS,
                    repair_tag="dps_deficit",
                )
            )

        if float(tb["defense_score"]) < targets.min_defense_score:
            diagnoses.append(
                DiagnosisItem(
                    code="DEFENSE_SCORE_LOW",
                    severity=DiagnosisSeverity.SOFT_TARGET,
                    message=f"Defense score {tb['defense_score']} below target {targets.min_defense_score}",
                    current_value=float(tb["defense_score"]),
                    target_value=targets.min_defense_score,
                    deficit_ratio=(targets.min_defense_score - float(tb["defense_score"])) / 100.0,
                    target_stage=BuildStage.PASSIVE_TREE,
                    repair_tag="ehp_deficit",
                )
            )

        tree_eff = float(tree_audit.get("tree_efficiency_score", 100.0) or 100.0)
        attr_ratio = float(tree_audit.get("attribute_travel_ratio", 0.0) or 0.0)
        if tree_eff < 72.0 or attr_ratio > 0.25:
            diagnoses.append(
                DiagnosisItem(
                    code="TREE_EFFICIENCY_LOW",
                    severity=DiagnosisSeverity.SOFT_TARGET,
                    message=f"Passive tree efficiency is {tree_eff:.1f}/100 (Attribute-highway ratio {attr_ratio * 100:.1f}%) — tighten routing via PassiveTreeOptimizer",
                    current_value=tree_eff,
                    target_value=80.0,
                    deficit_ratio=max(0.0, (80.0 - tree_eff) / 80.0),
                    target_stage=BuildStage.PASSIVE_TREE,
                    repair_tag="tree_efficiency",
                )
            )

        if float(tb["dps_score"]) < targets.min_dps_score:
            diagnoses.append(
                DiagnosisItem(
                    code="DPS_SCORE_LOW",
                    severity=DiagnosisSeverity.SOFT_TARGET,
                    message=f"DPS score {tb['dps_score']} below target {targets.min_dps_score}",
                    current_value=float(tb["dps_score"]),
                    target_value=targets.min_dps_score,
                    deficit_ratio=(targets.min_dps_score - float(tb["dps_score"])) / 100.0,
                    target_stage=BuildStage.RARE_GEAR,
                    repair_tag="dps_deficit",
                )
            )

        if float(comfort["overall_triad_score"]) < targets.min_triad_score:
            diagnoses.append(
                DiagnosisItem(
                    code="TRIAD_SCORE_LOW",
                    severity=DiagnosisSeverity.SOFT_TARGET,
                    message=f"Overall Triad score {comfort['overall_triad_score']} below target {targets.min_triad_score}",
                    current_value=float(comfort["overall_triad_score"]),
                    target_value=targets.min_triad_score,
                    deficit_ratio=(targets.min_triad_score - float(comfort["overall_triad_score"])) / 100.0,
                    target_stage=BuildStage.PASSIVE_TREE if float(tb["defense_score"]) < float(tb["dps_score"]) else BuildStage.RARE_GEAR,
                    repair_tag="ehp_deficit" if float(tb["defense_score"]) < float(tb["dps_score"]) else "dps_deficit",
                )
            )

        # Sort diagnoses: Structural HARD_FAIL (tier 0) -> Scaling Floor HARD_FAIL (tier 1) -> SOFT_TARGET (tier 2)
        scaling_floor_codes = {
            "DPS_BELOW_FLOOR",
            "EHP_BELOW_FLOOR",
            "PHYS_MAX_HIT_BELOW_FLOOR",
            "ELE_MAX_HIT_BELOW_FLOOR",
        }

        def _diag_sort_key(d: DiagnosisItem) -> tuple[int, float]:
            if d.severity == DiagnosisSeverity.HARD_FAIL:
                tier = 1 if d.code in scaling_floor_codes else 0
            else:
                tier = 2
            return (tier, -d.deficit_ratio)

        diagnoses.sort(key=_diag_sort_key)

        hard_fails = [d for d in diagnoses if d.severity == DiagnosisSeverity.HARD_FAIL]
        triad_val = float(comfort["overall_triad_score"])
        cheap_rew = min(targets.cheap_combo_reward_cap, float(econ_audit.cheap_combo_reward))
        # Value-adjusted score rewards cost discipline & cheap strong combos while preserving Triad dominance
        econ_term = targets.economy_weight * ((econ_audit.economy_score - 70.0) * 0.25)
        value_adj = round(max(0.0, min(110.0, triad_val + econ_term + cheap_rew)), 2)

        return EvaluationResult(
            passed_hard_gates=(len(hard_fails) == 0),
            passed_all_targets=(len(diagnoses) == 0),
            triad_score=triad_val,
            dps_score=float(tb["dps_score"]),
            defense_score=float(tb["defense_score"]),
            comfort_score=float(tb["comfort_score"]),
            full_dps=full_dps,
            combined_dps=combined_dps,
            total_ehp=total_ehp,
            phys_max_hit=phys_mh,
            ele_max_hit=ele_mh,
            chaos_max_hit=chaos_mh,
            uniques_equipped=uniques_equipped,
            legacy_uniques=legacy_uniques,
            diagnoses=diagnoses,
            invariants=inv,
            defense_architecture=comfort["defense_architecture"],
            skill_audit=skill_audit,
            gear_audit=gear_audit,
            tree_audit=tree_audit,
            estimated_total_divines=econ_audit.estimated_total_divines,
            total_price_weight=econ_audit.total_price_weight,
            budget_cap_divines=econ_audit.budget_cap_divines,
            economy_score=econ_audit.economy_score,
            cheap_combo_reward=cheap_rew,
            value_adjusted_score=value_adj,
            economy_audit=econ_audit.to_compact_dict(),
        )
