"""Dynamic, build- and gear-calibrated passive tree weight profiles (First-Principles Context v2)."""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from poe2_workbench.db.schema import DEFAULT_TRIAD_WEIGHTS

_PCT_RE = re.compile(r"([+-]?\d+(?:\.\d+)?)%")
_FLAT_NUM_RE = re.compile(r"([+-]?\d+(?:\.\d+)?)")

ALL_WEAPON_DOMAINS: tuple[str, ...] = (
    "bow",
    "quiver",
    "crossbow",
    "quarterstaff",
    "mace",
    "spear",
    "sword",
    "dagger",
    "claw",
    "axe",
    "flail",
    "talisman",
    "wand",
    "staff",
    "sceptre",
    "shield",
    "buckler",
    "focus",
    "two handed",
    "dual wield",
    "one handed",
)

BASE_HINTS_TO_DOMAIN: tuple[tuple[tuple[str, ...], tuple[str, ...]], ...] = (
    (("greatsword", "longsword", "broadsword", "sword", "rapier", "scimitar", "blade"), ("sword",)),
    (("quarterstaff", "bo staff", "gothic quarterstaff", "crescent quarterstaff"), ("quarterstaff", "two handed")),
    (("greatmace", "maul", "sledgehammer", "oak greathammer", "greathammer", "cultist greathammer"), ("mace", "two handed")),
    (("mace", "club", "gavel", "hammer", "morning star"), ("mace",)),
    (("spear", "lance", "pike", "halberd", "glaive", "harpoon"), ("spear",)),
    (("dagger", "knife", "stiletto", "kris", "shank"), ("dagger",)),
    (("claw", "talon", "gouger"), ("claw",)),
    (("greataxe", "battleaxe", "cleaver", "axe", "hatchet"), ("axe",)),
    (("flail",), ("flail",)),
    (("talisman",), ("talisman",)),
    (("crossbow", "arbalest"), ("crossbow", "two handed")),
    (("bow", "shortbow", "longbow", "greatbow"), ("bow", "two handed")),
    (("quiver",), ("quiver",)),
    (("wand",), ("wand", "one handed")),
    (("sceptre",), ("sceptre", "one handed")),
    (("staff", "warstaff"), ("staff", "two handed")),
    (("buckler",), ("buckler", "shield")),
    (("shield", "targe", "pavise", "tower shield", "kite shield"), ("shield",)),
    (("focus",), ("focus",)),
)


