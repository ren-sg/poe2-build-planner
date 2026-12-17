"""Tests for Phase 6 playability guardrails, PoB2 XML/stat parity, chase-mod caps, and tree audit."""

from __future__ import annotations

import subprocess
import xml.etree.ElementTree as ET

import pytest

from poe2_workbench.config import get_settings
from poe2_workbench.engine.comfort import evaluate_build_comfort_and_invariants
from poe2_workbench.engine.gear_realism import audit_item_realism
from poe2_workbench.engine.sessions import BuildSessionManager
from poe2_workbench.engine.worker_pool import PoB2WorkerPool
from poe2_workbench.hypotheses.tree_alternatives import audit_passive_tree


def test_comfort_flags_negative_life_regen_oom_mana_low_ehp_and_tiny_aoe() -> None:
    """Reproduce the exact failure modes from the Warbringer Comfort Windows PoB2 screenshot."""
    bad_scorecard = {
        "character": {
            "level": 90,
            "class_name": "Warrior",
            "ascendancy_name": "Warbringer",
            "allocated_nodes": 112,
            "max_passive_points": 113,
            "unspent_passive_points": 1,
            "active_buttons": 3,
            "uses_weapon_swap": False,
        },
        "offence": {
            "full_dps": 2_141_101.0,
            "combined_dps": 773_962.0,
            "speed": 0.71,
            "aoe_radius": 0.6,
        },
        "defence": {
            "life": 2396.0,
            "life_regen": -105.5,
            "life_leech_rate": 0.0,
            "energy_shield": 116.0,
            "armour": 3795.0,
            "phys_dr": 30.0,
            "total_ehp": 6655.0,
            "phys_max_hit": 3162.0,
            "fire_max_hit": 10072.0,
            "cold_max_hit": 10072.0,
            "lightning_max_hit": 10072.0,
            "chaos_max_hit": 3408.0,
            "fire_res": 75.0,
            "cold_res": 75.0,
            "lightning_res": 75.0,
            "chaos_res": 20.0,
        },
        "resources": {
            "mana": 683.0,
            "mana_regen": 34.2,
            "mana_leech_rate": 0.0,
            "mana_on_kill": 0.0,
            "mana_cost": 138.0,
            "mana_cost_per_sec": 98.31,
            "life_cost": 78.0,
            "life_cost_per_sec": 55.57,
            "spirit": 161.0,
            "spirit_unreserved": 1.0,
            "move_speed_mod": 1.283,
            "str": 186.0,
            "dex": 32.0,
            "int": 118.0,
            "req_str": 180.0,
            "req_dex": 30.0,
            "req_int": 137.0,
        },
        "unparsed_mod_count": 0,
    }
    res = evaluate_build_comfort_and_invariants(bad_scorecard)
    inv = res["invariants"]
    assert inv["mana_sustainable"] is False
    assert inv["mana_net_sustain"] < -50.0
    assert inv["life_regen_non_negative"] is False
    assert inv["ehp_healthy"] is False
    assert inv["aoe_comfortable"] is False
    assert inv["attributes_ok"] is False
    assert res["axes"]["resource_sustain"] < 45.0
    assert res["axes"]["clear_aoe"] < 40.0
    assert "ehp_caveats" in res["defense_architecture"]
    assert len(res["defense_architecture"]["ehp_caveats"]) >= 1


def test_gear_realism_rejects_comfort_jackpot_solar_amulet() -> None:
    """Reproduce the exact Solar Amulet from the user's screenshot (+Spirit, +2 Melee, Crit, Crit Multi, Life)."""
    settings = get_settings()
    jackpot_amulet = {
        "slot": "Amulet",
        "name": "Comfort Talisman",
        "rarity": "RARE",
        "anoint": "Overwhelming Strike",
        "explicit_mods": [
            "+46 to Spirit",
            "+88 to maximum Life",
            "+2 to Level of all Melee Skills",
            "32% increased Critical Hit Chance",
            "26% increased Critical Damage Bonus",
        ],
    }
    audit = audit_item_realism(jackpot_amulet, stage="comfort", db_path=settings.sqlite_path)
    assert audit["chase_mod_count"] >= 4
    assert any("chase mods" in v for v in audit["violations"])
    assert any("Spirit" in v and "Skill Levels" in v for v in audit["violations"])
    assert audit["status"] != "realistic"

    # Realistic Comfort Amulet (2P/3S, <= 2 chase mods, no Spirit+Skills jackpot)
    realistic_amulet = {
        "slot": "Amulet",
        "name": "Starter Ward",
        "rarity": "RARE",
        "anoint": "Overwhelming Strike",
        "explicit_mods": [
            "+78 to maximum Life",
            "28% increased Armour",
            "+2 to Level of all Melee Skills",
            "+24% to Fire Resistance",
            "+22% to Cold Resistance",
        ],
    }
    ok_audit = audit_item_realism(realistic_amulet, stage="comfort", db_path=settings.sqlite_path)
    assert ok_audit["violations"] == []
    assert ok_audit["status"] == "realistic"


