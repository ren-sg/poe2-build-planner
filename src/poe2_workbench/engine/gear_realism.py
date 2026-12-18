"""Realistic PoE2 rare gear, jewel, and unique obtainability validator backed by SQLite."""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING, Any

from poe2_workbench.config import Settings
from poe2_workbench.engine.affix_catalog import (
    SLOT_TO_WEIGHT_HINTS,
    STAGE_GEAR_BUDGETS,
    AffixCatalog,
    AffixTier,
    extract_values,
    get_affix_catalog,
)

if TYPE_CHECKING:
    from poe2_workbench.economy.valuator import ItemEconomyValuator

RUNE_SOCKETABLE_SLOTS = {"Weapon 1", "Body Armour", "Helmet", "Gloves", "Boots"}

_CHASE_PATTERNS: list[tuple[str, re.Pattern[str], float | None, bool]] = [
    ("skill_levels", re.compile(r"to level of all .+ skills", re.I), None, True),
    ("high_spell_dmg", re.compile(r"(\d+)% increased (?:spell|fire|cold|lightning|chaos|elemental) damage", re.I), 105.0, True),
    ("high_spell_dmg", re.compile(r"(\d+)% more spell damage", re.I), 35.0, True),
    ("gain_extra_dmg", re.compile(r"gain (\d+)% of damage as extra .+ damage", re.I), 20.0, True),
    ("spirit", re.compile(r"\+(\d+)\s+to spirit", re.I), 25.0, True),
    ("crit_chance", re.compile(r"critical hit chance", re.I), None, True),
    ("crit_multi", re.compile(r"critical (?:spell )?damage bonus", re.I), None, True),
    ("speed", re.compile(r"increased (?:attack|cast|skill) speed", re.I), 10.0, True),
    ("move_speed", re.compile(r"(\d+)% increased movement speed", re.I), 25.0, False),
    ("added_phys", re.compile(r"adds \d+ to \d+ physical damage", re.I), None, False),
    ("high_inc_phys", re.compile(r"(\d+)% increased physical damage", re.I), 140.0, True),
    ("chaos_res", re.compile(r"\+(\d+)% to chaos resistance", re.I), 17.0, False),
    ("high_es", re.compile(r"(?:\+(\d+)\s+to maximum energy shield|(\d+)% increased (?:evasion and |armour and )?energy shield)", re.I), 90.0, False),
    ("high_life", re.compile(r"\+(\d+) to maximum life", re.I), 90.0, False),
    ("pct_life", re.compile(r"(\d+)% increased maximum life", re.I), 4.0, False),
]


