---
name: poe2-build-synthesis
description: >-
  Synthesize, optimize, and benchmark Path of Exile 2 builds from first principles
  using poe2-mechanics-mcp and pob2-engine-mcp. Enforces full passive point allocation,
  PoE2 Quest Rewards, Full DPS calibration, configurable Defense × DPS × Comfort triad
  weights, 3-stage Progression Curve (Budget -> Comfort Breakpoint -> Optimal Endgame),
  and desktop PoB2 XML export.
---

# PoE2 First-Principles Build Synthesis Runbook

## Rules & Invariants
- Optimize the **configurable Defense × DPS × Comfort Triad** (load saved weights from `research_ledger(action="get_comfort_profile")` or accept custom `triad_weights` from the user).
- Always evaluate offence by **`Full DPS`** (configure `include_in_full_dps=true` and realistic `count` for multi-hit/combo skills like `Tempest Bell`, `Lightning Rod`, etc.).
- **Use the full passive-point budget** for the target level (`level - 1 + 24` quest points, up to 123 at lvl 100; leave `unspent_passive_points <= 10`).
- **Always configure Quest Rewards** (`{"op": "set_quest_rewards", "preset": "endgame_balanced", "choices": {...}}`) so permanent Act 1–4 & Interlude Spirit/Life/Resist/Sustain bonuses are active.
- Keep **active combat buttons at 1–4** (passive Spirit reservations like `Herald of Ice`, `Ghost Dance`, `Wind Dancer` do not penalize `button_economy`).
- Always audit red/unsupported mods (`audit_unsupported_mods` + `unparsed_mod_count`) and tag any Custom Mod workaround as `ESTIMATED`.

## Steps

1. **Load User Preferences & Benchmarks:**
   - Call `research_ledger(action="get_comfort_profile")` to inspect `triad_weights`, `comfort_weights`, `target_full_dps`, and recent `comfort_feedback`.
   - If the user supplied a reference build URL (`poe.ninja/poe2/pob/...`, `pobb.in/...`, `maxroll.gg/poe2/pob/...`), load it via `build_session(action="load", xml_or_code="<url>")` as a numeric benchmark (never blindly copy meta templates).

2. **Plan Full Passive Tree & Ascendancy:**
   - Use `tree_plan(action="steiner", ...)` and/or `tree_plan(action="weapon_set_split", ...)` to route keystones, defensive notables, AND offensive scaling wheels (Crit, Weapon Damage, Elemental/Attack Speed, Jewel Sockets) up to the full passive point budget for the target level.
   - Connect all 8/8 Ascendancy points starting from the Ascendancy Start node.

3. **Assemble & Sweep in `pob2-engine`:**
   - Create session (`build_session(action="create")`), apply `set_quest_rewards`, allocate full tree, equip realistic gear (with sockets/runes/jewels/anoints appropriate for the progression stage), and configure skills.
   - Use `sweep_candidates(metric="offence.full_dps")` in parallel across supports, uniques, notables, and anoints instead of single-step edits.

4. **Evaluate & Compare Across the 3-Stage Progression Curve:**
   - Build or compare **Budget → Comfort Breakpoint → Optimal Endgame** with `compare_builds(session_ids=[...], triad_weights=...)`.
   - Present concrete gear, 1–4 active skill setups, passive Spirit aura budgets, defensive layers, Quest Rewards choices, and red-mod notes for each stage.

5. **Export to Desktop PoB2:**
   - Export via `build_session(action="export", session_id=..., to_windows_pob2=True)` so the user can open and verify every number directly in Path of Building 2.
