"""Unit tests for single-target melee clear check in BuildComfortEvaluator and plan_respec diff logic."""

from __future__ import annotations

from types import SimpleNamespace

from poe2_workbench.config import get_settings
from poe2_workbench.engine.comfort import BuildComfortEvaluator
from poe2_workbench.engine.sessions import BuildSessionManager


def _base_scorecard(main_skill: str, aoe_radius: float = 0.0) -> dict:
    return {
        "character": {
            "main_skill": main_skill,
            "active_buttons": 2,
            "unspent_passive_points": 0,
            "uses_weapon_swap": False,
        },
        "offence": {
            "full_dps": 800_000.0,
            "combined_dps": 800_000.0,
            "aoe_radius": aoe_radius,
            "speed": 4.0,
        },
        "defence": {
            "life": 2800,
            "energy_shield": 0,
            "fire_res": 75,
            "cold_res": 75,
            "lightning_res": 75,
            "chaos_res": 20,
            "total_ehp": 26_000.0,
            "phys_max_hit": 9_000.0,
            "fire_max_hit": 25_000.0,
            "cold_max_hit": 25_000.0,
            "lightning_max_hit": 25_000.0,
            "chaos_max_hit": 9_000.0,
            "life_regen": 80.0,
            "life_leech_rate": 200.0,
        },
        "resources": {
            "mana_cost_per_sec": 60.0,
            "mana_regen": 50.0,
            "mana_leech_rate": 40.0,
            "spirit_unreserved": 10,
            "move_speed_mod": 1.3,
            "str": 150, "dex": 150, "int": 100,
            "req_str": 100, "req_dex": 100, "req_int": 50,
        },
    }


def test_single_target_melee_clear_flagged_while_cyclone_excused() -> None:
    db_path = get_settings().sqlite_path
    if not db_path.is_file():
        return
    ev = BuildComfortEvaluator(db_path=db_path)

    st = ev.evaluate(_base_scorecard("Shadow Assault", aoe_radius=0.0))
    assert st["invariants"]["single_target_melee_clear_warning"] is True
    assert st["invariants"]["aoe_comfortable"] is False
    assert st["axes"]["clear_aoe"] == 35.0
    assert st["axes"]["clunk_penalty"] < 70.0

    cyc = ev.evaluate(_base_scorecard("Cyclone", aoe_radius=0.0))
    assert cyc["invariants"]["single_target_melee_clear_warning"] is False
    assert cyc["invariants"]["aoe_comfortable"] is True
    assert cyc["axes"]["clear_aoe"] >= 70.0


def test_plan_respec_computes_exact_diff() -> None:
    mgr = BuildSessionManager(pool=SimpleNamespace(), settings=get_settings())
    cur_pat = {
        "character": {"level": 29, "class_name": "Huntress", "ascendancy_name": "Amazon", "main_skill": "Shadow Assault"},
        "allocated_node_ids": [35987, 56999, 2394, 41512],  # Blur, Locked On, Blade Flurry, Heavy Weaponry
        "skills": [{"active": "Shadow Assault"}, {"active": "Wind Dancer"}],
        "items": [{"slot": "Weapon 1", "base": "Engraved Knife", "rarity": "RARE"}],
    }
    tgt_pat = {
        "character": {"level": 92, "class_name": "Huntress", "ascendancy_name": "Amazon", "main_skill": "Cyclone"},
        "allocated_node_ids": [35987, 56999, 10265],  # Keeps Blur & Locked On, drops Blade Flurry & Heavy Weaponry
        "skills": [{"active": "Cyclone"}, {"active": "Wind Dancer"}, {"active": "Herald of Ice"}],
        "items": [{"slot": "Weapon 1", "base": "Broad Greatsword", "rarity": "RARE"}],
    }
    mgr.extract_patterns = lambda sid, include_allocated_ids=False: cur_pat if sid == "cur" else tgt_pat  # type: ignore[method-assign]
    diff = mgr.plan_respec("cur", "tgt")
    assert diff["same_class"] is True
    assert diff["ascendancy_change"]["requires_trial_switch"] is False
    assert diff["tree_respec"]["kept_node_count"] == 2
    assert diff["tree_respec"]["refund_node_count"] == 2
    assert diff["tree_respec"]["allocate_node_count"] == 1
    assert "Shadow Assault" in diff["skill_changes"]["drop"]
    assert "Cyclone" in diff["skill_changes"]["add"]
    assert "Wind Dancer" in diff["skill_changes"]["kept"]
