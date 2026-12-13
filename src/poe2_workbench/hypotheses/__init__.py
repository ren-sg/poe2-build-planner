"""Isolated, toggleable Hypothesis Lab for testing PoE2 build ideas, tree pivots, and unique experiments."""

from poe2_workbench.hypotheses.registry import HypothesisRegistry
from poe2_workbench.hypotheses.tree_alternatives import GOAL_PATTERNS, find_alternative_nodes
from poe2_workbench.hypotheses.unique_experiments import FOCUS_PROFILES, find_unique_candidates

__all__ = [
    "FOCUS_PROFILES",
    "GOAL_PATTERNS",
    "HypothesisRegistry",
    "find_alternative_nodes",
    "find_unique_candidates",
]
