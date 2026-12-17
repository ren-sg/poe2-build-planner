---
name: poe2-patch-sync
description: >-
  Synchronize PathOfBuilding-PoE2 and NeverSink upstream repos, re-index SQLite+FTS5
  (with non-legacy/current-variant unique filtering) and all 3 Qdrant collections
  (poe2_entities, poe2_build_states, poe2_repair_patterns), ingest official PoE2 patch
  notes URLs, and produce a concise patch diff + stale research ledger report.
---

# PoE2 Patch Sync & Diff Runbook

## Steps

1. **Pull & Re-index Game Data (with Non-Legacy Unique Filtering):**
   - Run `uv run workbench sync --pull` (fast-forwards `vendor/PathOfBuilding-PoE2` and `vendor/NeverSink-Filter-for-PoE2`, archives previous DB snapshot if commit changed, runs modular LuaJIT ETL + ModParser audit + Current-variant & obtainability tagging, and writes `data/diffs/diff_<prev>_to_<curr>.md`).
   - Confirm unobtainable legacy uniques are tagged `is_obtainable = 0` and excluded from embeddings.

2. **Incrementally Update All 3 Qdrant Collections:**
   - Run `uv run workbench index-qdrant --all-collections` (uses SHA-256 `embedding_cache` so only changed/new entities hit `llama-server`, and ensures `poe2_build_states` + `poe2_repair_patterns` are ready).
   - Verify with `uv run workbench qdrant-stats` and `uv run workbench doctor` (WSL2 RAM `< 75%`).

3. **Ingest Official GGG Patch Notes (if provided):**
   - Call `patch_diff(action="ingest_patch_notes", source="<url_or_file>", version="<ver>")` (or CLI `uv run workbench patch-notes <url> --version <ver>`).
   - Call `patch_diff(action="alerts", version="<ver>")` to review `PENDING_IN_POB2` items.

4. **Review Impact & Stale Notes:**
   - Call `patch_diff(action="diff_snapshots")` to highlight newly supported **Red → Green** mods, **Green → Red** regressions, and nerfed/buffed entities.
   - Call `research_ledger(action="list")` and flag any entries with `is_stale: true` for re-verification.

5. **Quick Retrieval & Regression Sanity Check:**
   - Run `uv run python evals/retrieval_eval.py` (verify Qdrant hybrid Recall@15 `>= 0.90`).
   - Run `uv run ruff check src tests && uv run pytest -q`.
