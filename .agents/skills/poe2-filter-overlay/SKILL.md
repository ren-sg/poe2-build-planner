---
name: poe2-filter-overlay
description: >-
  Sync upstream NeverSink-Filter-for-PoE2, author and validate declarative
  build-specific filter_overlay.yaml rules against SQLite BaseTypes/Uniques
  and NeverSink canonical Classes, compile non-destructive .filter files for
  Budget/Comfort/Endgame stages, and export to Windows Path of Exile 2.
---

# PoE2 NeverSink Filter Overlay Runbook

## Rules
- **Upstream Immutability:** NEVER edit any file inside `vendor/NeverSink-Filter-for-PoE2/`. Always inject custom rules non-destructively at NeverSink's official `c0.start` override waypoint via `filter_manager` or `workbench filter-compile`.
- **Mandatory Sync Before Release / League:** Run `filter_manager(action="sync", pull=True)` (or `workbench filter-sync`) to pull upstream NeverSink updates and review `CHANGELOG.md` diffs before recompiling build filters.
- **Zero-Typo Validation:** Every `BaseType`, `unique_name`, and `Class` MUST pass `validate_overlay` against SQLite `poe2_workbench.db` and NeverSink's canonical PoE2 vocabulary before exporting.

## Steps

1. **Sync Upstream NeverSink:**
   - Call `filter_manager(action="sync", pull=True)` (or `action="catalog"` for offline inspection).
   - Check `latest_version`, `new_releases` (from `CHANGELOG.md`), `available_strictness` (`0-SOFT`..`6-UBER-PLUS-STRICT`), and `available_styles` (`DEFAULT`, `DARKMODE`, `VAAL`, `NEBULA`, etc.).

2. **Draft or Author `filter_overlay.yaml` for the Build's Progression Stage:**
   - **Auto-draft from an exported PoB2 build:**
     Call `filter_manager(action="draft_from_build", build_xml_path="builds/YYYY-MM-DD_HH-MM_<slug>/<slug>.xml", stage="endgame", style="DEFAULT")` — automatically extracts equipped uniques (resolved to `BaseType` via SQLite), primary weapon bases, and armour/jewellery bases.
   - **Tune by Progression Stage:**
     - `budget` (`1-REGULAR` / `2-SEMI-STRICT`): highlight starter/leveling weapon & defensive bases (`ilvl >= 65`, Magic/Rare), key cheap uniques, Uncut Gems >= lv13, priority Runes.
     - `comfort` (`2-SEMI-STRICT` / `3-STRICT`): raise `min_item_level` to `75+`, highlight target Spirit/ES/Evasion/Armour transition bases, Uncut Gems >= lv16, Soul Cores.
     - `endgame` (`3-STRICT` / `4-VERY-STRICT`): highlight `ilvl >= 81/82` crafting bases (Normal/Magic/Rare), chase uniques (`unique_names`), Uncut Gems >= lv19, and optionally hide off-archetype Normal/Magic gear (`hide_off_archetype_classes`).

3. **Validate Against SQLite & NeverSink Vocabulary:**
   - Call `filter_manager(action="validate", overlay=...)` or `workbench filter-validate <overlay.yaml>`.
   - Fix any unknown `BaseType` or `Class` errors (note: singular classes like `Body Armour` / `Quarterstaff` / `Focus` are auto-normalized to `Body Armours` / `Quarterstaves` / `Foci`).

4. **Compile & Export to Path of Exile 2:**
   - Call `filter_manager(action="compile", overlay=..., output_dir="builds/<ts>_<slug>", export_to_poe2=True)` (or `workbench filter-compile --from-build <xml> --stage endgame --export-win`).
   - Saves both `<name>_<stage>.filter` and `<name>_<stage>_overlay.yaml` alongside the build (never inside `vendor/`) and copies the `.filter` to `C:\Users\qq\Documents\My Games\Path of Exile 2\` when present.
   - Tell the user the exact filter name to select in PoE2 (`Escape -> Options -> UI -> Item Filter`).
