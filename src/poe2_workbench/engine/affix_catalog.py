"""PoE2 Item and Jewel affix tier catalog loaded from SQLite."""

from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

NUM_RANGE_RE = re.compile(r"\((\d+(?:\.\d+)?)\s*-\s*(\d+(?:\.\d+)?)\)")
SINGLE_NUM_RE = re.compile(r"(?<![A-Za-z])(\d+(?:\.\d+)?)")

STAGE_GEAR_BUDGETS: dict[str, dict[str, Any]] = {
    "budget": {
        "label": "Budget (League-Start / Early Maps)",
        "target_affixes": (3, 4),
        "max_affixes": 4,
        "max_t1_per_item": 0,
        "max_t2_per_item": 1,
        "max_chase_mods_per_item": 1,
        "max_chase_mods_weapon": 2,
        "allow_legacy_runes": False,
        "target_tier_range": (4, 6),
        "roll_pct_range": (0.35, 0.60),
        "max_avg_roll_pct": 0.72,
        "jewel_max_mods": 2,
        "expect_anoint": False,
        "expect_runes": True,
        "expect_flasks": True,
        "expect_charms": True,
    },
    "comfort": {
        "label": "Comfort Breakpoint (Mid-Budget T15+ / Pinnacle Entry)",
        "target_affixes": (4, 5),
        "max_affixes": 5,
        "max_t1_per_item": 1,
        "max_t2_per_item": 2,
        "max_chase_mods_per_item": 2,
        "max_chase_mods_weapon": 3,
        "allow_legacy_runes": False,
        "target_tier_range": (2, 4),
        "roll_pct_range": (0.45, 0.70),
        "max_avg_roll_pct": 0.80,
        "jewel_max_mods": 3,
        "expect_anoint": True,
        "expect_runes": True,
        "expect_flasks": True,
        "expect_charms": True,
    },
    "endgame": {
        "label": "Optimal Endgame (High-Investment Achievable Trade/Craft, No Mirror 6xT1)",
        "target_affixes": (5, 6),
        "max_affixes": 6,
        "max_t1_per_item": 2,
        "max_t2_per_item": 4,
        "max_chase_mods_per_item": 3,
        "max_chase_mods_weapon": 4,
        "allow_legacy_runes": True,
        "target_tier_range": (1, 3),
        "roll_pct_range": (0.55, 0.80),
        "max_avg_roll_pct": 0.86,
        "jewel_max_mods": 4,
        "expect_anoint": True,
        "expect_runes": True,
        "expect_flasks": True,
        "expect_charms": True,
    },
}

SLOT_TO_WEIGHT_HINTS: dict[str, set[str]] = {
    "weapon 1": {"weapon", "staff", "quarterstaff", "bow", "crossbow", "wand", "sceptre", "mace", "two_hand_weapon", "one_hand_weapon", "attack_staff"},
    "weapon 2": {"weapon", "shield", "quiver", "focus", "buckler", "one_hand_weapon"},
    "weapon 1 swap": {"weapon", "staff", "quarterstaff", "bow", "crossbow", "wand", "sceptre", "mace"},
    "weapon 2 swap": {"weapon", "shield", "quiver", "focus", "buckler"},
    "helmet": {"helmet", "armour"},
    "body armour": {"body_armour", "armour"},
    "gloves": {"gloves", "armour"},
    "boots": {"boots", "armour"},
    "amulet": {"amulet", "jewellery"},
    "ring 1": {"ring", "jewellery"},
    "ring 2": {"ring", "jewellery"},
    "belt": {"belt", "jewellery"},
}


def normalize_template(line: str) -> str:
    s = NUM_RANGE_RE.sub("#", line.strip())
    s = SINGLE_NUM_RE.sub("#", s)
    return re.sub(r"\s+", " ", s).strip().lower()


def extract_ranges(line: str) -> list[tuple[float, float]]:
    out: list[tuple[float, float]] = []
    pos = 0
    for m in NUM_RANGE_RE.finditer(line):
        prefix = line[pos : m.start()]
        for sm in SINGLE_NUM_RE.finditer(prefix):
            v = float(sm.group(1))
            out.append((v, v))
        lo, hi = float(m.group(1)), float(m.group(2))
        out.append((min(lo, hi), max(lo, hi)))
        pos = m.end()
    for sm in SINGLE_NUM_RE.finditer(line[pos:]):
        v = float(sm.group(1))
        out.append((v, v))
    return out


