"""Qdrant Practice Memory & Quality Gate for Verified Gear <-> Passive Tree Strategies."""

from __future__ import annotations

import hashlib
import sqlite3
from pathlib import Path
from typing import Any

from poe2_workbench.hypotheses.dynamic_weights import DynamicBuildWeightProfile
from poe2_workbench.search.collections import QdrantKnowledgeStore, RepairPatternRecord


class TreePracticeMemory:
    """Recalls verified PASSIVE_TREE practices with novelty decay and persists ONLY invariant-clean trees."""

    def __init__(self, knowledge_store: QdrantKnowledgeStore | None, db_path: Path) -> None:
        self.knowledge_store = knowledge_store
        self.db_path = db_path

    def current_pob2_commit(self) -> str:
        try:
            con = sqlite3.connect(str(self.db_path))
            row = con.execute("SELECT value FROM meta WHERE key = 'pob2_commit'").fetchone()
            con.close()
            return str(row[0]) if row else ""
        except Exception:
            return ""

    def recall(
        self,
        profile: DynamicBuildWeightProfile,
    ) -> tuple[list[dict[str, Any]], dict[str, int], set[str]]:
        if self.knowledge_store is None:
            return [], {}, set()
        try:
            gear_q = " ".join(profile.gear_synergy_tags[:4])
            hits = self.knowledge_store.query_repair_patterns(
                f"tree practice {profile.archetype_signature} {' '.join(profile.primary_elements)} {gear_q}",
                target_stage="PASSIVE_TREE",
                current_commit=self.current_pob2_commit() or None,
                diversify=True,
                limit=5,
            )
            usage_by_notable: dict[str, int] = {}
            hint_notables: set[str] = set()
            for h in hits:
                u = max(1, int(h.get("usage_count", 0) or 0) + 1)
                for tag in h.get("tags") or []:
                    t = str(tag)
                    if t.startswith("notable:"):
                        name = t[8:].strip()
                        if name:
                            hint_notables.add(name)
                            low = name.lower()
                            usage_by_notable[low] = usage_by_notable.get(low, 0) + u
            return hits, usage_by_notable, hint_notables
        except Exception:
            return [], {}, set()

    def record_if_clean(
        self,
        profile: DynamicBuildWeightProfile,
        after_audit: dict[str, Any],
        dps_pct: float,
        ehp_pct: float,
        eff_delta: float,
    ) -> str | None:
        """Persist ONLY high-quality, clean, invariant-passing tree+gear practices (deterministic ID -> zero spam)."""
        if self.knowledge_store is None:
            return None
        after_eff = float(after_audit.get("live_efficiency_score", 0.0))
        topo = after_audit.get("topology") or {}
        if (
            after_eff < 86.0
            or int(after_audit.get("dead_weight_count", 1)) > 0
            or int(after_audit.get("off_archetype_count", 1)) > 0
            or int(topo.get("dead_end_points", 1)) > 0
            or int(topo.get("redundant_cycle_points", 1)) > 0
            or not bool(topo.get("attributes_ok", True))
        ):
            return None
        try:
            gear_key = "+".join(sorted(profile.gear_synergy_tags)) or "std_rares"
            gear_hash = hashlib.sha1(gear_key.encode("utf-8")).hexdigest()[:8]
            top_notables = [
                str(b["name"]).split(" [")[0]
                for b in (after_audit.get("highest_roi_branches") or [])[:6]
                if not str(b.get("name", "")).startswith("Peninsula[")
            ]
            tags = [
                "tree_practice",
                profile.archetype_signature,
                *profile.gear_synergy_tags[:4],
                *[f"notable:{n}" for n in top_notables[:6]],
            ]
            summary_action = (
                f"Verified tree+gear practice ({profile.archetype_signature}, gear={gear_key}): "
                f"eff={after_eff:.1f}/100, attr_ratio={topo.get('attribute_travel_ratio', 0):.2f}; "
                f"core clusters={', '.join(top_notables[:6])}"
            )
            rec = RepairPatternRecord(
                pattern_id=f"tree_practice:{profile.archetype_signature}:{gear_hash}",
                deficit_kind="tree_efficiency",
                target_stage="PASSIVE_TREE",
                archetype=profile.archetype_signature,
                symptom=f"Context-aware passive tree & gear synergy for {profile.archetype_signature} ({gear_key})",
                action_summary=summary_action,
                source="verified_tree_practice",
                pob2_commit=self.current_pob2_commit(),
                delta_dps_pct=round(max(0.0, dps_pct), 2),
                delta_ehp_pct=round(max(0.0, ehp_pct), 2),
                delta_triad=round(max(0.0, eff_delta), 2),
                tags=tags,
            )
            return self.knowledge_store.upsert_repair_pattern(rec)
        except Exception:
            return None
