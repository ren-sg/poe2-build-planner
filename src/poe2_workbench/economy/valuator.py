"""Rare 2-3 affix combo scarcity + unique price valuator backed by PoB2 weightVal, SQLite, and Qdrant."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any

from poe2_workbench.config import Settings, get_settings
from poe2_workbench.economy.models import (
    AffixComboMatch,
    BuildEconomyAudit,
    ItemValuation,
)
from poe2_workbench.economy.store import EconomyRepository
from poe2_workbench.economy.weights import EconomyWeightsManager
from poe2_workbench.engine.affix_catalog import extract_values, get_affix_catalog
from poe2_workbench.search.collections import QdrantKnowledgeStore

# Comprehensive PoE2 affix tag detectors covering Attack, Caster, Minion, ES/Life, Spirit & Mobility mods
_AFFIX_TAG_PATTERNS: list[tuple[str, re.Pattern[str], float | None, bool]] = [
    ("skill_levels_5plus", re.compile(r"\+(\d+)\s+to level of all .+ skills", re.I), 5.0, True),
    ("skill_levels_4", re.compile(r"\+(\d+)\s+to level of all .+ skills", re.I), 4.0, True),
    ("skill_levels_3", re.compile(r"\+(\d+)\s+to level of all .+ skills", re.I), 3.0, True),
    ("skill_levels_2", re.compile(r"\+(\d+)\s+to level of all .+ skills", re.I), 2.0, True),
    ("high_spell_dmg", re.compile(r"(\d+)% increased (?:spell|fire|cold|lightning|chaos|elemental) damage", re.I), 105.0, True),
    ("high_spell_dmg", re.compile(r"(\d+)% more spell damage", re.I), 35.0, True),
    ("gain_extra_dmg", re.compile(r"gain (\d+)% of damage as extra .+ damage", re.I), 20.0, True),
    ("high_inc_phys", re.compile(r"(\d+)% increased physical damage", re.I), 140.0, True),
    ("flat_phys_weapon", re.compile(r"adds (\d+) to (\d+) physical damage$", re.I), 58.0, True),
    ("flat_ele_weapon", re.compile(r"adds (\d+) to (\d+) (?:fire|cold|lightning) damage$", re.I), 65.0, True),
    ("spirit_high", re.compile(r"\+(\d+)\s+to spirit", re.I), 28.0, True),
    ("crit_chance", re.compile(r"(?:\+?(\d+(?:\.\d+)?)%?\s*(?:to|increased)\s*)?(?:spell\s+)?critical hit chance", re.I), None, True),
    ("crit_multi", re.compile(r"critical (?:spell )?damage bonus", re.I), None, True),
    ("speed", re.compile(r"(\d+)% increased (?:attack|cast|skill) speed", re.I), 12.0, True),
    ("move_speed_35", re.compile(r"(\d+)% increased movement speed", re.I), 35.0, False),
    ("move_speed_30", re.compile(r"(\d+)% increased movement speed", re.I), 30.0, False),
    ("chaos_res_high", re.compile(r"\+(\d+)% to chaos resistance", re.I), 20.0, False),
    ("high_es", re.compile(r"(?:\+(\d+)\s+to maximum energy shield|(\d+)% increased (?:evasion and |armour and )?energy shield)", re.I), 90.0, False),
    ("high_life", re.compile(r"\+(\d+)\s+to maximum life", re.I), 100.0, False),
    ("pct_life", re.compile(r"(\d+)% increased maximum life", re.I), 4.0, False),
    ("added_phys", re.compile(r"adds \d+ to \d+ physical damage to attacks", re.I), None, False),
]


def detect_affix_economy_tags(explicits: list[str], *, is_weapon: bool = False) -> list[str]:
    """Detect granular high-value affix tags including caster spell/extra/skill-level tiers."""
    tags: list[str] = []
    seen: set[str] = set()

    def _add(t: str) -> None:
        if t not in seen:
            seen.add(t)
            tags.append(t)

    for line in explicits:
        clean = line.strip()
        # Check skill level tier specifically so +5 doesn't duplicate into +4/+3/+2
        m_lvl = re.search(r"\+(\d+)\s+to level of all .+ skills", clean, re.I)
        if m_lvl:
            lvl_val = int(m_lvl.group(1))
            if lvl_val >= 5:
                _add("skill_levels_5plus")
            elif lvl_val == 4:
                _add("skill_levels_4")
            elif lvl_val == 3:
                _add("skill_levels_3")
            elif lvl_val >= 2:
                _add("skill_levels_2")
            continue

        # Check movement speed tier specifically
        m_ms = re.search(r"(\d+)% increased movement speed", clean, re.I)
        if m_ms and not is_weapon:
            ms_val = int(m_ms.group(1))
            if ms_val >= 35:
                _add("move_speed_35")
            elif ms_val >= 30:
                _add("move_speed_30")
            continue

        for tag, rx, min_val, on_weapon in _AFFIX_TAG_PATTERNS:
            if tag.startswith(("skill_levels_", "move_speed_")):
                continue
            if is_weapon and not on_weapon:
                continue
            if not rx.search(clean):
                continue
            if min_val is not None:
                vals = extract_values(clean)
                if not vals or max(vals) < min_val:
                    continue
            _add(tag)
            break

    return tags


def _tag_satisfies(required: str, tags: set[str]) -> bool:
    """Evaluate composite combo requirements like `skill_levels_4plus` or `speed_or_crit`."""
    if required in tags:
        return True
    if required == "skill_levels_4plus":
        return bool(tags & {"skill_levels_5plus", "skill_levels_4"})
    if required == "skill_levels_2plus" or required == "skill_levels_any":
        return bool(tags & {"skill_levels_5plus", "skill_levels_4", "skill_levels_3", "skill_levels_2"})
    if required == "speed_or_crit":
        return bool(tags & {"speed", "crit_chance", "crit_multi"})
    if required == "crit_any":
        return bool(tags & {"crit_chance", "crit_multi"})
    if required == "high_pool":
        return bool(tags & {"high_es", "high_life", "pct_life"})
    return False


class ItemEconomyValuator:
    """Evaluates rare items (PoB2 weightVal + 2-3 affix combos + Qdrant/SQLite) and uniques."""

    def __init__(
        self,
        db_path: Path | None = None,
        *,
        settings: Settings | None = None,
        weights: EconomyWeightsManager | None = None,
        repo: EconomyRepository | None = None,
        knowledge_store: QdrantKnowledgeStore | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.db_path = db_path or self.settings.sqlite_path
        self.weights = weights or EconomyWeightsManager(self.db_path, self.settings.economy_weights_path)
        self.repo = repo or EconomyRepository(self.db_path, settings=self.settings, weights=self.weights)
        self.knowledge_store = knowledge_store
        self.catalog = get_affix_catalog(str(self.db_path)) if self.db_path.is_file() else None

    @staticmethod
    def build_combo_key(slot: str, tags: list[str], stage: str, league: str) -> str:
        sig = f"{slot.lower()}|{'+'.join(sorted(set(tags)))}|{stage.lower()}|{league.lower()}"
        return "combo:" + hashlib.sha1(sig.encode("utf-8")).hexdigest()[:12]

    def match_expensive_combos(
        self,
        slot: str,
        affix_tags: list[str],
        stage: str,
    ) -> tuple[list[AffixComboMatch], list[AffixComboMatch]]:
        """Check editable 2-mod & 3-mod expensive combo rules against detected item affix tags."""
        tag_set = set(affix_tags)
        slot_low = slot.strip().lower()
        stage_low = stage.strip().lower()
        rules = self.weights.get_sorted_combo_rules(slot=slot_low, stage=stage_low)

        matched: list[AffixComboMatch] = []
        forbidden: list[AffixComboMatch] = []
        for rule in rules:
            req = rule["required_tags"]
            if req and all(_tag_satisfies(r, tag_set) for r in req):
                is_forbid = stage_low in rule["forbid_in"]
                cm = AffixComboMatch(
                    combo_id=rule["id"],
                    label=rule["label"],
                    arity=rule["arity"],
                    multiplier=rule["multiplier"],
                    min_divines=rule["min_divines"],
                    forbidden_for_stage=is_forbid,
                    matched_tags=sorted(tag_set),
                )
                matched.append(cm)
                if is_forbid:
                    forbidden.append(cm)
        return matched, forbidden

    def valuate_unique_item(
        self,
        item: dict[str, Any],
        *,
        stage: str = "comfort",
        league: str = "auto",
    ) -> ItemValuation:
        slot = str(item.get("slot") or "")
        name = str(item.get("name") or "")
        budget = self.weights.stage_budget(stage)
        max_u_div = float(budget.get("max_unique_div", 6.0))
        baseline = self.weights.classify_unique_baseline(name)

        rec = self.repo.get_unique_price(name, league=league)
        if rec is not None:
            est_div = rec.effective_divines
            src = "manual_override" if rec.manual_override_div is not None else rec.source
            conf = 1.0 if rec.manual_override_div is not None else rec.confidence
            # Only enforce baseline chase floor when live market listings are missing/illiquid;
            # trust fresh liquid poe2scout/poe.ninja market prices when listing_count >= 5!
            if (
                baseline["is_always_chase"]
                and rec.manual_override_div is None
                and (rec.source == "baseline" or rec.listing_count < 5)
            ):
                est_div = max(est_div, baseline["min_div_floor"])
        else:
            hist = self.repo.get_unique_history_median(name, league=league)
            if hist is not None and hist > 0:
                est_div = hist * self.weights.league_phase_multiplier
                src = "history_median"
                conf = 0.65
            else:
                est_div = baseline["baseline_divines"]
                src = "baseline_weight"
                conf = 0.45

        return ItemValuation(
            slot=slot,
            name=name,
            rarity="UNIQUE",
            estimated_divines=round(est_div, 4),
            price_weight=self.weights.divines_to_price_weight(est_div),
            price_source=src,
            confidence=conf,
            over_slot_budget=(est_div > max_u_div),
            slot_budget_divines=max_u_div,
        )

    def valuate_rare_item(
        self,
        item: dict[str, Any],
        *,
        stage: str = "comfort",
        league: str = "Standard",
        allow_qdrant_similar: bool = True,
        use_market_multipliers: bool = True,
        allow_cache: bool = True,
    ) -> ItemValuation:
        from poe2_workbench.economy.rare_calibrator import classify_slot_category

        slot = str(item.get("slot") or "")
        name = str(item.get("name") or slot)
        rarity = str(item.get("rarity") or "RARE").upper()
        is_jewel = slot.startswith("Jewel:") or "jewel" in slot.lower()
        is_flask_or_charm = slot.startswith(("Flask", "Charm"))
        budget = self.weights.stage_budget(stage)
        max_item_div = float(budget.get("max_single_item_div", 6.0))

        if is_flask_or_charm:
            return ItemValuation(
                slot=slot, name=name, rarity=rarity, estimated_divines=0.05,
                price_weight=self.weights.divines_to_price_weight(0.05),
                price_source="baseline_flask", confidence=0.9, slot_budget_divines=max_item_div,
            )

        explicits = list(item.get("explicit_mods") or [])
        is_weapon = slot.lower().startswith("weapon")
        tags = detect_affix_economy_tags(explicits, is_weapon=is_weapon)
        matched_combos, forbidden_combos = self.match_expensive_combos(slot, tags, stage)

        matched_mods = (
            [self.catalog.match_mod_line(ln, slot=slot, is_jewel=is_jewel) for ln in explicits]
            if self.catalog is not None
            else []
        )
        joint = (
            self.catalog.estimate_combo_joint_rarity(matched_mods, top_k=3)
            if self.catalog is not None
            else {"top_scarcity_sum": 0.0, "expected_rolls": 1, "high_ilvl_count": 0}
        )
        scarcity_score = float(joint["top_scarcity_sum"])
        expected_rolls = int(joint["expected_rolls"])

        # Analytical baseline: affix demand weights + PoB2 weightVal scarcity + 2-3 combo multiplier
        affix_w_map = {r["tag"]: r for r in self.weights.get_sorted_affix_weights()}
        base_slot_div = 0.25 if is_weapon else (0.20 if slot.lower() in {"amulet", "body armour", "boots"} else 0.12)
        if is_jewel:
            base_slot_div = 0.15

        tag_cost_sum = sum(float(affix_w_map[t]["base_divines"]) for t in tags if t in affix_w_map)
        t1_count = sum(1 for m in matched_mods if m.get("matched") and m.get("tier_rank") == 1 and (m.get("total_tiers") or 1) >= 3)
        t2_count = sum(1 for m in matched_mods if m.get("matched") and m.get("tier_rank") == 2 and (m.get("total_tiers") or 1) >= 3)

        # Three ordinary T3/T4 weapon mods sum to ~6.5-7.8 scarcity; penalize steeply above 8.2
        rarity_mult = 1.0 + max(0.0, (scarcity_score - 8.2) * 0.45) + (0.45 * t1_count) + (0.12 * t2_count)
        if t1_count >= 3:
            rarity_mult *= 2.8
        elif t1_count == 2 and len(tags) >= 3:
            rarity_mult *= 1.8

        combo_mult = max((c.multiplier for c in matched_combos), default=1.0)
        combo_floor = max((c.min_divines for c in matched_combos), default=0.0)

        # Apply live Trade2-calibrated 2-point (`category:stage` -> `category`) market multiplier
        slot_cat = classify_slot_category(slot, tags, explicits, base_name=str(item.get("base_name") or ""))
        slot_mkt_mult = 1.0
        cal_src = "analytical_weightval"
        if use_market_multipliers:
            cal_info = self.repo.get_slot_market_multipliers(league, apply_decay=True)
            mults = cal_info.get("multipliers") or {}
            stage_key_m = f"{slot_cat}:{stage.strip().lower()}"
            if stage_key_m in mults:
                slot_mkt_mult = float(mults[stage_key_m])
                cal_src = "anchor_calibrated_stale" if cal_info.get("is_stale") else "anchor_calibrated"
            elif slot_cat in mults:
                slot_mkt_mult = float(mults[slot_cat])
                cal_src = "anchor_calibrated_stale" if cal_info.get("is_stale") else "anchor_calibrated"

        analytical_div = max(
            combo_floor,
            (base_slot_div + tag_cost_sum)
            * rarity_mult
            * (1.0 + (combo_mult - 1.0) * 0.65)
            * self.weights.league_phase_multiplier
            * slot_mkt_mult,
        )

        # 1. Exact SQLite cache with smooth exponential Time-Decay Blending (never falls off a cliff when stale!)
        combo_key = self.build_combo_key(slot, tags, stage, league)
        cached = self.repo.get_rare_combo_cache(combo_key, allow_stale=True) if allow_cache else None
        if cached is not None and cached.get("source") in {"trade2_live", "manual_override"}:
            w_cache = 1.0 if cached.get("source") == "manual_override" else float(cached.get("freshness_weight", 0.5))
            cached_div = float(cached["median_div"])
            blended_div = (w_cache * cached_div) + ((1.0 - w_cache) * analytical_div)
            est_div = max(combo_floor, blended_div)
            stale_tag = "_decayed" if cached.get("is_stale") and cached.get("source") != "manual_override" else ""
            return ItemValuation(
                slot=slot, name=name, rarity=rarity,
                estimated_divines=round(est_div, 4),
                price_weight=self.weights.divines_to_price_weight(est_div),
                price_source=f"sqlite_cache:{cached['source']}{stale_tag}",
                confidence=round(0.55 + 0.35 * w_cache, 2),
                scarcity_score=scarcity_score,
                expected_rolls=expected_rolls,
                affix_tags=tags,
                matched_combos=matched_combos,
                forbidden_combos=forbidden_combos,
                over_slot_budget=(est_div > max_item_div),
                slot_budget_divines=max_item_div,
            )

        est_div = analytical_div
        src = cal_src
        conf = 0.74 if cal_src == "anchor_calibrated" else 0.60
        similar_hint = ""

        # 2. Semantic Qdrant similarity calibration across millions of unseen affix combos
        if allow_qdrant_similar and self.knowledge_store is not None and tags:
            try:
                q_text = f"{slot} {slot_cat} {' '.join(tags)} {' ; '.join(explicits[:4])}"
                hits = self.knowledge_store.query_similar_gear_combos(
                    q_text, slot=slot, item_kind="rare_combo", league=league, limit=2
                )
                if hits and float(hits[0].get("similarity", 0.0)) >= 0.80:
                    sim_div = float(hits[0].get("estimated_divines", 0.0) or 0.0)
                    if sim_div > 0:
                        est_div = max(combo_floor, (est_div * 0.50) + (sim_div * 0.50))
                        src = "qdrant_similar"
                        conf = 0.76
                        similar_hint = f"Matched similar {hits[0].get('combo_id')} ({sim_div:.2f} Div, sim={hits[0].get('similarity')})"
            except Exception:
                pass

        return ItemValuation(
            slot=slot,
            name=name,
            rarity=rarity,
            estimated_divines=round(est_div, 4),
            price_weight=self.weights.divines_to_price_weight(est_div),
            price_source=src,
            confidence=conf,
            scarcity_score=scarcity_score,
            expected_rolls=expected_rolls,
            affix_tags=tags,
            matched_combos=matched_combos,
            forbidden_combos=forbidden_combos,
            over_slot_budget=(est_div > max_item_div),
            slot_budget_divines=max_item_div,
            similar_hint=similar_hint,
        )

    def audit_build_economy(
        self,
        extracted_patterns: dict[str, Any],
        *,
        stage: str = "comfort",
        league: str = "Standard",
        budget_cap_override: float | None = None,
        cheap_combo_discoveries: int = 0,
    ) -> BuildEconomyAudit:
        """Compute full build Divine cost, continuous price_weight, violations, and Economy Score (0..100)."""
        stage_key = stage.strip().lower()
        budget = self.weights.stage_budget(stage_key)
        cap_div = float(budget_cap_override) if budget_cap_override is not None else float(budget.get("max_build_div", 25.0))
        rewards = self.weights.tradeoff_rewards()

        items = list(extracted_patterns.get("items") or [])
        jewels = list(extracted_patterns.get("jewels") or [])

        valuations: list[ItemValuation] = []
        for it in items + jewels:
            rarity = str(it.get("rarity") or "RARE").upper()
            if rarity in {"UNIQUE", "RELIC"}:
                valuations.append(self.valuate_unique_item(it, stage=stage_key, league=league))
            else:
                valuations.append(self.valuate_rare_item(it, stage=stage_key, league=league))

        total_div = sum(v.estimated_divines for v in valuations)
        total_pw = self.weights.divines_to_price_weight(total_div)
        util_pct = (total_div / max(cap_div, 0.1)) * 100.0

        over_slots: list[dict[str, Any]] = []
        over_uniques: list[dict[str, Any]] = []
        forbidden_slots: list[dict[str, Any]] = []
        for v in valuations:
            if v.forbidden_combos:
                forbidden_slots.append(
                    {
                        "slot": v.slot,
                        "name": v.name,
                        "estimated_divines": round(v.estimated_divines, 2),
                        "combos": [c.label for c in v.forbidden_combos],
                    }
                )
            if v.over_slot_budget:
                entry = {
                    "slot": v.slot,
                    "name": v.name,
                    "rarity": v.rarity,
                    "estimated_divines": round(v.estimated_divines, 2),
                    "slot_cap_divines": v.slot_budget_divines,
                    "price_weight": round(v.price_weight, 3),
                }
                if v.rarity == "UNIQUE":
                    over_uniques.append(entry)
                else:
                    over_slots.append(entry)

        # Economy Score (0..100): rewards staying comfortably under stage budget without forbidden combos
        if util_pct <= 60.0:
            econ_score = 100.0
        elif util_pct <= 100.0:
            econ_score = 100.0 - ((util_pct - 60.0) * 0.55)  # 100 -> 78 at full budget
        else:
            econ_score = max(0.0, 78.0 - ((util_pct - 100.0) * 0.90))
        econ_score = max(0.0, econ_score - (18.0 * len(forbidden_slots)) - (10.0 * len(over_slots)) - (12.0 * len(over_uniques)))

        per_disc = float(rewards.get("cheap_combo_reward_per_discovery", 1.5))
        cap_rew = float(rewards.get("cheap_combo_reward_cap", 6.0))
        cheap_reward = min(cap_rew, cheap_combo_discoveries * per_disc)

        return BuildEconomyAudit(
            stage=stage_key,
            league=league,
            estimated_total_divines=round(total_div, 4),
            total_price_weight=total_pw,
            budget_cap_divines=cap_div,
            budget_utilization_pct=round(util_pct, 1),
            economy_score=round(econ_score, 1),
            over_budget_slots=over_slots,
            over_budget_uniques=over_uniques,
            forbidden_combo_slots=forbidden_slots,
            item_valuations=valuations,
            cheap_combo_count=cheap_combo_discoveries,
            cheap_combo_reward=round(cheap_reward, 2),
        )
