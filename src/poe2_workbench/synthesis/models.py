"""Typed models for the PoE2 Build Synthesis State Machine."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field


class BuildStage(str, Enum):
    """Discrete stages of the first-principles PoE2 build synthesis state machine."""

    INIT = "INIT"
    CONCEPT = "CONCEPT"
    SKILLS = "SKILLS"
    PASSIVE_TREE = "PASSIVE_TREE"
    UNIQUE_GEAR = "UNIQUE_GEAR"
    RARE_GEAR = "RARE_GEAR"
    GEAR = "GEAR"  # Deprecated alias preserved for backwards compatibility with legacy blueprints
    BUFFS_CONFIG = "BUFFS_CONFIG"
    EVALUATE = "EVALUATE"
    BACKTRACK = "BACKTRACK"
    FINALIZE = "FINALIZE"


class DiagnosisSeverity(str, Enum):
    HARD_FAIL = "HARD_FAIL"
    SOFT_TARGET = "SOFT_TARGET"


class BuildTargets(BaseModel):
    """Configurable weighted targets and hard guardrails for final build acceptance."""

    stage_preset: str = Field(default="endgame", description="budget | comfort | endgame")
    min_full_dps: float = Field(default=1_000_000.0, ge=0.0, description="Hard floor for Full/Combined DPS")
    target_full_dps: float = Field(default=5_500_000.0, ge=10_000.0, description="Target endgame DPS sweet spot (5-6M+)")
    min_ehp: float = Field(default=25_000.0, ge=0.0)
    target_ehp: float = Field(default=50_000.0, ge=1_000.0)
    min_phys_max_hit: float = Field(default=8_000.0, ge=0.0)
    target_phys_max_hit: float = Field(default=14_000.0, ge=1_000.0)
    min_ele_max_hit: float = Field(default=25_000.0, ge=0.0)
    target_ele_max_hit: float = Field(default=45_000.0, ge=1_000.0)
    min_chaos_max_hit: float = Field(default=8_000.0, ge=0.0)
    min_ele_res: float = Field(default=75.0)
    require_chaos_res: bool = Field(default=True, description="Whether Chaos Res is a hard gate (optional on budget/comfort, 50%+ endgame)")
    min_chaos_res: float = Field(default=50.0)
    target_chaos_res: float = Field(default=60.0)
    min_triad_score: float = Field(default=78.0, ge=0.0, le=100.0)
    min_dps_score: float = Field(default=72.0, ge=0.0, le=100.0)
    min_defense_score: float = Field(default=70.0, ge=0.0, le=100.0)
    min_comfort_score: float = Field(default=70.0, ge=0.0, le=100.0)
    max_active_buttons: int = Field(default=4, ge=1, le=8)
    max_unique_items: int = Field(default=3, ge=0, le=10, description="Cap on unique slots (avoid full-unique builds)")
    require_obtainable_uniques: bool = Field(default=True, description="Reject 'No longer obtainable' legacy uniques")
    require_valid_skills: bool = Field(default=True)
    require_clean_tree: bool = Field(default=True)
    require_mana_sustain: bool = Field(default=True)
    require_non_negative_life_regen: bool = Field(default=True)
    require_realistic_gear: bool = Field(default=True)
    # Economy, continuous price_weight, value trade-off & configurable combo-search controls
    max_build_budget_divines: float = Field(default=150.0, ge=0.5, description="Total build Divine cap (budget=10, comfort=25, endgame=150)")
    max_single_item_divines: float = Field(default=40.0, ge=0.1)
    max_unique_price_divines: float = Field(default=45.0, ge=0.1)
    economy_weight: float = Field(default=0.15, ge=0.0, le=1.0)
    max_triad_concession: float = Field(default=2.5, ge=0.0, le=15.0, description="Max Triad dip allowed when compensated by cheaper/realistic gear")
    cheap_combo_reward_cap: float = Field(default=6.0, ge=0.0, le=20.0)
    combo_search_passes_per_iter: int = Field(default=1, ge=1, le=5, description="Guaranteed combo+price discovery passes per iteration")
    max_combo_candidates_per_pass: int = Field(default=6, ge=1, le=20)
    live_trade_mode: str = Field(default="cache_only", description="off | cache_only | guarded_live")
    max_live_trade_queries: int = Field(default=3, ge=0, le=10)
    league: str = Field(default="auto")
    defense_pool_mode: str = Field(default="auto_no_hybrid", description="auto_no_hybrid | pure_life | pure_es | hybrid")
    triad_weights: dict[str, float] = Field(
        default_factory=lambda: {"dps": 0.35, "defense": 0.35, "comfort": 0.30}
    )

    @classmethod
    def for_stage(cls, stage: str = "endgame", **overrides: Any) -> BuildTargets:
        st = stage.strip().lower()
        presets: dict[str, dict[str, Any]] = {
            "budget": {
                "stage_preset": "budget",
                "min_full_dps": 150_000.0,
                "target_full_dps": 500_000.0,
                "min_ehp": 15_000.0,
                "target_ehp": 25_000.0,
                "min_phys_max_hit": 5_500.0,
                "target_phys_max_hit": 8_000.0,
                "min_ele_max_hit": 16_000.0,
                "target_ele_max_hit": 24_000.0,
                "min_chaos_max_hit": 4_500.0,
                "require_chaos_res": False,
                "min_chaos_res": 0.0,
                "target_chaos_res": 0.0,
                "min_triad_score": 70.0,
                "min_dps_score": 65.0,
                "min_defense_score": 65.0,
                "min_comfort_score": 65.0,
                "max_unique_items": 2,
                "max_build_budget_divines": 10.0,
                "max_single_item_divines": 2.5,
                "max_unique_price_divines": 2.5,
            },
            "comfort": {
                "stage_preset": "comfort",
                "min_full_dps": 500_000.0,
                "target_full_dps": 2_000_000.0,
                "min_ehp": 20_000.0,
                "target_ehp": 38_000.0,
                "min_phys_max_hit": 7_000.0,
                "target_phys_max_hit": 11_000.0,
                "min_ele_max_hit": 20_000.0,
                "target_ele_max_hit": 35_000.0,
                "min_chaos_max_hit": 6_500.0,
                "require_chaos_res": False,
                "min_chaos_res": 0.0,
                "target_chaos_res": 15.0,
                "min_triad_score": 74.0,
                "min_dps_score": 70.0,
                "min_defense_score": 68.0,
                "min_comfort_score": 68.0,
                "max_unique_items": 3,
                "max_build_budget_divines": 25.0,
                "max_single_item_divines": 6.0,
                "max_unique_price_divines": 6.0,
            },
            "endgame": {
                "stage_preset": "endgame",
                "min_full_dps": 1_000_000.0,
                "target_full_dps": 5_500_000.0,
                "min_ehp": 25_000.0,
                "target_ehp": 50_000.0,
                "min_phys_max_hit": 8_000.0,
                "target_phys_max_hit": 14_000.0,
                "min_ele_max_hit": 25_000.0,
                "target_ele_max_hit": 45_000.0,
                "min_chaos_max_hit": 8_500.0,
                "require_chaos_res": True,
                "min_chaos_res": 50.0,
                "target_chaos_res": 60.0,
                "min_triad_score": 78.0,
                "min_dps_score": 72.0,
                "min_defense_score": 70.0,
                "min_comfort_score": 70.0,
                "max_unique_items": 3,
                "max_build_budget_divines": 150.0,
                "max_single_item_divines": 40.0,
                "max_unique_price_divines": 45.0,
            },
        }
        base = dict(presets.get(st, presets["endgame"]))
        from poe2_workbench.config import load_project_settings

        root_cfg = load_project_settings()
        if root_cfg:
            bd = root_cfg.get("build_defaults") or {}
            if isinstance(bd.get("triad_weights"), dict):
                base["triad_weights"] = {k: float(v) for k, v in bd["triad_weights"].items()}
            if bd.get("max_active_buttons") is not None:
                base["max_active_buttons"] = int(bd["max_active_buttons"])
            max_u = bd.get("max_unique_items")
            if isinstance(max_u, dict) and st in max_u:
                base["max_unique_items"] = int(max_u[st])
            sb = (root_cfg.get("stage_budgets") or {}).get(st) or {}
            if sb:
                if sb.get("max_build_div") is not None:
                    base["max_build_budget_divines"] = float(sb["max_build_div"])
                if sb.get("max_single_item_div") is not None:
                    base["max_single_item_divines"] = float(sb["max_single_item_div"])
                if sb.get("max_unique_div") is not None:
                    base["max_unique_price_divines"] = float(sb["max_unique_div"])
                if sb.get("require_chaos_res") is not None:
                    base["require_chaos_res"] = bool(sb["require_chaos_res"])
                if sb.get("min_chaos_res") is not None:
                    base["min_chaos_res"] = float(sb["min_chaos_res"])
                if sb.get("target_chaos_res") is not None:
                    base["target_chaos_res"] = float(sb["target_chaos_res"])
            lg = root_cfg.get("league") or {}
            if lg.get("active"):
                base["league"] = str(lg["active"])
            syn = root_cfg.get("synthesis") or {}
            if syn.get("max_triad_concession") is not None:
                base["max_triad_concession"] = float(syn["max_triad_concession"])
            if syn.get("combo_search_passes_per_iter") is not None:
                base["combo_search_passes_per_iter"] = int(syn["combo_search_passes_per_iter"])
            dpol = root_cfg.get("defense_policy") or {}
            if dpol.get("pool_mode"):
                base["defense_pool_mode"] = str(dpol["pool_mode"])

        for k, v in overrides.items():
            if v is not None:
                base[k] = v
        return cls(**base)


@dataclass
class DiagnosisItem:
    code: str
    severity: DiagnosisSeverity
    message: str
    current_value: float | str | bool
    target_value: float | str | bool
    deficit_ratio: float
    target_stage: BuildStage
    repair_tag: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "severity": self.severity.value,
            "message": self.message,
            "current": self.current_value,
            "target": self.target_value,
            "deficit_ratio": round(self.deficit_ratio, 3),
            "target_stage": self.target_stage.value,
            "repair_tag": self.repair_tag,
        }


@dataclass
class EvaluationResult:
    passed_hard_gates: bool
    passed_all_targets: bool
    triad_score: float
    dps_score: float
    defense_score: float
    comfort_score: float
    full_dps: float
    combined_dps: float
    total_ehp: float
    phys_max_hit: float
    ele_max_hit: float
    chaos_max_hit: float
    uniques_equipped: list[dict[str, Any]]
    legacy_uniques: list[str]
    diagnoses: list[DiagnosisItem]
    invariants: dict[str, Any]
    defense_architecture: dict[str, Any]
    skill_audit: dict[str, Any]
    gear_audit: dict[str, Any]
    tree_audit: dict[str, Any]
    estimated_total_divines: float = 0.0
    total_price_weight: float = 0.0
    budget_cap_divines: float = 150.0
    economy_score: float = 100.0
    cheap_combo_reward: float = 0.0
    value_adjusted_score: float = 0.0
    economy_audit: dict[str, Any] = field(default_factory=dict)

    @property
    def hard_fail_count(self) -> int:
        return sum(1 for d in self.diagnoses if d.severity == DiagnosisSeverity.HARD_FAIL)

    @property
    def objective_rank(self) -> tuple[int, int, float, float]:
        """Lexicographic ranking: fewer hard fails > targets met > Value-Adjusted Score > Triad."""
        vas = self.value_adjusted_score if self.value_adjusted_score > 0 else self.triad_score
        return (
            -self.hard_fail_count,
            1 if self.passed_all_targets else 0,
            round(vas, 2),
            round(self.triad_score, 2),
        )

    def to_compact_dict(self) -> dict[str, Any]:
        return {
            "passed_hard_gates": self.passed_hard_gates,
            "passed_all_targets": self.passed_all_targets,
            "hard_fail_count": self.hard_fail_count,
            "triad_score": self.triad_score,
            "value_adjusted_score": round(self.value_adjusted_score or self.triad_score, 2),
            "economy_score": round(self.economy_score, 1),
            "cheap_combo_reward": round(self.cheap_combo_reward, 2),
            "estimated_total_divines": round(self.estimated_total_divines, 3),
            "total_price_weight": round(self.total_price_weight, 3),
            "budget_cap_divines": round(self.budget_cap_divines, 2),
            "dps_score": self.dps_score,
            "defense_score": self.defense_score,
            "comfort_score": self.comfort_score,
            "full_dps": round(self.full_dps, 1),
            "combined_dps": round(self.combined_dps, 1),
            "total_ehp": round(self.total_ehp, 1),
            "phys_max_hit": round(self.phys_max_hit, 1),
            "ele_max_hit": round(self.ele_max_hit, 1),
            "chaos_max_hit": round(self.chaos_max_hit, 1),
            "uniques_count": len(self.uniques_equipped),
            "uniques": [u.get("name") for u in self.uniques_equipped],
            "legacy_uniques": self.legacy_uniques,
            "diagnoses": [d.to_dict() for d in self.diagnoses],
            "economy_audit": self.economy_audit,
        }


@dataclass
class StageSnapshot:
    iteration: int
    stage: BuildStage
    xml: str
    scorecard: dict[str, Any]
    evaluation: EvaluationResult | None = None
    note: str = ""


@dataclass
class TransitionRecord:
    iteration: int
    from_stage: BuildStage
    to_stage: BuildStage
    reason: str
    repair_applied: str = ""
    triad_before: float = 0.0
    triad_after: float = 0.0
    dps_before: float = 0.0
    dps_after: float = 0.0
    ehp_before: float = 0.0
    ehp_after: float = 0.0
    cost_div_before: float = 0.0
    cost_div_after: float = 0.0
    combo_pass_summary: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "iteration": self.iteration,
            "from": self.from_stage.value,
            "to": self.to_stage.value,
            "reason": self.reason,
            "repair_applied": self.repair_applied,
            "triad_before": round(self.triad_before, 1),
            "triad_after": round(self.triad_after, 1),
            "dps_before": round(self.dps_before, 0),
            "dps_after": round(self.dps_after, 0),
            "ehp_before": round(self.ehp_before, 0),
            "ehp_after": round(self.ehp_after, 0),
            "cost_div_before": round(self.cost_div_before, 2),
            "cost_div_after": round(self.cost_div_after, 2),
            "combo_pass_summary": self.combo_pass_summary,
        }


@dataclass
class StageRepairOption:
    """Declarative repair mutation available when backtracking to a specific BuildStage."""

    name: str
    stage: BuildStage
    repair_tags: list[str]
    ops: list[dict[str, Any]]
    description: str = ""


@dataclass
class BenchmarkReference:
    """Optional calibration benchmark (e.g. extracted from poe.ninja or prior verified run)."""

    label: str
    source_url: str = ""
    full_dps: float = 0.0
    total_ehp: float = 0.0
    phys_max_hit: float = 0.0
    triad_score: float = 0.0
    uniques: list[str] = field(default_factory=list)
    notes: str = ""


@dataclass
class BuildBlueprint:
    """Declarative first-principles build specification consumed by BuildStateMachine."""

    name: str
    archetype: str
    class_name: str
    ascendancy_name: str
    level: int = 92
    quest_choices: dict[str, str] = field(default_factory=dict)
    config_preset: str = "pinnacle_boss"
    config_values: dict[str, Any] = field(default_factory=dict)
    main_skill_op: dict[str, Any] = field(default_factory=dict)
    secondary_skill_ops: list[dict[str, Any]] = field(default_factory=list)
    buff_skill_ops: list[dict[str, Any]] = field(default_factory=list)
    support_sweep_pool: list[str] = field(default_factory=list)
    tree_start: str = ""
    tree_targets: list[str] = field(default_factory=list)
    ascendancy_nodes: list[str] = field(default_factory=list)
    attribute_cycle: list[str] = field(default_factory=lambda: ["Dexterity", "Intelligence", "Strength"])
    gear_ops: list[dict[str, Any]] = field(default_factory=list)
    jewel_ops: list[dict[str, Any]] = field(default_factory=list)
    unique_candidates: list[dict[str, Any]] = field(default_factory=list)
    repair_options: list[StageRepairOption] = field(default_factory=list)
    benchmark: BenchmarkReference | None = None
    notes: str = ""


@dataclass
class SynthesisResult:
    run_id: str
    build_name: str
    archetype: str
    status: str  # CONVERGED | BEST_EFFORT_BUDGET_EXHAUSTED | BEST_EFFORT_STAGNATED
    session_id: str
    iterations: int
    backtracks_count: int
    final_evaluation: EvaluationResult
    transitions: list[TransitionRecord]
    qdrant_hints_used: list[str] = field(default_factory=list)
    benchmark_comparison: dict[str, Any] | None = None
    exported_files: dict[str, Any] = field(default_factory=dict)
    report_markdown: str = ""

    def to_compact_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "build_name": self.build_name,
            "archetype": self.archetype,
            "status": self.status,
            "session_id": self.session_id,
            "iterations": self.iterations,
            "backtracks_count": self.backtracks_count,
            "evaluation": self.final_evaluation.to_compact_dict(),
            "transitions": [t.to_dict() for t in self.transitions],
            "qdrant_hints_used": self.qdrant_hints_used[:10],
            "benchmark_comparison": self.benchmark_comparison,
            "exported_files": self.exported_files,
        }
