"""6-Axis Comfort & Defensive Balance Scorer (Defense × DPS × Comfort Triad)."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from poe2_workbench.db.schema import DEFAULT_COMFORT_CONSTRAINTS, DEFAULT_COMFORT_WEIGHTS


def _load_comfort_profile(db_path: Path | None) -> tuple[dict[str, float], dict[str, Any]]:
    if db_path and db_path.is_file():
        try:
            con = sqlite3.connect(str(db_path))
            row = con.execute(
                "SELECT weights_json, constraints_json FROM comfort_profiles WHERE name = 'default'"
            ).fetchone()
            con.close()
            if row:
                return json.loads(row[0]), json.loads(row[1])
        except Exception:
            pass
    return dict(DEFAULT_COMFORT_WEIGHTS), dict(DEFAULT_COMFORT_CONSTRAINTS)


def _clamp(v: float, lo: float = 0.0, hi: float = 100.0) -> float:
    return max(lo, min(hi, v))


def evaluate_build_comfort_and_invariants(
    scorecard: dict[str, Any],
    *,
    db_path: Path | None = None,
    active_buttons: int | None = None,
    clear_aoe_rating: float | None = None,
    clunk_penalty_rating: float | None = None,
) -> dict[str, Any]:
    """Compute hard PoE2 build invariants + 6-axis Comfort Score (0-100) emphasizing Defense × DPS × Comfort."""
    weights, constraints = _load_comfort_profile(db_path)

    ch = scorecard.get("character") or {}
    off = scorecard.get("offence") or {}
    dfn = scorecard.get("defence") or {}
    res = scorecard.get("resources") or {}

    # 1. Hard Invariants
    fire_res = float(dfn.get("fire_res", 0))
    cold_res = float(dfn.get("cold_res", 0))
    light_res = float(dfn.get("lightning_res", 0))
    chaos_res = float(dfn.get("chaos_res", 0))
    spirit_unres = float(res.get("spirit_unreserved", 0))

    attr_deficits = {
        "str": max(0.0, float(res.get("req_str", 0)) - float(res.get("str", 0))),
        "dex": max(0.0, float(res.get("req_dex", 0)) - float(res.get("dex", 0))),
        "int": max(0.0, float(res.get("req_int", 0)) - float(res.get("int", 0))),
    }
    buttons = active_buttons if active_buttons is not None else int(ch.get("skill_groups", 1))
    max_btns = int(constraints.get("max_active_buttons", 4))

    invariants = {
        "ele_res_capped": min(fire_res, cold_res, light_res) >= 75.0,
        "chaos_res_non_negative": chaos_res >= float(constraints.get("min_chaos_res", 0)),
        "spirit_budget_ok": spirit_unres >= float(constraints.get("min_spirit_margin", 0)),
        "attributes_ok": all(v == 0.0 for v in attr_deficits.values()),
        "attr_deficits": attr_deficits,
        "buttons_within_target": buttons <= max_btns,
        "unparsed_red_mods": int(scorecard.get("unparsed_mod_count", 0)),
    }

    # 2. Axis 1: Button Economy (target: 1-4 active buttons)
    if buttons <= 2:
        btn_score = 100.0
    elif buttons <= 4:
        btn_score = 88.0 - (buttons - 2) * 4.0
    else:
        btn_score = _clamp(70.0 - (buttons - 4) * 18.0)

    # 3. Axis 2: Clear & AoE (uses explicit rating if provided, else neutral heuristic baseline)
    aoe_score = _clamp(clear_aoe_rating) if clear_aoe_rating is not None else 65.0

    # 4. Axis 3: Mobility & Clear Speed (EffectiveMovementSpeedMod: 1.0 = base, 1.3+ = comfortable)
    ms_mod = float(res.get("move_speed_mod", 1.0))
    ms_bonus_pct = (ms_mod - 1.0) * 100.0
    mobility_score = _clamp(55.0 + ms_bonus_pct * 1.1)

    # 5. Axis 4: Resource & Sustain Ergonomics (Spirit margin + Mana sustain vs cost)
    mana_cost = float(res.get("mana_cost", 0.0))
    speed = float(off.get("speed", 1.0))
    mana_regen = float(res.get("mana_regen", 0.0))
    mana_spend_per_sec = mana_cost * speed
    if mana_spend_per_sec <= 0.0:
        mana_ratio_score = 95.0
    else:
        ratio = mana_regen / mana_spend_per_sec
        mana_ratio_score = _clamp(ratio * 85.0)
    spirit_score = 100.0 if spirit_unres >= 0 else _clamp(40.0 + spirit_unres)
    sustain_score = 0.65 * mana_ratio_score + 0.35 * spirit_score

    # 6. Axis 5: Defensive Ergonomics & Layers (Resists + Chaos + Layered Mitigations + Max Hits)
    ele_min = min(fire_res, cold_res, light_res)
    res_pts = _clamp(((ele_min + 50.0) / 125.0) * 35.0, 0.0, 35.0)  # up to 35 pts for 75% Ele Res
    chaos_pts = _clamp(((chaos_res + 30.0) / 105.0) * 15.0, 0.0, 15.0)  # up to 15 pts for 75% Chaos Res

    # Count meaningful defensive layers (Armour/PDR, Evasion, Energy Shield, Block, Ward)
    layers_active: list[str] = []
    if float(dfn.get("armour", 0)) >= 1500 or float(dfn.get("phys_dr", 0)) >= 20:
        layers_active.append("Armour")
    if float(dfn.get("evasion", 0)) >= 1500 or float(dfn.get("evade_chance", 0)) >= 35:
        layers_active.append("Evasion")
    if float(dfn.get("energy_shield", 0)) >= 800:
        layers_active.append("EnergyShield")
    if float(dfn.get("block_chance", 0)) >= 25:
        layers_active.append("Block")
    if float(dfn.get("ward", 0)) >= 300:
        layers_active.append("Ward")
    layer_pts = min(len(layers_active) * 12.0, 25.0)  # up to 25 pts for >=2 layered defenses

    # Max-hit floor (Phys & Ele max hit survivability)
    phys_mh = float(dfn.get("phys_max_hit", 0))
    ele_mh = min(
        float(dfn.get("fire_max_hit", 0)),
        float(dfn.get("cold_max_hit", 0)),
        float(dfn.get("lightning_max_hit", 0)),
    )
    mh_pts = _clamp(
        (min(phys_mh, 8000.0) / 8000.0) * 12.5 + (min(ele_mh, 15000.0) / 15000.0) * 12.5, 0.0, 25.0
    )
    defense_score = _clamp(res_pts + chaos_pts + layer_pts + mh_pts)

    # 7. Axis 6: Low Clunk
    clunk_score = _clamp(clunk_penalty_rating) if clunk_penalty_rating is not None else 80.0

    axes = {
        "button_economy": round(btn_score, 1),
        "clear_aoe": round(aoe_score, 1),
        "mobility_clear_speed": round(mobility_score, 1),
        "resource_sustain": round(sustain_score, 1),
        "defensive_ergonomics": round(defense_score, 1),
        "clunk_penalty": round(clunk_score, 1),
    }

    total_comfort = sum(axes[k] * float(weights.get(k, 0.0)) for k in axes)
    return {
        "comfort_score": round(total_comfort, 1),
        "axes": axes,
        "active_defense_layers": layers_active,
        "invariants": invariants,
    }
