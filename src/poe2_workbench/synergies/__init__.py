"""SynergyLab package: lightweight PoB2 Benchmark Rigs, Qdrant `poe2_synergies` store, and closed-loop revalidation."""

from poe2_workbench.synergies.lab import SynergyLab
from poe2_workbench.synergies.rigs import BenchmarkRig, BenchmarkRigCatalog
from poe2_workbench.synergies.store import SynergyKnowledgeStore, SynergyRecord

__all__ = [
    "BenchmarkRig",
    "BenchmarkRigCatalog",
    "SynergyKnowledgeStore",
    "SynergyLab",
    "SynergyRecord",
]
