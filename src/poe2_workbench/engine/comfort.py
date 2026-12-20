"""Configurable Defense × DPS × Comfort Triad & 6-Axis Comfort/Defense Evaluator."""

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


class BuildComfortEvaluator:
    """Computes hard PoE2 invariants, 6-axis Comfort Score, Defense Architecture, and Triad Score."""

    def __init__(self, db_path: Path | None = None) -> None:
        self.db_path = db_path

    def load_profile(self) -> tuple[dict[str, float], dict[str, Any]]:
        weights = dict(DEFAULT_COMFORT_WEIGHTS)
        constraints = dict(DEFAULT_COMFORT_CONSTRAINTS)
        if self.db_path and self.db_path.is_file():
            try:
                con = sqlite3.connect(str(self.db_path))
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

    def _inspect_main_skill_clear_profile(self, main_skill: str) -> dict[str, Any]:
        """Classify main skill clear ergonomics from SQLite tags so single-target melee strikes aren't excused."""
        profile: dict[str, Any] = {
            "main_skill": main_skill,
            "is_single_target_melee": False,
            "has_clear_tag": False,
            "tags_checked": False,
        }
        if not main_skill or not self.db_path or not self.db_path.is_file():
            return profile
        try:
            con = sqlite3.connect(str(self.db_path))
            row = con.execute(
                "SELECT tags_json FROM entities WHERE entity_type = 'active_skill' AND LOWER(name) = LOWER(?) LIMIT 1",
                (main_skill,),
            ).fetchone()
            con.close()
            if not row or not row[0]:
                return profile
            tags = {str(t) for t in json.loads(row[0])}
            clear_tags = {
                "Projectile", "Chaining", "Nova", "Storm", "Slam",
                "Channel", "Sustained", "Minion", "Totem", "Trap", "Mine",
            }
            has_clear = bool(tags & clear_tags)
            is_st_melee = ("MeleeSingleTarget" in tags) and not has_clear
            profile.update({
                "is_single_target_melee": is_st_melee,
                "has_clear_tag": has_clear,
                "tags_checked": True,
            })
        except Exception:
            pass
        return profile

    @staticmethod
    def clamp(v: float, lo: float = 0.0, hi: float = 100.0) -> float:
        return max(lo, min(hi, v))

    @staticmethod
    def normalize_weights(w: dict[str, float]) -> dict[str, float]:
        total = sum(max(0.0, float(v)) for v in w.values())
        return dict(w) if total <= 0 else {k: max(0.0, float(v)) / total for k, v in w.items()}

    @classmethod
    def score_full_dps(cls, full_dps: float, target_full_dps: float) -> float:
        """Log-calibrated Full DPS score (0-100): smooth curve anchored at target_full_dps (~85 at target, 100 at 5x)."""
        if full_dps <= 0:
            return 0.0
        target = max(10_000.0, float(target_full_dps))
        low_anchor = math.log10(2_000.0)
        high_anchor = math.log10(target * 5.0)
        val = math.log10(max(full_dps, 1.0))
        return cls.clamp(((val - low_anchor) / max(high_anchor - low_anchor, 0.5)) * 100.0)

    def evaluate(
        self,
        scorecard: dict[str, Any],
        *,
        triad_weights: dict[str, float] | None = None,
        comfort_weights: dict[str, float] | None = None,
        target_full_dps: float | None = None,
        active_buttons: int | None = None,
        clear_aoe_rating: float | None = None,
        clunk_penalty_rating: float | None = None,
        target_ehp: float | None = None,
        target_phys_max_hit: float | None = None,
        target_ele_max_hit: float | None = None,
    ) -> dict[str, Any]:
        saved_cw, constraints = self.load_profile()
        cw = self.normalize_weights({**saved_cw, **(comfort_weights or {})})
        tw = self.normalize_weights(
            {**DEFAULT_TRIAD_WEIGHTS, **(constraints.get("triad_weights") or {}), **(triad_weights or {})}
        )

        ch = scorecard.get("character") or {}
        off = scorecard.get("offence") or {}
        dfn = scorecard.get("defence") or {}
        res = scorecard.get("resources") or {}

        full_dps = float(off.get("full_dps", 0.0) or 0.0)
        combined_dps = float(off.get("combined_dps", 0.0) or 0.0)
        primary_dps = max(full_dps, combined_dps)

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

        if active_buttons is not None:
            buttons = active_buttons
        elif "active_buttons" in ch:
            buttons = int(ch["active_buttons"])
        else:
            buttons = int(ch.get("skill_groups", 1))
        max_btns = int(constraints.get("max_active_buttons", 4))
        unspent_pts = int(ch.get("unspent_passive_points", 0))
        uses_weapon_swap = bool(ch.get("uses_weapon_swap", False))
        avoid_weapon_swap = bool(constraints.get("avoid_weapon_swap", True))

        speed = float(off.get("speed", 1.0) or 1.0)
        mana_cost = float(res.get("mana_cost", 0.0) or 0.0)
        mana_cost_per_sec = float(res.get("mana_cost_per_sec", 0.0) or 0.0)
        if mana_cost_per_sec <= 0.0 and mana_cost > 0.0:
            mana_cost_per_sec = mana_cost * speed
        mana_regen = float(res.get("mana_regen", 0.0) or 0.0)
        mana_leech_rate = float(res.get("mana_leech_rate", 0.0) or 0.0)
        mana_on_kill = float(res.get("mana_on_kill", 0.0) or 0.0)
        boss_mana_recovery = mana_regen + mana_leech_rate
        mana_net_sustain = round(boss_mana_recovery - mana_cost_per_sec, 2)
        mana_sustainable = (mana_cost_per_sec <= 0.0) or (boss_mana_recovery >= mana_cost_per_sec * 0.95)

        life_regen = float(dfn.get("life_regen", 0.0) or 0.0)
        life_leech_rate = float(dfn.get("life_leech_rate", 0.0) or 0.0)
        life_cost_per_sec = float(res.get("life_cost_per_sec", 0.0) or 0.0)
        life_net_sustain = round(life_regen + life_leech_rate - life_cost_per_sec, 2)
        life_regen_non_negative = life_regen >= 0.0

        total_ehp = float(dfn.get("total_ehp", 0.0) or 0.0)
        phys_mh = float(dfn.get("phys_max_hit", 0.0) or 0.0)
        ele_mh = min(
            float(dfn.get("fire_max_hit", 0.0) or 0.0),
            float(dfn.get("cold_max_hit", 0.0) or 0.0),
            float(dfn.get("lightning_max_hit", 0.0) or 0.0),
        )
        chaos_mh = float(dfn.get("chaos_max_hit", 0.0) or 0.0)
        eff_target_ehp = float(target_ehp or constraints.get("target_ehp", 15_000.0))
        eff_target_phys = float(target_phys_max_hit or constraints.get("target_phys_max_hit", 6_000.0))
        eff_target_ele = float(target_ele_max_hit or constraints.get("target_ele_max_hit", 18_000.0))
        ehp_healthy = total_ehp >= eff_target_ehp and phys_mh >= eff_target_phys

        aoe_radius = float(off.get("aoe_radius", 0.0) or 0.0)
        min_aoe_radius = float(constraints.get("min_aoe_radius", 1.4))
        clear_profile = self._inspect_main_skill_clear_profile(str(ch.get("main_skill") or ""))
        single_target_melee_warning = (aoe_radius <= 0.0) and bool(clear_profile["is_single_target_melee"])
        if single_target_melee_warning:
            aoe_comfortable = False
        else:
            aoe_comfortable = (aoe_radius <= 0.0) or (aoe_radius >= min_aoe_radius)

        invariants = {
            "ele_res_capped": min(fire_res, cold_res, light_res) >= 75.0,
            "chaos_res_non_negative": chaos_res >= float(constraints.get("min_chaos_res", 0)),
            "spirit_budget_ok": spirit_unres >= float(constraints.get("min_spirit_margin", 0)),
            "attributes_ok": all(v == 0.0 for v in attr_deficits.values()),
            "attr_deficits": attr_deficits,
            "mana_sustainable": mana_sustainable,
            "mana_cost_per_sec": round(mana_cost_per_sec, 2),
            "mana_recovery_per_sec": round(boss_mana_recovery, 2),
            "mana_net_sustain": mana_net_sustain,
            "life_regen_non_negative": life_regen_non_negative,
            "life_regen_net": round(life_regen, 1),
            "life_net_sustain": life_net_sustain,
            "ehp_healthy": ehp_healthy,
            "aoe_comfortable": aoe_comfortable,
            "aoe_radius": round(aoe_radius, 2),
            "single_target_melee_clear_warning": single_target_melee_warning,
            "main_skill_clear_profile": clear_profile,
            "buttons_within_target": buttons <= max_btns,
            "uses_weapon_swap": uses_weapon_swap,
            "no_weapon_swap": not (avoid_weapon_swap and uses_weapon_swap),
            "passive_points_utilized": unspent_pts <= 3,
            "unspent_passive_points": unspent_pts,
            "unparsed_red_mods": int(scorecard.get("unparsed_mod_count", 0)),
        }

        if buttons <= 2:
            btn_score = 100.0
        elif buttons <= 4:
            btn_score = 92.0 - (buttons - 2) * 4.0
        else:
            btn_score = self.clamp(70.0 - (buttons - 4) * 18.0)

        if clear_aoe_rating is not None:
            aoe_score = self.clamp(clear_aoe_rating)
        elif aoe_radius > 0.0:
            aoe_score = self.clamp(15.0 + aoe_radius * 31.0, 15.0, 98.0)
        elif single_target_melee_warning:
            aoe_score = 35.0
        elif clear_profile.get("has_clear_tag"):
            aoe_score = 78.0
        else:
            aoe_score = 70.0

        ms_mod = float(res.get("move_speed_mod", 1.0))
        mobility_score = self.clamp(50.0 + (ms_mod - 1.0) * 100.0 * 0.9)

        if mana_cost_per_sec <= 0.0:
            mana_ratio_score = 95.0
        else:
            clear_cushion = min(mana_on_kill * 0.4, mana_cost_per_sec * 0.15)
            ratio = (boss_mana_recovery + clear_cushion) / mana_cost_per_sec
            if boss_mana_recovery < mana_cost_per_sec * 0.95:
                mana_ratio_score = self.clamp(ratio * 55.0, 0.0, 58.0)
            else:
                mana_ratio_score = self.clamp(75.0 + min(ratio - 0.95, 0.75) * 33.0, 75.0, 100.0)

        if life_regen < 0.0:
            life_sustain_score = self.clamp(35.0 + life_regen * 0.35, 0.0, 35.0)
        else:
            life_pool = max(float(dfn.get("life", 1.0) or 1.0), 1.0)
            regen_pct = (life_regen / life_pool) * 100.0
            leech_bonus = min(20.0, (life_leech_rate / life_pool) * 100.0 * 1.5)
            cost_pen = min(25.0, (life_cost_per_sec / max(life_regen + life_leech_rate + 1.0, 1.0)) * 20.0)
            life_sustain_score = self.clamp(55.0 + regen_pct * 6.0 + leech_bonus - cost_pen)

        spirit_score = 100.0 if spirit_unres >= 0 else self.clamp(40.0 + spirit_unres * 0.5)
        sustain_score = 0.45 * mana_ratio_score + 0.35 * life_sustain_score + 0.20 * spirit_score

        ele_min = min(fire_res, cold_res, light_res)
        res_pts = self.clamp(((ele_min + 50.0) / 125.0) * 28.0, 0.0, 28.0)
        if ele_min > 75.0:
            res_pts = min(34.0, res_pts + (ele_min - 75.0) * 0.4)
        chaos_pts = self.clamp(((chaos_res + 30.0) / 105.0) * 12.0, 0.0, 12.0)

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
        if ele_min >= 78.0:
            layers_active.append("RaisedMaxRes")
        if float(dfn.get("ward", 0)) >= 300:
            layers_active.append("Ward")
        layer_pts = min(len(layers_active) * 8.0, 22.0)

        mh_pts = self.clamp(
            (min(phys_mh, eff_target_phys) / max(eff_target_phys, 1.0)) * 12.0
            + (min(ele_mh, eff_target_ele) / max(eff_target_ele, 1.0)) * 10.0
            + (min(total_ehp, eff_target_ehp) / max(eff_target_ehp, 1.0)) * 10.0,
            0.0,
            32.0,
        )
        defense_score = self.clamp(res_pts + chaos_pts + layer_pts + mh_pts)

        caveats: list[str] = []
        if float(dfn.get("block_chance", 0)) >= 20 or float(dfn.get("evade_chance", 0)) >= 25:
            caveats.append(
                "Block/Evasion inflate average EHP against multi-hit swarms, while one-shot survival depends on Phys/Ele/Chaos Max Hit."
            )
        if float(dfn.get("armour", 0)) >= 2000:
            caveats.append(
                "Armour mitigates small/medium physical hits well but loses efficiency against huge pinnacle slams unless backed by PDR/Phys-taken-as-Ele."
            )
        caveats.append(
            "Damage over Time (Bleed, Ignite, Poison, ground degens) bypasses Block, Evasion, and Armour — rely on Life/ES pool, Max Res, Chaos Res, and Net Regen/Leech."
        )
        defense_architecture = {
            "primary_layers": layers_active,
            "pool": {
                "life": round(float(dfn.get("life", 0.0) or 0.0), 0),
                "energy_shield": round(float(dfn.get("energy_shield", 0.0) or 0.0), 0),
                "total_pool": round(float(dfn.get("life", 0.0) or 0.0) + float(dfn.get("energy_shield", 0.0) or 0.0), 0),
            },
            "avoidance": {
                "block_chance": round(float(dfn.get("block_chance", 0.0) or 0.0), 1),
                "evade_chance": round(float(dfn.get("evade_chance", 0.0) or 0.0), 1),
                "deflect_chance": round(float(dfn.get("deflect_chance", 0.0) or 0.0), 1),
            },
            "mitigation": {
                "armour": round(float(dfn.get("armour", 0.0) or 0.0), 0),
                "phys_dr": round(float(dfn.get("phys_dr", 0.0) or 0.0), 1),
                "ele_min_res": round(ele_min, 1),
                "chaos_res": round(chaos_res, 1),
                "phys_max_hit": round(phys_mh, 0),
                "ele_max_hit": round(ele_mh, 0),
                "chaos_max_hit": round(chaos_mh, 0),
            },
            "recovery": {
                "life_regen_net": round(life_regen, 1),
                "life_leech_rate": round(life_leech_rate, 1),
                "es_regen": round(float(dfn.get("es_regen", 0.0) or 0.0), 1),
                "mana_regen": round(mana_regen, 1),
                "mana_leech_rate": round(mana_leech_rate, 1),
                "mana_cost_per_sec": round(mana_cost_per_sec, 1),
                "mana_net_sustain": mana_net_sustain,
            },
            "ehp_caveats": caveats,
        }

        if clunk_penalty_rating is not None:
            clunk_score = self.clamp(clunk_penalty_rating)
        else:
            base_clunk = 55.0 if (avoid_weapon_swap and uses_weapon_swap) else 80.0
            if single_target_melee_warning:
                base_clunk = max(25.0, base_clunk - 18.0)
            clunk_score = base_clunk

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
        dps_score = self.score_full_dps(primary_dps, dps_target)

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
            "defense_architecture": defense_architecture,
            "invariants": invariants,
        }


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
    """Backward-compatible facade for BuildComfortEvaluator.evaluate."""
    return BuildComfortEvaluator(db_path=db_path).evaluate(
        scorecard,
        triad_weights=triad_weights,
        comfort_weights=comfort_weights,
        target_full_dps=target_full_dps,
        active_buttons=active_buttons,
        clear_aoe_rating=clear_aoe_rating,
        clunk_penalty_rating=clunk_penalty_rating,
    )
