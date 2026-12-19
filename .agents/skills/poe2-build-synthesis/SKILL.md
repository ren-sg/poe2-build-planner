---
name: poe2-build-synthesis
description: >-
  Synthesize, optimize, and benchmark Path of Exile 2 builds from first principles
  using BuildStateMachine (split UNIQUE_GEAR -> RARE_GEAR with backtracking & value-aware rollback),
  poe2-mechanics-mcp, pob2-engine-mcp, and 4 Qdrant collections (poe2_entities, poe2_build_states,
  poe2_repair_patterns, poe2_gear_combos). Enforces current-league non-legacy unique filtering (max 2-3 uniques),
  live economy pricing & continuous price_weight (100 Div = 100.0), 2-3 affix rare combo realism
  (stage Divine caps 10/25/150 Div), configurable Chaos Res (optional 0-20% comfort, 50%+ endgame),
  native skill/weapon tag validation, honest PoB2 Configuration & 17 Quest Rewards,
  configurable Defense × DPS × Comfort triad weights, 3-stage Progression Curve, PoB2 export,
  and matching NeverSink filter overlays.
---

# PoE2 First-Principles Build Synthesis Runbook (State Machine Pipeline)

> Detailed architecture & routing tables: [docs/AGENT_QUICKSTART.md](../../../docs/AGENT_QUICKSTART.md) and [docs/BUILD_PIPELINE.md](../../../docs/BUILD_PIPELINE.md).

## Step 0 — Agent Entry Mode (Intake Questions vs Direct Brief)
1. **Preflight (always fast, zero raw vendor reads):**
   - `workbench_status()`
   - `research_ledger(action="get_comfort_profile")` + `hypothesis_lab(action="list_modules")`
   - `research_ledger(action="list", limit=10)`
2. **Choose Entry Mode:**
   - **Open-ended request** (e.g., *"собери билд"*, *"хочу Монка"*): ask **ONE compact batch of 5 intake questions** (archetype/skill, target stage `budget|comfort|endgame` or 3-stage curve, Triad weights + DPS/EHP goals, unique/league policy, optional `poe.ninja` URL & NeverSink filter).
   - **Explicit brief** (user already specified class/skill/goals): map directly to `BuildTargets` + blueprint parameters, state defaults briefly, and begin synthesis immediately.

## Hard Guardrails & Weighted Targets (`BuildTargets`)
- **Stage Guardrails & Economy Budgets (defaults, editable in root `settings.yaml`):**
  - `budget`: `min_full_dps >= 150k` (target `500k`), `EHP >= 15k`, `Phys Max Hit >= 5.5k`, `max_unique_items <= 2`, **Budget `<= 10 Div`** (slot `<= 2.5 Div`, `0` expensive 2-mod combos), **Chaos Res optional (`0%`)**.
  - `comfort`: `min_full_dps >= 500k` (target `2M`), `EHP >= 20k`, `Phys Max Hit >= 7k`, `max_unique_items <= 3`, **Budget `<= 25 Div`** (slot `<= 6 Div`, **`0` triple-chase jackpots** like `+5 skills + 170% spell + 50% extra`), **Chaos Res optional (`0–20%`)**.
  - `endgame`: **`min_full_dps >= 1M` (target `5–6M+`)**, `EHP >= 25k` (target `50k`), `Phys Max Hit >= 8k` (target `14k`), `Ele Max Hit >= 25k`, `max_unique_items <= 3`, **Budget `<= 150 Div`** (slot `<= 40 Div`), **Chaos Res `>= 50%`**, `min_triad_score >= 78`.
- **Economy Preflight:** Call `hypothesis_lab(action="economy_prices", limit=5)` and `hypothesis_lab(action="economy_weights", stage=...)` to verify live unique prices, `rare_slot_market_multipliers`, and editable 2–3 affix rules. If prices are stale or user asks to refresh, follow `.agents/skills/poe2-price-sync/SKILL.md`.
- **Non-Legacy / Current-League Uniques Only:**
  - Always pass `only_obtainable=True` to `search_entities` and `hypothesis_lab(action="unique_candidates")` (optionally `league="..."`).
  - Never equip `"No longer obtainable"` legacy uniques (`The Deepest Tower`, `Infernoclasp`, `Wylund's Stake`, etc.) and never exceed `max_unique_items`.
