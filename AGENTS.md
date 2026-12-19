# PoE2 First-Principles Research Workbench — Agent Rules

> **Quick Onboarding for Agents in a New Chat:** Read [settings.yaml](settings.yaml) (active league, budgets `10 / 25 / 150 Div`, Triad weights, `synergies.recall_mode` & seeding limits), [docs/SETTINGS_AND_PROMPTS.md](docs/SETTINGS_AND_PROMPTS.md) (YAML reference & prompt examples), [docs/AGENT_QUICKSTART.md](docs/AGENT_QUICKSTART.md), [docs/BUILD_PIPELINE.md](docs/BUILD_PIPELINE.md), `.agents/skills/poe2-synergy-seeding/SKILL.md` (when seeding Qdrant synergies), and `.agents/skills/poe2-price-sync/SKILL.md` (when updating PoE2 prices).

## 1. First-Principles Mandate & Anti-Comfort-Trap Protocol (70/30 Rule)
- Every build MUST be synthesized from first principles using verified PoE2 game mechanics, graph synergies, and isolated headless PoB2 probes — NEVER copy a meta build 1-to-1.
- **Memory & Qdrant Synergies Are Hypotheses, NEVER Absolute Truth (`settings.yaml → synergies`):**
  - Prior findings in `poe2_synergies`, `research_ledger`, `poe2_build_states`, `poe2_gear_combos`, and `poe2_repair_patterns` are **starting hints** (`recall_mode: hints_only` by default), NOT cookie-cutter templates.
  - Whenever an agent recalls a synergy from `poe2_synergies` during build synthesis, it MUST **re-verify it live in the real PoB2 build session** (never trust cached rig `%ΔDPS/%ΔEHP` or prices blindly — pay attention to `STALE_PATCH`, `PRICE_DRIFTED`, `NEEDS_RECHECK`, `CROSS_ARCHETYPE`, `DEGRADED` flags), benchmark it against fresh candidates outside Qdrant, and call **`synergy_lab(action="revalidate", ...)`** to confirm, degrade (native archetype only), mark cross-archetype incompatibility, or supersede it if a better variant is found.
- **Mandatory Fresh Exploration Budget (per new build):**
  - Run at least **1 fresh `query_mechanics_graph` synergy search** (including checking `PARTIAL` / red unsupported mods that PoB2 might under-report).
  - Run at least **1 isolated `probe_mechanic`** testing a build-specific scaling, conversion, or defensive interaction hypothesis.
  - Benchmark at least **2 novel/untested candidates** in `sweep_candidates` (uniques, keystones, supports, or defense layers NOT used in prior saved builds).
  - Refresh knowledge in-place: update `poe2_synergies` via `synergy_lab` and `research_ledger` whenever a new mechanic beats an older baseline or regresses after a PoB2 patch; `BuildStateMachine` refreshes `poe2_repair_patterns` in-place with `pob2_commit` freshness and novelty decay (`usage_count`) so overused crutches cannot monopolize recall.
- `poe.ninja` is allowed ONLY optionally during initial tuning/calibration (via `build_session(action="load", xml_or_code=<url>)` or `synthesize_build(poeninja_reference_url=...)`) to calibrate realistic DPS/defense targets or inspect mechanical patterns via `extract_patterns`. Distill verified insights into compact `research_ledger(category="poeninja_insight")` notes rather than keeping raw builds.

## 2. Token-Budget Discipline & Modularity
- NEVER read raw files inside `vendor/PathOfBuilding-PoE2/src/Data/`, `vendor/PathOfBuilding-PoE2/src/TreeData/`, or full PoB2 XML exports directly into LLM context.
- Always query structured data via `poe2-mechanics-mcp` (compact projection, strict `limit`) and simulate via `pob2-engine-mcp` (stateful `session_id`, delta-only responses, batch `sweep_candidates`, compact `extract_patterns`, `synthesize_build`).
- Persist verified mechanics, gear/buff patterns, and calibration insights in SQLite `research_ledger` (concise summaries `<= 900 chars`) and let `BuildStateMachine` persist build checkpoints & learned fixes in Qdrant (`poe2_build_states`, `poe2_repair_patterns`).
- Keep all code modules strictly OOP and `<= 1000` lines per file (`test_all_source_and_lua_files_under_1000_lines` enforces this).

## 3. Red-Mod Honesty Protocol
- Always inspect `ModParser` support status (`SUPPORTED` / `PARTIAL` / `UNSUPPORTED_EXPLICIT` / `UNSUPPORTED_UNPARSED`) before trusting PoB2 calculated numbers.
- Never assume an unsupported (red) mod is weak because PoB2 outputs `0`.
- Any Custom Mod approximation used to model a red mod MUST be explicitly tagged `ESTIMATED` with its formula rationale.

## 4. Upstream Immutability
- NEVER edit files inside `vendor/PathOfBuilding-PoE2/` or `vendor/NeverSink-Filter-for-PoE2/`.
- All Lua bridges (`engine/lua/`), ETL scripts, synthesis State Machine modules, and item filter overlays live outside `vendor/` so `git pull --ff-only` stays clean.

