---
name: poe2-synergy-seeding
description: >-
  Pre-seed and refresh Qdrant (`poe2_synergies`, `poe2_gear_combos`, `poe2_repair_patterns`)
  and SQLite `research_ledger` with lightweight, PoB2-benchmarked PoE2 mechanic synergies,
  defensive packages, and rejected-trap warnings BEFORE synthesizing full builds.
  Triggered by broad user requests like "прогрей qdrant под melee/range/caster/summon",
  "найди и занеси связки", "заполни базу механик", or "перепроверь устаревшие связки".
---

# PoE2 SynergyLab — Qdrant Pre-Seeding & Revalidation Runbook

This workflow discovers, benchmarks, prices, and stores **reusable PoE2 mechanic building blocks** in Qdrant **without running full build synthesis**. Limits (`max_candidates_per_run`, `max_save_per_run`, price tier buckets `budget / comfort / endgame / chase`, and archetype-to-rig mappings) come automatically from root [`settings.yaml`](../../../settings.yaml) — the user only needs to name a broad archetype (`melee`, `range`, `caster`, `summon`, or `defense`) or topic.

## Golden Rule (Anti-Dogma)
- Everything written into `poe2_synergies` is a **benchmarked hypothesis**, NEVER absolute truth.
- Real build synthesis (`poe2-build-synthesis`) recalls these entries as hints (`settings.yaml → synergies.recall_mode: hints_only`), re-tests them inside the real build, and calls `synergy_lab(action="revalidate", ...)` to confirm, degrade, or supersede them.

---

## Step-by-Step Procedure

### 1. Inspect Coverage & Active `settings.yaml` Limits
- Call `synergy_lab(action="stats")` and `synergy_lab(action="list_rigs", archetype=<melee|range|caster|summon|None>)`.
- Check:
  - Current coverage gaps (`by_archetype`, `by_role`, `by_price_tier`, `stale_commit_count`).
  - Active limits from `settings.yaml`: `max_candidates_per_run`, `max_save_per_run`, `price_tier_caps_divines` (`budget`, `comfort`, `endgame`, `chase`), `store_rejected_traps`.
  - **Do NOT artificially cut off expensive synergies (e.g. `<= 3 Div`)** — test across ALL tiers (`budget`, `comfort`, `endgame`, `chase`) and let `SynergyLab` tag each entry with its live `price_tier` and `value_per_divine`.

### 1.5. Auto-Add Missing Benchmark Rig (Zero Code Edits!)
- **NEVER edit Python (`rigs.py`) or Lua (`patcher.lua`) files during seeding or build synthesis!**
- Rigs live in modular YAML files under `config/rigs/<archetype>.yaml` (`melee.yaml`, `range.yaml`, `caster.yaml`, `summon.yaml`), sharing armour presets from `config/rigs/_common.yaml`.
- If the user asks to seed Qdrant for a weapon/ascendancy/playstyle not yet covered by `list_rigs` (e.g., Dual Claws, 2H Axe, Talisman, Blood Mage), **automatically register a new reusable rig** via:
  ```text
  synergy_lab(action="save_rig", rig_spec={...}, validate_in_pob2=True)
  ```
  - Always verify real PoE2 1.0 base names & active skill names in SQLite first (`search_entities`).
  - `validate_in_pob2=True` checks `validate_skills=True` and `Full DPS > 0` live in PoB2 before appending the compact ~25-line entry into `config/rigs/<archetype>.yaml`.
  - Mention any newly added rig in your final summary report!

