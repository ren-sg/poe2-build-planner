"""Configurable Defense × DPS × Comfort Triad & 6-Axis Comfort/Defense Scorer."""

from __future__ import annotations

import json
import math
import sqlite3
from pathlib import Path
from typing import Any

from poe2_workbench.db.schema import (
    DEFAULT_COMFORT_CONSTRAINTS,
    DEFAULT_COMFORT_WEIGHTS,
    DEFAULT_TRIAD_WEIGHTS,
)


def _load_comfort_profile(db_path: Path | None) -> tuple[dict[str, float], dict[str, Any]]:
    weights = dict(DEFAULT_COMFORT_WEIGHTS)
    constraints = dict(DEFAULT_COMFORT_CONSTRAINTS)
    if db_path and db_path.is_file():
        try:
            con = sqlite3.connect(str(db_path))
            row = con.execute(
                "SELECT weights_json, constraints_json FROM comfort_profiles WHERE name = 'default'"
            ).fetchone()
            con.close()
            if row:
                weights.update(json.loads(row[0]))
                constraints.update(json.loads(row[1]))
        except Exception:
            pass
    return weights, constraints


def _clamp(v: float, lo: float = 0.0, hi: float = 100.0) -> float:
    return max(lo, min(hi, v))


def _normalize_weights(w: dict[str, float]) -> dict[str, float]:
    total = sum(max(0.0, float(v)) for v in w.values())
    if total <= 0:
        return dict(w)
    return {k: max(0.0, float(v)) / total for k, v in w.items()}


def _score_full_dps(full_dps: float, target_full_dps: float) -> float:
    """Log-calibrated Full DPS score (0-100): 4k -> ~15, 100k -> ~55, 1M -> ~85, 5M+ -> 100."""
    if full_dps <= 0:
        return 0.0
    # Smooth log10 curve anchored around target_full_dps (~85 pts at target, 100 at 5x target)
    target = max(10_000.0, float(target_full_dps))
    low_anchor = math.log10(2_000.0)
    high_anchor = math.log10(target * 5.0)
    val = math.log10(max(full_dps, 1.0))
    return _clamp(((val - low_anchor) / max(high_anchor - low_anchor, 0.5)) * 100.0)


