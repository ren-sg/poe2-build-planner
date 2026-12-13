---
name: poe2-patch-sync
description: >-
  Synchronize PathOfBuilding-PoE2 and NeverSink upstream repos, re-index SQLite+FTS5
  and Qdrant incrementally, ingest official PoE2 patch notes URLs, and produce a
  concise patch diff + stale research ledger report. Use after any game patch or PoB2 update.
---

# PoE2 Patch Sync & Diff Runbook

## Steps

1. **Pull & Re-index Game Data:**
   - Run `uv run workbench sync --pull` (fast-forwards `vendor/PathOfBuilding-PoE2` and `vendor/NeverSink-Filter-for-PoE2`, archives previous DB snapshot if commit changed, runs LuaJIT ETL + ModParser audit, and writes `data/diffs/diff_<prev>_to_<curr>.md`).

2. **Incrementally Update Qdrant Vectors:**
   - Run `uv run workbench index-qdrant` (uses SHA-256 `embedding_cache` so only changed/new entities hit `llama-server`).
   - Confirm speed (`docs/s`) and WSL2 RAM (`< 75%`).

3. **Ingest Official GGG Patch Notes (if provided):**
   - Call `patch_diff(action="ingest_patch_notes", source="<url_or_file>", version="<ver>")` (or CLI `uv run workbench patch-notes ingest <url> --version <ver>`).
   - Call `patch_diff(action="alerts", version="<ver>")` to review `PENDING_IN_POB2` items (changes announced in patch notes that may not yet be reflected in PoB2 `src/Data`).

4. **Review Impact & Stale Notes:**
   - Call `patch_diff(action="diff_snapshots")` to highlight newly supported **Red → Green** mods, **Green → Red** regressions, and nerfed/buffed entities.
   - Call `research_ledger(action="list")` and flag any entries with `is_stale: true` for re-verification.

5. **Quick Retrieval Sanity Check:**
   - Run `uv run python evals/retrieval_eval.py` to confirm Qdrant hybrid Recall@15 has not regressed.