class GearRealismAuditor:
    """Audits rare items, 2-3 affix combo scarcity, jewels, runes, anoints, and unique obtainability/budget."""

    def __init__(self, db_path: Path | None = None, *, valuator: ItemEconomyValuator | None = None) -> None:
        from poe2_workbench.economy.valuator import ItemEconomyValuator as _Valuator

        self.db_path = db_path or Settings().sqlite_path
        self.catalog = get_affix_catalog(str(self.db_path))
        self.valuator = valuator or _Valuator(db_path=self.db_path)

    @staticmethod
    def detect_chase_mods(explicits: list[str], *, is_weapon: bool = False) -> list[str]:
        found: list[str] = []
        seen: set[str] = set()
        for line in explicits:
            for tag, rx, min_val, on_weapon in _CHASE_PATTERNS:
                if is_weapon and not on_weapon:
                    continue
                if not rx.search(line):
                    continue
                if min_val is not None:
                    vals = extract_values(line)
                    if not vals or max(vals) < min_val:
                        continue
                if tag not in seen:
                    seen.add(tag)
                    found.append(tag)
                break
        return found

    def audit_item(self, item: dict[str, Any], *, stage: str = "comfort") -> dict[str, Any]:
        stage_key = stage.lower() if stage.lower() in STAGE_GEAR_BUDGETS else "comfort"
        budget = STAGE_GEAR_BUDGETS[stage_key]
        slot = str(item.get("slot") or "")
        rarity = str(item.get("rarity") or "RARE").upper()
        is_jewel = slot.startswith("Jewel:") or "jewel" in slot.lower()
        is_flask_or_charm = slot.startswith(("Flask", "Charm"))

        violations: list[str] = []
        suggestions: list[str] = []
        score = 100

        if rarity in {"UNIQUE", "RELIC"}:
            u_val = self.valuator.valuate_unique_item(item, stage=stage_key)
            runes_list = [str(r) for r in (item.get("runes") or [])]
            legacy_runes = [r for r in runes_list if r.lower().startswith("legacy of ")]
            if legacy_runes and not budget.get("allow_legacy_runes", True):
                violations.append(
                    f"{slot} ({item.get('name')}): exotic Legacy rune(s) ({', '.join(legacy_runes)}) are too rare/expensive for {stage_key} stage (use standard Iron/Body/Mind/Rebirth Runes or Soul Cores)"
                )
                score -= 18 * len(legacy_runes)
            if u_val.over_slot_budget:
                violations.append(
                    f"{slot} ({item.get('name')}): estimated {u_val.estimated_divines:.2f} Div (weight={u_val.price_weight:.2f}) exceeds {stage_key} unique cap ({u_val.slot_budget_divines:.1f} Div)"
                )
                score -= 28
            if slot == "Amulet" and budget["expect_anoint"] and not item.get("anoint"):
                suggestions.append(f"{slot} ({item.get('name')}): missing Anoint for {stage_key} stage")
                score -= 5
            if slot in RUNE_SOCKETABLE_SLOTS and budget["expect_runes"] and not runes_list:
                suggestions.append(f"{slot} ({item.get('name')}): no Runes/Soul Cores socketed")
                score -= 5
            return {
                "slot": slot,
                "name": item.get("name", ""),
                "rarity": rarity,
                "estimated_divines": u_val.estimated_divines,
                "price_weight": u_val.price_weight,
                "price_source": u_val.price_source,
                "over_slot_budget": u_val.over_slot_budget,
                "forbidden_combos": [],
                "status": "unrealistic_mirror" if u_val.over_slot_budget else ("optimistic" if violations else "unique"),
                "realism_score": max(0, score),
                "violations": violations,
                "suggestions": suggestions,
            }

        if is_flask_or_charm:
            return {
                "slot": slot,
                "name": item.get("name", ""),
                "rarity": rarity,
                "status": "realistic",
                "realism_score": 100,
                "violations": [],
                "suggestions": [],
            }

        explicits: list[str] = list(item.get("explicit_mods") or [])
        matched_mods = [self.catalog.match_mod_line(ln, slot=slot, is_jewel=is_jewel) for ln in explicits]

        prefixes = sum(1 for m in matched_mods if m["affix_type"] == "Prefix")
        suffixes = sum(1 for m in matched_mods if m["affix_type"] == "Suffix")
        t1_count = sum(1 for m in matched_mods if m["matched"] and m["tier_rank"] == 1 and (m["total_tiers"] or 1) >= 3)
        t2_count = sum(1 for m in matched_mods if m["matched"] and m["tier_rank"] == 2 and (m["total_tiers"] or 1) >= 3)
        over_rolled = [m for m in matched_mods if m.get("over_rolled")]
        roll_pcts = [float(m["roll_pct"]) for m in matched_mods if m["matched"] and m["roll_pct"] is not None]
        avg_roll_pct = round(sum(roll_pcts) / len(roll_pcts), 3) if roll_pcts else None

        max_p = max_s = 2 if is_jewel else 3
        if prefixes > max_p:
            violations.append(f"{slot}: {prefixes} Prefixes exceeds PoE2 cap ({max_p})")
            score -= 30
        if suffixes > max_s:
            violations.append(f"{slot}: {suffixes} Suffixes exceeds PoE2 cap ({max_s})")
            score -= 30
        if over_rolled:
            for om in over_rolled:
                violations.append(f"{slot}: impossible over-roll '{om['line']}' (max tier template: {om['tier_template']})")
            score -= 35

        max_affixes = budget["jewel_max_mods"] if is_jewel else budget["max_affixes"]
        if len(explicits) > max_affixes:
            violations.append(f"{slot}: {len(explicits)} explicit mods exceeds {stage_key} cap ({max_affixes})")
            score -= 15
        if not is_jewel and t1_count > budget["max_t1_per_item"]:
            violations.append(
                f"{slot}: {t1_count}x T1 mods exceeds {stage_key} realism cap (max {budget['max_t1_per_item']}x T1 per rare)"
            )
            score -= 20 * (t1_count - budget["max_t1_per_item"])
        if not is_jewel and (t1_count + t2_count) > (budget["max_t1_per_item"] + budget["max_t2_per_item"]):
            violations.append(f"{slot}: {t1_count}x T1 + {t2_count}x T2 is too high-end for {stage_key} stage")
            score -= 12
        if avg_roll_pct is not None and len(roll_pcts) >= 3 and avg_roll_pct > budget["max_avg_roll_pct"]:
            violations.append(
                f"{slot}: average roll percentile {int(avg_roll_pct * 100)}% exceeds {stage_key} realistic ceiling ({int(budget['max_avg_roll_pct'] * 100)}%)"
            )
            score -= 15

        is_weapon_slot = slot.lower().startswith("weapon")
        chase_mods = self.detect_chase_mods(explicits, is_weapon=is_weapon_slot) if not is_jewel else []
        max_chase = budget["max_chase_mods_weapon"] if is_weapon_slot else budget["max_chase_mods_per_item"]
        if not is_jewel and len(chase_mods) > max_chase:
            violations.append(
                f"{slot}: {len(chase_mods)} scarce chase mods ({', '.join(chase_mods)}) exceeds {stage_key} trade-cost cap ({max_chase})"
            )
            score -= 18 * (len(chase_mods) - max_chase)

        # Evaluate 2-3 affix combination scarcity & continuous Divine/price_weight valuation
        r_val = self.valuator.valuate_rare_item(item, stage=stage_key, allow_qdrant_similar=False)
        for fc in r_val.forbidden_combos:
            violations.append(
                f"{slot}: forbidden {fc.arity}-mod trade jackpot '{fc.label}' (~{r_val.estimated_divines:.1f} Div, weight={r_val.price_weight:.1f}) is unrealistic for {stage_key} stage"
            )
            score -= 42
        if not is_jewel and r_val.over_slot_budget and not r_val.forbidden_combos:
            violations.append(
                f"{slot}: estimated {r_val.estimated_divines:.2f} Div (weight={r_val.price_weight:.2f}) exceeds {stage_key} single-slot cap ({r_val.slot_budget_divines:.1f} Div)"
            )
            score -= 22

        if (
            not is_jewel
            and slot.lower() == "amulet"
            and stage_key in {"budget", "comfort"}
            and "spirit" in chase_mods
            and "skill_levels" in chase_mods
            and not any(c.combo_id == "amulet_spirit_skills" for c in r_val.forbidden_combos)
        ):
            violations.append(
                f"Amulet: combining explicit +Spirit and +Skill Levels on one Amulet is a league-start/mid-budget trade jackpot (choose one or split Spirit onto Body Armour/Shield for {stage_key})"
            )
            score -= 20

        if not is_jewel:
            runes_list = [str(r) for r in (item.get("runes") or [])]
            legacy_runes = [r for r in runes_list if r.lower().startswith("legacy of ")]
            if legacy_runes and not budget.get("allow_legacy_runes", True):
                violations.append(
                    f"{slot}: exotic Legacy rune(s) ({', '.join(legacy_runes)}) are too rare/expensive for {stage_key} stage (use standard Iron/Body/Mind/Rebirth Runes or Soul Cores)"
                )
                score -= 18 * len(legacy_runes)
            if slot == "Amulet" and budget["expect_anoint"] and not item.get("anoint"):
                suggestions.append(f"Amulet: missing Distilled Emotion Anoint for {stage_key} stage")
                score -= 5
            if slot in RUNE_SOCKETABLE_SLOTS and budget["expect_runes"] and not runes_list:
                suggestions.append(f"{slot}: no Runes/Soul Cores socketed (free power/resists left on table)")
                score -= 4
            if slot in {"Weapon 1", "Body Armour"} and stage_key in {"comfort", "endgame"} and int(item.get("quality") or 0) < 15:
                suggestions.append(f"{slot}: Quality is {item.get('quality', 0)}% (consider 20% via Whetstone/Scrap)")

        score = max(0, min(100, score))
        status = (
            "unrealistic_mirror"
            if (r_val.forbidden_combos or score < 60)
            else ("realistic" if (score >= 85 and not violations) else "optimistic")
        )
        return {
            "slot": slot,
            "name": item.get("name", ""),
            "rarity": rarity,
            "explicit_count": len(explicits),
            "prefixes": prefixes,
            "suffixes": suffixes,
            "t1_count": t1_count,
            "t2_count": t2_count,
            "chase_mod_count": len(chase_mods),
            "chase_mods": chase_mods,
            "economy_tags": r_val.affix_tags,
            "estimated_divines": r_val.estimated_divines,
            "price_weight": r_val.price_weight,
            "price_source": r_val.price_source,
            "scarcity_score": r_val.scarcity_score,
            "expected_rolls": r_val.expected_rolls,
            "matched_combos": [c.to_dict() for c in r_val.matched_combos],
            "forbidden_combos": [c.to_dict() for c in r_val.forbidden_combos],
            "over_slot_budget": r_val.over_slot_budget,
            "avg_roll_pct": avg_roll_pct,
            "status": status,
            "realism_score": score,
            "violations": violations,
            "suggestions": suggestions,
        }

    def audit_build(self, extracted_patterns: dict[str, Any], *, stage: str = "comfort") -> dict[str, Any]:
        stage_key = stage.lower() if stage.lower() in STAGE_GEAR_BUDGETS else "comfort"
        budget = STAGE_GEAR_BUDGETS[stage_key]
        items = list(extracted_patterns.get("items") or [])
        jewels = list(extracted_patterns.get("jewels") or [])

        all_audits = [self.audit_item(it, stage=stage_key) for it in items] + [
            self.audit_item(jw, stage=stage_key) for jw in jewels
        ]
        rare_audits = [a for a in all_audits if a["rarity"] in {"RARE", "MAGIC"}]
        avg_score = round(sum(a["realism_score"] for a in rare_audits) / len(rare_audits), 1) if rare_audits else 100.0

        build_warnings: list[str] = []
        slots_present = {str(it.get("slot") or "") for it in items}
        if budget["expect_flasks"] and not any(s.startswith("Flask") for s in slots_present):
            build_warnings.append("No Life/Mana Flasks equipped")
        if budget["expect_charms"] and not any(s.startswith("Charm") for s in slots_present):
            build_warnings.append("No Charms equipped (Thawing/Stone/Amethyst Charms prevent Freeze/Stun/Chaos deaths)")
        if budget["expect_anoint"] and not any(it.get("anoint") for it in items if it.get("slot") == "Amulet"):
            build_warnings.append(f"Amulet has no Anoint for {stage_key} stage")
        alloc_jewel_sockets = int(extracted_patterns.get("jewel_sockets_allocated") or 0)
        if alloc_jewel_sockets > len(jewels):
            build_warnings.append(f"{alloc_jewel_sockets - len(jewels)} allocated Jewel Socket(s) left empty")

        uniques_list = list(extracted_patterns.get("uniques") or [])
        legacy_uniques = [u["name"] for u in uniques_list if u.get("is_obtainable") is False]
        if legacy_uniques:
            build_warnings.append(f"Unobtainable legacy unique(s) equipped: {', '.join(legacy_uniques)}")

        violations_all = [v for a in all_audits for v in a["violations"]]
        suggestions_all = [s for a in all_audits for s in a["suggestions"]]
        unrealistic_slots = [
            {
                "slot": a["slot"],
                "status": a["status"],
                "score": a["realism_score"],
                "explicit_count": a.get("explicit_count"),
                "t1_count": a.get("t1_count"),
                "chase_mods": a.get("chase_mods"),
                "avg_roll_pct": a.get("avg_roll_pct"),
                "violations": a["violations"],
            }
            for a in all_audits
            if a["violations"]
        ]

        overall_status = "realistic"
        if any(a["status"] == "unrealistic_mirror" for a in all_audits) or avg_score < 70 or legacy_uniques:
            overall_status = "unrealistic_mirror"
        elif violations_all or avg_score < 85:
            overall_status = "optimistic"

        econ = self.valuator.audit_build_economy(extracted_patterns, stage=stage_key)
        return {
            "stage": stage_key,
            "stage_label": budget["label"],
            "overall_status": overall_status,
            "realism_score": avg_score,
            "rare_items_checked": len(rare_audits),
            "uniques_equipped": len(uniques_list),
            "legacy_uniques": legacy_uniques,
            "jewels_socketed": len(jewels),
            "violation_count": len(violations_all),
            "estimated_total_divines": econ.estimated_total_divines,
            "total_price_weight": econ.total_price_weight,
            "budget_cap_divines": econ.budget_cap_divines,
            "economy_score": econ.economy_score,
            "forbidden_combo_slots": econ.forbidden_combo_slots,
            "over_budget_slots": econ.over_budget_slots,
            "over_budget_uniques": econ.over_budget_uniques,
            "flagged_slots": unrealistic_slots,
            "build_warnings": build_warnings,
            "suggestions": suggestions_all[:8],
        }

    def suggest_affix(
        self,
        query: str,
        *,
        stage: str = "comfort",
        slot: str | None = None,
        is_jewel: bool = False,
        limit: int = 8,
    ) -> list[dict[str, Any]]:
        return self.catalog.suggest_rolls(query=query, stage=stage, slot=slot, is_jewel=is_jewel, limit=limit)


