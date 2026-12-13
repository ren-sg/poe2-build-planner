---
name: poe2-build-synthesis
description: >-
  Synthesize, optimize, and benchmark Path of Exile 2 builds from first principles
  using poe2-mechanics-mcp and pob2-engine-mcp. Enforces PoB2 Configuration Tab
  honest combat & boss parity, full passive point allocation, PoE2 Quest Rewards,
  Full DPS calibration, configurable Defense × DPS × Comfort triad weights, 3-stage
  Progression Curve (Budget -> Comfort Breakpoint -> Optimal Endgame), timestamped
  builds/ export, and matching NeverSink filter overlays.
---

# PoE2 First-Principles Build Synthesis Runbook

## Rules & Invariants
- Optimize the **configurable Defense × DPS × Comfort Triad** (load saved weights from `research_ledger(action="get_comfort_profile")` or accept custom `triad_weights` from the user).
- Always evaluate offence by **`Full DPS`** (configure `include_in_full_dps=true` and realistic `count` for multi-hit/combo skills like `Tempest Bell`, `Lightning Rod`, etc.).
- **Work with the full PoB2 Configuration Tab (`General`, `When in Combat`, `For Effective DPS`, `Skill Options`, `Enemy Stats`, `Quest Rewards`):**
  - Always inspect visible build-relevant options via `build_session(action="get_config", session_id=...)` after setting up skills, tree, and items.
  - Standardize boss/enemy benchmarks using `{"op": "set_config", "preset": "pinnacle_boss"}` (Guardian/Pinnacle Boss, Enemy Level 82, Endgame `-60%` res penalty) or `"mapping"` when benchmarking clear.
  - Enable **ONLY honest combat & skill conditions** that the build provably generates and maintains (e.g., `usePowerCharges`, `conditionCritRecently`, `conditionEnemyChilled`, `conditionEnemyFrozen`, `conditionEnemyShocked`, `multiplierRage`, Wind Dancer stacks, Distance to enemy) — never tick fake PoB-warrior boxes!
  - When comparing against an external benchmark URL (`poe.ninja/poe2/pob/...`, `pobb.in/...`), inspect its `config_summary` / `get_config(only_non_default=True)` so both builds are compared on equal Configuration footing.
- **Use the full passive-point budget** for the target level (`level - 1 + 24` quest points, up to 123 at lvl 100; leave `unspent_passive_points <= 10`).
- **Always configure Quest Rewards** (`{"op": "set_quest_rewards", "preset": "endgame_balanced", "choices": {...}}`) so all 17 permanent Act 1–4 & Interlude Spirit/Life/Resist/Sustain bonuses are active.
- Keep **active combat buttons at 1–4** (passive Spirit reservations like `Herald of Ice`, `Ghost Dance`, `Wind Dancer` do not penalize `button_economy`).
- Always audit red/unsupported mods (`audit_unsupported_mods` + `unparsed_mod_count`) and tag any Custom Mod workaround as `ESTIMATED`.

## Steps

1. **Load User Preferences & Benchmarks:**
   - Call `research_ledger(action="get_comfort_profile")` to inspect `triad_weights`, `comfort_weights`, `target_full_dps`, and recent `comfort_feedback`.
   - If the user supplied a reference build URL (`poe.ninja/poe2/pob/...`, `pobb.in/...`, `maxroll.gg/poe2/pob/...`), load it via `build_session(action="load", xml_or_code="<url>")` and inspect its Configuration Tab (`get_config(only_non_default=True)`) as a numeric benchmark (never blindly copy meta templates).

2. **Plan Full Passive Tree & Ascendancy:**
   - Use `tree_plan(action="steiner", ...)` and/or `tree_plan(action="weapon_set_split", ...)` to route keystones, defensive notables, AND offensive scaling wheels (Crit, Weapon Damage, Elemental/Attack Speed, Jewel Sockets) up to the full passive point budget for the target level.
   - Connect all 8/8 Ascendancy points starting from the Ascendancy Start node.

3. **Assemble, Configure & Sweep in `pob2-engine`:**
   - Create session (`build_session(action="create")`), apply `set_quest_rewards`, allocate full tree, equip realistic gear (with sockets/runes/jewels/anoints appropriate for the progression stage), and configure skills.
   - Call `build_session(action="get_config", session_id=...)` to inspect every visible Configuration option (`When in Combat`, `For Effective DPS`, `Skill Options`, `Enemy Stats`), then apply honest combat settings + `preset="pinnacle_boss"` via `build_patch(ops=[{"op": "set_config", ...}])`.
   - Use `sweep_candidates(metric="offence.full_dps")` in parallel across supports, uniques, notables, and anoints instead of single-step edits.

4. **Evaluate & Compare Across the 3-Stage Progression Curve:**
   - Build or compare **Budget → Comfort Breakpoint → Optimal Endgame** with `compare_builds(session_ids=[...], triad_weights=...)` (verify zero `config_parity_warning`).
   - Present concrete gear, 1–4 active skill setups, passive Spirit aura budgets, defensive layers, Configuration assumptions, Quest Rewards choices, and red-mod notes for each stage.

5. **Export Timestamped Build & Optional NeverSink Filter:**
   - Export via `build_session(action="export", session_id=..., to_windows_pob2=True)` — automatically saves to `builds/YYYY-MM-DD_HH-MM_<slug>/` (untracked in git) + `<slug>_scorecard.json` + Windows PoB2 Builds folder.
   - Optionally generate matching stage-specific NeverSink `.filter` overlays via `filter_manager(action="draft_from_build", build_xml_path=..., stage=..., compile_after_draft=True, export_to_poe2=True)` (see `poe2-filter-overlay` skill).
