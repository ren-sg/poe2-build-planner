# PoE2 First-Principles Research Workbench — Agent Rules

## 1. First-Principles Mandate (with Optional Calibration)
- Every build MUST be synthesized from first principles using verified PoE2 game mechanics, graph synergies, and isolated headless PoB2 probes — NEVER copy a meta build 1-to-1.
- `poe.ninja` is allowed ONLY optionally during initial tuning/calibration (when genuinely helpful to calibrate realistic DPS/defense targets or inspect mechanical patterns via `extract_patterns`) and as an optional read-only economy/price reference. Distill any verified insight into compact `research_ledger(category="poeninja_insight")` notes rather than keeping raw builds.

## 2. Token-Budget Discipline
- NEVER read raw files inside `vendor/PathOfBuilding-PoE2/src/Data/`, `vendor/PathOfBuilding-PoE2/src/TreeData/`, or full PoB2 XML exports directly into LLM context.
- Always query structured data via `poe2-mechanics-mcp` (compact projection, strict `limit`) and simulate via `pob2-engine-mcp` (stateful `session_id`, delta-only responses, batch `sweep_candidates`, compact `extract_patterns`).
- Persist verified mechanics, gear/buff patterns, and calibration insights in SQLite `research_ledger` (concise summaries `<= 900 chars`) so future sessions never re-investigate solved mechanics or bloat context.

## 3. Red-Mod Honesty Protocol
- Always inspect `ModParser` support status (`SUPPORTED` / `PARTIAL` / `UNSUPPORTED_EXPLICIT` / `UNSUPPORTED_UNPARSED`) before trusting PoB2 calculated numbers.
- Never assume an unsupported (red) mod is weak because PoB2 outputs `0`.
- Any Custom Mod approximation used to model a red mod MUST be explicitly tagged `ESTIMATED` with its formula rationale.

## 4. Upstream Immutability
- NEVER edit files inside `vendor/PathOfBuilding-PoE2/` or `vendor/NeverSink-Filter-for-PoE2/`.
- All Lua bridges, ETL scripts, hypothesis modules, and item filter overlays live outside `vendor/` so `git pull --ff-only` stays clean.

## 5. PoE2 Math, Skill Tags & Realistic Gear Guardrails
- Damage conversion in PoE2 scales ONLY with modifiers to the final damage type (unlike PoE1).
- ALWAYS run `build_session(action="validate_skills")` before finalizing any build to guarantee zero dead supports or weapon-type mismatches (including Weapon Set I/II).
- NEVER fabricate mirror-tier 6×T1 max-roll rare items! Always pass `build_session(action="audit_gear", stage=...)` with achievable trade/craft compromises (incomplete slots, mixed tiers, mid-tier rolls from SQLite `suggest_affix`), plus stage-appropriate Quality, Runes/Soul Cores, Amulet Anoints, Jewels, Flasks, and Charms.
- Always validate hard invariants: Resistance caps, EHP / Phys & Ele / Chaos Max Hits, Attribute requirements, Spirit reservation budget, and all 17 Quest Rewards.

## 6. Playstyle Comfort, Defensive Balance & Toggleable Hypotheses
- Optimize the configurable triad **Defense × DPS × Comfort** — never build glass-cannon "PoB warriors" or clunky 6+ button chores (keep 1–4 active buttons; passive Spirit buffs excluded).
- Respect saved `comfort_feedback` and `hypothesis_flags` (`hypothesis_lab`) so experimental advisors (`tree_alternatives`, `unique_experiments`, `gear_realism_guard`, `poeninja_calibration`, `weapon_swap_combos`) can be toggled cleanly ON/OFF.
- Present builds as a **3-stage Progression Curve** (`Budget → Comfort Breakpoint → Optimal Endgame`) including alternative defense/comfort tree nodes, unique item experiments (budget, optimal, and defense/comfort utility uniques), buff/debuff kits, and matching NeverSink filter rules.
