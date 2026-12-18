"""Typed models for PoE2 economy pricing, continuous price weights, combo valuation, and rate limits."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class CurrencyRates:
    """Normalized currency exchange rates for a league (units per 1 Divine Orb)."""

    league: str
    per_divine: dict[str, float] = field(default_factory=dict)
    source: str = "baseline"
    updated_at: str = ""

    def to_divines(self, amount: float, currency: str) -> float:
        cur = currency.strip().lower()
        if cur in {"div", "divine", "divine orb", "divines"}:
            return float(amount)
        aliases = {
            "ex": "exalted orb",
            "exalt": "exalted orb",
            "exalted": "exalted orb",
            "c": "chaos orb",
            "chaos": "chaos orb",
            "alch": "orb of alchemy",
            "alchemy": "orb of alchemy",
            "regal": "regal orb",
            "vaal": "vaal orb",
            "mirror": "mirror of kalandra",
        }
        norm = aliases.get(cur, cur)
        for name, rate in self.per_divine.items():
            if name.lower() == norm and rate > 0:
                return float(amount) / float(rate)
        # Safe fallback if unknown currency
        return float(amount) / 180.0

    def from_divines(self, divines: float) -> dict[str, float]:
        ex_rate = self.per_divine.get("Exalted Orb", 180.0)
        ch_rate = self.per_divine.get("Chaos Orb", 45.0)
        return {
            "divine_value": round(float(divines), 4),
            "exalt_value": round(float(divines) * ex_rate, 2),
            "chaos_value": round(float(divines) * ch_rate, 2),
        }


@dataclass
class UniquePriceEntry:
    """Current price and continuous price_weight record for an obtainable unique item."""

    entity_id: str
    name: str
    slot: str
    league: str
    divine_value: float
    exalt_value: float = 0.0
    chaos_value: float = 0.0
    price_weight: float = 0.0
    listing_count: int = 0
    price_tier: str = "budget"  # budget | comfort | mid | high | chase_meta
    base_weight_pct: float = 10.0
    trend_7d_pct: float = 0.0
    manual_override_div: float | None = None
    confidence: float = 0.5
    source: str = "baseline"
    updated_at: str = ""

    @property
    def effective_divines(self) -> float:
        if self.manual_override_div is not None and self.manual_override_div >= 0:
            return float(self.manual_override_div)
        return float(self.divine_value)

    def to_dict(self) -> dict[str, Any]:
        return {
            "entity_id": self.entity_id,
            "name": self.name,
            "slot": self.slot,
            "league": self.league,
            "divine_value": round(self.effective_divines, 4),
            "exalt_value": round(self.exalt_value, 2),
            "chaos_value": round(self.chaos_value, 2),
            "price_weight": round(self.price_weight, 4),
            "listing_count": self.listing_count,
            "price_tier": self.price_tier,
            "base_weight_pct": round(self.base_weight_pct, 2),
            "trend_7d_pct": round(self.trend_7d_pct, 2),
            "manual_override_div": self.manual_override_div,
            "confidence": round(self.confidence, 2),
            "source": self.source,
            "updated_at": self.updated_at,
        }


@dataclass
class AffixComboMatch:
    """Matched 2-mod or 3-mod expensive affix combination on a rare item."""

    combo_id: str
    label: str
    arity: int
    multiplier: float
    min_divines: float
    forbidden_for_stage: bool
    matched_tags: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "combo_id": self.combo_id,
            "label": self.label,
            "arity": self.arity,
            "multiplier": self.multiplier,
            "min_divines": self.min_divines,
            "forbidden_for_stage": self.forbidden_for_stage,
            "matched_tags": self.matched_tags,
        }


@dataclass
class ItemValuation:
    """Full price, continuous price_weight, rarity, and combo valuation for one equipped item."""

    slot: str
    name: str
    rarity: str
    estimated_divines: float
    price_weight: float
    price_source: str  # poeninja | poe2scout | trade2_live | sqlite_cache | qdrant_similar | analytical | manual_override
    confidence: float = 0.5
    scarcity_score: float = 0.0
    expected_rolls: int = 1
    affix_tags: list[str] = field(default_factory=list)
    matched_combos: list[AffixComboMatch] = field(default_factory=list)
    forbidden_combos: list[AffixComboMatch] = field(default_factory=list)
    over_slot_budget: bool = False
    slot_budget_divines: float = 0.0
    similar_hint: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "slot": self.slot,
            "name": self.name,
            "rarity": self.rarity,
            "estimated_divines": round(self.estimated_divines, 4),
            "price_weight": round(self.price_weight, 4),
            "price_source": self.price_source,
            "confidence": round(self.confidence, 2),
            "scarcity_score": round(self.scarcity_score, 2),
            "expected_rolls": self.expected_rolls,
            "affix_tags": self.affix_tags,
            "matched_combos": [c.to_dict() for c in self.matched_combos],
            "forbidden_combos": [c.to_dict() for c in self.forbidden_combos],
            "over_slot_budget": self.over_slot_budget,
            "slot_budget_divines": round(self.slot_budget_divines, 2),
            "similar_hint": self.similar_hint,
        }


@dataclass
class BuildEconomyAudit:
    """Aggregated build budget, continuous price weight, and cheap-combo reward audit."""

    stage: str
    league: str
    estimated_total_divines: float
    total_price_weight: float
    budget_cap_divines: float
    budget_utilization_pct: float
    economy_score: float  # 0..100
    over_budget_slots: list[dict[str, Any]] = field(default_factory=list)
    over_budget_uniques: list[dict[str, Any]] = field(default_factory=list)
    forbidden_combo_slots: list[dict[str, Any]] = field(default_factory=list)
    item_valuations: list[ItemValuation] = field(default_factory=list)
    cheap_combo_count: int = 0
    cheap_combo_reward: float = 0.0

    def to_compact_dict(self) -> dict[str, Any]:
        return {
            "stage": self.stage,
            "league": self.league,
            "estimated_total_divines": round(self.estimated_total_divines, 3),
            "total_price_weight": round(self.total_price_weight, 3),
            "budget_cap_divines": round(self.budget_cap_divines, 2),
            "budget_utilization_pct": round(self.budget_utilization_pct, 1),
            "economy_score": round(self.economy_score, 1),
            "over_budget_slots": self.over_budget_slots,
            "over_budget_uniques": self.over_budget_uniques,
            "forbidden_combo_slots": self.forbidden_combo_slots,
            "cheap_combo_count": self.cheap_combo_count,
            "cheap_combo_reward": round(self.cheap_combo_reward, 2),
            "per_slot": [
                {
                    "slot": iv.slot,
                    "name": iv.name,
                    "rarity": iv.rarity,
                    "divines": round(iv.estimated_divines, 3),
                    "price_weight": round(iv.price_weight, 3),
                    "source": iv.price_source,
                    "over_budget": iv.over_slot_budget,
                    "forbidden_combos": [c.combo_id for c in iv.forbidden_combos],
                }
                for iv in self.item_valuations
            ],
        }
