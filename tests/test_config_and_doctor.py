"""Smoke tests for Phase 0 configuration and environment helpers."""

from __future__ import annotations

from poe2_workbench.config import get_settings
from poe2_workbench.doctor import _read_meminfo_gib


def test_default_settings() -> None:
    s = get_settings()
    assert s.qdrant_url.startswith("http")
    assert s.embedding_model == "intfloat/multilingual-e5-large"
    assert s.embedding_query_prefix == "query: "
    assert s.embedding_passage_prefix == "passage: "


def test_read_meminfo_gib() -> None:
    total, avail, pct = _read_meminfo_gib()
    assert total > 0
    assert 0 <= avail <= total
    assert 0.0 <= pct <= 100.0