- **Zero Dead Supports / Honest Single-Primary Full DPS:** ALWAYS pass `build_session(action="validate_skills")` (`valid: true`, 0 issues). NEVER tick `include_in_full_dps=True` on two competing self-cast/attack skills simultaneously (e.g., `Firestorm + Flameblast`); only **1 primary active skill** may be in Full DPS unless the secondary skill is genuinely asynchronous/triggered (`Totem`, `Minion`, `Meta/Trigger`, `Tempest Bell`, `Lightning Rod`, `Orb of Storms`, `Solar Orb`, `Frost Bomb`, `Living Bomb`, `Sigil`).
- **Realistic Non-Mirror Gear:** Use `hypothesis_lab(action="suggest_affix", stage=..., slot=...)` and ALWAYS pass `build_session(action="audit_gear", stage=...)` (no 6×T1 mirror rares, respect stage chase-mod caps, include Quality, Runes/Soul Cores, Anoint, Jewels, Flasks, Charms).
- **Playability & Live-PoB2 Dynamic Tree Efficiency Invariants:**
  - Draft trees with `tree_plan(action="optimize", ...)` and ALWAYS finish with **`tree_efficiency(session_id=..., action="optimize")`** + **`tree_efficiency(action="audit")`** (`pob2-engine-mcp`), which derives dynamic weights from exact skill/gear/deficits, measures real live PoB2 `%ΔDPS / %ΔEHP` per branch (catching class-specific overrides like Witch Minion vs Sorceress ES nodes), prunes dead-weight/off-archetype branches, tests 30% novel candidates, and saves strategies to Qdrant with novelty decay.
  - Require **`dead_end_points == 0`**, **`redundant_cycle_points == 0`**, **`dead_weight_count == 0`**, **`off_archetype_count == 0`**, and **`unspent_passive_points <= 2`**.
  - Boss-viable Mana & Life-Cost sustain (`mana_regen + mana_leech >= mana_cost_per_sec`; if `life_cost_per_sec > 0` via Lifetap / `Atalui's Bloodletting`, require `life_regen + life_leech >= life_cost_per_sec`), `NetLifeRegen >= 0`, `AoE >= 1.4m`, `1–4` active buttons, `Spirit Unreserved >= 0`, all 17 Quest Rewards, and **strictly honest `pinnacle_boss` Configuration** (verify every ticked flag like `useRage` / `multiplierRage` / `conditionEnemyBlinded` has a real source in skills, items, or tree!).
- **Red-Mod Honesty:** Check `audit_unsupported_mods` + `unparsed_mod_count`; tag any Custom Mod approximation `ESTIMATED`.
- **Qdrant Synergies Are Hints, NEVER Dogma (`settings.yaml → synergies.recall_mode: hints_only`):**
  - Optionally call `synergy_lab(action="query", ...)` during `CONCEPT` to see previously benchmarked combos and `REJECTED` traps.
  - NEVER copy a recalled synergy blindly: re-test it inside the real PoB2 build session, benchmark it against fresh candidates outside Qdrant, and call **`synergy_lab(action="revalidate", ...)`** at the end to confirm, degrade (if weak/nerfed in native archetype), mark cross-archetype incompatibility, or supersede it if you found a better variant.
- **Exploration Quota (Anti-Comfort-Trap 70/30 Rule):** Treat `poe2_synergies`, `research_ledger` & Qdrant memory as a *baseline to beat*, never a cookie-cutter template. Every new build MUST execute:
  1. ≥ 1 fresh `query_mechanics_graph` synergy search (including `PARTIAL` / red unsupported mods),
  2. ≥ 1 isolated `probe_mechanic` verifying a build-specific scaling/conversion/defense hypothesis,
  3. ≥ 2 novel/untested candidates in `sweep_candidates` (uniques, keystones, supports, or defense layers not used in prior builds).
  Refresh `research_ledger` whenever a fresh mechanic beats an older baseline or regresses on a new PoB2 patch (`[STALE_PATCH]`).

## State Machine Execution Pipeline (`INIT → ... → EVALUATE ⇄ BACKTRACK → FINALIZE`)

### Fast Path (Preset Archetypes)
Call `synthesize_build(...)` on `pob2-engine-mcp` (supports `warbringer_sunder_slam`, `invoker_ice_strike`, `deadeye_lightning_arrow`, custom `BuildTargets` overrides, `poeninja_reference_url`, and automatic Qdrant `poe2_build_states` + `poe2_repair_patterns` memory).

### Custom Build Path (Manual FSM Loop via MCP Tools)
1. **CONCEPT & CALIBRATION:**
   - Query `search_entities(..., only_obtainable=True)` + `query_mechanics_graph(action="synergies", concepts=[...])` + `audit_unsupported_mods(...)`.
   - Optionally load a `poe.ninja` reference (`build_session(action="load")`, `extract_patterns`) and distill compact insights (`<= 900 chars`) into `research_ledger(category="poeninja_insight")`.
2. **SKILLS:**
   - `build_session(action="create")` with `set_quest_rewards(preset="endgame_balanced")` + `set_config(preset="pinnacle_boss")`.
   - Add main skill (`include_in_full_dps=True`) + combo/secondary skills (realistic `count`) → verify `validate_skills` → rank supports with `sweep_candidates(category="support", metric="offence.full_dps")`.
