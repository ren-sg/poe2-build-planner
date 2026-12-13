"""Hybrid search: Qdrant dense vectors (multilingual-e5-large) + SQLite FTS5 RRF."""

from poe2_workbench.search.embeddings import EmbeddingClient
from poe2_workbench.search.hybrid import HybridSearcher, SearchHit
from poe2_workbench.search.qdrant_index import IndexStats, index_sqlite_to_qdrant

__all__ = [
    "EmbeddingClient",
    "HybridSearcher",
    "IndexStats",
    "SearchHit",
    "index_sqlite_to_qdrant",
]
