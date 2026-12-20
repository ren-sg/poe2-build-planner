"""Tests for Phase 5 NeverSink filter overlays, economy safety, BaseType validation, and dated build dirs."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest

from poe2_workbench.engine.importers import encode_pob2_share_code
from poe2_workbench.engine.sessions import (
    compact_build_slug,
    make_timestamped_build_dir,
    sanitize_build_slug,
)
from poe2_workbench.filters import (
    BaseHighlightSpec,
    CustomRuleSpec,
    FilterOverlaySpec,
    UniqueHighlightSpec,
    compile_filter_overlay,
    draft_overlay_from_build_xml,
    inject_overlay_into_neversink,
    list_neversink_catalog,
    parse_neversink_changelog,
    resolve_neversink_filter_path,
    validate_overlay,
)

SQLITE_DB = Path("data/poe2_workbench.db")
NEVERSINK_DIR = Path("vendor/NeverSink-Filter-for-PoE2")


def test_dated_build_dir_creation_and_collision(tmp_path: Path) -> None:
    ts = datetime(2026, 12, 13, 18, 5, 42)
    d1 = make_timestamped_build_dir("Invoker Frost / Endgame!", base_dir=tmp_path, timestamp=ts)
    assert d1.is_dir()
    assert d1 == tmp_path / "2026_12_13" / "Invoker_Frost_Endgame_18_05_42"

    # Second export at exact same second disambiguates cleanly
    d2 = make_timestamped_build_dir("Invoker Frost / Endgame!", base_dir=tmp_path, timestamp=ts)
    assert d2.is_dir()
    assert d2 == tmp_path / "2026_12_13" / "Invoker_Frost_Endgame_18_05_42_2"
    assert compact_build_slug("Amazon_ArcticCyclone_PureLife_v3_RightSideCrit_16-36-14") == "Amazon_ArcticCyclone"
    assert sanitize_build_slug("   ") == "WorkbenchBuild"


def test_inject_overlay_keeps_show_at_top_and_hide_below_economy() -> None:
    base = (
        "# Header\n"
        '# !! Waypoint c0.start : "Start - Override ALL rules" : "Gold"\n'
        'Show\n\tBaseType == "Gold"\n'
        "# [[0700]] Economy Crafting Bases\n"
        'Show\n\tBaseType == "Valuable Base"\n'
        "# [[1200]] Hide Layer 1 - Normal and Magic Endgame Gear\n"
        "Hide\n\tRarity <= Magic\n"
    )
    show_overlay = "# === POE2-WORKBENCH OVERLAY START ===\nShow\n# === POE2-WORKBENCH OVERLAY END ===\n"
    hide_overlay = "# === POE2-WORKBENCH LOW-PRIORITY HIDE ===\nHide\n# === END ===\n"
    out = inject_overlay_into_neversink(base, show_overlay, low_priority_hide_text=hide_overlay)
    assert out.index("POE2-WORKBENCH OVERLAY START") < out.index("Waypoint c0.start")
    assert out.index("Economy Crafting Bases") < out.index("POE2-WORKBENCH LOW-PRIORITY HIDE")


@pytest.mark.skipif(not NEVERSINK_DIR.is_dir(), reason="vendor NeverSink repo not cloned")
def test_neversink_catalog_and_changelog() -> None:
    cat = list_neversink_catalog(NEVERSINK_DIR)
    assert "2-SEMI-STRICT" in cat["available_strictness"]
    assert "DEFAULT" in cat["available_styles"]
    assert "DARKMODE" in cat["available_styles"]

    p = resolve_neversink_filter_path(NEVERSINK_DIR, "3-STRICT", style="DARKMODE")
    assert p.is_file()

    releases = parse_neversink_changelog(NEVERSINK_DIR / "CHANGELOG.md", max_releases=3)
    assert len(releases) >= 1
    assert releases[0].version


@pytest.mark.skipif(
    not (SQLITE_DB.is_file() and NEVERSINK_DIR.is_dir()),
    reason="SQLite DB or vendor NeverSink repo not present",
)
def test_economy_safety_blocks_hide_by_default_and_places_opt_in_below_economy(tmp_path: Path) -> None:
    # Default allow_hide_rules=False must block Hide rules to protect NeverSink economy
    unsafe_spec = FilterOverlaySpec(
        name="BlockedHide",
        stage="endgame",
        hide_off_archetype_classes=["Two Hand Maces"],
        custom_rules=[CustomRuleSpec(action="Hide", comment="Unsafe hide", classes=["Bows"])],
    )
    rep_blocked = validate_overlay(unsafe_spec, sqlite_path=SQLITE_DB, neversink_repo_dir=NEVERSINK_DIR)
    assert not rep_blocked.valid
    assert any("Economy safety guard" in e for e in rep_blocked.errors)
    assert any("Hide rule blocked" in e for e in rep_blocked.errors)

    # Explicit opt-in places Hide rules strictly BELOW NeverSink Economy layers ([[1200]])
    opt_in = FilterOverlaySpec(
        name="OptInHide",
        stage="endgame",
        allow_hide_rules=True,
        hide_off_archetype_classes=["Two Hand Maces"],
    )
    res = compile_filter_overlay(
        opt_in,
        sqlite_path=SQLITE_DB,
        neversink_repo_dir=NEVERSINK_DIR,
        output_dir=tmp_path,
    )
    txt = (tmp_path / "OptInHide_endgame.filter").read_text(encoding="utf-8")
    assert txt.index("# [[0700]] Economy Crafting Bases") < txt.index("LOW-PRIORITY HIDE RULES")
    assert res.change_report["hidden_count"] == 1
    assert "LOW_PRIORITY_HIDE_BELOW_ECONOMY" in res.change_report["economy_safety"]


@pytest.mark.skipif(
    not (SQLITE_DB.is_file() and NEVERSINK_DIR.is_dir()),
    reason="SQLite DB or vendor NeverSink repo not present",
)
def test_overlay_validation_compile_and_change_report(tmp_path: Path) -> None:
    spec = FilterOverlaySpec(
        name="Invoker_Frost_Test",
        stage="endgame",
        strictness="3-STRICT",
        style="DEFAULT",
        highlight_uniques=[
            UniqueHighlightSpec(label="Frost Staff", unique_names=["Matsya"]),
        ],
        highlight_bases=[
            BaseHighlightSpec(
                label="Endgame Quarterstaves",
                classes=["Quarterstaff"],  # singular -> should auto-normalize with warning
                min_item_level=81,
                rarity=">= Magic",
                style_preset="endgame_base",
            ),
        ],
        min_uncut_gem_level=19,
    )
    rep = validate_overlay(spec, sqlite_path=SQLITE_DB, neversink_repo_dir=NEVERSINK_DIR)
    assert rep.valid, f"Unexpected errors: {rep.errors}"
    assert rep.resolved_uniques.get("Matsya") == "Crescent Quarterstaff"
    assert any("Quarterstaves" in w for w in rep.warnings)

    res = compile_filter_overlay(
        spec,
        sqlite_path=SQLITE_DB,
        neversink_repo_dir=NEVERSINK_DIR,
        output_dir=tmp_path,
        export_to_poe2=False,
    )
    assert res.rules_generated == 3
    assert res.change_report["added_count"] == 3
    assert res.change_report["hidden_count"] == 0
    assert "SAFE_ADDITIVE_ONLY" in res.change_report["economy_safety"]
    assert "Что добавлено поверх NeverSink" in res.report_markdown
    assert "Ничего дополнительно не скрыто" in res.report_markdown

    filter_file = tmp_path / "Invoker_Frost_Test_endgame.filter"
    txt = filter_file.read_text(encoding="utf-8")
    assert 'BaseType == "Crescent Quarterstaff"' in txt
    assert 'Class == "Quarterstaves"' in txt
    assert txt.index("POE2-WORKBENCH OVERLAY START") < txt.index("Waypoint c0.start")


@pytest.mark.skipif(
    not (SQLITE_DB.is_file() and NEVERSINK_DIR.is_dir()),
    reason="SQLite DB or vendor NeverSink repo not present",
)
def test_overlay_validation_catches_typos() -> None:
    bad = FilterOverlaySpec(
        name="BrokenFilter",
        stage="budget",
        highlight_bases=[
            BaseHighlightSpec(
                label="Typo Test",
                base_types=["NonExistent Super Sword 9999"],
                classes=["Starships"],
            )
        ],
    )
    rep = validate_overlay(bad, sqlite_path=SQLITE_DB, neversink_repo_dir=NEVERSINK_DIR)
    assert not rep.valid
    assert any("NonExistent Super Sword 9999" in e for e in rep.errors)
    assert any("Starships" in e for e in rep.errors)


@pytest.mark.skipif(
    not (SQLITE_DB.is_file() and NEVERSINK_DIR.is_dir()),
    reason="SQLite DB or vendor NeverSink repo not present",
)
def test_draft_overlay_from_share_code(tmp_path: Path) -> None:
    xml = """<?xml version="1.0" encoding="UTF-8"?>
