"""Tests for Phase 5 NeverSink filter overlays, BaseType validation, and timestamped build dirs."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest

from poe2_workbench.engine.sessions import make_timestamped_build_dir, sanitize_build_slug
from poe2_workbench.filters import (
    BaseHighlightSpec,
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


def test_timestamped_build_dir_creation_and_collision(tmp_path: Path) -> None:
    ts = datetime(2026, 12, 13, 18, 5, 42)
    d1 = make_timestamped_build_dir("Invoker Frost / Endgame!", base_dir=tmp_path, timestamp=ts)
    assert d1.is_dir()
    assert d1.name == "2026-12-13_18-05_Invoker_Frost_Endgame"

    # Second export in the same minute disambiguates with seconds
    d2 = make_timestamped_build_dir("Invoker Frost / Endgame!", base_dir=tmp_path, timestamp=ts)
    assert d2.is_dir()
    assert d2 != d1
    assert d2.name == "2026-12-13_18-05-42_Invoker_Frost_Endgame"
    assert sanitize_build_slug("   ") == "WorkbenchBuild"


def test_inject_overlay_respects_c0_start_waypoint() -> None:
    base = (
        "# Header\n"
        '# !! Waypoint c0.start : "Start - Override ALL rules" : "Gold"\n'
        'Show\n\tBaseType == "Gold"\n'
    )
    overlay = "# === POE2-WORKBENCH OVERLAY START ===\nShow\n# === POE2-WORKBENCH OVERLAY END ===\n"
    out = inject_overlay_into_neversink(base, overlay)
    assert out.index("POE2-WORKBENCH OVERLAY START") < out.index("Waypoint c0.start")
    assert 'BaseType == "Gold"' in out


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
def test_overlay_validation_and_compile(tmp_path: Path) -> None:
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
        hide_off_archetype_classes=["Two Hand Maces"],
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
    assert res.rules_generated == 4
    filter_file = tmp_path / "Invoker_Frost_Test_endgame.filter"
    yaml_file = tmp_path / "Invoker_Frost_Test_endgame_overlay.yaml"
    assert filter_file.is_file()
    assert yaml_file.is_file()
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
def test_draft_overlay_from_minimal_build_xml(tmp_path: Path) -> None:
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
    spec = draft_overlay_from_build_xml(
        xml,
        build_name="InvokerDraft",
        stage="comfort",
        sqlite_path=SQLITE_DB,
    )
    rep = validate_overlay(spec, sqlite_path=SQLITE_DB, neversink_repo_dir=NEVERSINK_DIR)
    assert rep.valid, f"Draft errors: {rep.errors}"
    assert rep.resolved_uniques.get("Matsya") == "Crescent Quarterstaff"
    res = compile_filter_overlay(
        spec,
        sqlite_path=SQLITE_DB,
        neversink_repo_dir=NEVERSINK_DIR,
        output_dir=tmp_path,
    )
    assert res.rules_generated >= 2