@dataclass
class DynamicBuildWeightProfile:
    """Build-derived stat, gear-synergy, comfort, and live-PoB2 metric weights."""

    archetype_signature: str = "generic"
    # Live PoB2 metric reward multipliers (applied to real %ΔDPS, %ΔEHP, %ΔMaxHit, ΔMana, ΔRes)
    w_dps: float = 1.0
    w_ehp: float = 0.85
    w_phys_mh: float = 0.65
    w_ele_mh: float = 0.35
    w_mana_regen: float = 0.25
    w_ele_res: float = 0.60
    w_chaos_res: float = 0.40
    w_comfort: float = 0.90
    # Active build & skill traits derived from live scorecard + patterns + SQLite
    uses_spells: bool = False
    uses_attacks: bool = False
    uses_minions: bool = False
    uses_companions: bool = False
    uses_totems: bool = False
    uses_crit: bool = False
    uses_shapeshift: bool = False
    uses_melee: bool = False
    uses_projectiles: bool = False
    uses_area: bool = False
    is_channelling: bool = False
    uses_poison: bool = False
    uses_bleed: bool = False
    uses_ignite: bool = False
    is_full_life: bool = False
    # Gear & unique synergy flags
    is_stat_stacker: bool = False
    ignores_ele_res_on_crit: bool = False
    has_phys_taken_as_ele: bool = False
    resolved_pool: str = "pure_life"
    weapon_domains: set[str] = field(default_factory=set)
    gear_synergy_tags: list[str] = field(default_factory=list)
    attr_deficits: dict[str, float] = field(default_factory=dict)
    primary_elements: list[str] = field(default_factory=list)
    default_attribute: str = "Intelligence"
    # Dynamic text pre-filter weights & domain exclusions
    stat_weights: dict[str, float] = field(default_factory=dict)
    excluded_domains: set[str] = field(default_factory=set)
    # Active defence presence for downside penalty calibration
    has_evasion_layer: bool = False
    has_armour_layer: bool = False
    has_es_layer: bool = False
    # Penalty tuning
    attribute_hop_penalty: float = 0.48
    overpriced_branch_threshold: int = 4
    rationale: list[str] = field(default_factory=list)

    @classmethod
    def _infer_weapon_domains(cls, items: list[dict[str, Any]], db_path: Path | None) -> set[str]:
        domains: set[str] = set()
        w1 = next((it for it in items if it.get("slot") == "Weapon 1"), None)
        w2 = next((it for it in items if it.get("slot") == "Weapon 2"), None)

        def _classify_item(it: dict[str, Any] | None) -> set[str]:
            if not it:
                return set()
            found: set[str] = set()
            base = str(it.get("base") or it.get("name") or "").lower()
            sub_blob = base
            if db_path and db_path.is_file() and base:
                try:
                    con = sqlite3.connect(str(db_path))
                    row = con.execute(
                        "SELECT slot, sub_type, tags_json FROM entities WHERE LOWER(name) = LOWER(?) LIMIT 1",
                        (str(it.get("base") or ""),),
                    ).fetchone()
                    con.close()
                    if row:
                        sub_blob += " " + " ".join(str(x or "").lower() for x in row)
                except Exception:
                    pass
            if "two hand" in sub_blob or "two_hand" in sub_blob or "2h" in sub_blob:
                found.add("two handed")
            if "one hand" in sub_blob or "one_hand" in sub_blob or "1h" in sub_blob:
                found.add("one handed")
            for hints, mapped in BASE_HINTS_TO_DOMAIN:
                if any(h in sub_blob for h in hints):
                    found.update(mapped)
                    break
            return found

        d1 = _classify_item(w1)
        d2 = _classify_item(w2)
        domains |= d1 | d2

        non_weapon_offhands = {"shield", "buckler", "focus", "quiver"}
        if d1 and d2 and not (d2 & non_weapon_offhands) and "two handed" not in d1:
            domains.add("dual wield")
            domains.add("one handed")
        elif d1 and "two handed" not in d1:
            domains.add("one handed")
        return domains

    @classmethod
    def from_build(
        cls,
        scorecard: dict[str, Any],
        patterns: dict[str, Any],
        *,
        db_path: Path | None = None,
        triad_weights: dict[str, float] | None = None,
        target_full_dps: float = 1_500_000.0,
        target_ehp: float = 35_000.0,
        target_phys_mh: float = 10_000.0,
        target_chaos_res: float = 35.0,
    ) -> DynamicBuildWeightProfile:
        """Infer dynamic weights directly from the live build's scorecard, skills, weapon, uniques, and deficits."""
        tw = dict(DEFAULT_TRIAD_WEIGHTS)
        if triad_weights:
            tw.update(triad_weights)
        tw_sum = sum(max(0.0, float(v)) for v in tw.values()) or 1.0
        tw = {k: max(0.0, float(v)) / tw_sum for k, v in tw.items()}

        ch = scorecard.get("character") or {}
        off = scorecard.get("offence") or {}
        dfn = scorecard.get("defence") or {}
        res = scorecard.get("resources") or {}
        cfg = (patterns.get("config") or {}).get("active_options") or {}
        skills = list(patterns.get("skills") or [])
        items = list(patterns.get("items") or [])

        main_skill = str(ch.get("main_skill") or "")
        main_skill_entry = next(
            (s for s in skills if str(s.get("active") or "").lower() == main_skill.lower()),
            skills[0] if skills else {},
        )
        if not main_skill and main_skill_entry:
            main_skill = str(main_skill_entry.get("active") or "")

        # 1. Inspect actual skill tags & supports from SQLite + patterns
        skill_tags_low = main_skill.lower()
        skill_blob = main_skill.lower()
        all_skill_names = " ".join(str(s.get("active") or "") for s in skills).lower()
        main_supports = " ".join(main_skill_entry.get("supports") or []).lower()
        if db_path and db_path.is_file() and main_skill:
            try:
                con = sqlite3.connect(str(db_path))
                row = con.execute(
                    "SELECT tags_json, summary_mods FROM entities WHERE LOWER(name) = LOWER(?) AND entity_type = 'active_skill' LIMIT 1",
                    (main_skill,),
                ).fetchone()
                if not row:
                    row = con.execute(
                        "SELECT tags_json, summary_mods FROM entities WHERE LOWER(name) = LOWER(?) LIMIT 1",
                        (main_skill,),
                    ).fetchone()
                con.close()
                if row:
                    skill_tags_low += " " + str(row[0] or "").lower()
                    skill_blob += " " + str(row[0] or "").lower() + " " + str(row[1] or "").lower()
            except Exception:
                pass

        weapon_domains = cls._infer_weapon_domains(items, db_path)

        uses_minions = ("minion" in skill_tags_low) or any(
            k in all_skill_names for k in ("skeletal", "zombie", "spectre", "raging spirits", "arsonist")
        )
        uses_companions = ("companion" in skill_tags_low) or any(
            k in all_skill_names for k in ("tame beast", "companion", "summon rhoa", "rhoa mount")
        )
        uses_totems = ("totem" in skill_tags_low) or any(
            "totem" in str(s.get("active") or "").lower() and s.get("include_in_full_dps")
            for s in skills
        )
        uses_shapeshift = any(k in skill_tags_low for k in ("shapeshift", "bear", "wolf", "wyvern"))
        uses_spells = ("spell" in skill_tags_low) or any(
            k in main_skill.lower()
            for k in ("firestorm", "ember fusillade", "fireball", "spark", "arc", "comet", "essence drain", "contagion")
        )
        uses_attacks = ("attack" in skill_tags_low) or (not uses_spells and not uses_minions)
        uses_melee = ("melee" in skill_tags_low) or (
            any(w in weapon_domains for w in ("sword", "mace", "quarterstaff", "spear", "dagger", "claw", "axe", "flail"))
            and "projectile" not in skill_tags_low
        )
        uses_projectiles = ("projectile" in skill_tags_low) or any(w in weapon_domains for w in ("bow", "crossbow", "wand"))
        uses_area = ("area" in skill_tags_low) or ("slam" in skill_tags_low) or ("cyclone" in main_skill.lower()) or ("area" in main_supports)
        is_channelling = bool(main_skill_entry.get("is_channelling")) or ("channel" in skill_tags_low) or ("cyclone" in main_skill.lower())

        poison_dps = float(off.get("poison_dps", 0.0) or 0.0)
        bleed_dps = float(off.get("bleed_dps", 0.0) or 0.0)
        ignite_dps = float(off.get("ignite_dps", 0.0) or 0.0)
        uses_poison = poison_dps > 100.0 or "poison" in skill_tags_low or "poison" in main_supports
        uses_bleed = bleed_dps > 100.0 or "bleed" in skill_tags_low or "lacerate" in main_supports or "bleed" in main_supports
        uses_ignite = ignite_dps > 500.0 or "ignite" in skill_tags_low or "ignite" in main_supports

        crit_chance = float(off.get("crit_chance", 0.0) or 0.0)
        has_no_crit_supp = "controlled destruction" in main_supports
        uses_crit = (crit_chance >= 8.0) and not has_no_crit_supp
        is_full_life = bool(cfg.get("conditionFullLife"))

        primary_elements: list[str] = []
        for elem in ("fire", "cold", "lightning", "chaos", "physical"):
            if elem in skill_blob:
                primary_elements.append(elem)
        if "withering presence" in all_skill_names or "necromantic conduit" in " ".join(patterns.get("ascendancy_notables") or []).lower():
            if "chaos" not in primary_elements:
                primary_elements.append("chaos")
        if not primary_elements:
            primary_elements = ["physical"] if uses_attacks else ["fire", "cold", "lightning"]

        # 2. Inspect Uniques & Gear Mods for Gear <-> Tree Synergies!
        uniques_list = [str(u.get("name") or "") for u in (patterns.get("uniques") or []) if u.get("name")]
        uniques_low = " | ".join(uniques_list).lower()
        all_item_mods_low = " \n ".join(
            " ".join(it.get("explicit_mods") or []) + " " + " ".join(it.get("implicit_mods") or [])
            for it in items
        ).lower()
        if db_path and db_path.is_file() and uniques_list:
            try:
                con = sqlite3.connect(str(db_path))
                ph = ",".join("?" for _ in uniques_list)
                rows = con.execute(
                    f"SELECT summary_mods FROM entities WHERE entity_type = 'unique' AND LOWER(name) IN ({ph})",
                    [u.lower() for u in uniques_list],
                ).fetchall()
                con.close()
                for r in rows:
                    all_item_mods_low += " \n " + str(r[0] or "").lower()
            except Exception:
                pass

        keystones_blob = " ".join(str(k) for k in (patterns.get("keystones") or [])).lower()
        gear_synergy_tags: list[str] = []
        ignores_ele_res_on_crit = (
            "beacon of azis" in uniques_low
            or "ignore enemy monster elemental resistances" in all_item_mods_low
        )
        if ignores_ele_res_on_crit:
            gear_synergy_tags.append("crit_ignores_ele_res")

        has_phys_taken_as_ele = (
            "cloak of flame" in uniques_low
            or "lightning coil" in uniques_low
            or "physical damage from hits taken as" in all_item_mods_low
            or "physical damage taken as" in all_item_mods_low
        )
        if has_phys_taken_as_ele:
            gear_synergy_tags.append("phys_taken_as_ele")

        is_stat_stacker = any(
            kw in uniques_low or kw in all_item_mods_low
            for kw in (
                "hand of wisdom and action",
                "pillar of the caged god",
                "astramentis",
                "per 10 strength",
                "per 10 dexterity",
                "per 10 intelligence",
                "per 15 strength",
                "per 15 dexterity",
                "per 15 intelligence",
                "per 20 strength",
                "per 20 dexterity",
                "per 20 intelligence",
            )
        )
        if is_stat_stacker:
            gear_synergy_tags.append("attribute_stacker")

        spell_applies_to_attack = "crown of eyes" in uniques_low or "increases and reductions to spell damage also apply to attacks" in all_item_mods_low
        if spell_applies_to_attack:
            gear_synergy_tags.append("spell_dmg_to_attacks")

        for u_name in uniques_list[:3]:
            slug = re.sub(r"[^a-z0-9]+", "_", u_name.lower()).strip("_")
            if slug:
                gear_synergy_tags.append(f"unique:{slug}")

        # 3. Live Defence & Resource Ratios -> Dynamic Stat Weights!
        life = float(dfn.get("life", 0.0) or 0.0)
        es = float(dfn.get("energy_shield", 0.0) or 0.0)
        armour = float(dfn.get("armour", 0.0) or 0.0)
        evasion = float(dfn.get("evasion", 0.0) or 0.0)
        block = float(dfn.get("block_chance", 0.0) or 0.0)
        total_ehp = float(dfn.get("total_ehp", 0.0) or 0.0)
        phys_mh = float(dfn.get("phys_max_hit", 0.0) or 0.0)
        ele_min_res = min(
            float(dfn.get("fire_res", 0.0) or 0.0),
            float(dfn.get("cold_res", 0.0) or 0.0),
            float(dfn.get("lightning_res", 0.0) or 0.0),
        )
        chaos_res = float(dfn.get("chaos_res", 0.0) or 0.0)

        mana_regen = float(res.get("mana_regen", 0.0) or 0.0)
        mana_leech = float(res.get("mana_leech_rate", 0.0) or 0.0)
        mana_cost_s = float(res.get("mana_cost_per_sec", 0.0) or 0.0)
        mana_net = (mana_regen + mana_leech) - mana_cost_s

        req_str = float(res.get("req_str", 0.0) or 0.0)
        req_dex = float(res.get("req_dex", 0.0) or 0.0)
        req_int = float(res.get("req_int", 0.0) or 0.0)
        cur_str = float(res.get("str", 0.0) or 0.0)
        cur_dex = float(res.get("dex", 0.0) or 0.0)
        cur_int = float(res.get("int", 0.0) or 0.0)
        attr_deficits = {
            "Strength": round(max(0.0, req_str - cur_str), 1),
            "Dexterity": round(max(0.0, req_dex - cur_dex), 1),
            "Intelligence": round(max(0.0, req_int - cur_int), 1),
        }
        if max(attr_deficits.values()) > 0:
            default_attr = max(attr_deficits, key=lambda k: attr_deficits[k])
        else:
            default_attr = max(
                (("Strength", max(req_str, cur_str)), ("Dexterity", max(req_dex, cur_dex)), ("Intelligence", max(req_int, cur_int))),
                key=lambda kv: kv[1],
            )[0]

        # 4. Adaptive Live-PoB2 Metric Weights (scale with Triad + real live deficits!)
        full_dps = max(float(off.get("full_dps", 0.0) or 0.0), float(off.get("combined_dps", 0.0) or 0.0))
        dps_pressure = 1.35 if full_dps < target_full_dps * 0.6 else (1.10 if full_dps < target_full_dps else 0.85)
        ehp_pressure = 1.45 if total_ehp < target_ehp * 0.7 else (1.15 if total_ehp < target_ehp else 0.80)
        phys_pressure = 1.45 if phys_mh < target_phys_mh * 0.8 else (1.05 if phys_mh < target_phys_mh else 0.70)

        w_dps = round(3.2 * tw["dps"] * dps_pressure, 3)
        w_ehp = round(1.50 * tw["defense"] * ehp_pressure, 3)
        w_phys_mh = round(0.95 * tw["defense"] * phys_pressure, 3)
        w_ele_mh = round(0.25 * tw["defense"], 3)
        w_comfort = round(2.6 * tw["comfort"], 3)

        if mana_cost_s > 0 and mana_net < 10.0:
            w_mana = 1.60 * tw["comfort"]
        elif mana_cost_s > 0 and mana_net < 80.0:
            w_mana = 0.45 * tw["comfort"]
        else:
            w_mana = 0.08 * tw["comfort"]

        w_ele_res = 2.5 if ele_min_res < 75.0 else 0.05
        w_chaos_res = 1.2 if chaos_res < target_chaos_res else 0.12

        # 5. Dynamic Text Weights & Strict Off-Context Exclusions
        stat_weights: dict[str, float] = {}
        excluded: set[str] = set()
        rationale: list[str] = []

        if not uses_minions:
            excluded.add("minion")
        else:
            stat_weights["minion"] = 3.8 * w_dps
        if not uses_companions:
            excluded.add("companion")
        else:
            stat_weights["companion"] = 3.4 * w_dps
        if not uses_totems:
            excluded.add("totem")
        else:
            stat_weights["totem"] = 3.5 * w_dps
        if not uses_shapeshift:
            excluded.add("shapeshift")

        if not uses_poison:
            excluded.add("poison")
        else:
            stat_weights["poison"] = 3.4 * w_dps
        if not uses_bleed:
            excluded.add("bleed")
        else:
            stat_weights["bleed"] = 3.4 * w_dps
        if not (uses_poison or uses_bleed or uses_ignite):
            excluded.add("damaging_ailments")

        # Weapon-category exclusions: exclude every non-equipped specific weapon family!
        if weapon_domains:
            for wdom in ALL_WEAPON_DOMAINS:
                if wdom not in weapon_domains:
                    excluded.add(wdom)
            for wdom in weapon_domains:
                if wdom not in {"one handed"}:
                    stat_weights[wdom] = round(2.8 * w_dps, 2)

        if uses_spells and not uses_attacks:
            excluded.update({"attack", "melee", "bow", "mace", "quarterstaff", "crossbow", "spear", "sword", "dagger", "two handed"})
            stat_weights["spell damage"] = 3.2 * w_dps
            stat_weights["cast speed"] = 3.2 * w_dps + 0.8 * w_comfort
            stat_weights["skill speed"] = 2.4 * w_dps + 0.7 * w_comfort
        elif uses_attacks and not uses_spells:
            if not spell_applies_to_attack:
                excluded.add("spell")
            else:
                stat_weights["spell damage"] = 3.0 * w_dps
            stat_weights["attack damage"] = 3.0 * w_dps
            stat_weights["attack speed"] = 3.0 * w_dps + 0.9 * w_comfort
            stat_weights["skill speed"] = 2.3 * w_dps + 0.7 * w_comfort
            if uses_melee:
                stat_weights["melee damage"] = 3.1 * w_dps
                stat_weights["melee strike range"] = 1.6 * w_comfort
                stat_weights["rage"] = 2.4 * w_dps

        if not uses_projectiles:
            excluded.add("projectile")
        else:
            stat_weights["projectile"] = 2.6 * w_dps
            stat_weights["projectile speed"] = 1.4 * w_comfort

        if uses_area:
            stat_weights["area damage"] = 3.0 * w_dps
            stat_weights["area of effect"] = 2.8 * w_comfort + 0.8 * w_dps
        else:
            stat_weights["area of effect"] = 1.2 * w_comfort

        for elem in primary_elements:
            stat_weights[f"{elem} damage"] = 3.2 * w_dps
            stat_weights[f"extra {elem}"] = 4.2 * w_dps
        if any(e in primary_elements for e in ("fire", "cold", "lightning")):
            stat_weights["elemental damage"] = 2.7 * w_dps
            if not ignores_ele_res_on_crit:
                stat_weights["exposure"] = 2.2 * w_dps
                stat_weights["penetrate"] = 2.4 * w_dps
            else:
                rationale.append("Gear synergy [crit_ignores_ele_res]: zeroed penetration/exposure weights, boosted crit chance")
        if "cold" in primary_elements:
            stat_weights["freeze"] = 1.8 * w_dps + 0.6 * w_comfort
            stat_weights["chill"] = 1.5 * w_dps + 0.5 * w_comfort
            stat_weights["herald"] = 2.0 * w_dps if "herald" in all_skill_names else 0.5
        if "chaos" in primary_elements:
            stat_weights["withered"] = 3.2 * w_dps

        if uses_crit:
            crit_mult_boost = 1.38 if ignores_ele_res_on_crit else 1.0
            stat_weights["critical hit chance"] = round(3.3 * w_dps * crit_mult_boost, 2)
            stat_weights["critical damage bonus"] = round(3.5 * w_dps, 2)
            if uses_spells:
                stat_weights["critical spell damage bonus"] = round(3.6 * w_dps, 2)
        else:
            excluded.add("critical")

        # 6. Defence Policy (Pure Life vs Pure ES) + Diminishing Returns
        from poe2_workbench.config import get_settings

        def _diminishing(val: float, cap_cfg: dict[str, Any], soft_m: float, hard_m: float) -> float:
            soft = float(cap_cfg.get("soft_cap", 1e9))
            hard = float(cap_cfg.get("hard_cap", 1e9))
            if val >= hard:
                return hard_m
            if val >= soft:
                return soft_m
            return 1.0

        dpol = get_settings().defense_policy()
        dr_cfg = dpol.get("diminishing_returns") or {}
        soft_m = float(dr_cfg.get("soft_mult", 0.45))
        hard_m = float(dr_cfg.get("hard_mult", 0.12))
        pool_mode = str(dpol.get("pool_mode", "auto_no_hybrid"))

        evade_chance = float(dfn.get("evade_chance", 0.0) or 0.0)
        es_regen = float(dfn.get("es_regen", 0.0) or 0.0)
        es_leech = float(dfn.get("es_leech_rate", 0.0) or 0.0)
        has_active_es_recovery = (
            es_regen >= 80.0
            or es_leech >= 15.0
            or "essentia sanguis" in uniques_low
            or "soul tether" in uniques_low
            or "eternal youth" in keystones_blob
            or "zealot's oath" in keystones_blob
            or "chaos inoculation" in keystones_blob
            or "ghost dance" in all_skill_names
        )
        is_ranged_or_caster = uses_spells or uses_minions or (uses_projectiles and not uses_melee)

        pool_total = max(life + es, 1.0)
        es_share = es / pool_total
        life_share = life / pool_total

        if pool_mode == "pure_life":
            resolved_pool = "pure_life"
        elif pool_mode == "pure_es":
            resolved_pool = "pure_es"
        elif pool_mode == "hybrid":
            resolved_pool = "hybrid"
        else:
            is_ci = "chaos inoculation" in keystones_blob or (life <= 10.0 and es >= 1000.0)
            if is_ci or (es_share >= 0.70 and (has_active_es_recovery or is_ranged_or_caster)):
                resolved_pool = "pure_es"
            else:
                resolved_pool = "pure_life"

        stage_key = "endgame" if target_full_dps >= 3_000_000 else ("comfort" if target_full_dps >= 1_000_000 else "budget")
        life_dim = _diminishing(life, (dr_cfg.get("pure_life") or {}).get(stage_key, {}), soft_m, hard_m)
        es_dim = _diminishing(es, (dr_cfg.get("pure_es") or {}).get(stage_key, {}), soft_m, hard_m)
        ev_dim = _diminishing(evade_chance, dr_cfg.get("evade_chance_pct") or {}, soft_m, hard_m)
        ar_dim = _diminishing(armour, dr_cfg.get("armour") or {}, soft_m, hard_m)

        has_es_layer = resolved_pool == "pure_es" or (resolved_pool == "hybrid" and (es_share >= 0.25 or es >= 1000))
        if has_es_layer:
            stat_weights["maximum energy shield"] = round(4.2 * max(es_share, 0.5) * w_ehp * es_dim, 2)
            stat_weights["energy shield from equipped"] = round(3.4 * max(es_share, 0.5) * w_ehp * es_dim, 2)
            stat_weights["energy shield recharge"] = round(2.5 * w_ehp, 2)
            stat_weights["energy shield to your stun threshold"] = round(2.4 * w_ehp, 2)
            stat_weights["energy shield to your ailment threshold"] = round(2.0 * w_ehp, 2)
        else:
            excluded.add("energy shield")

        if resolved_pool == "pure_life" or (resolved_pool == "hybrid" and (life_share >= 0.25 or life >= 1800)):
            life_mult = 1.20 if has_phys_taken_as_ele else 1.0
            stat_weights["maximum life"] = round(4.0 * max(life_share, 0.55) * w_ehp * life_dim * life_mult, 2)
            stat_weights["life regeneration"] = round(2.2 * max(life_share, 0.4) * w_ehp, 2)
            stat_weights["life leech"] = round(2.0 * w_ehp, 2)

        if has_phys_taken_as_ele:
            stat_weights["maximum fire resistance"] = round(4.5 * w_phys_mh, 2)
            stat_weights["maximum all elemental resistances"] = round(4.5 * w_phys_mh, 2)

        has_armour_layer = armour >= 1500 or "iron reflexes" in keystones_blob
        if has_armour_layer:
            stat_weights["armour"] = round(3.0 * w_phys_mh * ar_dim, 2)
            stat_weights["physical damage reduction"] = round(3.4 * w_phys_mh, 2)
        else:
            excluded.add("armour")

        has_evasion_layer = evasion >= 1500
        if has_evasion_layer:
            stat_weights["evasion"] = round(3.1 * w_ehp * ev_dim, 2)
            stat_weights["deflect"] = round(3.4 * w_ehp, 2)
        else:
            excluded.add("evasion")

        if block >= 15 or "shield" in weapon_domains or "buckler" in weapon_domains:
            stat_weights["block chance"] = round(3.0 * w_ehp, 2)
        else:
            excluded.add("block")

        if w_mana >= 0.3:
            stat_weights["mana regeneration"] = round(3.0 * w_mana, 2)
            stat_weights["mana cost"] = round(2.8 * w_mana, 2)
            stat_weights["cost efficiency"] = round(2.8 * w_mana, 2)
            stat_weights["mana leech"] = round(2.8 * w_mana, 2)
        if w_ele_res >= 1.0:
            stat_weights["elemental resistances"] = 3.5
        if w_chaos_res >= 0.5:
            stat_weights["chaos resistance"] = 3.0

        # Comfort & Mobility core stats
        stat_weights["movement speed"] = round(2.8 * w_comfort, 2)
        if is_channelling:
            stat_weights["while channelling"] = round(2.6 * w_comfort + 1.2 * w_dps, 2)
            stat_weights["slowing potency"] = round(2.2 * w_comfort, 2)

        if is_full_life:
            excluded.add("low life")

        attr_hop_pen = 0.08 if is_stat_stacker else 0.52

        rationale.append(
            f"Defense policy: mode={pool_mode} -> {resolved_pool} "
            f"(diminishing mults: life={life_dim:.2f}, es={es_dim:.2f}, ev={ev_dim:.2f}, ar={ar_dim:.2f})"
        )
        asc = str(ch.get("ascendancy_name") or ch.get("class_name") or "generic").lower()
        sig = f"{asc}:{main_skill.lower().replace(' ', '_')}:{'crit' if uses_crit else 'noncrit'}:{resolved_pool}"
        rationale.append(
            f"Context [{sig}]: weapons={sorted(weapon_domains)}, gear_tags={gear_synergy_tags}, "
            f"attr_deficits={attr_deficits}, w_dps={w_dps}, w_ehp={w_ehp}, w_comfort={w_comfort}"
        )

        return cls(
            archetype_signature=sig,
            w_dps=w_dps,
            w_ehp=w_ehp,
            w_phys_mh=w_phys_mh,
            w_ele_mh=w_ele_mh,
            w_mana_regen=round(w_mana, 3),
            w_ele_res=w_ele_res,
            w_chaos_res=w_chaos_res,
            w_comfort=w_comfort,
            uses_spells=uses_spells,
            uses_attacks=uses_attacks,
            uses_minions=uses_minions,
            uses_companions=uses_companions,
            uses_totems=uses_totems,
            uses_crit=uses_crit,
            uses_shapeshift=uses_shapeshift,
            uses_melee=uses_melee,
            uses_projectiles=uses_projectiles,
            uses_area=uses_area,
            is_channelling=is_channelling,
            uses_poison=uses_poison,
            uses_bleed=uses_bleed,
            uses_ignite=uses_ignite,
            is_full_life=is_full_life,
            is_stat_stacker=is_stat_stacker,
            ignores_ele_res_on_crit=ignores_ele_res_on_crit,
            has_phys_taken_as_ele=has_phys_taken_as_ele,
            resolved_pool=resolved_pool,
            weapon_domains=weapon_domains,
            gear_synergy_tags=gear_synergy_tags,
            attr_deficits=attr_deficits,
            primary_elements=primary_elements,
            default_attribute=default_attr,
            stat_weights=stat_weights,
            excluded_domains=excluded,
            has_evasion_layer=has_evasion_layer,
            has_armour_layer=has_armour_layer,
            has_es_layer=has_es_layer,
            attribute_hop_penalty=attr_hop_pen,
            rationale=rationale,
        )

    def is_node_off_archetype(self, mods: list[str], name: str = "") -> tuple[bool, str]:
        """Return (True, reason) if a node clearly belongs to an excluded weapon, ailment, or defence domain."""
        text = (name + " \n " + " \n ".join(mods)).lower()
        if not text.strip():
            return False, ""
        domain_triggers: dict[str, tuple[str, ...]] = {
            "minion": ("minions have", "minions deal", "minion damage", "minion life", "revive"),
            "companion": ("companion", "companions have", "companions deal", "in your presence while you have a companion", "bond of the"),
            "totem": ("by totems", "totems gain", "totem placement", "totem damage", "totem life"),
            "shapeshift": ("while shapeshifted", "shapeshifting"),
            "low life": ("when on low life", "while on low life", "reduced cast speed when on full life"),
            "armour": ("of armour also applies", "increased armour", "armour from equipped"),
            "evasion": ("increased evasion rating", "evasion from equipped"),
            "energy shield": ("increased maximum energy shield", "energy shield from equipped", "energy shield recharge"),
            "block": ("block chance", "raised shield"),
            "poison": ("poisons", "poison you inflict", "poison damage", "poison duration", "chance to poison"),
            "bleed": ("bleeding", "chance to bleed", "aggravate bleeding"),
            "damaging_ailments": ("duration of damaging ailments", "faster damaging ailments", "damaging ailments deal"),
            "projectile": ("projectile damage", "projectile speed", "projectiles pierce", "projectiles chain", "projectiles fork", "projectile stun"),
            "spell": ("increased spell damage", "increased cast speed", "critical hit chance for spells"),
            "bow": ("damage with bows", "with bows", "bow attacks"),
            "quiver": ("from equipped quiver", "quiver"),
            "crossbow": ("with crossbows", "crossbow", "reload speed"),
            "quarterstaff": ("with quarterstaves", "quarterstaff"),
            "mace": ("with maces", "mace"),
            "spear": ("with spears", "spear"),
            "sword": ("with swords", "sword"),
            "dagger": ("with daggers", "dagger"),
            "claw": ("with claws", "claw"),
            "axe": ("with axes", "axe"),
            "flail": ("with flails", "flail"),
            "wand": ("with wands", "wand"),
            "staff": ("with staves",),
            "shield": ("equipped shield", "shield defences"),
            "dual wield": ("while dual wielding", "dual wielding"),
            "two handed": ("with two handed", "two handed melee"),
            "one handed": ("with one handed", "one handed melee"),
        }
        strict_Summon_domains = {"minion", "companion", "totem", "shapeshift"}
        for dom in self.excluded_domains:
            triggers = domain_triggers.get(dom)
            if not triggers:
                continue
            if any(t in text for t in triggers):
                if dom in strict_Summon_domains:
                    return True, f"off_archetype:{dom}"
                # Allow only if another line carries a genuinely relevant non-excluded stat for this build
                good_lines = [
                    m
                    for m in mods
                    if not any(t in m.lower() for t in triggers)
                    and any(kw in m.lower() for kw in self.stat_weights if self.stat_weights[kw] >= 1.5)
                ]
                if not good_lines:
                    return True, f"off_archetype:{dom}"
        return False, ""

    def downside_penalty(self, mods: list[str]) -> float:
        """Compute mechanical downside penalty calibrated to this build's active defence & skill mechanics."""
        text = " \n ".join(mods).lower()
        if not text:
            return 0.0
        pen = 0.0
        for dkw, base_pen in (
            ("reduced mana regeneration rate while stationary", 6.0),
            ("reduced spell damage", 5.0 if self.uses_spells else 0.0),
            ("reduced cast speed", 4.5 if self.uses_spells else 0.0),
            ("reduced attack speed", 4.8 if self.uses_attacks else 0.0),
            ("reduced movement speed", 5.5),
            ("reduced area of effect", 4.5 if self.uses_area else 1.5),
            ("less area of effect", 5.0 if self.uses_area else 1.5),
            ("less damage", 4.8),
            ("converted to life cost", 4.0),
            ("reduced maximum life", 5.5 if self.resolved_pool != "pure_es" else 0.5),
        ):
            if base_pen > 0 and dkw in text:
                pen += base_pen

        # Catch hybrid defence-shredding traps like Cooked ("25% reduced Armour, Evasion and Energy Shield")!
        if "reduced armour, evasion and energy shield" in text:
            if self.has_evasion_layer or self.has_armour_layer or self.has_es_layer:
                pen += 4.2 * max(self.w_ehp, 0.7)
        else:
            if self.has_evasion_layer and "reduced evasion" in text:
                pen += 3.8 * max(self.w_ehp, 0.7)
            if self.has_armour_layer and "reduced armour" in text:
                pen += 3.8 * max(self.w_phys_mh, 0.7)
            if self.has_es_layer and "reduced maximum energy shield" in text:
                pen += 4.2 * max(self.w_ehp, 0.7)

        # Rapid-hit channelling skills get almost zero uptime on "Opening Blows" (only first hit on full-life enemy)
        if self.is_channelling and "opening blows" in text:
            pen += 3.2
        return round(pen, 3)

    def score_utility_and_comfort_mods(self, mods: list[str], points: int = 1) -> float:
        """Compute build-calibrated Comfort & Non-PoB2-DPS Utility reward per point (AoE, Speed, Mobility, Range)."""
        if not mods:
            return 0.0
        pts = max(1, int(points))
        cw = max(0.35, self.w_comfort)
        bonus = 0.0
        for raw_line in mods:
            ln = raw_line.lower()
            if "reduced " in ln or "less " in ln or "slower " in ln:
                continue
            m_pct = _PCT_RE.search(ln)
            pct_val = abs(float(m_pct.group(1))) if m_pct else 0.0

            if "area of effect" in ln and "damage" not in ln:
                # Avoid conditional AoE traps on builds that don't satisfy the condition
                if "two handed" in ln and "two handed" in self.excluded_domains:
                    continue
                mult = 1.45 if self.uses_area else 0.65
                bonus += (max(pct_val, 8.0) * 0.11) * cw * mult
            elif "movement speed" in ln:
                bonus += (max(pct_val, 3.0) * 0.28) * cw
            elif ("attack speed" in ln and self.uses_attacks) or ("cast speed" in ln and self.uses_spells) or "skill speed" in ln:
                # Responsiveness / animation smoothness bonus on top of raw PoB2 DPS
                bonus += (max(pct_val, 4.0) * 0.09) * cw
            elif "melee strike range" in ln and self.uses_melee:
                m_num = _FLAT_NUM_RE.search(ln)
                meters = abs(float(m_num.group(1))) if m_num else 0.2
                bonus += (meters * 3.2) * cw
            elif "slowing potency" in ln or "cannot be slowed" in ln:
                mult = 1.35 if (self.is_channelling or self.uses_melee) else 0.8
                bonus += (max(pct_val, 10.0) * 0.07) * cw * mult
            elif "cost efficiency" in ln or "reduced mana cost" in ln:
                bonus += (max(pct_val, 8.0) * 0.07) * max(cw, self.w_mana_regen * 2.0)
            elif "cooldown recovery" in ln:
                bonus += (max(pct_val, 8.0) * 0.06) * cw
            elif ("stun threshold" in ln or "ailment threshold" in ln or "freeze threshold" in ln) and "energy shield to" not in ln:
                bonus += (max(pct_val, 12.0) * 0.035) * cw
            elif "deflect" in ln and self.has_evasion_layer:
                bonus += 0.55 * max(self.w_ehp, 0.6)

        return round(bonus / pts, 3)

    def prefilter_score_node(self, mods: list[str], node_type: str = "notable", name: str = "") -> float:
        """Fast build-calibrated shortlist score (before live PoB2 verification)."""
        if node_type == "jewel_socket":
            return 6.2
        off, _ = self.is_node_off_archetype(mods, name=name)
        if off:
            return -10.0
        text = " \n ".join(mods).lower()
        if not text:
            return 0.0
        score = 0.0
        for kw, w in self.stat_weights.items():
            if kw in text:
                score += w
        score += self.score_utility_and_comfort_mods(mods, points=1) * 1.35
        score -= self.downside_penalty(mods)
        if node_type == "small":
            if len(mods) == 1 and "+5 to " in text and not self.is_stat_stacker:
                return 0.0
            return score * 0.45
        return round(score, 3)

    def score_live_pob2_delta(
        self,
        *,
        dps_pct: float,
        ehp_pct: float,
        phys_mh_pct: float,
        ele_mh_pct: float = 0.0,
        mana_regen_delta: float = 0.0,
        ele_res_delta: float = 0.0,
        chaos_res_delta: float = 0.0,
        aoe_pct: float = 0.0,
        move_speed_pct: float = 0.0,
        points: int = 1,
        attr_hops: int = 0,
        mods: list[str] | None = None,
    ) -> float:
        """Compute build-calibrated Reward-per-Point from REAL live PoB2 simulation deltas + Comfort/Utility mods."""
        pts = max(1, int(points))
        mana_term = (mana_regen_delta / 25.0) * self.w_mana_regen
        res_term = (ele_res_delta * 0.15 * self.w_ele_res) + (chaos_res_delta * 0.12 * self.w_chaos_res)
        live_comfort = (max(0.0, aoe_pct) * 0.16 + max(0.0, move_speed_pct) * 0.30) * self.w_comfort
        mod_comfort = self.score_utility_and_comfort_mods(mods or [], points=1) if mods else 0.0
        # Avoid double-counting if PoB2 already reported aoe_pct / move_speed_pct
        comfort_term = max(live_comfort, mod_comfort * pts)

        gross = (
            self.w_dps * dps_pct
            + self.w_ehp * ehp_pct
            + self.w_phys_mh * phys_mh_pct
            + self.w_ele_mh * ele_mh_pct
            + mana_term
            + res_term
            + comfort_term
        )
        downside_pen = (0.35 * self.downside_penalty(mods)) if mods else 0.0
        penalty = self.attribute_hop_penalty * max(0, attr_hops) + downside_pen
        if pts > self.overpriced_branch_threshold:
            penalty += 0.65 * (pts - self.overpriced_branch_threshold)
        return round((gross - penalty) / pts, 3)

    def rank_strong_node_combos(
        self,
        tree_graph: Any,
        allocated_ids: list[int] | set[int] | None = None,
        *,
        gear_pressure: list[str] | None = None,
        max_cluster_hops: int = 5,
        limit: int = 12,
    ) -> dict[str, Any]:
        """Sort strong passive notables AND 2-3 notable synergy clusters, with optional gear-compensation boost."""
        import networkx as nx

        alloc = {int(n) for n in (allocated_ids or [])}
        pressure = {p.strip().lower() for p in (gear_pressure or []) if p.strip()}
        boost_map = {
            "crit": ("critical hit chance", "critical damage bonus", "critical spell damage bonus"),
            "res": ("elemental resistances", "chaos resistance", "fire resistance", "cold resistance", "lightning resistance"),
            "mana": ("mana regeneration", "mana cost", "cost efficiency", "maximum mana"),
            "spell": ("spell damage", "cast speed", "extra "),
            "attack": ("attack damage", "attack speed", "physical damage"),
            "defense": ("maximum energy shield", "maximum life", "armour", "evasion", "deflect", "block chance"),
            "comfort": ("area of effect", "movement speed", "skill speed", "attack speed", "cast speed"),
        }
        boosted_kws: set[str] = set()
        for p in pressure:
            boosted_kws.update(boost_map.get(p, (p,)))

        notables: list[dict[str, Any]] = []
        for nid, nd in tree_graph.nodes_by_id.items():
            if nd.get("node_type") not in {"notable", "keystone"} or nd.get("ascendancy_name"):
                continue
            mods = list(nd.get("mods") or [])
            base_score = self.prefilter_score_node(mods, node_type=nd["node_type"], name=str(nd.get("name") or ""))
            if base_score <= 0.5:
                continue
            text_low = " ".join(mods).lower()
            comp_bonus = sum(1.8 for kw in boosted_kws if kw in text_low)
            total_w = round(base_score + comp_bonus, 3)
            notables.append(
                {
                    "node_id": int(nid),
                    "name": str(nd.get("name") or nid),
                    "node_type": str(nd["node_type"]),
                    "allocated": int(nid) in alloc,
                    "weight": total_w,
                    "base_weight": round(base_score, 3),
                    "gear_compensation_bonus": round(comp_bonus, 3),
                    "mods": mods[:4],
                }
            )

        notables.sort(key=lambda r: (-r["weight"], r["name"]))
        top_pool = notables[: max(limit * 3, 30)]

        combos: list[dict[str, Any]] = []
        seen_pairs: set[tuple[int, int]] = set()
        for i, a in enumerate(top_pool[:24]):
            aid = a["node_id"]
            if aid not in tree_graph.graph:
                continue
            try:
                lengths = nx.single_source_shortest_path_length(tree_graph.graph, aid, cutoff=max_cluster_hops)
            except Exception:
                continue
            neighbors_ranked = [
                (b, int(lengths[b["node_id"]]))
                for b in top_pool[i + 1 :]
                if b["node_id"] in lengths and lengths[b["node_id"]] > 0
            ]
            for b, dist_ab in neighbors_ranked[:4]:
                pair_key = (min(aid, b["node_id"]), max(aid, b["node_id"]))
                if pair_key in seen_pairs:
                    continue
                seen_pairs.add(pair_key)
                combined_w = a["weight"] + b["weight"]
                roi = round(combined_w / max(dist_ab + 1, 1), 3)
                combos.append(
                    {
                        "nodes": [a["name"], b["name"]],
                        "node_ids": [aid, b["node_id"]],
                        "arity": 2,
                        "graph_hops": dist_ab,
                        "combined_weight": round(combined_w, 3),
                        "weight_per_hop": roi,
                        "compensates_gear": bool(a["gear_compensation_bonus"] > 0 or b["gear_compensation_bonus"] > 0),
                    }
                )
        combos.sort(key=lambda c: (-c["weight_per_hop"], -c["combined_weight"], c["graph_hops"]))

        return {
            "archetype_signature": self.archetype_signature,
            "gear_pressure": sorted(pressure),
            "gear_synergy_tags": self.gear_synergy_tags,
            "sorted_stat_weights": [
                {"stat": k, "weight": round(v, 3)}
                for k, v in sorted(self.stat_weights.items(), key=lambda kv: (-kv[1], kv[0]))
            ],
            "top_strong_nodes": notables[:limit],
            "top_node_combos": combos[:limit],
        }

    def to_summary_dict(self) -> dict[str, Any]:
        return {
            "archetype_signature": self.archetype_signature,
            "metric_weights": {
                "w_dps": self.w_dps, "w_ehp": self.w_ehp, "w_phys_mh": self.w_phys_mh,
                "w_ele_mh": self.w_ele_mh, "w_mana_regen": self.w_mana_regen,
                "w_ele_res": self.w_ele_res, "w_chaos_res": self.w_chaos_res, "w_comfort": self.w_comfort,
            },
            "traits": {
                "uses_spells": self.uses_spells, "uses_attacks": self.uses_attacks,
                "uses_melee": self.uses_melee, "uses_projectiles": self.uses_projectiles,
                "uses_area": self.uses_area, "is_channelling": self.is_channelling,
                "uses_minions": self.uses_minions, "uses_totems": self.uses_totems,
                "uses_crit": self.uses_crit, "is_full_life": self.is_full_life,
                "resolved_pool": self.resolved_pool, "weapon_domains": sorted(self.weapon_domains),
                "gear_synergy_tags": self.gear_synergy_tags, "attr_deficits": self.attr_deficits,
                "primary_elements": self.primary_elements, "default_attribute": self.default_attribute,
            },
            "excluded_domains": sorted(self.excluded_domains),
            "top_stat_weights": dict(sorted(self.stat_weights.items(), key=lambda kv: -kv[1])[:10]),
        }
