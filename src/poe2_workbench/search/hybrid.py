"""Hybrid search combining Qdrant dense vectors + SQLite FTS5 Porter BM25 via RRF."""

from __future__ import annotations

import json
import re
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from qdrant_client import QdrantClient
from qdrant_client.http import models as qm

from poe2_workbench.config import Settings, get_settings
from poe2_workbench.search.embeddings import EmbeddingClient


@dataclass
class SearchHit:
    id: str
    entity_type: str
    name: str
    slot: str
    sub_type: str
    support_status: str
    score: float
    sources: list[str]
    tags: list[str]
    top_mods: list[str]

    def to_compact_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "type": self.entity_type,
            "name": self.name,
            "slot": self.slot,
            "support": self.support_status,
            "score": round(self.score, 4),
            "sources": self.sources,
            "mods": self.top_mods[:5],
        }


def _sanitize_fts_query(query: str) -> str:
    """Convert arbitrary user text (RU or EN) into a safe FTS5 OR/AND match string."""
    tokens = re.findall(r"[A-Za-z0-9_]+", query)
    if not tokens:
        return ""
    # Deduplicate preserving order
    seen: set[str] = set()
    uniq = []
    for t in tokens:
        tl = t.lower()
        if len(tl) >= 2 and tl not in seen:
            seen.add(tl)
            uniq.append(t)
    if not uniq:
        return ""
    # Use OR when > 3 tokens so multi-word natural language queries still recall relevant entities
    joiner = " OR " if len(uniq) > 3 else " "
    return joiner.join(f'"{t}"' for t in uniq[:12])


