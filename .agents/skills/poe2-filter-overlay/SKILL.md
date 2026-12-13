---
name: poe2-filter-overlay
description: >-
  Sync upstream NeverSink-Filter-for-PoE2, interactively ask the user for the target
  game stage and NeverSink strictness preset, author and validate economy-safe additive
  filter_overlay.yaml rules against SQLite BaseTypes/Uniques and NeverSink canonical
  Classes, compile non-destructive .filter files without breaking NeverSink economy or
  other-class drops, export to Windows PoE2, and present a clear "What was added / What
  was hidden" diff report.
---

# PoE2 NeverSink Filter Overlay Runbook

## Rules (Non-Negotiable)
- **Economy & Multi-Class Safety First (NeverSink Preset as Foundation):**
  - The chosen upstream **NeverSink preset** (`0-SOFT`..`6-UBER-PLUS-STRICT`) is ALWAYS the base for hiding trash and protecting valuable currency, uniques, high-ilvl crafting bases, and expensive drops for **other classes and the PoE2 economy**.
  - Overlays injected at `c0.start` MUST be **strictly additive (`Show` highlights only)** (`allow_hide_rules: false` by default). NEVER inject `Hide` rules above NeverSink's Economy / Exotic / Exceptional / Unique / Tiered layers.
  - Only if the user explicitly requests hiding something beyond NeverSink's strictness may `allow_hide_rules: true` be used — and even then the compiler injects those `Hide` rules strictly BELOW NeverSink's economy layers (`[[1200]] Hide Layer 1`).
- **Always Ask Target Game Stage Before Saving:**
  - NEVER guess the game stage silently. Before compiling/saving a filter, ALWAYS ask the user (using `ask_question` when available) which **game stage / NeverSink preset** (and optional visual style) to generate for.
- **Always Report "Что добавлено / Что убрано":**
  - After every compilation, ALWAYS present the generated `report_markdown` / `change_report` clearly listing:
    1. Base NeverSink preset (strictness, style, upstream version & commit)
    2. **Что добавлено** (exact build-specific highlights: uniques, bases, classes, ilvl/rarity thresholds, gems, socketables)
    3. **Что убрано / скрыто** (confirming that NeverSink's economy & valuable off-class rules are untouched, or listing any user-requested low-priority hides)
- **Upstream Immutability:** NEVER edit any file inside `vendor/NeverSink-Filter-for-PoE2/`.
- **Zero-Typo Validation:** Every `BaseType`, `unique_name`, and `Class` MUST pass `validate_overlay` against SQLite `poe2_workbench.db` and NeverSink's canonical PoE2 vocabulary before exporting.

## Steps

1. **Sync Upstream NeverSink (or check catalog):**
   - Call `filter_manager(action="sync", pull=True)` (or `action="catalog"` if offline).
   - Briefly mention `latest_version`, any new `CHANGELOG.md` highlights if updated, and available strictness/styles.

2. **Ask the User for Target Game Stage & NeverSink Preset:**
   - Ask the user which stage to save the filter for (suggesting the matching NeverSink preset as the foundation):
     - `campaign` — Кампания / Акты 1–4 (`0-SOFT` / `1-REGULAR`)
     - `budget` / `early_maps` — Старт билда / Ранние карты (`1-REGULAR` / `2-SEMI-STRICT`)
     - `comfort` / `mid_maps` — Выход на комфорт / Средние карты (`2-SEMI-STRICT`)
     - `endgame` — Эндгейм T15+ (`3-STRICT`)
     - `uber_endgame` — Сочный эндгейм / Убер-фарм (`4-VERY-STRICT` / `5-UBER-STRICT`)
   - Optionally ask if they want a NeverSink visual style (`DEFAULT`, `DARKMODE`, `VAAL`, `NEBULA`, etc.) and whether to copy directly to Windows `Documents\My Games\Path of Exile 2\`.

3. **Draft & Validate Additive Overlay:**
   - Auto-draft from a dated build folder's `_share_code.txt` (e.g. `builds/YYYY-MM-DD/<BuildName>/<BuildName>_share_code.txt`) or from a PoB2 URL/Share Code:
     `filter_manager(action="draft_from_build", build_xml_path="builds/YYYY-MM-DD/<BuildName>/<BuildName>_share_code.txt", stage="<chosen_stage>", strictness="<optional>", style="<chosen_style>")`
   - Keep `allow_hide_rules: false` so ONLY additive build highlights are added on top of NeverSink's economy-aware preset.
   - Verify `validation.valid == true` (fix any unknown `BaseType` or `Class`).

4. **Compile, Save to Dated Build Folder & Present Diff Report:**
   - Call `filter_manager(action="compile", overlay=..., output_dir="builds/YYYY-MM-DD/<BuildName>", export_to_poe2=<user_choice>)`.
   - Output `report_markdown` to the user showing **основу NeverSink**, **✅ Что добавлено**, **🧹 Что убрано / скрыто**, **🛡️ Защиту экономики и других классов**, and the exact `.filter` filename to pick in PoE2 (`Escape -> Options -> UI -> Item Filter`).