def test_gear_realism_rejects_legacy_runes_on_comfort_normal_body() -> None:
    """Reproduce the Normal Abyssal Cuirass with exotic Legacy runes from the user's screenshot."""
    settings = get_settings()
    legacy_chest = {
        "slot": "Body Armour",
        "name": "Masterwork Cuirass",
        "rarity": "NORMAL",
        "runes": ["Legacy of Blackbraid", "Legacy of Bristleboar"],
        "explicit_mods": [],
    }
    comf_audit = audit_item_realism(legacy_chest, stage="comfort", db_path=settings.sqlite_path)
    assert comf_audit["status"] != "realistic"
    assert any("Legacy rune" in v for v in comf_audit["violations"])

    std_chest = {
        "slot": "Body Armour",
        "name": "Masterwork Cuirass",
        "rarity": "NORMAL",
        "runes": ["Greater Iron Rune", "Greater Iron Rune"],
        "explicit_mods": [],
    }
    ok_audit = audit_item_realism(std_chest, stage="comfort", db_path=settings.sqlite_path)
    assert ok_audit["violations"] == []
    assert ok_audit["status"] == "realistic"


def test_audit_passive_tree_catches_dangling_travel_stubs() -> None:
    """Verify audit_passive_tree flags dead-end small travel nodes and suggests adjacent notables."""
    settings = get_settings()
    from poe2_workbench.graphs.tree_graph import PassiveTreeGraph

    tg = PassiveTreeGraph(settings.sqlite_path)
    # Build a valid small Warrior tree with one deliberate 2-node dead-end travel stub
    plan = tg.plan_steiner("Warrior", ["Beef"])
    base_nodes = set(plan["allocated_node_ids"])
    # Pick a small neighbor of the allocated tree that is NOT a notable/keystone/socket to create a stub
    stub_id = None
    for u in list(base_nodes):
        for v in tg.graph.neighbors(u):
            if v not in base_nodes and tg.nodes_by_id[v]["node_type"] == "small" and not tg.nodes_by_id[v]["ascendancy_name"]:
                stub_id = v
                break
        if stub_id is not None:
            break
    assert stub_id is not None

    clean_audit = audit_passive_tree(settings.sqlite_path, list(base_nodes), tree=tg)
    assert clean_audit["dead_end_points"] == 0
    assert clean_audit["clean_tree"] is True

    dirty_audit = audit_passive_tree(settings.sqlite_path, list(base_nodes | {stub_id}), tree=tg)
    assert dirty_audit["clean_tree"] is False
    assert dirty_audit["dead_end_points"] >= 1
    assert any(s["node_id"] == stub_id for s in dirty_audit["dead_end_stubs"])
    assert len(dirty_audit["missed_adjacent_notables"]) >= 1


def _docker_available() -> bool:
    try:
        r = subprocess.run(["docker", "info"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3)
        return r.returncode == 0
    except Exception:
        return False


@pytest.mark.skipif(not _docker_available(), reason="Docker daemon not reachable in test sandbox")
def test_rpc_worker_net_life_regen_clear_skills_sync_and_item_pruning() -> None:
    """Verify headless PoB2 worker fixes: NetLifeRegen, clear_skills XML sync, and replaced item pruning."""
    settings = get_settings()
    pool = PoB2WorkerPool(pool_size=1, settings=settings)
    try:
        mgr = BuildSessionManager(pool, settings)
        sess = mgr.create(name="GuardVerify", class_name="Warrior", level=70)
        # 1. Equip item twice in same slot -> XML must contain only 1 Body Armour item, not 2
        mgr.patch(
            sess.session_id,
            [
                {
                    "op": "equip_item",
                    "slot": "Body Armour",
                    "item_name": "First Plate",
                    "base_name": "Conqueror Plate",
                    "rarity": "RARE",
                    "mods": ["+40 to maximum Life"],
                },
                {
                    "op": "equip_item",
                    "slot": "Body Armour",
                    "item_name": "Second Plate",
                    "base_name": "Conqueror Plate",
                    "rarity": "RARE",
                    "mods": ["+60 to maximum Life"],
                },
                {
                    "op": "set_main_skill",
                    "active_skill": {"name": "Mace Strike", "level": 18},
                    "supports": ["Martial Tempo"],
                },
                {
                    "op": "add_skill_group",
                    "active_skill": {"name": "Vulnerability", "level": 18},
                },
            ],
        )
        # 2. Clear skills and replace with level 10 skills -> XML must NOT retain stale lvl 18 Vulnerability
        res = mgr.patch(
            sess.session_id,
            [
                {"op": "clear_skills"},
                {
                    "op": "set_main_skill",
                    "active_skill": {"name": "Mace Strike", "level": 10},
                    "supports": ["Martial Tempo"],
                },
            ],
            return_mode="full",
        )
        sc = res["scorecard"]
        assert "mana_cost_per_sec" in sc["resources"]
        assert "mana_net_sustain" in sc["resources"]
        assert "life_regen_gross" in sc["defence"]
        assert "aoe_radius" in sc["offence"]

        root = ET.fromstring(mgr.get(sess.session_id).xml)
        item_texts = [el.text or "" for el in root.findall(".//Items/Item")]
        assert sum("First Plate" in t for t in item_texts) == 0
        assert sum("Second Plate" in t for t in item_texts) == 1

        gem_names = [g.attrib.get("nameSpec", "") for g in root.findall(".//Skills//Gem")]
        assert "Vulnerability" not in gem_names
        assert "Mace Strike" in gem_names
    finally:
        pool.close()