def extract_values(line: str) -> list[float]:
    return [float(m.group(1)) for m in SINGLE_NUM_RE.finditer(line)]


def render_mid_roll(template_line: str, pct: float) -> str:
    def _repl(match: re.Match[str]) -> str:
        lo_s, hi_s = match.group(1), match.group(2)
        lo, hi = float(lo_s), float(hi_s)
        val = lo + (hi - lo) * pct
        if "." in lo_s or "." in hi_s:
            return f"{val:.1f}"
        return str(int(round(val)))

    return NUM_RANGE_RE.sub(_repl, template_line)


@dataclass(frozen=True)
class AffixTier:
    mod_id: str
    affix_group: str
    affix_type: str
    category: str
    level: int
    line: str
    template: str
    ranges: tuple[tuple[float, float], ...]
    weight_keys: frozenset[str]
    tier_rank: int
    total_tiers: int


class AffixCatalog:
    """In-memory index of PoE2 Item and Jewel affix tiers from SQLite."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.by_template: dict[str, list[AffixTier]] = {}
        self.all_tiers: list[AffixTier] = []
        self._load()

    def _load(self) -> None:
        con = sqlite3.connect(str(self.db_path))
        rows = con.execute(
            "SELECT name, slot, summary_mods, data_json FROM entities WHERE entity_type = 'affix' AND slot IN ('Item', 'Jewel')"
        ).fetchall()
        con.close()

        grouped: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
        for _name, slot, summary_mods, data_json in rows:
            if not summary_mods:
                continue
            try:
                data = json.loads(data_json or "{}")
            except json.JSONDecodeError:
                data = {}
            mod_id = str(data.get("mod_id") or "")
            is_special = any(tok in mod_id.lower() for tok in ("essence", "influence", "abyss", "desecrat", "delirium"))
            affix_group = str(data.get("affix_group") or "")
            affix_type = str(data.get("affix_type") or "Unknown")
            level = int(data.get("level") or 1)
            wkeys = frozenset(str(k).lower() for k in (data.get("weight_keys") or []))

            lines = [ln.strip() for ln in str(summary_mods).splitlines() if ln.strip()]
            for ln in lines:
                ranges = tuple(extract_ranges(ln))
                if not ranges:
                    continue
                tmpl = normalize_template(ln)
                grouped.setdefault((str(slot), tmpl, affix_type), []).append(
                    {
                        "mod_id": mod_id,
                        "affix_group": affix_group,
                        "affix_type": affix_type,
                        "category": str(slot),
                        "level": level,
                        "line": ln,
                        "template": tmpl,
                        "ranges": ranges,
                        "weight_keys": wkeys,
                        "is_special": is_special,
                        "is_hybrid": len(lines) > 1,
                    }
                )

        for (_cat, tmpl, _atype), entries in grouped.items():
            regular = [e for e in entries if not e["is_special"] and not e["is_hybrid"]]
            pool = regular or entries
            pool_sorted = sorted(pool, key=lambda e: (sum(hi for _, hi in e["ranges"]), e["level"]), reverse=True)
            distinct_bands: list[tuple[tuple[float, float], ...]] = []
            for e in pool_sorted:
                if e["ranges"] not in distinct_bands:
                    distinct_bands.append(e["ranges"])
            total_tiers = max(1, len(distinct_bands))
            band_to_rank = {band: idx + 1 for idx, band in enumerate(distinct_bands)}

            for e in pool_sorted:
                tier = AffixTier(
                    mod_id=e["mod_id"],
                    affix_group=e["affix_group"],
                    affix_type=e["affix_type"],
                    category=e["category"],
                    level=e["level"],
                    line=e["line"],
                    template=tmpl,
                    ranges=e["ranges"],
                    weight_keys=e["weight_keys"],
                    tier_rank=band_to_rank[e["ranges"]],
                    total_tiers=total_tiers,
                )
                self.by_template.setdefault(tmpl, []).append(tier)
                self.all_tiers.append(tier)

    def match_mod_line(self, line: str, slot: str | None = None, is_jewel: bool = False) -> dict[str, Any]:
        tmpl = normalize_template(line)
        vals = extract_values(line)
        candidates = self.by_template.get(tmpl, [])
        if not candidates:
            return {
                "line": line, "matched": False, "affix_type": "Unknown",
                "tier_rank": None, "total_tiers": None, "roll_pct": None,
            }

        target_cat = "Jewel" if is_jewel else "Item"
        cat_cands = [c for c in candidates if c.category == target_cat] or candidates
        slot_hints = SLOT_TO_WEIGHT_HINTS.get((slot or "").lower(), set())
        if slot_hints:
            slot_cands = [c for c in cat_cands if c.weight_keys & slot_hints]
            if slot_cands:
                cat_cands = slot_cands

        best_tier: AffixTier | None = None
        best_roll_pct: float | None = None
        best_dist = float("inf")

        for cand in cat_cands:
            if len(cand.ranges) != len(vals):
                continue
            inside = True
            pcts: list[float] = []
            dist = 0.0
            for v, (lo, hi) in zip(vals, cand.ranges, strict=False):
                if v < lo:
                    inside = False
                    dist += lo - v
                    pcts.append(0.0)
                elif v > hi:
                    inside = False
                    dist += v - hi
                    pcts.append(1.0 + (v - hi) / max(hi, 1.0))
                else:
                    pcts.append(0.5 if hi == lo else (v - lo) / (hi - lo))
            avg_pct = sum(pcts) / len(pcts) if pcts else 0.5
            if inside:
                if best_dist > 0 or (best_tier is not None and cand.tier_rank > best_tier.tier_rank):
                    best_tier, best_roll_pct, best_dist = cand, avg_pct, 0.0
            elif best_dist > 0 and dist < best_dist:
                best_tier, best_roll_pct, best_dist = cand, avg_pct, dist

        if best_tier is None:
            best_tier, best_roll_pct = cat_cands[0], 0.5

        return {
            "line": line,
            "matched": True,
            "affix_group": best_tier.affix_group,
            "affix_type": best_tier.affix_type,
            "tier_rank": best_tier.tier_rank,
            "total_tiers": best_tier.total_tiers,
            "ilvl": best_tier.level,
            "roll_pct": round(float(best_roll_pct), 3) if best_roll_pct is not None else None,
            "tier_template": best_tier.line,
            "over_rolled": bool(best_roll_pct is not None and best_roll_pct > 1.01),
        }

    def suggest_rolls(
        self,
        query: str,
        stage: str = "comfort",
        slot: str | None = None,
        is_jewel: bool = False,
        limit: int = 8,
    ) -> list[dict[str, Any]]:
        budget = STAGE_GEAR_BUDGETS.get(stage.lower(), STAGE_GEAR_BUDGETS["comfort"])
        lo_tier, hi_tier = budget["target_tier_range"]
        lo_pct, hi_pct = budget["roll_pct_range"]
        mid_pct = (lo_pct + hi_pct) / 2.0
        q = query.strip().lower()
        target_cat = "Jewel" if is_jewel else "Item"
        slot_hints = SLOT_TO_WEIGHT_HINTS.get((slot or "").lower(), set())

        matching_by_key: dict[tuple[str, str], list[AffixTier]] = {}
        for t in self.all_tiers:
            if t.category != target_cat:
                continue
            if slot_hints and t.weight_keys and not (t.weight_keys & slot_hints) and "default" not in t.weight_keys:
                continue
            if q in t.line.lower() or q in t.affix_group.lower():
                matching_by_key.setdefault((t.template, t.affix_group), []).append(t)

        ordered = sorted(
            matching_by_key.items(),
            key=lambda kv: (kv[1][0].total_tiers, max(x.level for x in kv[1])),
            reverse=True,
        )
        results: list[dict[str, Any]] = []
        for _key, tiers in ordered[:limit]:
            target_rank = max(1, min(tiers[0].total_tiers, (lo_tier + hi_tier) // 2))
            chosen = min(tiers, key=lambda t: (abs(t.tier_rank - target_rank), t.tier_rank))
            results.append(
                {
                    "suggested_mod": render_mid_roll(chosen.line, mid_pct),
                    "tier_template": chosen.line,
                    "affix_type": chosen.affix_type,
                    "affix_group": chosen.affix_group,
                    "tier": f"T{chosen.tier_rank}/{chosen.total_tiers}",
                    "ilvl": chosen.level,
                    "roll_pct": round(mid_pct, 2),
                }
            )
        return results


@lru_cache(maxsize=4)
def get_affix_catalog(db_path_str: str) -> AffixCatalog:
    return AffixCatalog(Path(db_path_str))
