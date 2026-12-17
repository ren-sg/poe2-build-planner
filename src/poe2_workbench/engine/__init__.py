"""Headless PoB2 LuaJIT worker pool, stateful build sessions, realism auditing, and Comfort/Defense scoring."""

from poe2_workbench.engine.affix_catalog import AffixCatalog, AffixTier
from poe2_workbench.engine.comfort import BuildComfortEvaluator, evaluate_build_comfort_and_invariants
from poe2_workbench.engine.gear_realism import GearRealismAuditor
from poe2_workbench.engine.importers import BuildImporter, PoB2ShareCodeCodec
from poe2_workbench.engine.sessions import BuildSession, BuildSessionManager, compute_scorecard_delta
from poe2_workbench.engine.worker_pool import PoB2WorkerPool

__all__ = [
    "AffixCatalog",
    "AffixTier",
    "BuildComfortEvaluator",
    "BuildImporter",
    "BuildSession",
    "BuildSessionManager",
    "GearRealismAuditor",
    "PoB2ShareCodeCodec",
    "PoB2WorkerPool",
    "compute_scorecard_delta",
    "evaluate_build_comfort_and_invariants",
]
