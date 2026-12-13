"""Tests for Phase 4: PoB URL importer, Full DPS calibration, and configurable Triad weights."""

from __future__ import annotations

from poe2_workbench.engine.comfort import evaluate_build_comfort_and_invariants
from poe2_workbench.engine.importers import resolve_pob_download_url


def test_resolve_pob_download_urls() -> None:
    assert (
        resolve_pob_download_url("https://poe.ninja/poe2/pob/2835c") == "https://poe.ninja/poe2/pob/raw/2835c"
    )
    assert resolve_pob_download_url("https://pobb.in/abcDEF123") == "https://pobb.in/pob/abcDEF123"
    assert (
        resolve_pob_download_url("https://maxroll.gg/poe2/pob/xyz99")
        == "https://maxroll.gg/poe2/api/pob/xyz99"
    )
    assert resolve_pob_download_url("https://pob.codes/b/myCode") == "https://api.pob.codes/myCode/raw"
    assert resolve_pob_download_url("https://poe2db.tw/pob/test1") == "https://poe2db.tw/pob/test1/raw"


def test_configurable_triad_weights_and_active_buttons_vs_passive_spirit() -> None:
    high_dps_glass = {
        "character": {
            "allocated_nodes": 115,
            "max_passive_points": 118,
            "unspent_passive_points": 3,
            "skill_groups": 9,
            "active_buttons": 3,
            "passive_spirit_groups": 6,
        },
        "offence": {"full_dps": 5_000_000.0, "combined_dps": 1_000_000.0, "speed": 3.0},
        "defence": {
            "life": 3000.0,
            "energy_shield": 100.0,
            "armour": 200.0,
            "phys_dr": 3.0,
            "evasion": 1800.0,
            "evade_chance": 18.0,
            "deflect_chance": 0.0,
            "deflection_rating": 0.0,
            "block_chance": 0.0,
            "ward": 0.0,
            "phys_max_hit": 3500.0,
            "fire_max_hit": 12000.0,
            "cold_max_hit": 12000.0,
            "lightning_max_hit": 12000.0,
            "chaos_max_hit": 12000.0,
            "fire_res": 75.0,
            "cold_res": 75.0,
            "lightning_res": 75.0,
            "chaos_res": 75.0,
        },
        "resources": {
            "mana_cost": 80.0,
            "mana_regen": 35.0,
            "mana_on_kill": 17.0,
            "spirit_unreserved": 10.0,
            "move_speed_mod": 1.9,
            "str": 150,
            "dex": 170,
            "int": 90,
            "req_str": 140,
            "req_dex": 160,
            "req_int": 80,
        },
        "unparsed_mod_count": 0,
    }
    tank_mid_dps = {
        "character": {
            "allocated_nodes": 110,
            "max_passive_points": 113,
            "unspent_passive_points": 3,
            "skill_groups": 6,
            "active_buttons": 3,
            "passive_spirit_groups": 3,
        },
        "offence": {"full_dps": 250_000.0, "combined_dps": 180_000.0, "speed": 4.0},
        "defence": {
            "life": 2200.0,
            "energy_shield": 5000.0,
            "armour": 0.0,
            "phys_dr": 45.0,
            "evasion": 7500.0,
            "evade_chance": 45.0,
            "deflect_chance": 15.0,
            "deflection_rating": 1800.0,
            "block_chance": 18.0,
            "ward": 0.0,
            "phys_max_hit": 8200.0,
            "fire_max_hit": 25000.0,
            "cold_max_hit": 25000.0,
            "lightning_max_hit": 25000.0,
            "chaos_max_hit": 18000.0,
            "fire_res": 75.0,
            "cold_res": 75.0,
            "lightning_res": 75.0,
            "chaos_res": 75.0,
        },
        "resources": {
            "mana_cost": 40.0,
            "mana_regen": 90.0,
            "mana_on_kill": 20.0,
            "spirit_unreserved": 100.0,
            "move_speed_mod": 1.4,
            "str": 100,
            "dex": 160,
            "int": 160,
            "req_str": 50,
            "req_dex": 150,
            "req_int": 150,
        },
        "unparsed_mod_count": 0,
    }

    # Passive Spirit buffs must NOT fail buttons_within_target when active_buttons == 3!
    e_dps_first_g = evaluate_build_comfort_and_invariants(
        high_dps_glass, triad_weights={"dps": 0.65, "defense": 0.20, "comfort": 0.15}
    )
    e_dps_first_t = evaluate_build_comfort_and_invariants(
        tank_mid_dps, triad_weights={"dps": 0.65, "defense": 0.20, "comfort": 0.15}
    )
    assert e_dps_first_g["invariants"]["buttons_within_target"] is True
    assert e_dps_first_g["invariants"]["passive_points_utilized"] is True
    assert e_dps_first_g["overall_triad_score"] > e_dps_first_t["overall_triad_score"]

    # Flipping weights toward Defense + Comfort flips the winner!
    e_def_first_g = evaluate_build_comfort_and_invariants(
        high_dps_glass, triad_weights={"dps": 0.20, "defense": 0.50, "comfort": 0.30}
    )
    e_def_first_t = evaluate_build_comfort_and_invariants(
        tank_mid_dps, triad_weights={"dps": 0.20, "defense": 0.50, "comfort": 0.30}
    )
    assert len(e_def_first_t["active_defense_layers"]) == 5
    assert e_def_first_t["overall_triad_score"] > e_def_first_g["overall_triad_score"]
