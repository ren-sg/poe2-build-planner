---
name: poe2-build-synthesis
description: >-
  Synthesize, optimize, and benchmark Path of Exile 2 builds from first principles
  using poe2-mechanics-mcp and pob2-engine-mcp. Enforces native skill/weapon tag
  validation, realistic non-mirror rare gear & crafting (Runes/Soul Cores/Anoints/
  Jewels/Flasks/Charms), honest PoB2 Configuration Tab & Quest Rewards, buff/debuff
  kits, toggleable Hypothesis Lab experiments (alternative tree nodes & budget/utility/
  optimal uniques), configurable Defense × DPS × Comfort triad weights, 3-stage
  Progression Curve (Budget -> Comfort Breakpoint -> Optimal Endgame), timestamped
  builds/ export, and matching NeverSink filter overlays.
---

# PoE2 First-Principles Build Synthesis Runbook

## Rules & Invariants
- Optimize the **configurable Defense × DPS × Comfort Triad** (load saved weights from `research_ledger(action="get_comfort_profile")` or accept custom `triad_weights` from the user).
- Always evaluate offence by **`Full DPS`** (configure `include_in_full_dps=true` and realistic `count` / `skill_part` for multi-hit/combo skills like `Tempest Bell`, `Lightning Rod`, etc.).
- **Zero Dead Supports / Weapon Mismatches:** ALWAYS run `build_session(action="validate_skills", session_id=...)` after editing skills or weapons (including Weapon Set I / II splits). Never leave incompatible supports or wrong-weapon skills in a build.
- **Realistic Achievable Gear Only (No Mirror 6×T1 PoB-Warrior Rares):**
  - Use `hypothesis_lab(action="suggest_affix", query=..., stage=..., slot=...)` to pull real SQLite PoE2 affix tiers & mid-tier rolls instead of inventing numbers.
  - ALWAYS run `build_session(action="audit_gear", session_id=..., stage=...)`:
    - `budget`: 3–4 mods per rare (T4–T6, 35–60% rolls, 0×T1), 1–2 two-mod jewels, basic runes, flasks + charms.
    - `comfort`: 4–5 mods per rare (T2–T4, max 1×T1, 45–70% rolls), 20% quality on weapon/body, solid runes/soul cores, mid Amulet Anoint, 2–3 three-mod jewels, flasks + charms.
    - `endgame`: 5–6 mods per rare (T1–T3 mix, **hard cap max 2×T1**, 55–80% rolls), Soul Cores / top runes, BiS Anoint, 3–4 strong jewels, optional realistic single corruption, flasks + charms.
- **Full PoB2 Configuration Tab & Buff/Debuff Kit:**
  - Always inspect visible options via `build_session(action="get_config", session_id=...)` and standardize boss parity via `preset="pinnacle_boss"` (or `"mapping"` for clear).
  - Include a real, honest **buff/debuff kit** (Curse, Mark, Exposure, Wither, Armour Break, Charge generation, or Weapon Set II debuff caster) within the 1–4 active-button budget — enable ONLY combat checkboxes the build provably maintains!
- **Full Passive Tree + 17 Quest Rewards:**
  - Allocate full passive budget (`level - 1 + 24`, up to 123 at lvl 100; `unspent_passive_points <= 10`) + 8/8 Ascendancy points.
  - Apply `{"op": "set_quest_rewards", "preset": "endgame_balanced", "choices": {...}}` so all 17 permanent Act 1–4 & Interlude rewards are active.
- **Toggleable Hypothesis Lab (`hypothesis_lab`):**
  - Respect enabled flags (`list_modules`). When enabled, run `tree_alternatives` (nearby 1–5 pt defense/comfort/sustain pivots + anoints) and `unique_candidates` (test budget enablers, optimal uniques, AND defense/comfort-boosting off-meta uniques via `sweep_candidates`!).
- **Red-Mod Honesty:** audit `audit_unsupported_mods` + `unparsed_mod_count`; tag any Custom Mod workaround `ESTIMATED`.

## Steps

1. **Load Preferences, Active Hypotheses & Optional Calibration:**
   - Call `research_ledger(action="get_comfort_profile")` and `hypothesis_lab(action="list_modules")`.
   - Check `research_ledger(action="list")` for already-verified mechanics, gear patterns, and buff/debuff kits to avoid duplicate work.
   - Optionally (when tuning or calibrating against a user-provided benchmark URL), load via `build_session(action="load", xml_or_code="<url>")`, inspect `extract_patterns` + `get_config(only_non_default=True)`, and save only compact distilled insights (`<= 900 chars`) into `research_ledger(category="poeninja_insight")`.

2. **Plan Passive Tree, Jewel Sockets & Alternative Pivots:**
   - Use `tree_plan(action="steiner")` / `weapon_set_split` to route keystones, defensive notables, offensive scaling wheels, AND 2–4 Jewel Sockets up to the full passive budget.
   - Call `hypothesis_lab(action="tree_alternatives", allocated_node_ids=..., goals=["stun_ailment", "phys_mitigation", "mana_spirit", "comfort_mobility"])` to identify 1–5 pt defense/comfort swap options and Amulet Anoint candidates.

3. **Assemble Gear, Runes, Anoint, Jewels, Flasks/Charms & Skills:**
   - Create session (`build_session(action="create")`), apply `set_quest_rewards`, allocate tree, socket Jewels (`equip_jewel`), equip realistic gear (`quality`, `sockets`, `runes`, `anoint`, `corrupted`) + Flasks + Charms + Weapon Swap if used, and configure 1–4 active skills + passive Spirit buffs + buff/debuff kit.
   - Run `validate_skills` (must be `valid: true`, 0 issues!) and `audit_gear(stage=...)` (must have realistic rolls, 0 mirror-gear violations!).
   - Inspect `get_config` and set honest combat flags + `preset="pinnacle_boss"`.

4. **Experiment with Uniques & Parallel Sweeps:**
   - Query `hypothesis_lab(action="unique_candidates", focus="defense"|"comfort"|"budget_enabler"|"offense_synergy")` to surface budget, optimal, and defense/comfort utility uniques.
   - Run `sweep_candidates` in parallel across supports, uniques, notables, and anoints — evaluating BOTH `Full DPS` AND Defense/Comfort deltas (never pick pure DPS if it tanks EHP/Comfort).

5. **Compare 3-Stage Progression Curve & Export:**
   - Compare **Budget → Comfort Breakpoint → Optimal Endgame** via `compare_builds(session_ids=[...], triad_weights=..., include_audits=True, stage=...)` (verify zero `config_parity_warning`, `skills_valid: true`, and realistic gear scores).
   - Present concrete examples per stage: gear/runes/anoint/jewels/flasks/charms, 1–4 active skill + debuff kit, Spirit budget, defensive layers, tested unique alternatives, and swappable defense/comfort passive nodes.
   - Export via `build_session(action="export", session_id=..., to_windows_pob2=True)` (saves to `builds/YYYY-MM-DD/<slug>/` + Windows PoB2 Builds folder) and optionally generate matching NeverSink `.filter` via `poe2-filter-overlay`.