3. **PASSIVE_TREE:**
   - Route keystones, scaling/defensive notables, 2–4 Jewel Sockets, and 8/8 Ascendancy via `tree_plan(action="steiner")`.
   - Verify `hypothesis_lab(action="audit_tree")` (`dead_end_points == 0`) and discover 1–5 pt pivots/anoints via `hypothesis_lab(action="tree_alternatives")`.
4a. **UNIQUE_GEAR (Mechanic-Enabling Uniques FIRST):**
    - Discover obtainable, budget-fitting uniques via `hypothesis_lab(action="unique_candidates", only_obtainable=True, focus=...)` prioritizing skill synergies, non-standard defenses, and DPS multipliers (low weight on basic resists), strictly within `max_unique_price_divines` and `uniques <= max_unique_items`.
4b. **RARE_GEAR (Patch Holes & Cheap 2–3 Affix Combos):**
    - Fill all remaining slots with realistic SQLite-backed rares (patching Ele Res ≥ 75%, attributes, mana sustain, pool, and optional/endgame Chaos Res) + runes/soul cores + anoint + jewels + flasks/charms.
    - Verify `build_session(action="audit_gear", stage=...)` — **zero `UNREALISTIC_AFFIX_COMBO` or `ITEM_OVER_BUDGET` flags**.
    - Every synthesis iteration MUST perform ≥ 1 combo+price discovery pass (rewarding cheap high-ROI combos and allowing controlled Triad concessions up to `max_triad_concession` when compensated by major item cost savings, without looping).
5. **BUFFS_CONFIG:**
   - Add Spirit buffs & debuff kit (Curse/Mark/Exposure) (`1–4` active buttons) and verify honest combat flags via `build_session(action="get_config", only_non_default=True)`.
6. **EVALUATE ⇄ BACKTRACK Loop (Never Loop Infinitely):**
   - Run `compare_builds(session_ids=[...], triad_weights=..., include_audits=True, stage=...)`.
   - If ANY hard gate or weighted target fails, route back to the responsible stage:
     - `INVALID_SKILLS` / support DPS gap → **`SKILLS`**
     - `TREE_DEAD_ENDS` / `ATTR_DEFICIT` / notable pivots → **`PASSIVE_TREE`**
     - `LEGACY_UNIQUE` / `TOO_MANY_UNIQUES` / `UNIQUE_OVER_BUDGET` → **`UNIQUE_GEAR`**
     - `UNREALISTIC_AFFIX_COMBO` / `ITEM_OVER_BUDGET` / `ELE_RES` / `CHAOS_RES` / `MANA` / `UNREALISTIC_GEAR` / weapon DPS / EHP / Phys Max Hit → **`RARE_GEAR`** (with passive tree compensation via `rank_node_combos`)
     - `SPIRIT_DEFICIT` / `NEGATIVE_LIFE_REGEN` / `TOO_MANY_BUTTONS` / debuff kit → **`BUFFS_CONFIG`**
   - Revert any mutation that worsens hard fails or crashes Triad score (greedy checkpoint guard). Stop once converged or after hitting the retry budget (`max_iterations` / `stagnation_limit`), restoring the globally best snapshot.
7. **FINALIZE, POPULATE PoB2 NOTES & DELIVER:**
   - Benchmark **2–3 alternative main attack skill gems** (DPS vs AoE/comfort).
   - **ALWAYS populate the PoB2 `Notes` tab before/during export** (`build_session(action="set_notes", session_id=..., notes=...)` or `build_session(action="export", ..., notes=...)`, using PoB2 color tags like `^xFFCC00...^7`):
     - Итоги билда (стадия, бюджет в Div, метрики на `pinnacle_boss`),
     - Ключевые механики, синергии, красные моды и оговорки EHP,
     - Приоритет статов по слотам и порядок поиска/покупки гира и камней,
     - Гайд по левелингу (`lvl 1 → акты → ранние карты → переход в билд`) и доступные альтернативные скиллы по уровням.
   - Present: **Card of Metrics**, **Defense Architecture + EHP Caveats**, **FSM Transition / Backtracking Table**, **3-Stage Progression Curve**, **Leveling 1 → Comfort Guide + Gear/Gem Priority**, **Alternative Main Skills & Tree/Unique Swaps**, **Red-Mod Audit**, and **What Was Discovered Fresh (new probes/candidates tested & rejected hypotheses)**.
   - Export via `build_session(action="export", session_id=..., to_windows_pob2=True, notes=...)` (`builds/YYYY-MM-DD/<slug>/` + Windows PoB2 XML) and optionally compile matching NeverSink `.filter` via `poe2-filter-overlay`.
