"""Tests for Deep Phase 4: gear realism, toggleable Hypothesis Lab, tree alternatives, unique experiments, compact ledger."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from poe2_workbench.db.schema import connect_db, ensure_schema
from poe2_workbench.engine.gear_realism import (
    audit_build_gear_realism,
    audit_item_realism,
    suggest_realistic_affix_roll,
)
from poe2_workbench.hypotheses import (
    HypothesisRegistry,
    find_alternative_nodes,
    find_unique_candidates,
)

REAL_DB = Path("data/poe2_workbench.db")


@pytest.mark.skipif(not REAL_DB.is_file(), reason="Indexed SQLite DB not present")
def test_gear_realism_rejects_mirror_6x_t1_and_accepts_realistic_rares() -> None:
    mirror_staff = {
        "slot": "Weapon 1",
        "rarity": "RARE",
        "name": "Mirror PoB Staff",
        "quality": 20,
        "runes": ["Greater Iron Rune", "Greater Iron Rune"],
        "explicit_mods": [
            "179% increased Physical Damage",
            "Adds 49 to 98 Physical Damage",
            "27% increased Attack Speed",
            "+5.0% to Critical Hit Chance",
            "+7 to Level of all Melee Skills",
            "+38% to Critical Damage Bonus",
        ],
    }
    mirror_audit = audit_item_realism(mirror_staff, stage="endgame", db_path=REAL_DB)
    assert mirror_audit["status"] == "unrealistic_mirror"
    assert mirror_audit["realism_score"] < 50
    assert len(mirror_audit["violations"]) >= 3

    realistic_staff = {
        "slot": "Weapon 1",
        "rarity": "RARE",
        "name": "Achievable Comfort Staff",
        "quality": 20,
        "runes": ["Greater Iron Rune", "Greater Iron Rune"],
        "explicit_mods": [
            "118% increased Physical Damage",
            "Adds 22 to 44 Physical Damage",
            "16% increased Attack Speed",
            "+3.1% to Critical Hit Chance",
        ],
    }
    ok_audit = audit_item_realism(realistic_staff, stage="comfort", db_path=REAL_DB)
    assert ok_audit["status"] == "realistic"
    assert ok_audit["realism_score"] == 100
    assert ok_audit["violations"] == []


@pytest.mark.skipif(not REAL_DB.is_file(), reason="Indexed SQLite DB not present")
def test_suggest_realistic_affix_roll_returns_stage_tiers() -> None:
    budget_sugg = suggest_realistic_affix_roll(
        "increased Physical Damage", stage="budget", slot="Weapon 1", limit=3, db_path=REAL_DB
    )
    endgame_sugg = suggest_realistic_affix_roll(
        "increased Physical Damage", stage="endgame", slot="Weapon 1", limit=3, db_path=REAL_DB
    )
    assert len(budget_sugg) >= 1
    assert len(endgame_sugg) >= 1
    assert budget_sugg[0]["affix_type"] == "Prefix"
    assert endgame_sugg[0]["ilvl"] >= budget_sugg[0]["ilvl"]


@pytest.mark.skipif(not REAL_DB.is_file(), reason="Indexed SQLite DB not present")
def test_audit_build_gear_realism_flags_missing_charms_and_empty_jewel_sockets() -> None:
    patterns = {
        "items": [
            {
                "slot": "Amulet",
                "rarity": "RARE",
                "name": "Starter Amulet",
                "explicit_mods": ["+55 to maximum Life", "+22% to Cold Resistance", "+30 to Spirit"],
            }
        ],
        "jewels": [],
        "uniques": [],
        "jewel_sockets_allocated": 2,
    }
    report = audit_build_gear_realism(patterns, stage="comfort", db_path=REAL_DB)
    assert report["rare_items_checked"] == 1
    assert any("Charms" in w for w in report["build_warnings"])
    assert any("Jewel Socket" in w for w in report["build_warnings"])
    assert any("Anoint" in w for w in report["build_warnings"])


def test_hypothesis_registry_toggle_isolation(tmp_path: Path) -> None:
    db_path = tmp_path / "hyp_test.db"
    reg = HypothesisRegistry(db_path)
    mods = {m["module"]: m["enabled"] for m in reg.list_modules()}
    assert mods["tree_alternatives"] is True
    assert mods["unique_experiments"] is True
    assert mods["weapon_swap_combos"] is False

    # Toggle OFF and verify persistence
    res_off = reg.set_enabled("unique_experiments", False)
    assert res_off["enabled"] is False
    assert reg.is_enabled("unique_experiments") is False

    # Register a brand-new custom experimental module
    res_custom = reg.set_enabled("poison_bow_lab", True, description="Experimental poison bow synergy tests")
    assert res_custom["module"] == "poison_bow_lab"
    assert reg.is_enabled("poison_bow_lab") is True


def test_research_ledger_migration_and_category(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy_v1.db"
    # Simulate an older v1 research_ledger without the category column
    con = sqlite3.connect(str(db_path))
    con.execute(
        """
        CREATE TABLE research_ledger (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            topic TEXT NOT NULL,
            tags_json TEXT NOT NULL DEFAULT '[]',
            entity_ids_json TEXT NOT NULL DEFAULT '[]',
            verdict TEXT NOT NULL,
            summary TEXT NOT NULL,
            details_json TEXT NOT NULL DEFAULT '{}',
            pob2_commit TEXT,
            is_stale INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """
    )
    con.commit()
    con.close()

    con2 = connect_db(db_path)
    ensure_schema(con2)
    cols = {row[1] for row in con2.execute("PRAGMA table_info(research_ledger)").fetchall()}
    assert "category" in cols
    con2.close()


@pytest.mark.skipif(not REAL_DB.is_file(), reason="Indexed SQLite DB not present")
def test_tree_alternatives_and_unique_experiments() -> None:
    from poe2_workbench.graphs.tree_graph import PassiveTreeGraph

    tg = PassiveTreeGraph(REAL_DB)
    monk_start = tg.resolve_node("Monk")
    assert monk_start is not None

    alts = find_alternative_nodes(
        REAL_DB,
        allocated_node_ids=[monk_start],
        goals=["stun_ailment", "mana_spirit"],
        max_travel_points=5,
        include_anoints=True,
        limit=6,
        tree=tg,
    )
    assert len(alts["nearby_alternatives"]) >= 1
    assert len(alts["anoint_alternatives"]) >= 3

    u_shatter = find_unique_candidates(
        REAL_DB,
        focus="comfort",
        keywords=["shatter"],
        limit=8,
    )
    names = [c["name"] for c in u_shatter["candidates"]]
    assert "Polcirkeln" in names

    u_def = find_unique_candidates(REAL_DB, focus="defense", limit=6)
    assert len(u_def["candidates"]) >= 4
    # Generated mega-variant pool should be excluded by default
    assert all(c["slot"] != "generated" for c in u_def["candidates"])
    # Ensure JSON serializability
    json.dumps(u_def)


def test_comfort_scorer_penalizes_weapon_swap_by_default(tmp_path: Path) -> None:
    from poe2_workbench.engine.comfort import evaluate_build_comfort_and_invariants

    db_path = tmp_path / "comfort_swap.db"
    con = connect_db(db_path)
    ensure_schema(con)
    con.close()

    base_sc = {
        "character": {"active_buttons": 3, "unspent_passive_points": 2, "uses_weapon_swap": False},
        "offence": {"full_dps": 500_000, "speed": 2.0},
        "defence": {"fire_res": 75, "cold_res": 75, "lightning_res": 75, "chaos_res": 20, "phys_max_hit": 5000, "fire_max_hit": 15000, "cold_max_hit": 15000, "lightning_max_hit": 15000, "evasion": 3000, "energy_shield": 1500},
        "resources": {"spirit_unreserved": 20, "mana_cost": 15, "mana_regen": 40, "move_speed_mod": 1.3},
    }
    swap_sc = {**base_sc, "character": {**base_sc["character"], "uses_weapon_swap": True}}

    r_clean = evaluate_build_comfort_and_invariants(base_sc, db_path=db_path)
    r_swap = evaluate_build_comfort_and_invariants(swap_sc, db_path=db_path)

    assert r_clean["invariants"]["no_weapon_swap"] is True
    assert r_swap["invariants"]["no_weapon_swap"] is False
    assert r_swap["axes"]["clunk_penalty"] < r_clean["axes"]["clunk_penalty"]
    assert r_swap["comfort_score"] < r_clean["comfort_score"]
