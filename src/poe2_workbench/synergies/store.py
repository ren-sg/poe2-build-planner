"""Dedicated Qdrant store for verified PoE2 multi-entity mechanic synergies (`poe2_synergies`).

Key anti-dogma guarantees:
- Every recalled synergy carries `freshness_flags` (`STALE_PATCH`, `STALE_LEAGUE`, `PRICE_DRIFTED`,
  `NEEDS_RECHECK`, `CROSS_ARCHETYPE`, `DIFFERENT_RIG`, `DEGRADED`) and `requires_live_recheck`.
- Live unique pricing is recomputed from SQLite on every query (`< 1 ms`) without re-indexing.
- Closed-loop `revalidate()` confirms, degrades (only in native archetype), marks cross-archetype
  incompatibility (without corrupting native records), or supersedes entries in-place.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from qdrant_client import QdrantClient
from qdrant_client.http import models as qm

from poe2_workbench.config import Settings, get_settings
from poe2_workbench.search.embeddings import EmbeddingClient


@dataclass
class SynergyRecord:
    """Verified (or rejected-trap) multi-entity PoE2 mechanic synergy stored in `poe2_synergies`."""

    synergy_id: str
    title: str
    role: str = "offense_core"  # offense_core | defense_layer | sustain | utility_comfort
    archetype: str = "melee"    # melee | range | caster | summon | universal
    rig_name: str = ""
    weapon_types: list[str] = field(default_factory=list)
    damage_types: list[str] = field(default_factory=list)
    entities: list[str] = field(default_factory=list)
    unique_names: list[str] = field(default_factory=list)
    ops_bundle: list[dict[str, Any]] = field(default_factory=list)
    delta_dps_pct: float = 0.0
    delta_ehp_pct: float = 0.0
    delta_phys_max_hit_pct: float = 0.0
    synergy_bonus_pct: float = 0.0
    cost_divines: float = 0.0
    price_weight: float = 0.0
    price_tier: str = "comfort"  # budget | comfort | endgame | chase
    value_per_divine: float = 0.0
    verdict: str = "VERIFIED"    # VERIFIED | ESTIMATED | REJECTED
    status: str = "ACTIVE"       # ACTIVE | DEGRADED | SUPERSEDED
    red_mods: list[str] = field(default_factory=list)
    incompatible_archetypes: list[str] = field(default_factory=list)
    supersedes: str = ""
    superseded_by: str = ""
    pob2_commit: str = ""
    league: str = "Standard"
    usage_count: int = 0
    verified_builds_count: int = 0
    summary: str = ""
    tags: list[str] = field(default_factory=list)

    def to_embedding_text(self) -> str:
        return (
            f"[Synergy | {self.verdict} | {self.role} | {self.archetype} | {self.price_tier}] {self.title}\n"
            f"Rig: {self.rig_name or 'any'} | Weapons: {', '.join(self.weapon_types) or 'any'} | "
            f"Damage: {', '.join(self.damage_types) or 'any'}\n"
            f"Entities: {', '.join(self.entities) or 'None'}\n"
            f"Uniques: {', '.join(self.unique_names) or 'None'} | Cost: {self.cost_divines:.2f} Div (wt={self.price_weight:.2f})\n"
            f"Impact: DPS {self.delta_dps_pct:+.1f}%, EHP {self.delta_ehp_pct:+.1f}%, "
            f"PhysMaxHit {self.delta_phys_max_hit_pct:+.1f}%, SynergyBonus {self.synergy_bonus_pct:+.1f}%\n"
            f"RedMods: {' ; '.join(self.red_mods[:3]) or 'None'}\n"
            f"Tags: {', '.join(self.tags)}\n"
            f"Summary: {self.summary}"
        )


class SynergyKnowledgeStore:
    """Manages `poe2_synergies` Qdrant collection with freshness, price-drift, and closed-loop revalidation."""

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

    @staticmethod
    def _point_uuid(synergy_id: str) -> str:
        return str(uuid.uuid5(uuid.NAMESPACE_URL, f"poe2-workbench-fsm:synergy:{synergy_id}"))

    def ensure_collection(self, vector_dim: int | None = None) -> str:
        client = self._get_qdrant()
        col = self.settings.qdrant_synergies_collection
        existing = {c.name for c in client.get_collections().collections}
        if col in existing:
            return "exists"
        dim = vector_dim
        if dim is None:
            dim = len(self._get_emb().embed_query("poe2 mechanic synergy"))
        client.create_collection(
            collection_name=col,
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
            client.create_payload_index(collection_name=col, field_name=fname, field_schema=fschema)
        return "created"

    def upsert_synergy(self, record: SynergyRecord) -> str:
        """Upsert or refresh a synergy in-place by deterministic `synergy_id`."""
        vec = self._get_emb().embed_passages([record.to_embedding_text()])[0]
        self.ensure_collection(vector_dim=len(vec))
        col = self.settings.qdrant_synergies_collection
        pid = self._point_uuid(record.synergy_id)
        usage_count = record.usage_count
        verified_builds = record.verified_builds_count
        incompat = list(record.incompatible_archetypes)
        try:
            existing = self._get_qdrant().retrieve(collection_name=col, ids=[pid], with_payload=True)
            if existing and existing[0].payload:
                prev = existing[0].payload
                usage_count = max(usage_count, int(prev.get("usage_count", 0) or 0))
                verified_builds = max(verified_builds, int(prev.get("verified_builds_count", 0) or 0))
                for a in prev.get("incompatible_archetypes") or []:
                    if a not in incompat:
                        incompat.append(a)
        except Exception:
            pass
        now = datetime.now(timezone.utc).isoformat()
        payload = {
            "synergy_id": record.synergy_id,
            "title": record.title,
            "role": record.role,
            "archetype": record.archetype,
            "rig_name": record.rig_name,
            "weapon_types": record.weapon_types,
            "damage_types": record.damage_types,
            "entities": record.entities,
            "unique_names": record.unique_names,
            "ops_bundle": record.ops_bundle[:15],
            "delta_dps_pct": round(float(record.delta_dps_pct), 2),
            "delta_ehp_pct": round(float(record.delta_ehp_pct), 2),
            "delta_phys_max_hit_pct": round(float(record.delta_phys_max_hit_pct), 2),
            "synergy_bonus_pct": round(float(record.synergy_bonus_pct), 2),
            "cost_divines": round(float(record.cost_divines), 4),
            "price_weight": round(float(record.price_weight), 4),
            "price_tier": record.price_tier,
            "value_per_divine": round(float(record.value_per_divine), 3),
            "verdict": record.verdict,
            "status": record.status,
            "red_mods": record.red_mods[:5],
            "incompatible_archetypes": incompat,
            "supersedes": record.supersedes,
            "superseded_by": record.superseded_by,
            "pob2_commit": record.pob2_commit,
            "league": record.league,
            "usage_count": usage_count,
            "verified_builds_count": verified_builds,
            "summary": record.summary[:900],
            "tags": record.tags,
            "last_verified_at": now,
            "updated_at": now,
        }
        self._get_qdrant().upsert(
            collection_name=col,
            points=[qm.PointStruct(id=pid, vector=vec, payload=payload)],
            wait=True,
        )
        return pid

    def query_synergies(
        self,
        query: str,
        *,
        archetype: str | None = None,
        rig_name: str | None = None,
        role: str | None = None,
        max_divines: float | None = None,
        verdict: str | None = None,
        include_rejected: bool = True,
        current_commit: str | None = None,
        active_league: str | None = None,
        live_price_resolver: Callable[[list[str]], float | None] | None = None,
        policy: dict[str, Any] | None = None,
        limit: int = 8,
    ) -> list[dict[str, Any]]:
        """Semantic recall of synergies as hypotheses with live price-drift & staleness flags."""
        pol = policy or self.settings.synergy_policy()
        fresh_cfg = pol.get("freshness") or {}
        alpha = float(pol.get("novelty_decay_alpha", 0.15))
        max_age_days = int(fresh_cfg.get("max_age_days", 14))
        stale_patch_pen = float(fresh_cfg.get("stale_patch_penalty", 0.65))
        drift_warn_pct = float(fresh_cfg.get("price_drift_warn_pct", 50.0))

        self.ensure_collection()
        vec = self._get_emb().embed_query(query)
        must: list[qm.Condition] = []
        if role:
            must.append(qm.FieldCondition(key="role", match=qm.MatchValue(value=role)))
        if verdict:
            must.append(qm.FieldCondition(key="verdict", match=qm.MatchValue(value=verdict)))
        qfilter = qm.Filter(must=must) if must else None
        resp = self._get_qdrant().query_points(
            collection_name=self.settings.qdrant_synergies_collection,
            query=vec,
            query_filter=qfilter,
            limit=max(limit * 4, 24),
            with_payload=True,
        )
        now = datetime.now(timezone.utc)
        ranked: list[dict[str, Any]] = []
        for pt in resp.points:
            pl = dict(pt.payload or {})
            if not include_rejected and pl.get("verdict") == "REJECTED":
                continue
            if pl.get("status") == "SUPERSEDED":
                continue
            if archetype and archetype in (pl.get("incompatible_archetypes") or []):
                continue

            flags: list[str] = []
            pat_commit = str(pl.get("pob2_commit") or "")
            if current_commit and pat_commit and pat_commit != current_commit:
                flags.append("STALE_PATCH")
            pat_league = str(pl.get("league") or "")
            if active_league and active_league != "auto" and pat_league and pat_league.lower() != active_league.lower():
                flags.append("STALE_LEAGUE")
            last_v = str(pl.get("last_verified_at") or pl.get("updated_at") or "")
            if last_v:
                try:
                    age_days = (now - datetime.fromisoformat(last_v.replace("Z", "+00:00"))).total_seconds() / 86400.0
                    if age_days > max_age_days:
                        flags.append("NEEDS_RECHECK")
                except Exception:
                    pass
            rec_arch = str(pl.get("archetype") or "")
            if archetype and rec_arch not in {"", "universal", archetype}:
                flags.append("CROSS_ARCHETYPE")
            if rig_name and pl.get("rig_name") and pl.get("rig_name") != rig_name and "CROSS_ARCHETYPE" not in flags:
                flags.append("DIFFERENT_RIG")
            if pl.get("status") == "DEGRADED":
                flags.append("DEGRADED")

            rec_cost = float(pl.get("cost_divines", 0.0) or 0.0)
            live_cost = rec_cost
            if live_price_resolver and pl.get("unique_names"):
                resolved = live_price_resolver(list(pl.get("unique_names") or []))
                if resolved is not None:
                    live_cost = round(float(resolved), 4)
                    if rec_cost > 0.05 and ((live_cost - rec_cost) / rec_cost) * 100.0 >= drift_warn_pct:
                        flags.append("PRICE_DRIFTED")
            if max_divines is not None and live_cost > float(max_divines):
                continue

            raw_sim = float(pt.score)
            usage = int(pl.get("usage_count", 0) or 0)
            novelty_mult = 1.0 / (1.0 + alpha * usage)
            penalty = 1.0
            if "STALE_PATCH" in flags:
                penalty *= stale_patch_pen
            if "DEGRADED" in flags:
                penalty *= 0.55
            if "CROSS_ARCHETYPE" in flags:
                penalty *= 0.80
            if "PRICE_DRIFTED" in flags:
                penalty *= 0.85

            pl["live_cost_divines"] = live_cost
            pl["freshness_flags"] = flags
            pl["requires_live_recheck"] = bool(pol.get("require_live_recheck", True)) or bool(flags)
            pl["similarity"] = round(raw_sim, 4)
            pl["adjusted_score"] = round(raw_sim * novelty_mult * penalty, 4)
            ranked.append(pl)

        ranked.sort(key=lambda r: float(r["adjusted_score"]), reverse=True)
        return ranked[:limit]

    def revalidate(
        self,
        synergy_id: str,
        *,
        observed_delta_dps_pct: float | None = None,
        observed_delta_ehp_pct: float | None = None,
        observed_cost_divines: float | None = None,
        tested_archetype: str | None = None,
        current_commit: str | None = None,
        broken: bool = False,
        superseded_by: str | None = None,
        note: str = "",
        degrade_ratio: float | None = None,
    ) -> dict[str, Any]:
        """Closed-loop revalidation after a real build tests a recalled synergy."""
        col = self.settings.qdrant_synergies_collection
        pid = self._point_uuid(synergy_id)
        pts = self._get_qdrant().retrieve(collection_name=col, ids=[pid], with_payload=True)
        if not pts or not pts[0].payload:
            return {"updated": False, "error": f"Synergy not found: {synergy_id}"}

        pol_ratio = float((self.settings.synergy_policy().get("freshness") or {}).get("degrade_ratio", 0.50))
        ratio = pol_ratio if degrade_ratio is None else float(degrade_ratio)

        pl = dict(pts[0].payload)
        native_arch = str(pl.get("archetype") or "")
        is_cross = bool(tested_archetype and native_arch not in {"", "universal", tested_archetype})
        now = datetime.now(timezone.utc).isoformat()
        action_taken = "confirmed"

        # Protect native records when tested on a different archetype
        if is_cross and (
            broken
            or (
                observed_delta_dps_pct is not None
                and observed_delta_dps_pct < 5.0
                and float(pl.get("delta_dps_pct", 0.0)) >= 10.0
            )
        ):
            incompat = list(pl.get("incompatible_archetypes") or [])
            if tested_archetype and tested_archetype not in incompat:
                incompat.append(tested_archetype)
            pl["incompatible_archetypes"] = incompat
            action_taken = "marked_cross_archetype_incompatible"
        else:
            rec_dps = float(pl.get("delta_dps_pct", 0.0) or 0.0)
            rec_ehp = float(pl.get("delta_ehp_pct", 0.0) or 0.0)
            degraded = broken
            if not degraded and observed_delta_dps_pct is not None and rec_dps >= 10.0:
                if observed_delta_dps_pct < rec_dps * ratio:
                    degraded = True
            if not degraded and observed_delta_ehp_pct is not None and rec_ehp >= 12.0:
                if observed_delta_ehp_pct < rec_ehp * ratio:
                    degraded = True

            if observed_delta_dps_pct is not None:
                pl["delta_dps_pct"] = round(float(observed_delta_dps_pct), 2)
            if observed_delta_ehp_pct is not None:
                pl["delta_ehp_pct"] = round(float(observed_delta_ehp_pct), 2)
            if observed_cost_divines is not None:
                pl["cost_divines"] = round(float(observed_cost_divines), 4)
            if current_commit:
                pl["pob2_commit"] = current_commit
            pl["usage_count"] = int(pl.get("usage_count", 0) or 0) + 1
            pl["last_verified_at"] = now

            if superseded_by:
                pl["status"] = "SUPERSEDED"
                pl["superseded_by"] = superseded_by
                action_taken = "superseded"
            elif broken:
                pl["verdict"] = "REJECTED"
                pl["status"] = "DEGRADED"
                action_taken = "demoted_to_rejected"
            elif degraded:
                pl["status"] = "DEGRADED"
                action_taken = "demoted_to_degraded"
            else:
                pl["status"] = "ACTIVE"
                pl["verified_builds_count"] = int(pl.get("verified_builds_count", 0) or 0) + 1
                action_taken = "confirmed"

        if note:
            prev_sum = str(pl.get("summary") or "")
            pl["summary"] = f"{prev_sum} | Recheck: {note}"[:900]
        pl["updated_at"] = now
        self._get_qdrant().set_payload(collection_name=col, payload=pl, points=[pid], wait=True)
        return {
            "updated": True,
            "synergy_id": synergy_id,
            "action_taken": action_taken,
            "status": pl.get("status"),
            "verdict": pl.get("verdict"),
            "incompatible_archetypes": pl.get("incompatible_archetypes", []),
        }

    def stats(self, *, current_commit: str | None = None) -> dict[str, Any]:
        """Return compact coverage statistics of `poe2_synergies`."""
        col = self.settings.qdrant_synergies_collection
        client = self._get_qdrant()
        existing = {c.name for c in client.get_collections().collections}
        if col not in existing:
            return {"collection": col, "total": 0, "by_archetype": {}, "by_role": {}, "by_verdict": {}, "by_price_tier": {}, "stale_commit_count": 0}

        points, _ = client.scroll(collection_name=col, limit=500, with_payload=True, with_vectors=False)
        by_arch: dict[str, int] = {}
        by_role: dict[str, int] = {}
        by_verdict: dict[str, int] = {}
        by_tier: dict[str, int] = {}
        by_status: dict[str, int] = {}
        stale = 0
        for pt in points:
            pl = pt.payload or {}
            arch = str(pl.get("archetype") or "unknown")
            role = str(pl.get("role") or "unknown")
            verdict = str(pl.get("verdict") or "unknown")
            tier = str(pl.get("price_tier") or "unknown")
            st = str(pl.get("status") or "ACTIVE")
            by_arch[arch] = by_arch.get(arch, 0) + 1
            by_role[role] = by_role.get(role, 0) + 1
            by_verdict[verdict] = by_verdict.get(verdict, 0) + 1
            by_tier[tier] = by_tier.get(tier, 0) + 1
            by_status[st] = by_status.get(st, 0) + 1
            if current_commit and pl.get("pob2_commit") and pl.get("pob2_commit") != current_commit:
                stale += 1

        return {
            "collection": col,
            "total": len(points),
            "by_archetype": by_arch,
            "by_role": by_role,
            "by_verdict": by_verdict,
            "by_price_tier": by_tier,
            "by_status": by_status,
            "stale_commit_count": stale,
        }
