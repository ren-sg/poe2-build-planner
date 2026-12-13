"""Incremental SQLite -> Qdrant vector indexer with SHA-256 cache and speed/RAM telemetry."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from qdrant_client import QdrantClient
from qdrant_client.http import models as qm

from poe2_workbench.config import Settings, get_settings
from poe2_workbench.doctor import _read_meminfo_gib
from poe2_workbench.search.embeddings import EmbeddingClient

TEMPLATE_VERSION = "v1"


@dataclass
class IndexStats:
    collection: str
    total_eligible: int
    embedded_now: int
    skipped_cached: int
    deleted_stale: int
    vector_dim: int
    elapsed_seconds: float
    docs_per_second: float
    wsl_ram_used_pct: float
    warnings: list[str]


def entity_uuid(entity_id: str) -> str:
    """Deterministic UUIDv5 for idempotent Qdrant upserts."""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"poe2-workbench:{entity_id}"))


def format_entity_document(row: sqlite3.Row, template: str = "structured") -> str:
    """Format an SQLite entity row into an embedding-ready semantic card."""
    etype = str(row["entity_type"])
    name = str(row["name"])
    slot = str(row["slot"] or "")
    sub_type = str(row["sub_type"] or "")
    base_name = str(row["base_name"] or "")
    tags = json.loads(row["tags_json"] or "[]")
    mods = str(row["summary_mods"] or "").strip()
    desc = ""
    if "data_json" in row.keys():
        try:
            dj = json.loads(row["data_json"] or "{}")
            desc = str(dj.get("description") or "").strip()
        except Exception:
            desc = ""

    if template == "raw":
        parts = [name, base_name, desc, mods]
        return "\n".join(p for p in parts if p)

    header_bits = [etype.replace("_", " ")]
    if slot:
        header_bits.append(slot)
    if sub_type and sub_type.lower() != slot.lower():
        header_bits.append(sub_type)
    header = f"[{' | '.join(header_bits)}] {name}"
    if base_name and base_name.lower() != name.lower():
        header += f" ({base_name})"

    lines = [header]
    if desc:
        lines.append("Description: " + desc)
    if tags:
        lines.append("Tags: " + ", ".join(str(t) for t in tags[:16]))
    if mods:
        lines.append("Mods:\n" + mods)
    return "\n".join(lines)


def _text_hash(text: str, template: str) -> str:
    return hashlib.sha256(f"{TEMPLATE_VERSION}:{template}:{text}".encode()).hexdigest()


def ensure_qdrant_collection(client: QdrantClient, collection: str, vector_dim: int) -> None:
    """Ensure Qdrant collection exists with FP32 in-memory vectors and payload indexes."""
    existing = {c.name for c in client.get_collections().collections}
    if collection not in existing:
        client.create_collection(
            collection_name=collection,
            vectors_config=qm.VectorParams(
                size=vector_dim,
                distance=qm.Distance.COSINE,
                on_disk=False,
            ),
            hnsw_config=qm.HnswConfigDiff(m=16, ef_construct=128, on_disk=False),
        )
        for field_name in ("entity_type", "slot", "support_status", "tags"):
            client.create_payload_index(
                collection_name=collection,
                field_name=field_name,
                field_schema=qm.PayloadSchemaType.KEYWORD,
            )


def index_sqlite_to_qdrant(
    settings: Settings | None = None,
    *,
    collection_override: str | None = None,
    template: str = "structured",
    recreate: bool = False,
    batch_size: int | None = None,
    db_path_override: Path | None = None,
) -> IndexStats:
    """Incrementally embed `embed_eligible=1` entities from SQLite into Qdrant."""
    t0 = time.perf_counter()
    cfg = settings or get_settings()
    db_path = db_path_override or cfg.sqlite_path
    collection = collection_override or cfg.qdrant_collection
    bs = batch_size or cfg.embedding_batch_size
    model_key = f"{cfg.embedding_model}::{collection}::{template}"

    con = sqlite3.connect(str(db_path))
    con.row_factory = sqlite3.Row

    rows = con.execute(
        """
        SELECT id, entity_type, name, slot, sub_type, base_name,
               tags_json, summary_mods, support_status, data_json
        FROM entities
        WHERE embed_eligible = 1
        ORDER BY id
        """
    ).fetchall()

    cached: dict[str, str] = {}
    if not recreate:
        for cr in con.execute(
            "SELECT entity_id, text_hash FROM embedding_cache WHERE model_id = ?",
            (model_key,),
        ):
            cached[str(cr["entity_id"])] = str(cr["text_hash"])

    to_embed: list[tuple[sqlite3.Row, str, str]] = []
    current_ids: set[str] = set()
    for r in rows:
        eid = str(r["id"])
        current_ids.add(eid)
        doc = format_entity_document(r, template=template)
        thash = _text_hash(doc, template)
        if cached.get(eid) != thash:
            to_embed.append((r, doc, thash))

    stale_ids = set(cached.keys()) - current_ids

    qdrant = QdrantClient(url=cfg.qdrant_url, timeout=60.0)
    if recreate:
        existing = {c.name for c in qdrant.get_collections().collections}
        if collection in existing:
            qdrant.delete_collection(collection_name=collection)
        with con:
            con.execute("DELETE FROM embedding_cache WHERE model_id = ?", (model_key,))

    vector_dim = 0
    embedded_now = 0
    now = datetime.now(timezone.utc).isoformat()

    if to_embed:
        with EmbeddingClient(cfg) as emb:
            # Process in chunks of `bs * 4` so Qdrant upserts stream steadily without hoarding RAM
            stream_chunk = max(bs * 4, 256)
            for i in range(0, len(to_embed), stream_chunk):
                slice_items = to_embed[i : i + stream_chunk]
                docs = [item[1] for item in slice_items]
                vecs = emb.embed_passages(docs, batch_size=bs)
                if vector_dim == 0 and vecs:
                    vector_dim = len(vecs[0])
                    ensure_qdrant_collection(qdrant, collection, vector_dim)

                points: list[qm.PointStruct] = []
                cache_updates: list[tuple[str, str, str, str]] = []
                for (row, _doc, thash), vec in zip(slice_items, vecs, strict=True):
                    eid = str(row["id"])
                    tags = json.loads(row["tags_json"] or "[]")
                    payload: dict[str, Any] = {
                        "entity_id": eid,
                        "entity_type": str(row["entity_type"]),
                        "name": str(row["name"]),
                        "slot": str(row["slot"] or ""),
                        "support_status": str(row["support_status"]),
                        "tags": [str(t) for t in tags],
                    }
                    points.append(qm.PointStruct(id=entity_uuid(eid), vector=vec, payload=payload))
                    cache_updates.append((eid, model_key, thash, now))

                qdrant.upsert(collection_name=collection, points=points, wait=True)
                with con:
                    con.executemany(
                        """
                        INSERT OR REPLACE INTO embedding_cache
                            (entity_id, model_id, text_hash, updated_at)
                        VALUES (?, ?, ?, ?)
                        """,
                        cache_updates,
                    )
                embedded_now += len(points)
    else:
        # Probe existing collection vector dim if nothing needed re-embedding
        existing = {c.name for c in qdrant.get_collections().collections}
        if collection in existing:
            info = qdrant.get_collection(collection_name=collection)
            vc = info.config.params.vectors
            if hasattr(vc, "size"):
                vector_dim = int(vc.size)

    deleted_stale = 0
    if stale_ids and not recreate:
        qdrant.delete(
            collection_name=collection,
            points_selector=qm.PointIdsList(points=[entity_uuid(eid) for eid in stale_ids]),
            wait=True,
        )
        with con:
            con.executemany(
                "DELETE FROM embedding_cache WHERE entity_id = ? AND model_id = ?",
                [(eid, model_key) for eid in stale_ids],
            )
        deleted_stale = len(stale_ids)

    con.close()
    qdrant.close()

    elapsed = time.perf_counter() - t0
    dps = (embedded_now / elapsed) if elapsed > 0 and embedded_now > 0 else 0.0
    _tot, _avail, ram_pct = _read_meminfo_gib()

    warnings: list[str] = []
    if embedded_now >= 200 and dps < 40.0:
        warnings.append(
            f"Slow embedding throughput ({dps:.1f} docs/s). Check llama-server GPU offload (-ngl 99) and batch size."
        )
    if ram_pct >= 75.0:
        warnings.append(f"High WSL2 RAM usage ({ram_pct:.1f}%).")

    return IndexStats(
        collection=collection,
        total_eligible=len(rows),
        embedded_now=embedded_now,
        skipped_cached=len(rows) - embedded_now,
        deleted_stale=deleted_stale,
        vector_dim=vector_dim,
        elapsed_seconds=elapsed,
        docs_per_second=dps,
        wsl_ram_used_pct=ram_pct,
        warnings=warnings,
    )