def evaluate_build_comfort_and_invariants(
    scorecard: dict[str, Any],
    *,
    db_path: Path | None = None,
    triad_weights: dict[str, float] | None = None,
    comfort_weights: dict[str, float] | None = None,
    target_full_dps: float | None = None,
    active_buttons: int | None = None,
    clear_aoe_rating: float | None = None,
    clunk_penalty_rating: float | None = None,
) -> dict[str, Any]:
    """Compute hard PoE2 invariants, 6-axis Comfort Score, and configurable Defense × DPS × Comfort Triad Score."""
    saved_cw, constraints = _load_comfort_profile(db_path)
    cw = _normalize_weights({**saved_cw, **(comfort_weights or {})})
    tw = _normalize_weights(
        {
            **DEFAULT_TRIAD_WEIGHTS,
            **(constraints.get("triad_weights") or {}),
            **(triad_weights or {}),
        }
    )

    ch = scorecard.get("character") or {}
    off = scorecard.get("offence") or {}
    dfn = scorecard.get("defence") or {}
    res = scorecard.get("resources") or {}

    # Effective primary DPS: prefer Full DPS when available, else Combined DPS
    full_dps = float(off.get("full_dps", 0.0) or 0.0)
    combined_dps = float(off.get("combined_dps", 0.0) or 0.0)
    primary_dps = max(full_dps, combined_dps)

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
    # Use real pressed active_buttons (excluding passive Spirit buffs) when reported by worker
    if active_buttons is not None:
        buttons = active_buttons
    elif "active_buttons" in ch:
        buttons = int(ch["active_buttons"])
    else:
        buttons = int(ch.get("skill_groups", 1))
    max_btns = int(constraints.get("max_active_buttons", 4))

    unspent_pts = int(ch.get("unspent_passive_points", 0))

    invariants = {
        "ele_res_capped": min(fire_res, cold_res, light_res) >= 75.0,
        "chaos_res_non_negative": chaos_res >= float(constraints.get("min_chaos_res", 0)),
        "spirit_budget_ok": spirit_unres >= float(constraints.get("min_spirit_margin", 0)),
        "attributes_ok": all(v == 0.0 for v in attr_deficits.values()),
        "attr_deficits": attr_deficits,
        "buttons_within_target": buttons <= max_btns,
        "passive_points_utilized": unspent_pts <= 10,
        "unspent_passive_points": unspent_pts,
        "unparsed_red_mods": int(scorecard.get("unparsed_mod_count", 0)),
    }

    # 2. Axis 1: Button Economy (target: 1-4 active buttons, passive Spirit buffs do NOT penalize!)
    if buttons <= 2:
        btn_score = 100.0
    elif buttons <= 4:
        btn_score = 92.0 - (buttons - 2) * 4.0
    else:
        btn_score = _clamp(70.0 - (buttons - 4) * 18.0)

    # 3. Axis 2: Clear & AoE
    aoe_score = _clamp(clear_aoe_rating) if clear_aoe_rating is not None else 70.0

    # 4. Axis 3: Mobility & Clear Speed (EffectiveMovementSpeedMod: 1.0 = base, 1.35+ = fast, 2.0+ = zoom)
    ms_mod = float(res.get("move_speed_mod", 1.0))
    ms_bonus_pct = (ms_mod - 1.0) * 100.0
    mobility_score = _clamp(50.0 + ms_bonus_pct * 0.9)

    # 5. Axis 4: Resource & Sustain Ergonomics (Spirit margin + Mana regen + Mana-on-Kill vs cost)
    mana_cost = float(res.get("mana_cost", 0.0))
    speed = float(off.get("speed", 1.0))
    mana_regen = float(res.get("mana_regen", 0.0))
    mana_on_kill = float(res.get("mana_on_kill", 0.0))
    mana_spend_per_sec = mana_cost * speed
    if mana_spend_per_sec <= 0.0:
        mana_ratio_score = 95.0
    else:
        effective_recovery = mana_regen + mana_on_kill * 2.0
        mana_ratio_score = _clamp((effective_recovery / mana_spend_per_sec) * 85.0)
    spirit_score = 100.0 if spirit_unres >= 0 else _clamp(40.0 + spirit_unres * 0.5)
    sustain_score = 0.65 * mana_ratio_score + 0.35 * spirit_score

    # 6. Axis 5: Defensive Ergonomics & Layers (Resists + Chaos + Layered Mitigations + Max Hits)
    ele_min = min(fire_res, cold_res, light_res)
    res_pts = _clamp(((ele_min + 50.0) / 125.0) * 32.0, 0.0, 32.0)
    chaos_pts = _clamp(((chaos_res + 30.0) / 105.0) * 14.0, 0.0, 14.0)

    layers_active: list[str] = []
    if float(dfn.get("armour", 0)) >= 1500 or float(dfn.get("phys_dr", 0)) >= 20:
        layers_active.append("Armour/PDR")
    if float(dfn.get("evasion", 0)) >= 1500 or float(dfn.get("evade_chance", 0)) >= 30:
        layers_active.append("Evasion")
    if float(dfn.get("deflect_chance", 0)) >= 10 or float(dfn.get("deflection_rating", 0)) >= 300:
        layers_active.append("Deflection")
    if float(dfn.get("energy_shield", 0)) >= 800:
        layers_active.append("EnergyShield")
    if float(dfn.get("block_chance", 0)) >= 15:
        layers_active.append("Block")
    if float(dfn.get("ward", 0)) >= 300:
        layers_active.append("Ward")
    layer_pts = min(len(layers_active) * 8.5, 24.0)

    target_phys = float(constraints.get("target_phys_max_hit", 6000.0))
    target_ele = float(constraints.get("target_ele_max_hit", 18000.0))
    phys_mh = float(dfn.get("phys_max_hit", 0))
    ele_mh = min(
        float(dfn.get("fire_max_hit", 0)),
        float(dfn.get("cold_max_hit", 0)),
        float(dfn.get("lightning_max_hit", 0)),
    )
    mh_pts = _clamp(
        (min(phys_mh, target_phys) / max(target_phys, 1.0)) * 15.0
        + (min(ele_mh, target_ele) / max(target_ele, 1.0)) * 15.0,
        0.0,
        30.0,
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

    comfort_total = sum(axes[k] * float(cw.get(k, 0.0)) for k in axes)
    dps_target = target_full_dps or float(constraints.get("target_full_dps", 1_000_000.0))
    dps_score = _score_full_dps(primary_dps, dps_target)

    # Balanced Triad Score (user-configurable DPS / Defense / Comfort weights)
    triad_score = (
        tw.get("dps", 0.35) * dps_score
        + tw.get("defense", 0.35) * defense_score
        + tw.get("comfort", 0.30) * comfort_total
    )

    return {
        "overall_triad_score": round(triad_score, 1),
        "triad_breakdown": {
            "dps_score": round(dps_score, 1),
            "defense_score": round(defense_score, 1),
            "comfort_score": round(comfort_total, 1),
        },
        "triad_weights_used": {k: round(v, 3) for k, v in tw.items()},
        "comfort_score": round(comfort_total, 1),
        "axes": axes,
        "active_defense_layers": layers_active,
        "invariants": invariants,
    }