def audit_item_realism(item: dict[str, Any], stage: str = "comfort", db_path: Path | None = None) -> dict[str, Any]:
    return GearRealismAuditor(db_path=db_path).audit_item(item, stage=stage)


def audit_build_gear_realism(
    extracted_patterns: dict[str, Any], stage: str = "comfort", db_path: Path | None = None
) -> dict[str, Any]:
    return GearRealismAuditor(db_path=db_path).audit_build(extracted_patterns, stage=stage)


def suggest_realistic_affix_roll(
    query: str,
    stage: str = "comfort",
    slot: str | None = None,
    is_jewel: bool = False,
    limit: int = 8,
    db_path: Path | None = None,
) -> list[dict[str, Any]]:
    return GearRealismAuditor(db_path=db_path).suggest_affix(
        query, stage=stage, slot=slot, is_jewel=is_jewel, limit=limit
    )


__all__ = [
    "AffixCatalog",
    "AffixTier",
    "GearRealismAuditor",
    "RUNE_SOCKETABLE_SLOTS",
    "SLOT_TO_WEIGHT_HINTS",
    "STAGE_GEAR_BUDGETS",
    "audit_build_gear_realism",
    "audit_item_realism",
    "get_affix_catalog",
    "suggest_realistic_affix_roll",
]