class HybridSearcher:
    """Unified token-budgeted search across SQLite FTS5 and Qdrant."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        db_path: Path | None = None,
        collection: str | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.db_path = db_path or self.settings.sqlite_path
        self.collection = collection or self.settings.qdrant_collection
        self._qdrant: QdrantClient | None = None
        self._emb: EmbeddingClient | None = None

    def _get_qdrant(self) -> QdrantClient:
        if self._qdrant is None:
            self._qdrant = QdrantClient(url=self.settings.qdrant_url, timeout=15.0)
        return self._qdrant

    def _get_emb(self) -> EmbeddingClient:
        if self._emb is None:
            self._emb = EmbeddingClient(self.settings, timeout=15.0)
        return self._emb

    def close(self) -> None:
        if self._qdrant is not None:
            self._qdrant.close()
            self._qdrant = None
        if self._emb is not None:
            self._emb.close()
            self._emb = None

    def __enter__(self) -> HybridSearcher:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    def _fts_search(
        self,
        con: sqlite3.Connection,
        query: str,
        entity_types: list[str] | None,
        slot: str | None,
        support_filter: str | None,
        limit: int,
    ) -> list[str]:
        fts_q = _sanitize_fts_query(query)
        if not fts_q:
            return []
        sql = """
            SELECT e.id, bm25(entities_fts) AS rank_score
            FROM entities_fts
            JOIN entities e ON e.id = entities_fts.entity_id
            WHERE entities_fts MATCH ?
        """
        params: list[Any] = [fts_q]
        if entity_types:
            ph = ",".join("?" for _ in entity_types)
            sql += f" AND e.entity_type IN ({ph})"
            params.extend(entity_types)
        if slot:
            sql += " AND LOWER(e.slot) = LOWER(?)"
            params.append(slot)
        if support_filter:
            sql += " AND e.support_status = ?"
            params.append(support_filter.upper())
        sql += " ORDER BY rank_score LIMIT ?"
        params.append(limit)
        try:
            rows = con.execute(sql, params).fetchall()
            return [str(r["id"]) for r in rows]
        except sqlite3.OperationalError:
            return []

    def _qdrant_search(
        self,
        query: str,
        entity_types: list[str] | None,
        slot: str | None,
        support_filter: str | None,
        tags: list[str] | None,
        limit: int,
    ) -> list[tuple[str, float]]:
        vec = self._get_emb().embed_query(query)
        must: list[qm.Condition] = []
        if entity_types:
            must.append(qm.FieldCondition(key="entity_type", match=qm.MatchAny(any=entity_types)))
        if slot:
            must.append(qm.FieldCondition(key="slot", match=qm.MatchValue(value=slot)))
        if support_filter:
            must.append(
                qm.FieldCondition(
                    key="support_status",
                    match=qm.MatchValue(value=support_filter.upper()),
                )
            )
        if tags:
            must.append(qm.FieldCondition(key="tags", match=qm.MatchAny(any=tags)))

        qfilter = qm.Filter(must=must) if must else None
        resp = self._get_qdrant().query_points(
            collection_name=self.collection,
            query=vec,
            query_filter=qfilter,
            limit=limit,
            with_payload=["entity_id"],
        )
        out: list[tuple[str, float]] = []
        for pt in resp.points:
            eid = (pt.payload or {}).get("entity_id")
            if eid:
                out.append((str(eid), float(pt.score)))
        return out

    def search(
        self,
        query: str,
        *,
        mode: str = "hybrid",
        entity_types: list[str] | None = None,
        slot: str | None = None,
        support_filter: str | None = None,
        tags: list[str] | None = None,
        limit: int = 15,
        rrf_k: int = 60,
        sem_weight: float = 1.25,
        fts_weight: float = 1.0,
    ) -> tuple[list[SearchHit], dict[str, Any]]:
        """Run exact, semantic, or RRF hybrid search and return compact hits + metadata."""
        t0 = time.perf_counter()
        con = sqlite3.connect(str(self.db_path))
        con.row_factory = sqlite3.Row

        fetch_k = max(limit * 3, 40)
        fts_ids: list[str] = []
        sem_pairs: list[tuple[str, float]] = []
        fallback_note: str | None = None

        if mode in {"exact", "hybrid"}:
            fts_ids = self._fts_search(con, query, entity_types, slot, support_filter, fetch_k)

        if mode in {"semantic", "hybrid"}:
            try:
                sem_pairs = self._qdrant_search(query, entity_types, slot, support_filter, tags, fetch_k)
            except Exception as exc:
                fallback_note = f"semantic unavailable ({exc.__class__.__name__}), used FTS5 fallback"
                if mode == "semantic":
                    fts_ids = self._fts_search(con, query, entity_types, slot, support_filter, fetch_k)

        # Combine scores via Reciprocal Rank Fusion
        scores: dict[str, float] = {}
        sources: dict[str, list[str]] = {}

        if mode == "semantic" and sem_pairs:
            for eid, sim in sem_pairs:
                scores[eid] = sim
                sources[eid] = ["qdrant"]
        else:
            for rank, eid in enumerate(fts_ids, start=1):
                scores[eid] = scores.get(eid, 0.0) + fts_weight / (rrf_k + rank)
                sources.setdefault(eid, []).append("fts5")
            for rank, (eid, _sim) in enumerate(sem_pairs, start=1):
                scores[eid] = scores.get(eid, 0.0) + sem_weight / (rrf_k + rank)
                sources.setdefault(eid, []).append("qdrant")

        ranked_ids = [eid for eid, _ in sorted(scores.items(), key=lambda kv: kv[1], reverse=True)]

        # Post-filter tags if FTS5 returned items when tags filter is set
        hits: list[SearchHit] = []
        if ranked_ids:
            placeholders = ",".join("?" for _ in ranked_ids[:fetch_k])
            rows = con.execute(
                f"""
                SELECT id, entity_type, name, slot, sub_type, support_status,
                       tags_json, summary_mods
                FROM entities
                WHERE id IN ({placeholders})
                """,
                ranked_ids[:fetch_k],
            ).fetchall()
            row_map = {str(r["id"]): r for r in rows}
            req_tags_lower = {t.lower() for t in (tags or [])}

            for eid in ranked_ids:
                r = row_map.get(eid)
                if r is None:
                    continue
                r_tags = [str(t) for t in json.loads(r["tags_json"] or "[]")]
                if req_tags_lower and not (req_tags_lower & {t.lower() for t in r_tags}):
                    continue
                mod_lines = [ln.strip() for ln in str(r["summary_mods"] or "").splitlines() if ln.strip()]
                hits.append(
                    SearchHit(
                        id=eid,
                        entity_type=str(r["entity_type"]),
                        name=str(r["name"]),
                        slot=str(r["slot"] or ""),
                        sub_type=str(r["sub_type"] or ""),
                        support_status=str(r["support_status"]),
                        score=scores[eid],
                        sources=sources.get(eid, []),
                        tags=r_tags,
                        top_mods=mod_lines[:6],
                    )
                )
                if len(hits) >= limit:
                    break

        con.close()
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        meta: dict[str, Any] = {
            "mode": mode,
            "elapsed_ms": round(elapsed_ms, 2),
            "fts_candidates": len(fts_ids),
            "semantic_candidates": len(sem_pairs),
        }
        if fallback_note:
            meta["warning"] = fallback_note
        return hits, meta
