"""Dedicated Qdrant collections for Build State Machine checkpoints, repair patterns, and gear/price combos.

Collections managed:
- `poe2_build_states`: Semantic index of verified FSM stage checkpoints & completed builds for instant recall/branching.
- `poe2_repair_patterns`: Semantic index of verified repair strategies & poe.ninja calibration heuristics for fast backtracking.
- `poe2_gear_combos`: Semantic index of priced rare affix combinations & cheap high-ROI unique/rare slot setups.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from qdrant_client import QdrantClient
from qdrant_client.http import models as qm

from poe2_workbench.config import Settings, get_settings
from poe2_workbench.search.embeddings import EmbeddingClient


@dataclass
class BuildStateRecord:
    state_id: str
    run_id: str
    build_name: str
    archetype: str
    stage: str
    stage_preset: str
    class_name: str
    ascendancy_name: str
    main_skill: str
    triad_score: float
    dps_score: float
    defense_score: float
    comfort_score: float
    full_dps: float
    total_ehp: float
    phys_max_hit: float
    passed_hard_gates: bool
    unique_count: int = 0
    uniques: list[str] = field(default_factory=list)
    weaknesses: list[str] = field(default_factory=list)
    ops_snapshot: list[dict[str, Any]] = field(default_factory=list)
    notes: str = ""

    def to_embedding_text(self) -> str:
        return (
            f"[BuildState | {self.stage} | {self.stage_preset}] {self.build_name} ({self.archetype})\n"
            f"Class: {self.class_name} / {self.ascendancy_name} | Main Skill: {self.main_skill}\n"
            f"Metrics: Triad={self.triad_score:.1f} DPS={self.full_dps:,.0f} EHP={self.total_ehp:,.0f} "
            f"PhysMaxHit={self.phys_max_hit:,.0f} GatesOK={self.passed_hard_gates}\n"
            f"Uniques ({self.unique_count}): {', '.join(self.uniques) or 'None'}\n"
            f"Weaknesses: {', '.join(self.weaknesses) or 'None'}\n"
            f"Notes: {self.notes}"
        )


@dataclass
class RepairPatternRecord:
    pattern_id: str
    deficit_kind: str
    target_stage: str
    archetype: str
    symptom: str
    action_summary: str
    source: str = "first_principles"
    pob2_commit: str = ""
    usage_count: int = 0
    delta_dps_pct: float = 0.0
    delta_ehp_pct: float = 0.0
    delta_triad: float = 0.0
    tags: list[str] = field(default_factory=list)
    ops_hint: list[dict[str, Any]] = field(default_factory=list)

    def to_embedding_text(self) -> str:
        return (
            f"[RepairPattern | {self.deficit_kind} -> {self.target_stage}] {self.archetype}\n"
            f"Symptom: {self.symptom}\n"
            f"Action: {self.action_summary}\n"
            f"Tags: {', '.join(self.tags)}\n"
            f"Observed Gain: DPS {self.delta_dps_pct:+.1f}%, EHP {self.delta_ehp_pct:+.1f}%, Triad {self.delta_triad:+.1f}"
        )


@dataclass
class GearComboRecord:
    """Semantic record of a priced rare affix combo or cheap high-ROI unique/rare slot synergy."""

    combo_id: str
    item_kind: str  # rare_combo | unique_synergy
    slot: str
    base_category: str = ""
    stage_preset: str = "comfort"
    archetype: str = "general"
    league: str = "Standard"
    affix_tags: list[str] = field(default_factory=list)
    mod_lines: list[str] = field(default_factory=list)
    unique_name: str = ""
    estimated_divines: float = 0.0
    price_weight: float = 0.0
    price_source: str = "analytical"
    delta_dps_pct: float = 0.0
    delta_ehp_pct: float = 0.0
    value_per_divine: float = 0.0
    usage_count: int = 0
    pob2_commit: str = ""
    notes: str = ""

    def to_embedding_text(self) -> str:
        header = f"[GearCombo | {self.item_kind} | {self.slot} | {self.stage_preset}] {self.unique_name or self.base_category}"
        return (
            f"{header}\n"
            f"Archetype: {self.archetype} | League: {self.league}\n"
            f"AffixTags: {', '.join(self.affix_tags) or 'None'}\n"
            f"Mods: {' ; '.join(self.mod_lines[:6]) or 'None'}\n"
            f"Cost: {self.estimated_divines:.3f} Div (weight={self.price_weight:.3f}, src={self.price_source})\n"
            f"Impact: DPS {self.delta_dps_pct:+.1f}%, EHP {self.delta_ehp_pct:+.1f}%, Value/Div={self.value_per_divine:.2f}\n"
            f"Notes: {self.notes}"
        )


DEFAULT_REPAIR_PATTERNS: list[RepairPatternRecord] = [
    RepairPatternRecord(
        pattern_id="repair:dps:weapon_and_crit_supports",
        deficit_kind="dps_deficit",
        target_stage="SKILLS",
        archetype="attack_crit",
        symptom="Full DPS below target floor (<1M or <5M endgame) on attack build with sub-optimal support gems",
        action_summary="Sweep compatible More-multiplier support gems (Elemental Focus, Primal Armament, Ambush, Supercritical, Martial Tempo, Heavy Swing) and verify skill level 20 + 20% quality.",
        tags=["dps", "skills", "supports", "attack", "crit"],
    ),
    RepairPatternRecord(
        pattern_id="repair:dps:weapon_upgrade_and_runes",
        deficit_kind="dps_deficit",
        target_stage="GEAR",
        archetype="attack_weapon",
        symptom="Low base weapon DPS or flat damage causing low Combined/Full DPS",
        action_summary="Upgrade Weapon 1 to higher-tier %Physical/Flat Elemental prefixes + Attack Speed + Crit Chance suffixes, 20% quality, and Greater Iron / Storm / Glacial Runes or Soul Core of Ticaba.",
        tags=["dps", "gear", "weapon", "runes", "crit"],
    ),
    RepairPatternRecord(
        pattern_id="repair:dps:offensive_tree_notables",
        deficit_kind="dps_deficit",
        target_stage="PASSIVE_TREE",
        archetype="general",
        symptom="Passive tree over-invested in travel nodes or missing nearby crit/penetration/more-damage notables",
        action_summary="Prune dead-end travel stubs via audit_tree and reallocate into nearby 1-3pt Crit Multiplier, Penetration, Extra Damage, or Attack/Cast Speed notables.",
        tags=["dps", "tree", "notables", "crit", "penetration"],
    ),
    RepairPatternRecord(
        pattern_id="repair:dps:debuff_kit_and_heralds",
        deficit_kind="dps_deficit",
        target_stage="BUFFS_CONFIG",
        archetype="elemental_or_phys",
        symptom="Missing Exposure, Curse, Mark, or Herald/Spirit offensive reservation within 1-4 active buttons",
        action_summary="Add compatible Curse/Mark (Conductivity, Flammability, Hypothermia, Sniper's Mark, Voltaic Mark) or passive Spirit Herald/Combat Frenzy and enable verified combat config flags.",
        tags=["dps", "buffs", "curse", "mark", "exposure", "spirit"],
    ),
    RepairPatternRecord(
        pattern_id="repair:def:phys_max_hit_armour_es",
        deficit_kind="phys_max_hit",
        target_stage="GEAR",
        archetype="general",
        symptom="Physical Max Hit below floor (<8k endgame) or EHP too low against pinnacle slams",
        action_summary="Upgrade Body Armour/Helmet/Shield to high Life + Energy Shield or Armour/Evasion hybrid base with 20% quality, Iron/Body Runes, and Soul Core of Azcapa/Zalatl; consider obtainable defensive unique (e.g. Cloak of Flame for Phys taken as Fire).",
        tags=["defense", "phys_max_hit", "ehp", "armour", "es", "gear"],
    ),
    RepairPatternRecord(
        pattern_id="repair:def:tree_mitigation_and_pool",
        deficit_kind="ehp_deficit",
        target_stage="PASSIVE_TREE",
        archetype="general",
        symptom="Low Total EHP, low Energy Shield/Evasion/Armour pool, or missing defensive layers",
        action_summary="Allocate nearby 1-4pt Energy Shield, Evasion, Deflection, Block, Armour, or +Max Resistance notables and socket defensive rare jewels.",
        tags=["defense", "tree", "ehp", "es", "evasion", "block", "deflection"],
    ),
    RepairPatternRecord(
        pattern_id="repair:def:ele_and_chaos_resists",
        deficit_kind="res_deficit",
        target_stage="GEAR",
        archetype="general",
        symptom="Fire, Cold, or Lightning Resistance below 75% cap or Chaos Resistance negative",
        action_summary="Patch suffixes on Rings, Belt, Boots, Gloves, or socket Desert/Glacial/Storm/Chaos Runes and Soul Cores until all Ele Res >= 75% and Chaos Res >= 0% (35%+ endgame).",
        tags=["defense", "resistance", "chaos_res", "gear", "runes"],
    ),
    RepairPatternRecord(
        pattern_id="repair:sustain:mana_oom",
        deficit_kind="mana_sustain",
        target_stage="GEAR",
        archetype="general",
        symptom="Mana cost per second exceeds boss-viable Mana Regen + Mana Leech",
        action_summary="Add % Physical Damage Leeched as Mana on Ring/Gloves, flat/percent Mana Regen on Amulet/Rings, Inspiration support, or allocate nearby mana_spirit tree notables.",
        tags=["sustain", "mana", "leech", "regen", "gear", "skills"],
    ),
    RepairPatternRecord(
        pattern_id="repair:sustain:spirit_budget",
        deficit_kind="spirit_deficit",
        target_stage="BUFFS_CONFIG",
        archetype="general",
        symptom="Spirit unreserved < 0 (over-reserved persistent buffs)",
        action_summary="Add +Spirit on Body Armour/Amulet/Sceptre or trim lowest-ROI persistent Spirit buff / support reservation multiplier until Spirit unreserved >= 0.",
        tags=["spirit", "buffs", "reservation"],
    ),
    RepairPatternRecord(
        pattern_id="repair:attr:attribute_deficit",
        deficit_kind="attr_deficit",
        target_stage="PASSIVE_TREE",
        archetype="general",
        symptom="STR, DEX, or INT below gem/item attribute requirements",
        action_summary="Switch flexible Attribute travel nodes via attribute_overrides/attribute_cycle or add +All Attributes / specific stat suffix on Amulet/Ring/Belt.",
        tags=["attributes", "tree", "gear", "str", "dex", "int"],
    ),
    RepairPatternRecord(
        pattern_id="repair:gear:unique_cap_and_legacy",
        deficit_kind="unique_policy",
        target_stage="GEAR",
        archetype="general",
        symptom="Too many uniques equipped (>max_unique_items) or unobtainable legacy unique detected",
        action_summary="Replace lowest-impact or legacy unique with a realistic SQLite-backed rare item (fixing resistances, Life/ES, and attributes) while keeping only 1-3 high-impact obtainable uniques.",
        tags=["uniques", "legacy", "gear", "realism"],
    ),
]


class QdrantKnowledgeStore:
    """Manages Qdrant collections for FSM state checkpoints (`poe2_build_states`) & repair patterns (`poe2_repair_patterns`)."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        qdrant_client: QdrantClient | None = None,
        embedding_client: EmbeddingClient | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self._qdrant: QdrantClient | None = qdrant_client
        self._emb: EmbeddingClient | None = embedding_client

    def _get_qdrant(self) -> QdrantClient:
        if self._qdrant is None:
            self._qdrant = QdrantClient(url=self.settings.qdrant_url, timeout=20.0)
        return self._qdrant

    def _get_emb(self) -> EmbeddingClient:
        if self._emb is None:
            self._emb = EmbeddingClient(self.settings, timeout=20.0)
        return self._emb

    def close(self) -> None:
        if self._qdrant is not None:
            self._qdrant.close()
            self._qdrant = None
        if self._emb is not None:
            self._emb.close()
            self._emb = None

    def __enter__(self) -> QdrantKnowledgeStore:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    @staticmethod
    def _point_uuid(namespace_key: str) -> str:
        return str(uuid.uuid5(uuid.NAMESPACE_URL, f"poe2-workbench-fsm:{namespace_key}"))

    def ensure_collections(self, vector_dim: int | None = None) -> dict[str, str]:
        """Ensure both `poe2_build_states` and `poe2_repair_patterns` collections exist with payload indexes."""
        client = self._get_qdrant()
        existing = {c.name for c in client.get_collections().collections}
        dim = vector_dim
        if dim is None:
            vec = self._get_emb().embed_query("poe2 build synthesis state")
            dim = len(vec)

        status: dict[str, str] = {}
        states_col = self.settings.qdrant_states_collection
        if states_col not in existing:
            client.create_collection(
                collection_name=states_col,
                vectors_config=qm.VectorParams(size=dim, distance=qm.Distance.COSINE, on_disk=False),
                hnsw_config=qm.HnswConfigDiff(m=16, ef_construct=128, on_disk=False),
            )
            for fname, fschema in (
                ("run_id", qm.PayloadSchemaType.KEYWORD),
                ("archetype", qm.PayloadSchemaType.KEYWORD),
                ("stage", qm.PayloadSchemaType.KEYWORD),
                ("stage_preset", qm.PayloadSchemaType.KEYWORD),
                ("class_name", qm.PayloadSchemaType.KEYWORD),
                ("passed_hard_gates", qm.PayloadSchemaType.BOOL),
                ("triad_score", qm.PayloadSchemaType.FLOAT),
                ("full_dps", qm.PayloadSchemaType.FLOAT),
            ):
                client.create_payload_index(collection_name=states_col, field_name=fname, field_schema=fschema)
            status[states_col] = "created"
        else:
            status[states_col] = "exists"

        repairs_col = self.settings.qdrant_repairs_collection
        if repairs_col not in existing:
            client.create_collection(
                collection_name=repairs_col,
                vectors_config=qm.VectorParams(size=dim, distance=qm.Distance.COSINE, on_disk=False),
                hnsw_config=qm.HnswConfigDiff(m=16, ef_construct=128, on_disk=False),
            )
            for fname, fschema in (
                ("deficit_kind", qm.PayloadSchemaType.KEYWORD),
                ("target_stage", qm.PayloadSchemaType.KEYWORD),
                ("archetype", qm.PayloadSchemaType.KEYWORD),
                ("source", qm.PayloadSchemaType.KEYWORD),
                ("tags", qm.PayloadSchemaType.KEYWORD),
            ):
                client.create_payload_index(collection_name=repairs_col, field_name=fname, field_schema=fschema)
            status[repairs_col] = "created"
        else:
            status[repairs_col] = "exists"

        combos_col = self.settings.qdrant_gear_combos_collection
        if combos_col not in existing and hasattr(client, "create_collection"):
            client.create_collection(
                collection_name=combos_col,
                vectors_config=qm.VectorParams(size=dim, distance=qm.Distance.COSINE, on_disk=False),
                hnsw_config=qm.HnswConfigDiff(m=16, ef_construct=128, on_disk=False),
            )
            for fname, fschema in (
                ("item_kind", qm.PayloadSchemaType.KEYWORD),
                ("slot", qm.PayloadSchemaType.KEYWORD),
                ("stage_preset", qm.PayloadSchemaType.KEYWORD),
                ("archetype", qm.PayloadSchemaType.KEYWORD),
                ("league", qm.PayloadSchemaType.KEYWORD),
                ("estimated_divines", qm.PayloadSchemaType.FLOAT),
                ("price_weight", qm.PayloadSchemaType.FLOAT),
                ("value_per_divine", qm.PayloadSchemaType.FLOAT),
            ):
                client.create_payload_index(collection_name=combos_col, field_name=fname, field_schema=fschema)
            status[combos_col] = "created"
        else:
            status[combos_col] = "exists"

        syn_col = self.settings.qdrant_synergies_collection
        if syn_col not in existing and hasattr(client, "create_collection"):
            client.create_collection(
                collection_name=syn_col,
                vectors_config=qm.VectorParams(size=dim, distance=qm.Distance.COSINE, on_disk=False),
                hnsw_config=qm.HnswConfigDiff(m=16, ef_construct=128, on_disk=False),
            )
            for fname, fschema in (
                ("synergy_id", qm.PayloadSchemaType.KEYWORD),
                ("role", qm.PayloadSchemaType.KEYWORD),
                ("archetype", qm.PayloadSchemaType.KEYWORD),
                ("rig_name", qm.PayloadSchemaType.KEYWORD),
                ("price_tier", qm.PayloadSchemaType.KEYWORD),
                ("verdict", qm.PayloadSchemaType.KEYWORD),
                ("status", qm.PayloadSchemaType.KEYWORD),
                ("league", qm.PayloadSchemaType.KEYWORD),
                ("pob2_commit", qm.PayloadSchemaType.KEYWORD),
                ("cost_divines", qm.PayloadSchemaType.FLOAT),
                ("synergy_bonus_pct", qm.PayloadSchemaType.FLOAT),
            ):
                client.create_payload_index(collection_name=syn_col, field_name=fname, field_schema=fschema)
            status[syn_col] = "created"
        else:
            status[syn_col] = "exists"

        return status

    def seed_default_repair_patterns(self) -> int:
        """Upsert curated first-principles PoE2 backtracking repair strategies into `poe2_repair_patterns`."""
        texts = [p.to_embedding_text() for p in DEFAULT_REPAIR_PATTERNS]
        vecs = self._get_emb().embed_passages(texts)
        if not vecs:
            return 0
        self.ensure_collections(vector_dim=len(vecs[0]))
        now = datetime.now(timezone.utc).isoformat()
        points = [
            qm.PointStruct(
                id=self._point_uuid(p.pattern_id),
                vector=vec,
                payload={
                    "pattern_id": p.pattern_id,
                    "deficit_kind": p.deficit_kind,
                    "target_stage": p.target_stage,
                    "archetype": p.archetype,
                    "symptom": p.symptom,
                    "action_summary": p.action_summary,
                    "source": p.source,
                    "delta_dps_pct": p.delta_dps_pct,
                    "delta_ehp_pct": p.delta_ehp_pct,
                    "delta_triad": p.delta_triad,
                    "tags": p.tags,
                    "ops_hint": p.ops_hint,
                    "updated_at": now,
                },
            )
            for p, vec in zip(DEFAULT_REPAIR_PATTERNS, vecs, strict=True)
        ]
        self._get_qdrant().upsert(
            collection_name=self.settings.qdrant_repairs_collection,
            points=points,
            wait=True,
        )
        return len(points)

    def upsert_build_state(self, record: BuildStateRecord) -> str:
        """Persist a build FSM stage checkpoint into `poe2_build_states` for fast recall/backtracking."""
        vec = self._get_emb().embed_passages([record.to_embedding_text()])[0]
        self.ensure_collections(vector_dim=len(vec))
        pid = self._point_uuid(record.state_id)
        payload = {
            "state_id": record.state_id,
            "run_id": record.run_id,
            "build_name": record.build_name,
            "archetype": record.archetype,
            "stage": record.stage,
            "stage_preset": record.stage_preset,
            "class_name": record.class_name,
            "ascendancy_name": record.ascendancy_name,
            "main_skill": record.main_skill,
            "triad_score": record.triad_score,
            "dps_score": record.dps_score,
            "defense_score": record.defense_score,
            "comfort_score": record.comfort_score,
            "full_dps": record.full_dps,
            "total_ehp": record.total_ehp,
            "phys_max_hit": record.phys_max_hit,
            "passed_hard_gates": record.passed_hard_gates,
            "unique_count": record.unique_count,
            "uniques": record.uniques,
            "weaknesses": record.weaknesses,
            "ops_snapshot": record.ops_snapshot[:60],
            "notes": record.notes,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        self._get_qdrant().upsert(
            collection_name=self.settings.qdrant_states_collection,
            points=[qm.PointStruct(id=pid, vector=vec, payload=payload)],
            wait=True,
        )
        return pid

    def upsert_repair_pattern(self, record: RepairPatternRecord) -> str:
        """Record or refresh a verified FSM backtracking fix (deduplicated by deterministic pattern_id)."""
        vec = self._get_emb().embed_passages([record.to_embedding_text()])[0]
        self.ensure_collections(vector_dim=len(vec))
        pid = self._point_uuid(record.pattern_id)
        # Preserve & increment usage_count if refreshing an existing verified pattern
        usage_count = record.usage_count
        try:
            existing = self._get_qdrant().retrieve(
                collection_name=self.settings.qdrant_repairs_collection,
                ids=[pid],
                with_payload=True,
            )
            if existing and existing[0].payload:
                usage_count = max(usage_count, int(existing[0].payload.get("usage_count", 0)) + 1)
        except Exception:
            pass
        payload = {
            "pattern_id": record.pattern_id,
            "deficit_kind": record.deficit_kind,
            "target_stage": record.target_stage,
            "archetype": record.archetype,
            "symptom": record.symptom,
            "action_summary": record.action_summary,
            "source": record.source,
            "pob2_commit": record.pob2_commit,
            "usage_count": usage_count,
            "delta_dps_pct": record.delta_dps_pct,
            "delta_ehp_pct": record.delta_ehp_pct,
            "delta_triad": record.delta_triad,
            "tags": record.tags,
            "ops_hint": record.ops_hint[:20],
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        self._get_qdrant().upsert(
            collection_name=self.settings.qdrant_repairs_collection,
            points=[qm.PointStruct(id=pid, vector=vec, payload=payload)],
            wait=True,
        )
        return pid

    def query_repair_patterns(
        self,
        symptom_query: str,
        *,
        deficit_kind: str | None = None,
        target_stage: str | None = None,
        current_commit: str | None = None,
        diversify: bool = True,
        limit: int = 5,
    ) -> list[dict[str, Any]]:
        """Retrieve high-leverage repair patterns with novelty decay & patch-freshness reranking.

        Prevents the "comfort-mechanic echo chamber":
        - Deduplicates repeated identical action_summary entries.
        - Applies gentle novelty decay `1 / (1 + 0.15 * usage_count)` so overused crutches don't crowd out fresh ideas.
        - Flags & softly penalizes patterns verified on older PoB2 commits (`stale_commit=True`).
        """
        vec = self._get_emb().embed_query(symptom_query)
        must: list[qm.Condition] = []
        if deficit_kind:
            must.append(qm.FieldCondition(key="deficit_kind", match=qm.MatchValue(value=deficit_kind)))
        if target_stage:
            must.append(qm.FieldCondition(key="target_stage", match=qm.MatchValue(value=target_stage)))
        qfilter = qm.Filter(must=must) if must else None
        fetch_k = max(limit * 4, 15) if diversify else limit
        resp = self._get_qdrant().query_points(
            collection_name=self.settings.qdrant_repairs_collection,
            query=vec,
            query_filter=qfilter,
            limit=fetch_k,
            with_payload=True,
        )
        ranked: list[dict[str, Any]] = []
        seen_actions: set[str] = set()
        for pt in resp.points:
            pl = dict(pt.payload or {})
            action_key = str(pl.get("action_summary", "")).strip().lower()[:80]
            if diversify and action_key in seen_actions:
                continue
            seen_actions.add(action_key)

            raw_sim = float(pt.score)
            usage = int(pl.get("usage_count", 0) or 0)
            pat_commit = str(pl.get("pob2_commit") or "")
            is_stale = bool(current_commit and pat_commit and pat_commit != current_commit)

            novelty_mult = (1.0 / (1.0 + 0.15 * usage)) if diversify else 1.0
            freshness_mult = 0.80 if is_stale else 1.0
            adj_score = raw_sim * novelty_mult * freshness_mult

            pl["similarity"] = round(raw_sim, 4)
            pl["adjusted_score"] = round(adj_score, 4)
            pl["is_stale_commit"] = is_stale
            ranked.append(pl)

        ranked.sort(key=lambda r: float(r["adjusted_score"]), reverse=True)
        return ranked[:limit]

    def query_similar_states(
        self,
        query: str,
        *,
        stage_preset: str | None = None,
        only_passed: bool = False,
        min_triad_score: float | None = None,
        limit: int = 5,
    ) -> list[dict[str, Any]]:
        """Retrieve high-scoring prior FSM build states for fast warm-starting or backtracking."""
        vec = self._get_emb().embed_query(query)
        must: list[qm.Condition] = []
        if stage_preset:
            must.append(qm.FieldCondition(key="stage_preset", match=qm.MatchValue(value=stage_preset)))
        if only_passed:
            must.append(qm.FieldCondition(key="passed_hard_gates", match=qm.MatchValue(value=True)))
        if min_triad_score is not None:
            must.append(qm.FieldCondition(key="triad_score", range=qm.Range(gte=min_triad_score)))
        qfilter = qm.Filter(must=must) if must else None
        resp = self._get_qdrant().query_points(
            collection_name=self.settings.qdrant_states_collection,
            query=vec,
            query_filter=qfilter,
            limit=limit,
            with_payload=True,
        )
        return [{**(pt.payload or {}), "similarity": round(float(pt.score), 4)} for pt in resp.points]

    def upsert_gear_combo(self, record: GearComboRecord) -> str:
        """Persist or refresh a priced rare affix combo / cheap unique synergy in `poe2_gear_combos`."""
        vec = self._get_emb().embed_passages([record.to_embedding_text()])[0]
        self.ensure_collections(vector_dim=len(vec))
        pid = self._point_uuid(f"combo:{record.combo_id}")
        usage_count = record.usage_count
        try:
            existing = self._get_qdrant().retrieve(
                collection_name=self.settings.qdrant_gear_combos_collection,
                ids=[pid],
                with_payload=True,
            )
            if existing and existing[0].payload:
                usage_count = max(usage_count, int(existing[0].payload.get("usage_count", 0)) + 1)
        except Exception:
            pass
        payload = {
            "combo_id": record.combo_id,
            "item_kind": record.item_kind,
            "slot": record.slot,
            "base_category": record.base_category,
            "stage_preset": record.stage_preset,
            "archetype": record.archetype,
            "league": record.league,
            "affix_tags": record.affix_tags,
            "mod_lines": record.mod_lines[:8],
            "unique_name": record.unique_name,
            "estimated_divines": round(float(record.estimated_divines), 4),
            "price_weight": round(float(record.price_weight), 4),
            "price_source": record.price_source,
            "delta_dps_pct": round(float(record.delta_dps_pct), 2),
            "delta_ehp_pct": round(float(record.delta_ehp_pct), 2),
            "value_per_divine": round(float(record.value_per_divine), 3),
            "usage_count": usage_count,
            "pob2_commit": record.pob2_commit,
            "notes": record.notes,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        self._get_qdrant().upsert(
            collection_name=self.settings.qdrant_gear_combos_collection,
            points=[qm.PointStruct(id=pid, vector=vec, payload=payload)],
            wait=True,
        )
        return pid

    def query_similar_gear_combos(
        self,
        query: str,
        *,
        slot: str | None = None,
        item_kind: str | None = None,
        max_divines: float | None = None,
        league: str | None = None,
        current_commit: str | None = None,
        diversify: bool = True,
        limit: int = 5,
    ) -> list[dict[str, Any]]:
        """Retrieve semantically similar priced item combinations or cheap high-ROI slot setups."""
        vec = self._get_emb().embed_query(query)
        must: list[qm.Condition] = []
        if slot:
            must.append(qm.FieldCondition(key="slot", match=qm.MatchValue(value=slot)))
        if item_kind:
            must.append(qm.FieldCondition(key="item_kind", match=qm.MatchValue(value=item_kind)))
        if max_divines is not None:
            must.append(qm.FieldCondition(key="estimated_divines", range=qm.Range(lte=float(max_divines))))
        qfilter = qm.Filter(must=must) if must else None
        fetch_k = max(limit * 3, 12) if diversify else limit
        resp = self._get_qdrant().query_points(
            collection_name=self.settings.qdrant_gear_combos_collection,
            query=vec,
            query_filter=qfilter,
            limit=fetch_k,
            with_payload=True,
        )
        ranked: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        for pt in resp.points:
            pl = dict(pt.payload or {})
            cid = str(pl.get("combo_id") or "")
            if cid in seen_ids:
                continue
            seen_ids.add(cid)
            raw_sim = float(pt.score)
            usage = int(pl.get("usage_count", 0) or 0)
            pat_commit = str(pl.get("pob2_commit") or "")
            pat_league = str(pl.get("league") or "")
            is_stale = bool(
                (current_commit and pat_commit and pat_commit != current_commit)
                or (league and league != "auto" and pat_league and pat_league.lower() != league.lower())
            )
            novelty_mult = (1.0 / (1.0 + 0.15 * usage)) if diversify else 1.0
            freshness_mult = 0.82 if is_stale else 1.0
            pl["similarity"] = round(raw_sim, 4)
            pl["adjusted_score"] = round(raw_sim * novelty_mult * freshness_mult, 4)
            pl["is_stale"] = is_stale
            ranked.append(pl)
        ranked.sort(key=lambda r: float(r["adjusted_score"]), reverse=True)
        return ranked[:limit]

    def collection_stats(self) -> dict[str, Any]:
        client = self._get_qdrant()
        out: dict[str, Any] = {}
        for c in client.get_collections().collections:
            info = client.get_collection(collection_name=c.name)
            out[c.name] = {
                "points_count": info.points_count,
                "status": str(info.status),
            }
        return out

    def cleanup_knowledge_collections(
        self,
        *,
        current_commit: str | None = None,
        unobtainable_names: set[str] | None = None,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        """Purge low-quality/broken/duplicate points across Qdrant knowledge collections."""
        import re

        client = self._get_qdrant()
        existing = {c.name for c in client.get_collections().collections}
        legacy_low = {n.lower() for n in (unobtainable_names or {"the deepest tower", "infernoclasp", "wylund's stake"})}
        eff_arrow_re = re.compile(r"eff\s+\d+(?:\.\d+)?->(\d+(?:\.\d+)?)")

        report: dict[str, Any] = {"dry_run": dry_run, "deleted_counts": {}, "deleted_samples": {}}

        def _scroll_all(col: str) -> list[Any]:
            if col not in existing:
                return []
            pts_all: list[Any] = []
            offset = None
            while True:
                pts, offset = client.scroll(collection_name=col, limit=200, offset=offset, with_payload=True, with_vectors=False)
                pts_all.extend(pts)
                if offset is None:
                    break
            return pts_all

        # 1. Clean `poe2_repair_patterns` (legacy spammy `tree_strategy:*`, negative/broken gains, legacy uniques, duplicates)
        rep_col = self.settings.qdrant_repairs_collection
        rep_pts = _scroll_all(rep_col)
        rep_delete_ids: list[Any] = []
        rep_samples: list[str] = []
        by_group: dict[tuple[str, str, str], list[tuple[float, Any, str]]] = {}

        for pt in rep_pts:
            pl = pt.payload or {}
            pid_str = str(pl.get("pattern_id") or pt.id)
            src = str(pl.get("source") or "")
            summary = str(pl.get("action_summary") or "")
            low_blob = f"{pid_str} {summary}".lower()

            if any(leg in low_blob for leg in legacy_low):
                rep_delete_ids.append(pt.id)
                rep_samples.append(f"{pid_str} (legacy_unique)")
                continue

            # Purge deprecated un-gated `tree_strategy:*` entries (superseded by gated `tree_practice:*`)
            if pid_str.startswith("tree_strategy:") or src == "tree_strategy":
                m = eff_arrow_re.search(summary)
                final_eff = float(m.group(1)) if m else 0.0
                is_old_commit = bool(current_commit and pl.get("pob2_commit") and pl.get("pob2_commit") != current_commit)
                if final_eff < 88.0 or is_old_commit or pid_str.startswith("tree_strategy:"):
                    rep_delete_ids.append(pt.id)
                    rep_samples.append(f"{pid_str} (deprecated/low_eff={final_eff})")
                    continue

            if src not in {"first_principles"}:
                d_dps = float(pl.get("delta_dps_pct", 0.0) or 0.0)
                d_ehp = float(pl.get("delta_ehp_pct", 0.0) or 0.0)
                d_tri = float(pl.get("delta_triad", 0.0) or 0.0)
                if d_tri < -0.5 or (d_dps <= 0.0 and d_ehp <= 0.0 and d_tri <= 0.0):
                    rep_delete_ids.append(pt.id)
                    rep_samples.append(f"{pid_str} (non_positive_gain)")
                    continue
                gkey = (str(pl.get("archetype") or ""), str(pl.get("target_stage") or ""), str(pl.get("deficit_kind") or ""))
                fresh_bonus = 100.0 if (not current_commit or pl.get("pob2_commit") == current_commit) else 0.0
                rank_val = fresh_bonus + d_tri * 2.0 + (d_dps + d_ehp) * 0.2
                by_group.setdefault(gkey, []).append((rank_val, pt.id, pid_str))

        for _gkey, items in by_group.items():
            if len(items) > 2:
                items.sort(key=lambda x: x[0], reverse=True)
                for _rv, dup_id, dup_lbl in items[2:]:
                    rep_delete_ids.append(dup_id)
                    rep_samples.append(f"{dup_lbl} (excess_duplicate)")

        if rep_delete_ids and not dry_run:
            client.delete(collection_name=rep_col, points_selector=qm.PointIdsList(points=rep_delete_ids), wait=True)
        report["deleted_counts"][rep_col] = len(rep_delete_ids)
        report["deleted_samples"][rep_col] = rep_samples[:15]

        # 2. Clean `poe2_build_states` (drop failed low-score noise)
        st_col = self.settings.qdrant_states_collection
        st_del: list[Any] = []
        for pt in _scroll_all(st_col):
            pl = pt.payload or {}
            if not pl.get("passed_hard_gates", False) and float(pl.get("triad_score", 0.0) or 0.0) < 58.0:
                st_del.append(pt.id)
        if st_del and not dry_run:
            client.delete(collection_name=st_col, points_selector=qm.PointIdsList(points=st_del), wait=True)
        report["deleted_counts"][st_col] = len(st_del)

        # 3. Clean `poe2_gear_combos` (drop zero/negative impact or legacy uniques)
        gc_col = self.settings.qdrant_gear_combos_collection
        gc_del: list[Any] = []
        for pt in _scroll_all(gc_col):
            pl = pt.payload or {}
            uname = str(pl.get("unique_name") or "").lower()
            if (uname and uname in legacy_low) or (
                float(pl.get("delta_dps_pct", 0.0) or 0.0) <= 0.0 and float(pl.get("delta_ehp_pct", 0.0) or 0.0) <= 0.0
            ):
                gc_del.append(pt.id)
        if gc_del and not dry_run:
            client.delete(collection_name=gc_col, points_selector=qm.PointIdsList(points=gc_del), wait=True)
        report["deleted_counts"][gc_col] = len(gc_del)

        # 4. Clean `poe2_synergies` (drop DEGRADED non-trap noise & legacy uniques)
        syn_col = self.settings.qdrant_synergies_collection
        syn_del: list[Any] = []
        for pt in _scroll_all(syn_col):
            pl = pt.payload or {}
            blob = f"{pl.get('title', '')} {' '.join(pl.get('entities') or [])}".lower()
            if any(leg in blob for leg in legacy_low) or (
                str(pl.get("status") or "") == "DEGRADED" and str(pl.get("verdict") or "") != "REJECTED"
            ):
                syn_del.append(pt.id)
        if syn_del and not dry_run:
            client.delete(collection_name=syn_col, points_selector=qm.PointIdsList(points=syn_del), wait=True)
        report["deleted_counts"][syn_col] = len(syn_del)

        report["total_deleted"] = sum(report["deleted_counts"].values())
        return report
