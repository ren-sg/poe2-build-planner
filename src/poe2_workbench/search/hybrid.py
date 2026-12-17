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
    is_obtainable: bool = True
    league: str = ""

    def to_compact_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "id": self.id,
            "type": self.entity_type,
            "name": self.name,
            "slot": self.slot,
            "support": self.support_status,
            "score": round(self.score, 4),
            "sources": self.sources,
            "mods": self.top_mods[:5],
        }
        if self.entity_type == "unique":
            out["is_obtainable"] = self.is_obtainable
            if self.league:
                out["league"] = self.league
        return out


class HybridSearcher:
    """Unified token-budgeted search across SQLite FTS5 and Qdrant with obtainability/league filtering."""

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

    @staticmethod
    def sanitize_fts_query(query: str) -> str:
        tokens = re.findall(r"[A-Za-z0-9_]+", query)
        if not tokens:
            return ""
        seen: set[str] = set()
        uniq: list[str] = []
        for t in tokens:
            tl = t.lower()
            if len(tl) >= 2 and tl not in seen:
                seen.add(tl)
                uniq.append(t)
        if not uniq:
            return ""
        joiner = " OR " if len(uniq) > 3 else " "
        return joiner.join(f'"{t}"' for t in uniq[:12])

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
        only_obtainable: bool,
        league: str | None,
        has_obt_col: bool,
        has_league_col: bool,
        limit: int,
    ) -> list[str]:
        fts_q = self.sanitize_fts_query(query)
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
        if only_obtainable and has_obt_col:
            sql += " AND e.is_obtainable = 1"
        if league and has_league_col:
            sql += " AND (e.league = '' OR LOWER(e.league) = LOWER(?))"
            params.append(league.strip())
        sql += " ORDER BY rank_score LIMIT ?"
        params.append(limit)
        try:
            return [str(r["id"]) for r in con.execute(sql, params).fetchall()]
        except sqlite3.OperationalError:
            return []

    def _qdrant_search(
        self,
        query: str,
        entity_types: list[str] | None,
        slot: str | None,
        support_filter: str | None,
        tags: list[str] | None,
        only_obtainable: bool,
        limit: int,
    ) -> list[tuple[str, float]]:
        vec = self._get_emb().embed_query(query)
        must: list[qm.Condition] = []
        if entity_types:
            must.append(qm.FieldCondition(key="entity_type", match=qm.MatchAny(any=entity_types)))
        if slot:
            must.append(qm.FieldCondition(key="slot", match=qm.MatchValue(value=slot)))
        if support_filter:
            must.append(qm.FieldCondition(key="support_status", match=qm.MatchValue(value=support_filter.upper())))
        if tags:
            must.append(qm.FieldCondition(key="tags", match=qm.MatchAny(any=tags)))
        if only_obtainable:
            must.append(qm.FieldCondition(key="is_obtainable", match=qm.MatchValue(value=True)))

        qfilter = qm.Filter(must=must) if must else None
        resp = self._get_qdrant().query_points(
            collection_name=self.collection,
            query=vec,
            query_filter=qfilter,
            limit=limit,
            with_payload=["entity_id"],
        )
        return [
            (str(pt.payload["entity_id"]), float(pt.score))
            for pt in resp.points
            if pt.payload and pt.payload.get("entity_id")
        ]

    def search(
        self,
        query: str,
        *,
        mode: str = "hybrid",
        entity_types: list[str] | None = None,
        slot: str | None = None,
        support_filter: str | None = None,
        tags: list[str] | None = None,
        only_obtainable: bool = True,
        league: str | None = None,
        limit: int = 15,
        rrf_k: int = 60,
        sem_weight: float = 1.25,
        fts_weight: float = 1.0,
    ) -> tuple[list[SearchHit], dict[str, Any]]:
        t0 = time.perf_counter()
        con = sqlite3.connect(str(self.db_path))
        con.row_factory = sqlite3.Row
        cols = {row[1] for row in con.execute("PRAGMA table_info(entities)").fetchall()}
        has_obt_col = "is_obtainable" in cols
        has_league_col = "league" in cols

        fetch_k = max(limit * 3, 40)
        fts_ids: list[str] = []
        sem_pairs: list[tuple[str, float]] = []
        fallback_note: str | None = None

        if mode in {"exact", "hybrid"}:
            fts_ids = self._fts_search(
                con, query, entity_types, slot, support_filter, only_obtainable, league, has_obt_col, has_league_col, fetch_k
            )

        if mode in {"semantic", "hybrid"}:
            try:
                sem_pairs = self._qdrant_search(query, entity_types, slot, support_filter, tags, only_obtainable, fetch_k)
            except Exception as exc:
                fallback_note = f"semantic unavailable ({exc.__class__.__name__}), used FTS5 fallback"
                if mode == "semantic":
                    fts_ids = self._fts_search(
                        con, query, entity_types, slot, support_filter, only_obtainable, league, has_obt_col, has_league_col, fetch_k
                    )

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
        hits: list[SearchHit] = []
        if ranked_ids:
            placeholders = ",".join("?" for _ in ranked_ids[:fetch_k])
            extra_sel = ""
            if has_obt_col:
                extra_sel += ", is_obtainable"
            if has_league_col:
                extra_sel += ", league"
            rows = con.execute(
                f"SELECT id, entity_type, name, slot, sub_type, support_status, tags_json, summary_mods{extra_sel} FROM entities WHERE id IN ({placeholders})",
                ranked_ids[:fetch_k],
            ).fetchall()
            row_map = {str(r["id"]): r for r in rows}
            req_tags_lower = {t.lower() for t in (tags or [])}

            for eid in ranked_ids:
                r = row_map.get(eid)
                if r is None:
                    continue
                is_obt = bool(r["is_obtainable"]) if has_obt_col else True
                item_league = str(r["league"] or "") if has_league_col else ""
                if only_obtainable and not is_obt:
                    continue
                if league and item_league and item_league.lower() != league.strip().lower():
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
                        is_obtainable=is_obt,
                        league=item_league,
                    )
                )
                if len(hits) >= limit:
                    break

        con.close()
        meta: dict[str, Any] = {
            "mode": mode,
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            "fts_candidates": len(fts_ids),
            "semantic_candidates": len(sem_pairs),
            "only_obtainable": only_obtainable,
        }
        if fallback_note:
            meta["warning"] = fallback_note
        return hits, meta