<PathOfBuilding2>
  <Items>
    <Item id="1">Rarity: UNIQUE
Matsya
Crescent Quarterstaff
</Item>
    <Item id="2">Rarity: RARE
Test Armour
Sleek Jacket
</Item>
    <Slot name="Weapon 1" itemId="1"/>
    <Slot name="Body Armour" itemId="2"/>
  </Items>
</PathOfBuilding2>"""
    share_code = encode_pob2_share_code(xml)
    spec = draft_overlay_from_build_xml(
        share_code,
        build_name="InvokerDraft",
        stage="early_maps",
        sqlite_path=SQLITE_DB,
    )
    assert spec.allow_hide_rules is False
    assert spec.resolved_strictness() == "2-SEMI-STRICT"
    rep = validate_overlay(spec, sqlite_path=SQLITE_DB, neversink_repo_dir=NEVERSINK_DIR)
    assert rep.valid, f"Draft errors: {rep.errors}"
    assert rep.resolved_uniques.get("Matsya") == "Crescent Quarterstaff"
    res = compile_filter_overlay(
        spec,
        sqlite_path=SQLITE_DB,
        neversink_repo_dir=NEVERSINK_DIR,
        output_dir=tmp_path,
    )
    assert res.change_report["hidden_count"] == 0
    assert res.rules_generated >= 2
