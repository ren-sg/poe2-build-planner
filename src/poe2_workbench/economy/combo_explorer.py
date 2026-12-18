"""Gear & Price Combo Explorer: Stage 4a UNIQUE_GEAR -> Stage 4b RARE_GEAR + mandatory per-iteration discovery pass."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from poe2_workbench.economy.valuator import ItemEconomyValuator
from poe2_workbench.hypotheses.unique_experiments import UniqueAdvisor
from poe2_workbench.search.collections import GearComboRecord, QdrantKnowledgeStore

if TYPE_CHECKING:
    from poe2_workbench.engine.sessions import BuildSessionManager


@dataclass
class ComboPassResult:
    """Outcome of one bounded combo & price discovery pass."""

    applied: bool
    kind: str  # unique_mechanic | rare_budget_combo | cheap_downgrade | noop
    slot: str
    description: str
    cost_div_before: float
    cost_div_after: float
    price_weight_after: float
    cheap_discovery: bool = False
    ops_applied: list[dict[str, Any]] = field(default_factory=list)
    candidates_evaluated: int = 0


class GearComboExplorer:
    """Discovers budget-friendly, high-ROI uniques and 2-3 affix rare combos with anti-loop guards.

    Design aligned with user workflow:
    - Stage 4a (`UNIQUE_GEAR`): prioritizes mechanic-enabling uniques (skill synergies, non-standard
      defenses, DPS multipliers) with LOW weight on basic resistances and strict price budget.
    - Stage 4b (`RARE_GEAR`): fills remaining slots & patches holes (ele resists, attributes, mana,
      optional chaos res) using realistic 2-3 affix rare combos without mirror jackpots.
    - Anti-looping: tracks `tested_signatures`, `tested_uniques`, and `slot_cooldowns` (prevents
      ping-ponging a downgraded slot right back to an expensive item).
    """

    def __init__(
        self,
        manager: BuildSessionManager,
        valuator: ItemEconomyValuator,
        *,
        knowledge_store: QdrantKnowledgeStore | None = None,
    ) -> None:
        self.manager = manager
        self.valuator = valuator
        self.knowledge_store = knowledge_store
        self.tested_signatures: set[str] = set()
        self.tested_uniques: set[str] = set()
        self.slot_cooldowns: dict[str, int] = {}
        self.cheap_discoveries: int = 0

    def tick_cooldowns(self) -> None:
        expired = [s for s, ttl in self.slot_cooldowns.items() if ttl <= 1]
        for s in expired:
            del self.slot_cooldowns[s]
        for s in list(self.slot_cooldowns):
            self.slot_cooldowns[s] -= 1

    def set_slot_cooldown(self, slot: str, turns: int = 2) -> None:
        if slot:
            self.slot_cooldowns[slot.lower()] = max(turns, self.slot_cooldowns.get(slot.lower(), 0))

    def is_slot_on_cooldown(self, slot: str) -> bool:
        return self.slot_cooldowns.get(slot.lower(), 0) > 0

    @staticmethod
    def _sig(slot: str, label: str, mods: list[str]) -> str:
        raw = f"{slot.lower()}|{label.lower()}|{'|'.join(sorted(m.lower() for m in mods))}"
        return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]

    def build_budget_rare_alternatives(
        self,
        slot: str,
        *,
        stage: str = "comfort",
        is_caster: bool = False,
        need_fire: bool = False,
        need_cold: bool = False,
        need_light: bool = False,
        need_chaos: bool = False,
        need_mana: bool = False,
        base_name: str = "",
    ) -> list[dict[str, Any]]:
        """Generate 3-4 realistic, stage-compliant rare 2-3 affix combinations (zero mirror jackpots)."""
        st = stage.lower()
        sl = slot.lower()
        res_roll = "+28%" if st == "budget" else ("+34%" if st == "comfort" else "+40%")
        life_roll = "+72 to maximum Life" if st == "budget" else ("+88 to maximum Life" if st == "comfort" else "+112 to maximum Life")
        es_flat = "+48 to maximum Energy Shield" if st == "budget" else ("+68 to maximum Energy Shield" if st == "comfort" else "+95 to maximum Energy Shield")
        es_pct = "70% increased Evasion and Energy Shield" if st == "budget" else ("95% increased Evasion and Energy Shield" if st == "comfort" else "120% increased Evasion and Energy Shield")

        hole_suffixes: list[str] = []
        if need_fire:
            hole_suffixes.append(f"{res_roll} to Fire Resistance")
        if need_cold:
            hole_suffixes.append(f"{res_roll} to Cold Resistance")
        if need_light:
            hole_suffixes.append(f"{res_roll} to Lightning Resistance")
        if need_chaos:
            hole_suffixes.append("+18% to Chaos Resistance" if st != "endgame" else "+27% to Chaos Resistance")
        if need_mana:
            hole_suffixes.append("32% increased Mana Regeneration Rate" if is_caster else "Leeches 5% of Physical Damage as Mana")

        alts: list[dict[str, Any]] = []
        if sl == "weapon 1" and is_caster:
            b = base_name or "Attuned Wand"
            lvl_mod = "+2 to Level of all Spell Skills" if st == "budget" else ("+3 to Level of all Spell Skills" if st == "comfort" else "+4 to Level of all Spell Skills")
            alts.extend(
                [
                    {
                        "label": f"Budget Spell Skills + Cast Speed ({st})",
                        "op": {
                            "op": "equip_item", "slot": slot, "base_name": b,
                            "item_name": f"Value {b} (Skills+Speed)", "quality": 20, "sockets": 1,
                            "mods": [lvl_mod, "78% increased Spell Damage", "16% increased Cast Speed", "34% increased Mana Regeneration Rate"],
                        },
                    },
                    {
                        "label": f"Spell Dmg + Extra Dmg + Crit ({st})",
                        "op": {
                            "op": "equip_item", "slot": slot, "base_name": b,
                            "item_name": f"Value {b} (Spell+Extra)", "quality": 20, "sockets": 1,
                            "mods": ["92% increased Spell Damage", "Gain 24% of Damage as Extra Lightning Damage", "22% increased Spell Critical Hit Chance", "+85 to maximum Mana"],
                        },
                    },
                    {
                        "label": f"Spell Skills + Crit Multi + Mana ({st})",
                        "op": {
                            "op": "equip_item", "slot": slot, "base_name": b,
                            "item_name": f"Value {b} (Skills+Crit)", "quality": 20, "sockets": 1,
                            "mods": [lvl_mod, "+24% to Critical Spell Damage Bonus", "14% increased Cast Speed", "+90 to maximum Mana"],
                        },
                    },
                ]
            )
        elif sl == "weapon 1":
            b = base_name or "Striking Quarterstaff"
            phys_pct = "105% increased Physical Damage" if st == "budget" else ("128% increased Physical Damage" if st == "comfort" else "152% increased Physical Damage")
            alts.extend(
                [
                    {
                        "label": f"Balanced Phys + Attack Speed ({st})",
                        "op": {
                            "op": "equip_item", "slot": slot, "base_name": b,
                            "item_name": f"Value {b} (Phys+AS)", "quality": 20, "sockets": 2,
                            "runes": ["Iron Rune", "Iron Rune"],
                            "mods": [phys_pct, "Adds 26 to 48 Physical Damage", "15% increased Attack Speed", "+2.2% to Critical Hit Chance"],
                        },
                    },
                    {
                        "label": f"Hybrid Ele + Crit Weapon ({st})",
                        "op": {
                            "op": "equip_item", "slot": slot, "base_name": b,
                            "item_name": f"Value {b} (Ele+Crit)", "quality": 20, "sockets": 2,
                            "runes": ["Iron Rune", "Iron Rune"],
                            "mods": ["112% increased Physical Damage", "Adds 24 to 52 Cold Damage", "Adds 16 to 58 Lightning Damage", "+2.6% to Critical Hit Chance"],
                        },
                    },
                ]
            )
        elif sl == "amulet":
            b = base_name or "Solar Amulet"
            sufs = hole_suffixes[:2] or [f"{res_roll} to all Elemental Resistances" if st == "endgame" else "+12% to all Elemental Resistances", "34% increased Mana Regeneration Rate"]
            alts.extend(
                [
                    {
                        "label": f"Amulet Spirit + Life + Res ({st})",
                        "op": {
                            "op": "equip_item", "slot": slot, "base_name": b,
                            "item_name": f"Value {b} (Spirit+Res)",
                            "mods": ["+30 to Spirit", life_roll, *sufs[:2]],
                        },
                    },
                    {
                        "label": f"Amulet Skill + Life + Res ({st})",
                        "op": {
                            "op": "equip_item", "slot": slot, "base_name": b,
                            "item_name": f"Value {b} (Skill+Res)",
                            "mods": ["+2 to Level of all Spell Skills" if is_caster else "+2 to Level of all Melee Skills", life_roll, *sufs[:2]],
                        },
                    },
                ]
            )
        else:
            b = base_name or {
                "body armour": "Austere Garb",
                "helmet": "Grinning Mask",
                "gloves": "Secured Wraps",
                "boots": "Daggerfoot Shoes",
                "ring 1": "Prismatic Ring",
                "ring 2": "Amethyst Ring",
                "belt": "Fine Belt",
            }.get(sl, "Prismatic Ring")
            core_mods = [life_roll]
            if sl in {"body armour", "helmet", "boots"}:
                core_mods.extend([es_pct, es_flat])
            if sl == "boots":
                core_mods.insert(0, "25% increased Movement Speed" if st == "budget" else "30% increased Movement Speed")
            sufs = hole_suffixes[:2] if hole_suffixes else [f"{res_roll} to Fire Resistance", f"{res_roll} to Cold Resistance"]
            alts.append(
                {
                    "label": f"Hole-Patch Rare {slot} ({st})",
                    "op": {
                        "op": "equip_item", "slot": slot, "base_name": b,
                        "item_name": f"Value {b}", "quality": 20 if sl in {"body armour", "helmet", "gloves", "boots"} else 0,
                        "mods": (core_mods + sufs)[:5],
                    },
                }
            )
        return alts

    def discover_mechanic_uniques(
        self,
        *,
        archetype_keywords: list[str],
        stage: str,
        league: str,
        max_unique_div: float,
        exclude_names: set[str] | None = None,
        limit: int = 5,
    ) -> list[dict[str, Any]]:
        """Rank obtainable uniques for Stage 4a UNIQUE_GEAR: mechanic/synergy/defense-first, low resist weight, within budget."""
        adv = UniqueAdvisor(self.valuator.db_path)
        excluded = set(self.tested_uniques) | {n.lower() for n in (exclude_names or set())}
        rewards = self.valuator.weights.tradeoff_rewards()
        mech_w = float(rewards.get("unique_mechanic_weight", 1.35))
        res_w = float(rewards.get("unique_resist_weight", 0.25))

        pool: dict[str, dict[str, Any]] = {}
        for focus in ("offense_synergy", "defense", "spirit", "comfort"):
            res = adv.find_candidates(
                focus=focus,
                keywords=archetype_keywords[:2] if focus == "offense_synergy" and archetype_keywords else None,
                only_obtainable=True,
                include_generated=False,
                exclude_names=excluded,
                limit=8,
            )
            for c in res.get("candidates") or []:
                pool.setdefault(c["name"].lower(), c)

        ranked: list[dict[str, Any]] = []
        for c in pool.values():
            val = self.valuator.valuate_unique_item(
                {"name": c["name"], "slot": c["slot"], "rarity": "UNIQUE"},
                stage=stage,
                league=league,
            )
            if val.estimated_divines > max_unique_div:
                continue
            # Emphasize build-changing mechanics & non-standard defense/DPS combos; downweight basic resistances
            mods_blob = " ".join(c.get("key_mods") or []).lower()
            mechanic_bonus = 0.0
            for kw in ("converted", "as extra", "taken as", "ignores", "lucky", "trigger", "spirit", "charge", "shatter", "explode", "more "):
                if kw in mods_blob:
                    mechanic_bonus += 2.2 * mech_w
            res_only_penalty = 0.0
            if "resistance" in mods_blob and mechanic_bonus == 0.0:
                res_only_penalty = 2.0 * (1.0 - res_w)

            affordability = 1.0 / (0.35 + val.estimated_divines)
            combo_rank = (float(c["score"]) * mech_w + mechanic_bonus - res_only_penalty) * (1.0 + 0.35 * affordability)
            ranked.append(
                {
                    **c,
                    "estimated_divines": val.estimated_divines,
                    "price_weight": val.price_weight,
                    "price_source": val.price_source,
                    "mechanic_rank": round(combo_rank, 3),
                }
            )
        ranked.sort(key=lambda r: (-r["mechanic_rank"], r["estimated_divines"]))
        return ranked[:limit]

    def record_discovery_to_qdrant(
        self,
        *,
        item_kind: str,
        slot: str,
        base_category: str,
        stage_preset: str,
        archetype: str,
        league: str,
        affix_tags: list[str],
        mod_lines: list[str],
        unique_name: str,
        estimated_divines: float,
        price_source: str,
        delta_dps_pct: float,
        delta_ehp_pct: float,
        pob2_commit: str = "",
        notes: str = "",
    ) -> None:
        if self.knowledge_store is None:
            return
        try:
            cid = hashlib.sha1(
                f"{item_kind}:{slot}:{unique_name or '+'.join(sorted(affix_tags))}:{stage_preset}".encode("utf-8")
            ).hexdigest()[:12]
            val_per_div = (max(0.0, delta_dps_pct) + max(0.0, delta_ehp_pct)) / max(estimated_divines, 0.1)
            rec = GearComboRecord(
                combo_id=f"{item_kind}:{slot.lower().replace(' ', '_')}:{cid}",
                item_kind=item_kind,
                slot=slot,
                base_category=base_category,
                stage_preset=stage_preset,
                archetype=archetype,
                league=league,
                affix_tags=affix_tags,
                mod_lines=mod_lines,
                unique_name=unique_name,
                estimated_divines=estimated_divines,
                price_weight=self.valuator.weights.divines_to_price_weight(estimated_divines),
                price_source=price_source,
                delta_dps_pct=delta_dps_pct,
                delta_ehp_pct=delta_ehp_pct,
                value_per_divine=round(val_per_div, 3),
                pob2_commit=pob2_commit,
                notes=notes,
            )
            self.knowledge_store.upsert_gear_combo(rec)
        except Exception:
            pass
