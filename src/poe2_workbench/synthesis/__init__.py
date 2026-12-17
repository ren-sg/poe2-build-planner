"""First-principles PoE2 Build Synthesis State Machine package."""

from poe2_workbench.synthesis.archetypes import ArchetypeCatalog
from poe2_workbench.synthesis.evaluator import WeightedBuildEvaluator
from poe2_workbench.synthesis.models import (
    BenchmarkReference,
    BuildBlueprint,
    BuildStage,
    BuildTargets,
    DiagnosisItem,
    DiagnosisSeverity,
    EvaluationResult,
    StageRepairOption,
    StageSnapshot,
    SynthesisResult,
    TransitionRecord,
)
from poe2_workbench.synthesis.repairs import RepairOutcome, StageRepairEngine
from poe2_workbench.synthesis.state_machine import BuildStateMachine

__all__ = [
    "ArchetypeCatalog",
    "BenchmarkReference",
    "BuildBlueprint",
    "BuildStage",
    "BuildStateMachine",
    "BuildTargets",
    "DiagnosisItem",
    "DiagnosisSeverity",
    "EvaluationResult",
    "RepairOutcome",
    "StageRepairEngine",
    "StageRepairOption",
    "StageSnapshot",
    "SynthesisResult",
    "TransitionRecord",
    "WeightedBuildEvaluator",
]