### 2. Discover Candidate Hypotheses (First-Principles, Zero Raw Vendor Reads)
Pick 1–2 rigs from `archetype_rigs` for the requested broad archetype (e.g., for `melee`: `melee_quarterstaff`, `melee_2h_mace`, `melee_1h_shield`, `melee_spear`):
- Call `query_mechanics_graph(action="synergies", concepts=[...], include_unsupported=True)` to surface cross-entity chains (`CONVERTS_TO`, `GENERATES -> CONSUMES`, `SCALES_WITH`, defensive layers).
- Call `search_entities(query=..., only_obtainable=True, limit=15)` and `hypothesis_lab(action="unique_candidates", only_obtainable=True, focus=...)` across multiple roles:
  - `offense_core`: unique + keystone, unique + support/Lineage support, unique + rune/jewel, ascendancy + skill mechanics.
  - `defense_layer`: ES/EV/Armour/Block/Deflection/Phys-taken-as-Ele packages.
  - `sustain` / `utility_comfort`: boss mana sustain, leech, recovery, clear speed.
- Skip unobtainable legacy uniques (`only_obtainable=True`). Check `synergy_lab(action="query", ...)` to avoid re-testing already fresh entries (unless refreshing `[STALE_PATCH]` / `[PRICE_DRIFTED]` entries).

### 3. Benchmark on Lightweight Rigs (A, B, A+B)
- For multi-component combos (2–3 pieces), call `synergy_lab(action="probe_combo", rig_name=..., title=..., components=[...], decompose_components=True)` to measure:
  - `delta_dps_pct`, `delta_ehp_pct`, `delta_phys_max_hit_pct`
  - **`synergy_bonus_pct`** $= \Delta(A+B) - (\Delta A + \Delta B)$ (separates true multiplicative synergies from two unrelated strong items)
  - Live SQLite unique cost (`cost_divines`, `price_weight`, `price_tier`, `value_per_divine`) — **0 Trade2 API calls**
  - Automatic `ModParser` red-mod check (`red_mods`) and legacy unique guard.
- For broad sweeps of single uniques / supports / runes / keystones (up to `max_candidates_per_run` from `settings.yaml`), call `synergy_lab(action="sweep_pairs", rig_name=..., candidates=[...])`.

### 4. Filter & Commit to Qdrant (`Anti-Trash Gate`)
Call `synergy_lab(action="commit", entries=[...], sync_to_ledger=True)` ONLY for:
- **`VERIFIED`** — passed the gate (`DPS >= min_dps_gain_pct`, or `EHP/PhysMaxHit >= min_ehp_gain_pct`, or `synergy_bonus_pct >= min_synergy_bonus_pct`, or solves critical sustain) with zero unparsed red-mod caveats.
- **`ESTIMATED`** — contains `PARTIAL` / `UNSUPPORTED` red mods that PoB2 under-reports; include exact red-mod text and honest explanation in `summary`.
- **`REJECTED`** *(if `store_rejected_traps: true`)* — ONLY high-value **traps / myths** (e.g., an interaction players expect to work in PoE2 1.0 that actually gives `0%` or breaks sustain), so future build agents don't waste time on them.
- Discard mediocre noise (`+2% DPS`, no synergy) — do NOT pollute Qdrant!
- Set `also_save_gear_combo=True` + `slot=...` for strong single-slot unique/rare value items (routes into `poe2_gear_combos`), and `repair_deficit_kind=...` for verified deficit solvers (routes into `poe2_repair_patterns`).

### 5. Revalidation Mode (Refreshing Stale Synergies)
When the user asks *"перепроверь устаревшие связки"* (or after a PoB2 patch):
- Query stale entries (`STALE_PATCH`, `PRICE_DRIFTED`, `NEEDS_RECHECK`), re-run `probe_combo` on their native rig, and call `synergy_lab(action="revalidate", ...)` to confirm, degrade, or supersede them.

### 6. Concise Report to User
Always conclude with a compact Russian summary table:
- **Архетип / Стенды**, сколько гипотез проверено (`N`), сколько записано (`VERIFIED` / `ESTIMATED` / `REJECTED`).
- Таблица записанных связок: `Название | Роль | Тир / Цена (Div) | ΔDPS | ΔEHP / PhysHit | SynBonus | Вердикт | Куда записано`.
- Итоговый счётчик точек в Qdrant (`poe2_synergies`, `poe2_gear_combos`, `poe2_repair_patterns`).
