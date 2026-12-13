"""Unit tests for Phase 3 engine helpers: deltas, share codes, 6-axis defensive Comfort Score."""

from __future__ import annotations

from poe2_workbench.engine.comfort import evaluate_build_comfort_and_invariants
from poe2_workbench.engine.sessions import (
    compute_scorecard_delta,
    decode_pob2_share_code,
    encode_pob2_share_code,
)


def test_share_code_roundtrip() -> None:
    xml = "<PathOfBuilding2><Build level='80' className='Monk'/></PathOfBuilding2>"
    code = encode_pob2_share_code(xml)
    assert code and not code.startswith("<")
    assert decode_pob2_share_code(code) == xml


def test_scorecard_delta_only_returns_changed_metrics() -> None:
    prev = {
        "offence": {"combined_dps": 100.0, "crit_chance": 10.0},
        "defence": {"life": 1500.0, "armour": 2000.0},
        "resources": {"spirit_unreserved": 100.0},
        "unparsed_mod_count": 0,
    }
    curr = {
        "offence": {"combined_dps": 145.0, "crit_chance": 10.0},
        "defence": {"life": 1500.0, "armour": 2000.0},
        "resources": {"spirit_unreserved": 40.0},
        "unparsed_mod_count": 1,
    }
    delta = compute_scorecard_delta(prev, curr)
    assert set(delta.keys()) == {
        "offence.combined_dps",
        "resources.spirit_unreserved",
        "unparsed_mod_count",
    }
    assert delta["offence.combined_dps"]["pct"] == 45.0
    assert delta["resources.spirit_unreserved"]["delta"] == -60.0


def test_six_axis_comfort_and_defensive_balance() -> None:
    glass_cannon = {
        "character": {"skill_groups": 6},
        "offence": {"combined_dps": 500000.0, "speed": 3.0},
        "defence": {
            "life": 1200.0,
            "energy_shield": 0.0,
            "armour": 200.0,
            "phys_dr": 2.0,
            "evasion": 100.0,
            "evade_chance": 5.0,
            "block_chance": 0.0,
            "ward": 0.0,
            "phys_max_hit": 1400.0,
            "fire_max_hit": 900.0,
            "cold_max_hit": 900.0,
            "lightning_max_hit": 900.0,
            "chaos_max_hit": 800.0,
            "fire_res": -20.0,
            "cold_res": -20.0,
            "lightning_res": -20.0,
            "chaos_res": -40.0,
        },
        "resources": {
            "mana_cost": 40.0,
            "mana_regen": 10.0,
            "spirit_unreserved": -10.0,
            "move_speed_mod": 1.0,
            "str": 50,
            "dex": 50,
            "int": 50,
            "req_str": 100,
            "req_dex": 50,
            "req_int": 50,
        },
        "unparsed_mod_count": 2,
    }
    balanced = {
        "character": {"skill_groups": 3},
        "offence": {"combined_dps": 250000.0, "speed": 2.5},
        "defence": {
            "life": 2600.0,
            "energy_shield": 2200.0,
            "armour": 0.0,
            "phys_dr": 0.0,
            "evasion": 9000.0,
            "evade_chance": 70.0,
            "block_chance": 45.0,
            "ward": 0.0,
            "phys_max_hit": 7500.0,
            "fire_max_hit": 18000.0,
            "cold_max_hit": 18000.0,
            "lightning_max_hit": 18000.0,
            "chaos_max_hit": 9000.0,
            "fire_res": 75.0,
            "cold_res": 75.0,
            "lightning_res": 75.0,
            "chaos_res": 50.0,
        },
        "resources": {
            "mana_cost": 20.0,
            "mana_regen": 60.0,
            "spirit_unreserved": 30.0,
            "move_speed_mod": 1.35,
            "str": 100,
            "dex": 150,
            "int": 150,
            "req_str": 80,
            "req_dex": 120,
            "req_int": 120,
        },
        "unparsed_mod_count": 0,
    }

    gc_eval = evaluate_build_comfort_and_invariants(glass_cannon)
    bal_eval = evaluate_build_comfort_and_invariants(balanced)

    assert gc_eval["invariants"]["ele_res_capped"] is False
    assert gc_eval["invariants"]["buttons_within_target"] is False
    assert gc_eval["invariants"]["attributes_ok"] is False

    assert bal_eval["invariants"]["ele_res_capped"] is True
    assert bal_eval["invariants"]["chaos_res_non_negative"] is True
    assert bal_eval["invariants"]["spirit_budget_ok"] is True
    assert bal_eval["invariants"]["buttons_within_target"] is True
    assert set(bal_eval["active_defense_layers"]) >= {"Evasion", "EnergyShield", "Block"}
    assert bal_eval["axes"]["defensive_ergonomics"] > gc_eval["axes"]["defensive_ergonomics"] + 40
    assert bal_eval["comfort_score"] > gc_eval["comfort_score"] + 35
