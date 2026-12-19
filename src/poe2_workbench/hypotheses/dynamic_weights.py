"""Dynamic, build-calibrated passive tree weight profiles (replaces rigid hardcoded goal weights)."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from poe2_workbench.db.schema import DEFAULT_TRIAD_WEIGHTS


@dataclass
class DynamicBuildWeightProfile:
    """Build-derived stat & live-PoB2 metric weights adapted to exact skill, gear, defence, and deficits."""

    archetype_signature: str = "generic"
    # Live PoB2 metric reward multipliers (applied to real %ΔDPS, %ΔEHP, %ΔMaxHit, ΔMana, ΔRes)
    w_dps: float = 1.0
    w_ehp: float = 0.85
    w_phys_mh: float = 0.65
    w_ele_mh: float = 0.35
    w_mana_regen: float = 0.25
    w_ele_res: float = 0.60
    w_chaos_res: float = 0.40
    # Active build traits derived from live scorecard + patterns
    uses_spells: bool = False
    uses_attacks: bool = False
    uses_minions: bool = False
    uses_totems: bool = False
    uses_crit: bool = False
    uses_shapeshift: bool = False
    is_full_life: bool = False
    primary_elements: list[str] = field(default_factory=list)
    default_attribute: str = "Intelligence"
    # Dynamic text pre-filter weights (for fast candidate shortlist before live PoB2 batch eval)
    stat_weights: dict[str, float] = field(default_factory=dict)
    excluded_domains: set[str] = field(default_factory=set)
    # Penalty tuning
    attribute_hop_penalty: float = 0.45
    overpriced_branch_threshold: int = 5
    rationale: list[str] = field(default_factory=list)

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
        """Infer dynamic weights directly from the live build's scorecard, skills, gear, and active deficits."""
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

        main_skill = str(ch.get("main_skill") or "")
        if not main_skill and skills:
            main_skill = str(skills[0].get("active") or "")

        # 1. Inspect actual skill tags & supports from SQLite + patterns
        skill_blob = main_skill.lower()
        all_skill_names = " ".join(str(s.get("active") or "") for s in skills).lower()
        all_supports = " ".join(" ".join(s.get("supports") or []) for s in skills).lower()
        if db_path and db_path.is_file() and main_skill:
            try:
                con = sqlite3.connect(str(db_path))
                row = con.execute(
                    "SELECT tags_json, summary_mods FROM entities WHERE LOWER(name) = LOWER(?) LIMIT 1",
                    (main_skill,),
                ).fetchone()
                con.close()
                if row:
                    skill_blob += " " + str(row[0] or "").lower() + " " + str(row[1] or "").lower()
            except Exception:
                pass

        uses_minions = ("minion" in skill_blob) or any(
            k in all_skill_names for k in ("skeletal", "zombie", "spectre", "raging spirits", "arsonist")
        )
        uses_totems = ("totem" in skill_blob) or any(
            "totem" in str(s.get("active") or "").lower() and s.get("include_in_full_dps")
            for s in skills
        )
        uses_shapeshift = any(k in skill_blob for k in ("shapeshift", "bear", "wolf", "wyvern"))
        uses_spells = ("spell" in skill_blob) or any(
            k in skill_blob for k in ("firestorm", "ember fusillade", "fireball", "spark", "arc", "comet", "essence drain", "contagion")
        )
        uses_attacks = ("attack" in skill_blob) or (not uses_spells and not uses_minions)
        crit_chance = float(off.get("crit_chance", 0.0) or 0.0)
        has_no_crit_supp = "controlled destruction" in all_supports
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

        # 2. Live Defence & Resource Ratios -> Dynamic Stat Weights!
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

        # Determine dominant attribute for attribute travel nodes
        req_str = float(res.get("req_str", 0.0) or 0.0)
        req_dex = float(res.get("req_dex", 0.0) or 0.0)
        req_int = float(res.get("req_int", 0.0) or 0.0)
        cur_str = float(res.get("str", 0.0) or 0.0)
        cur_dex = float(res.get("dex", 0.0) or 0.0)
        cur_int = float(res.get("int", 0.0) or 0.0)
        attr_deficits = {
            "Strength": max(0.0, req_str - cur_str),
            "Dexterity": max(0.0, req_dex - cur_dex),
            "Intelligence": max(0.0, req_int - cur_int),
        }
        if max(attr_deficits.values()) > 0:
            default_attr = max(attr_deficits, key=lambda k: attr_deficits[k])
        else:
            default_attr = max(
                (("Strength", req_str), ("Dexterity", req_dex), ("Intelligence", req_int)),
                key=lambda kv: kv[1],
            )[0]

        # 3. Adaptive Live-PoB2 Metric Weights (scale with Triad + real live deficits!)
        full_dps = max(float(off.get("full_dps", 0.0) or 0.0), float(off.get("combined_dps", 0.0) or 0.0))
        dps_pressure = 1.35 if full_dps < target_full_dps * 0.6 else (1.10 if full_dps < target_full_dps else 0.85)
        ehp_pressure = 1.45 if total_ehp < target_ehp * 0.7 else (1.15 if total_ehp < target_ehp else 0.80)
        phys_pressure = 1.45 if phys_mh < target_phys_mh * 0.8 else (1.05 if phys_mh < target_phys_mh else 0.70)

        w_dps = round(2.8 * tw["dps"] * dps_pressure, 3)
        w_ehp = round(2.4 * tw["defense"] * ehp_pressure, 3)
        w_phys_mh = round(1.8 * tw["defense"] * phys_pressure, 3)
        w_ele_mh = round(0.8 * tw["defense"], 3)

        if mana_cost_s > 0 and mana_net < 10.0:
            w_mana = 1.60 * tw["comfort"]
        elif mana_cost_s > 0 and mana_net < 80.0:
            w_mana = 0.45 * tw["comfort"]
        else:
            w_mana = 0.08 * tw["comfort"]

        w_ele_res = 2.5 if ele_min_res < 75.0 else 0.05
        w_chaos_res = 1.2 if chaos_res < target_chaos_res else 0.12

        # 4. Dynamic Text Pre-Filter Weights (strictly adapted to THIS build — zero irrelevant domains!)
        stat_weights: dict[str, float] = {}
        excluded: set[str] = set()
        rationale: list[str] = []

        if not uses_minions:
            excluded.add("minion")
        else:
            stat_weights["minion"] = 3.8 * w_dps
        if not uses_totems:
            excluded.add("totem")
        else:
            stat_weights["totem"] = 3.5 * w_dps
        if not uses_shapeshift:
            excluded.add("shapeshift")
        if uses_spells and not uses_attacks:
            excluded.update({"attack", "melee", "bow", "mace", "quarterstaff", "crossbow", "spear", "two handed"})
            stat_weights["spell damage"] = 3.2 * w_dps
            stat_weights["cast speed"] = 3.4 * w_dps
            stat_weights["skill speed"] = 2.4 * w_dps
        elif uses_attacks and not uses_spells:
            excluded.update({"spell damage", "cast speed"})
            stat_weights["attack damage"] = 3.0 * w_dps
            stat_weights["attack speed"] = 3.2 * w_dps
            stat_weights["skill speed"] = 2.4 * w_dps

        for elem in primary_elements:
            stat_weights[f"{elem} damage"] = 3.2 * w_dps
            stat_weights[f"extra {elem}"] = 4.2 * w_dps
        if any(e in primary_elements for e in ("fire", "cold", "lightning")):
            stat_weights["elemental damage"] = 2.6 * w_dps
            stat_weights["exposure"] = 2.2 * w_dps
            stat_weights["penetrate"] = 2.2 * w_dps
        if "chaos" in primary_elements:
            stat_weights["withered"] = 3.2 * w_dps
        if "projectile" in skill_blob:
            stat_weights["projectile"] = 2.5 * w_dps
        if "area" in skill_blob or "slam" in skill_blob:
            stat_weights["area damage"] = 2.6 * w_dps
            stat_weights["area of effect"] = 2.0 * tw["comfort"]

        if uses_crit:
            stat_weights["critical hit chance"] = 3.0 * w_dps
            stat_weights["critical damage bonus"] = 3.4 * w_dps
            stat_weights["critical spell damage bonus"] = 3.6 * w_dps
        else:
            excluded.add("critical")

        # Defence layers: respect root settings.yaml `defense_policy` (Pure Life vs Pure ES) + Diminishing Returns!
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
        uniques_blob = " ".join(str(u.get("name") or "") for u in (patterns.get("uniques") or [])).lower()
        keystones_blob = " ".join(str(k) for k in (patterns.get("keystones") or [])).lower()
        has_active_es_recovery = (
            es_regen >= 80.0
            or es_leech >= 15.0
            or "essentia sanguis" in uniques_blob
            or "soul tether" in uniques_blob
            or "eternal youth" in keystones_blob
            or "zealot's oath" in keystones_blob
            or "chaos inoculation" in keystones_blob
            or "ghost dance" in all_skill_names
        )
        is_ranged_or_caster = uses_spells or uses_minions or ("projectile" in skill_blob and "melee" not in skill_blob)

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
            # auto_no_hybrid: Pure Life is first-class for ALL archetypes (melee, range, caster, summon — matching poe.ninja!).
            # Pure ES is selected only when the build genuinely commits to ES (>=70% ES share or CI) with recovery or ranged safety.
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

        if resolved_pool == "pure_es" or (resolved_pool == "hybrid" and (es_share >= 0.25 or es >= 1000)):
            stat_weights["maximum energy shield"] = round(4.2 * max(es_share, 0.5) * w_ehp * es_dim, 2)
            stat_weights["energy shield from equipped"] = round(3.4 * max(es_share, 0.5) * w_ehp * es_dim, 2)
            stat_weights["energy shield recharge"] = round(2.5 * w_ehp, 2)
            stat_weights["energy shield to your stun threshold"] = round(2.4 * w_ehp, 2)
            stat_weights["energy shield to your ailment threshold"] = round(2.0 * w_ehp, 2)
        else:
            excluded.add("energy shield")

        if resolved_pool == "pure_life" or (resolved_pool == "hybrid" and (life_share >= 0.25 or life >= 1800)):
            stat_weights["maximum life"] = round(3.8 * max(life_share, 0.55) * w_ehp * life_dim, 2)
            stat_weights["life regeneration"] = round(2.2 * max(life_share, 0.4) * w_ehp, 2)

        if armour >= 1500:
            stat_weights["armour"] = round(3.0 * w_phys_mh * ar_dim, 2)
            stat_weights["physical damage reduction"] = round(3.4 * w_phys_mh, 2)
        else:
            excluded.add("armour")

        if evasion >= 1500:
            stat_weights["evasion"] = round(3.0 * w_ehp * ev_dim, 2)
            stat_weights["deflect"] = round(3.2 * w_ehp, 2)
        else:
            excluded.add("evasion")

        if block >= 15:
            stat_weights["block chance"] = round(3.0 * w_ehp, 2)
        else:
            excluded.add("block")

        rationale.append(
            f"Defense policy: mode={pool_mode} -> {resolved_pool} "
            f"(diminishing mults: life={life_dim:.2f}, es={es_dim:.2f}, ev={ev_dim:.2f}, ar={ar_dim:.2f})"
        )

        if w_mana >= 0.3:
            stat_weights["mana regeneration"] = round(3.0 * w_mana, 2)
            stat_weights["mana cost"] = round(2.8 * w_mana, 2)
            stat_weights["cost efficiency"] = round(2.6 * w_mana, 2)
        if w_ele_res >= 1.0:
            stat_weights["elemental resistances"] = 3.5
        if w_chaos_res >= 0.5:
            stat_weights["chaos resistance"] = 3.0
        stat_weights["movement speed"] = round(2.2 * tw["comfort"], 2)

        if is_full_life:
            excluded.add("low life")

        asc = str(ch.get("ascendancy_name") or ch.get("class_name") or "generic").lower()
        sig = f"{asc}:{main_skill.lower().replace(' ', '_')}:{'crit' if uses_crit else 'noncrit'}:{'es' if es_share >= 0.5 else 'life'}"
        rationale.append(
            f"Dynamic profile [{sig}]: w_dps={w_dps}, w_ehp={w_ehp}, w_phys_mh={w_phys_mh}, w_mana={round(w_mana, 2)}, "
            f"elements={primary_elements}, excluded={sorted(excluded)}"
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
            uses_spells=uses_spells,
            uses_attacks=uses_attacks,
            uses_minions=uses_minions,
            uses_totems=uses_totems,
            uses_crit=uses_crit,
            uses_shapeshift=uses_shapeshift,
            is_full_life=is_full_life,
            primary_elements=primary_elements,
            default_attribute=default_attr,
            stat_weights=stat_weights,
            excluded_domains=excluded,
            rationale=rationale,
        )

    def is_node_off_archetype(self, mods: list[str], name: str = "") -> tuple[bool, str]:
        """Return (True, reason) if a node clearly belongs to an excluded/harmful domain for this build."""
        text = (name + " \n " + " \n ".join(mods)).lower()
        if not text.strip():
            return False, ""
        # Check strict domain exclusions (e.g., Totem / Minion / Shapeshift / Low Life / 0-Armour)
        domain_triggers = {
            "minion": ("minions have", "minions deal", "minion damage", "minion life", "revive"),
            "totem": ("by totems", "totems gain", "totem placement", "totem damage", "totem life"),
            "shapeshift": ("while shapeshifted", "shapeshifting"),
            "low life": ("when on low life", "while on low life", "reduced cast speed when on full life"),
            "armour": ("of armour also applies", "increased armour", "armour from equipped"),
            "evasion": ("increased evasion rating", "evasion from equipped"),
            "block": ("block chance", "raised shield"),
        }
        for dom in self.excluded_domains:
            triggers = domain_triggers.get(dom)
            if not triggers:
                continue
            if any(t in text for t in triggers):
                # Only allow if the node ALSO contains a strong positive non-excluded line
                good_lines = [
                    m for m in mods
                    if not any(t in m.lower() for t in triggers)
                    and any(kw in m.lower() for kw in self.stat_weights)
                ]
                if not good_lines:
                    return True, f"off_archetype:{dom}"
        return False, ""

    def prefilter_score_node(self, mods: list[str], node_type: str = "notable", name: str = "") -> float:
        """Fast build-calibrated shortlist score (before live PoB2 verification)."""
        if node_type == "jewel_socket":
            return 10.0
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
        # Penalize clear downsides
        for dkw, pen in (
            ("reduced mana regeneration rate while stationary", 6.0),
            ("reduced spell damage", 5.0),
            ("reduced cast speed", 4.5),
            ("reduced attack speed", 4.5),
            ("reduced movement speed", 5.0),
            ("less damage", 4.5),
            ("converted to life cost", 4.0),
        ):
            if dkw in text:
                score -= pen
        if node_type == "small":
            return score * 0.4
        return score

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
        points: int = 1,
        attr_hops: int = 0,
    ) -> float:
        """Compute build-calibrated Reward-per-Point directly from REAL live PoB2 simulation deltas."""
        pts = max(1, int(points))
        mana_term = (mana_regen_delta / 25.0) * self.w_mana_regen
        res_term = (ele_res_delta * 0.15 * self.w_ele_res) + (chaos_res_delta * 0.12 * self.w_chaos_res)
        gross = (
            self.w_dps * dps_pct
            + self.w_ehp * ehp_pct
            + self.w_phys_mh * phys_mh_pct
            + self.w_ele_mh * ele_mh_pct
            + mana_term
            + res_term
        )
        penalty = self.attribute_hop_penalty * max(0, attr_hops)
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
        """Sort strong passive notables AND 2-3 notable synergy clusters, with optional gear-compensation boost.

        When an expensive item is downgraded to fit budget, pass `gear_pressure` (e.g. ['crit', 'res', 'mana', 'spell'])
        to boost compensating passive tree node clusters so the tree absorbs the stat loss cheaply.
        """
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

        # Build sorted 2-node and 3-node nearby synergy combinations (within max_cluster_hops in graph)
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
                "w_dps": self.w_dps,
                "w_ehp": self.w_ehp,
                "w_phys_mh": self.w_phys_mh,
                "w_ele_mh": self.w_ele_mh,
                "w_mana_regen": self.w_mana_regen,
                "w_ele_res": self.w_ele_res,
                "w_chaos_res": self.w_chaos_res,
            },
            "traits": {
                "uses_spells": self.uses_spells,
                "uses_attacks": self.uses_attacks,
                "uses_minions": self.uses_minions,
                "uses_totems": self.uses_totems,
                "uses_crit": self.uses_crit,
                "is_full_life": self.is_full_life,
                "primary_elements": self.primary_elements,
                "default_attribute": self.default_attribute,
            },
            "excluded_domains": sorted(self.excluded_domains),
            "top_stat_weights": dict(sorted(self.stat_weights.items(), key=lambda kv: -kv[1])[:10]),
        }
