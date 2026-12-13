---
name: poe2-embedding-eval
description: >-
  Benchmark embedding models, GGUF quantizations (F16 vs Q8_0), document templates,
  and search modes (FTS5 exact vs Qdrant dense vs Hybrid RRF) on the RU/EN golden
  query dataset, while monitoring throughput and WSL2 RAM. Use when tuning semantic search.
---

# PoE2 Embedding & Retrieval Eval Runbook

## Steps

1. **Verify Health & Baseline RAM:**
   - Run `uv run workbench doctor` and confirm `Qdrant` and `Embedding Server` are `OK`, noting baseline `WSL2 Memory`.

2. **Run Retrieval Benchmark:**
   - Run `uv run python evals/retrieval_eval.py` (evaluates `exact`, `semantic`, and `hybrid` on [golden_queries.yaml](../../../evals/golden_queries.yaml)).
   - Inspect **Recall@5**, **Recall@15**, **MRR@10**, **NDCG@10** separately for `ru`, `en`, and `all`, plus `p50/p95 ms` latency and `WSL2 RAM`.

3. **Diagnose Misses:**
   - Inspect `misses_in_top5` in `data/eval_report.json` to see why any expected entity ranked outside Top 5 (missing field in `format_entity_document`, E5 prefix mismatch, or noisy dedup).

4. **A/B Test Template or Quantization Changes:**
   - Test alternative template or model into a temporary Qdrant collection (`workbench index-qdrant --template raw` or different `.env` `EMBEDDING_MODEL`) without overwriting production data until Recall/MRR improves.
   - Warn the user immediately if indexing throughput drops below `40 docs/s` or `WSL2 RAM` exceeds `75%`.
