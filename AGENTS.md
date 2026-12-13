# PoE2 First-Principles Research Workbench — Agent Rules

## 1. First-Principles Mandate
- NEVER copy, scrape, or imitate meta builds or build templates from `poe.ninja`.
- `poe.ninja` is allowed ONLY as an optional read-only price source in Phase 5+ for Budget vs Endgame cost tagging.
- Every build must originate from verified game mechanics, graph synergies, and isolated PoB2 engine probes.

## 2. Token-Budget Discipline
- NEVER read raw files inside `vendor/PathOfBuilding-PoE2/src/Data/`, `vendor/PathOfBuilding-PoE2/src/TreeData/`, or full PoB2 XML exports directly into LLM context.
- Always query structured data via `poe2-mechanics-mcp` (compact projection by default, strict `limit`) and simulate via `pob2-engine-mcp` (stateful `session_id`, delta-only responses, batch `sweep_candidates`).
- Persist verified findings and formulas in `research_ledger` so future sessions do not re-investigate solved mechanics.

## 3. Red-Mod Honesty Protocol
- Always inspect `ModParser` support status (`SUPPORTED` / `PARTIAL` / `UNSUPPORTED_EXPLICIT` / `UNSUPPORTED_UNPARSED`) before trusting PoB2 calculated numbers.
- Never assume an unsupported (red) mod is weak because PoB2 outputs `0`.
- Any Custom Mod approximation used to model a red mod MUST be explicitly tagged `ESTIMATED` with its formula rationale.

## 4. Upstream Immutability
- NEVER edit files inside `vendor/PathOfBuilding-PoE2/` or `vendor/NeverSink-Filter-for-PoE2/`.
- All Lua bridges, ETL scripts, and item filter customizations must live outside `vendor/` (`engine/lua/`, `filters/`) as external shims/overlays so `git pull --ff-only` stays clean.

## 5. PoE2 Math & Mechanics Guardrails
- Damage conversion in PoE2 scales ONLY with modifiers to the final damage type (unlike PoE1).
- Always validate hard build invariants: Resistance caps, EHP / Phys & Ele / Chaos Max Hits, Attribute requirements, and Spirit reservation budget (including meta/trigger gems and Weapon Set passive point splits).

## 6. Playstyle Comfort, Defensive Balance & Progression Standard
- Build synthesis priority MUST optimize the balanced triad: **Defense × DPS × Comfort** — never build glass-cannon "PoB warriors" and never build clunky 6+ button chores.
- Evaluate builds by the 6-axis **Comfort Score (0–100)**: 1–4 active skills, AoE/clear feel, mobility/clear speed, Spirit/Mana/ES/Life sustain ergonomics, **Defensive Ergonomics & Layers** (Elemental/Chaos resists & max res, Armour/Evasion/Deflection/ES/Block/Guard/Ward/MoM/Damage-Taken-As, Stun & Ailment mitigation, reliable always-on vs conditional layers), and low clunk.
- Respect saved `comfort_feedback` preferences from the user.
- Present builds as a **3-stage Progression Curve** (`Budget → Comfort Breakpoint → Optimal Endgame`) with concrete examples of gear, 1–4 skill setups, defensive layers, Spirit aura budgets, and matching NeverSink filter rules.