## 5. PoE2 Math, Non-Legacy Uniques, Skill Tags & Realistic Gear Guardrails
- Damage conversion in PoE2 scales ONLY with modifiers to the final damage type (unlike PoE1).
- **Current-League Non-Legacy Uniques & Unique Cap:** ALWAYS filter `only_obtainable=True` in `search_entities` and `hypothesis_lab(action="unique_candidates")`. NEVER equip `"No longer obtainable"` legacy uniques (e.g., `The Deepest Tower`, `Infernoclasp`, `Wylund's Stake`), ALWAYS use `Current` unique variants, and enforce the unique slot cap (`max_unique_items <= 3`, `<= 2` on budget) so builds stay balanced with realistic rares.
- ALWAYS run `build_session(action="validate_skills")` before finalizing any build to guarantee zero dead supports or weapon-type mismatches.
- **Honest Single-Primary Full DPS Rule:** NEVER tick `include_in_full_dps=True` on two competing self-cast or self-attack skills simultaneously (e.g., `Firestorm + Flameblast` — you cannot cast both at 100% uptime!). Only **1 primary active skill** may be in Full DPS; secondary skills may co-count in Full DPS ONLY if they are genuinely **asynchronous / passive / triggered** (`Totem`, `Minion`, `Meta/Trigger`, `Tempest Bell`, `Lightning Rod`, `Orb of Storms`, `Solar Orb`, `Frost Bomb`, `Living Bomb`, `Sigil`).
- NEVER fabricate mirror-tier 6×T1 max-roll rare items OR league-start/mid-budget multi-chase-mod trade jackpots! Always pass `build_session(action="audit_gear", stage=...)` (chase-mod caps: `budget <= 1`, `comfort <= 2`, `endgame <= 3` non-weapon chase mods) with achievable rolls from SQLite `suggest_affix`, plus Quality, Runes/Soul Cores, Amulet Anoints, Jewels, Flasks, and Charms.
- **Dynamic Live-PoB2 Tree Efficiency & Zero Wasted Nodes:** Never trust static keyword heuristics alone (classes like Witch vs Sorceress override starting node mods in PoB2!). After initial routing (`tree_plan(action="optimize", ...)`), ALWAYS run **`tree_efficiency(session_id=..., action="optimize")`** (live PoB2 `evaluate_tree_power` with `DynamicBuildWeightProfile` derived from exact skill/gear/deficits + 70/30 exploration + Qdrant strategy memory with novelty decay) and **`tree_efficiency(action="audit")`**: require **`dead_end_points == 0`**, **`redundant_cycle_points == 0`**, **`dead_weight_count == 0`**, **`off_archetype_count == 0`**, and **`unspent_passive_points <= 2`**.
- Validate hard invariants: Resistance caps (`>= 75%` Ele, non-negative Chaos / `>= 20%` endgame), healthy EHP (`>= 15k` budget, `>= 25k` endgame) & Phys/Ele/Chaos Max Hits, **boss-viable Mana & Life-Cost sustainability** (`mana_regen + mana_leech >= mana_cost_per_sec`; if using Lifetap / `Atalui's Bloodletting` / Blood Magic, `life_regen + life_leech >= life_cost_per_sec`), **non-negative Net Life Regen** (`NetLifeRegen >= 0`), **honest Configuration flags** (every ticked buff like `useRage`, `conditionEnemyBlinded`, `usePowerCharges` MUST have a real source in skills/items/tree!), comfortable AoE radius (`>= 1.4m`), Attribute requirements, Spirit reservation budget (`>= 0`), and all 17 Quest Rewards.

## 6. Agent Entry Modes, State Machine Backtracking & Comfort Triad
- **Two Entry Modes in New Chats:**
  - If the user's request is broad/unspecified ("собери билд"), ask **1 concise batch of 4–5 intake questions** (archetype/playstyle, stage `budget|comfort|endgame`, Triad weights + DPS/EHP targets, unique/league policy, optional `poe.ninja` URL or loot filter) before synthesizing.
  - If the user provides an explicit initial brief, extract `BuildTargets` + `BuildBlueprint` immediately, state assumptions briefly, and start synthesis without redundant questions.
- **Backtracking State Machine (`BuildStateMachine` / `synthesize_build`):** Build synthesis follows `INIT → CONCEPT → SKILLS → PASSIVE_TREE → GEAR → BUFFS_CONFIG → EVALUATE ⇄ BACKTRACK → FINALIZE`. Whenever final weighted evaluation fails a hard gate or target floor (e.g. Endgame `min_full_dps >= 1M`, target `5–6M+`, EHP/Max Hit balance), diagnose the root cause and backtrack to the responsible stage (`SKILLS`, `PASSIVE_TREE`, `GEAR`, or `BUFFS_CONFIG`) with greedy checkpoint rollback and anti-loop limits (`max_iterations`, `stagnation_limit`, `max_backtracks_per_stage`).
- Optimize the configurable triad **Defense × DPS × Comfort** — keep **1–4 active buttons** (passive Spirit buffs excluded).
- **Explicit Defense Architecture & EHP Honesty:** ALWAYS explain Pool, Avoidance, Mitigation, and Recovery AND state EHP caveats (Max Hit vs one-shots, Armour falloff on big slams, Block/Evasion variance, DoT bypass).
- **Alternative Main Attack Skill Gems:** ALWAYS benchmark and present 2–3 alternative main attack skill gem options (DPS vs AoE/mobility/comfort trade-offs).
- Present builds as a **3-stage Progression Curve** (`Budget → Comfort Breakpoint → Optimal Endgame`) with transition/backtracking trace, tested non-legacy unique alternatives, swappable defense/comfort tree nodes, **Leveling 1 → Comfort Transition Guide** (available skills by level, gear/gem priority), **populated PoB2 `Notes` tab** (`set_notes` / `export(..., notes=...)` containing summary, key mechanics, stat/gear priority, and leveling plan), PoB2 export, and optional NeverSink `.filter` overlay.
