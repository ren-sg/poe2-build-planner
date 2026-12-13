"""Realistic PoE2 rare gear, jewel, and crafting validator backed by SQLite ModItem/ModJewel tiers.

Prevents unrealistic "mirror-tier 6xT1 max-roll" rare items in build synthesis by enforcing
stage-appropriate affix counts, Prefix/Suffix caps (<=3P/<=3S on gear, <=2P/<=2S on jewels),
tier ceilings, and mid-tier roll percentiles across Budget -> Comfort Breakpoint -> Optimal Endgame.
"""

from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

from poe2_workbench.config import Settings

NUM_RANGE_RE = re.compile(r"\((\d+(?:\.\d+)?)\s*-\s*(\d+(?:\.\d+)?)\)")
SINGLE_NUM_RE = re.compile(r"(?<![A-Za-z])(\d+(?:\.\d+)?)")

# Stage realism budgets (first-principles achievable trade/craft compromises)
STAGE_GEAR_BUDGETS: dict[str, dict[str, Any]] = {
    "budget": {
        "label": "Budget (League-Start / Early Maps)",
        "target_affixes": (3, 4),
        "max_affixes": 4,
        "max_t1_per_item": 0,
        "max_t2_per_item": 1,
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

# Map PoB2 equipped slot labels to PoE2 ModItem weight_key tokens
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

RUNE_SOCKETABLE_SLOTS = {"Weapon 1", "Body Armour", "Helmet", "Gloves", "Boots"}


def _normalize_template(line: str) -> str:
    """Replace numeric ranges `(10-20)` and numbers `42` with `#` for canonical matching."""
    s = NUM_RANGE_RE.sub("#", line.strip())
    s = SINGLE_NUM_RE.sub("#", s)
    return re.sub(r"\s+", " ", s).strip().lower()


def _extract_ranges(line: str) -> list[tuple[float, float]]:
    """Extract ordered (min, max) pairs for every numeric token in a mod template line."""
    out: list[tuple[float, float]] = []
    pos = 0
    for m in NUM_RANGE_RE.finditer(line):
        # Capture any standalone numbers before this range
        prefix = line[pos : m.start()]
        for sm in SINGLE_NUM_RE.finditer(prefix):
            v = float(sm.group(1))
            out.append((v, v))
        lo, hi = float(m.group(1)), float(m.group(2))
        out.append((min(lo, hi), max(lo, hi)))
        pos = m.end()
    tail = line[pos:]
    for sm in SINGLE_NUM_RE.finditer(tail):
        v = float(sm.group(1))
        out.append((v, v))
    return out


def _extract_values(line: str) -> list[float]:
    return [float(m.group(1)) for m in SINGLE_NUM_RE.finditer(line)]


@dataclass(frozen=True)
class AffixTier:
    mod_id: str
    affix_group: str
    affix_type: str  # Prefix | Suffix | Unknown
    category: str  # Item | Jewel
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
            """
            SELECT name, slot, summary_mods, data_json
            FROM entities
            WHERE entity_type = 'affix' AND slot IN ('Item', 'Jewel')
            """
        ).fetchall()
        con.close()

        # Group single-line mods by (category, template, affix_type) to compute real tier ranks
        grouped: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
        for _name, slot, summary_mods, data_json in rows:
            if not summary_mods:
                continue
            try:
                data = json.loads(data_json or "{}")
            except json.JSONDecodeError:
                data = {}
            mod_id = str(data.get("mod_id") or "")
            # Exclude Essence/Influence/Desecrated/Abyss special pools from standard tier ranking when base tiers exist
            is_special = any(tok in mod_id.lower() for tok in ("essence", "influence", "abyss", "desecrat", "delirium"))
            affix_group = str(data.get("affix_group") or "")
            affix_type = str(data.get("affix_type") or "Unknown")
            level = int(data.get("level") or 1)
            wkeys = frozenset(str(k).lower() for k in (data.get("weight_keys") or []))

            lines = [ln.strip() for ln in str(summary_mods).splitlines() if ln.strip()]
            if not lines:
                continue
            # Index each line (single-line mods are primary; hybrid multi-line mods keep their full lines too)
            for ln in lines:
                ranges = tuple(_extract_ranges(ln))
                if not ranges:
                    continue
                tmpl = _normalize_template(ln)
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
            # Prefer non-hybrid, non-special entries for clean tier ranking if available
            regular = [e for e in entries if not e["is_special"] and not e["is_hybrid"]]
            pool = regular if regular else entries
            # Deduplicate identical (level, ranges) tiers across weapon/armour sub-pools by keeping highest max
            pool_sorted = sorted(
                pool,
                key=lambda e: (sum(hi for _, hi in e["ranges"]), e["level"]),
                reverse=True,
            )
            # Assign distinct tier ranks per distinct numeric max band
            distinct_bands: list[tuple[tuple[float, float], ...]] = []
            for e in pool_sorted:
                if e["ranges"] not in distinct_bands:
                    distinct_bands.append(e["ranges"])
            total_tiers = max(1, len(distinct_bands))
            band_to_rank = {band: idx + 1 for idx, band in enumerate(distinct_bands)}

            for e in pool_sorted:
                rank = band_to_rank[e["ranges"]]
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
                    tier_rank=rank,
                    total_tiers=total_tiers,
                )
                self.by_template.setdefault(tmpl, []).append(tier)
                self.all_tiers.append(tier)

    def match_mod_line(self, line: str, slot: str | None = None, is_jewel: bool = False) -> dict[str, Any]:
        """Match a concrete explicit mod line to its SQLite PoE2 affix tier and roll percentile."""
        tmpl = _normalize_template(line)
        vals = _extract_values(line)
        candidates = self.by_template.get(tmpl, [])
        if not candidates:
            return {
                "line": line,
                "matched": False,
                "affix_type": "Unknown",
                "tier_rank": None,
                "total_tiers": None,
                "roll_pct": None,
            }

        target_cat = "Jewel" if is_jewel else "Item"
        cat_cands = [c for c in candidates if c.category == target_cat] or candidates

        # Filter by slot weight hints when available
        slot_hints = SLOT_TO_WEIGHT_HINTS.get((slot or "").lower(), set())
        if slot_hints:
            slot_cands = [c for c in cat_cands if c.weight_keys & slot_hints]
            if slot_cands:
                cat_cands = slot_cands

        # Find exact containing tier first; otherwise closest tier (detecting over-rolls)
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
                # Prefer the tighter/better-fitting tier (lowest tier_rank if ambiguous? No, lowest dist=0, prefer lower level/more conservative tier)
                if best_dist > 0 or (best_tier is not None and cand.tier_rank > best_tier.tier_rank):
                    best_tier = cand
                    best_roll_pct = avg_pct
                    best_dist = 0.0
            elif best_dist > 0 and dist < best_dist:
                best_tier = cand
                best_roll_pct = avg_pct
                best_dist = dist

        if best_tier is None:
            best_tier = cat_cands[0]
            best_roll_pct = 0.5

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
        """Suggest realistic SQLite-backed mod lines for a given stat query and progression stage."""
        budget = STAGE_GEAR_BUDGETS.get(stage.lower(), STAGE_GEAR_BUDGETS["comfort"])
        lo_tier, hi_tier = budget["target_tier_range"]
        lo_pct, hi_pct = budget["roll_pct_range"]
        mid_pct = (lo_pct + hi_pct) / 2.0
        q = query.strip().lower()
        target_cat = "Jewel" if is_jewel else "Item"
        slot_hints = SLOT_TO_WEIGHT_HINTS.get((slot or "").lower(), set())

        seen_keys: set[tuple[str, str]] = set()
        results: list[dict[str, Any]] = []

        # Group matching templates by (template, affix_group) and prefer rich multi-tier standard affixes first
        matching_by_key: dict[tuple[str, str], list[AffixTier]] = {}
        for t in self.all_tiers:
            if t.category != target_cat:
                continue
            if slot_hints and t.weight_keys and not (t.weight_keys & slot_hints) and "default" not in t.weight_keys:
                continue
            if q in t.line.lower() or q in t.affix_group.lower():
                matching_by_key.setdefault((t.template, t.affix_group), []).append(t)

        ordered_groups = sorted(
            matching_by_key.items(),
            key=lambda kv: (kv[1][0].total_tiers, max(x.level for x in kv[1])),
            reverse=True,
        )
        for key, tiers in ordered_groups:
            if key in seen_keys:
                continue
            seen_keys.add(key)
            # Pick tier closest to target stage tier band
            target_rank = max(1, min(tiers[0].total_tiers, (lo_tier + hi_tier) // 2))
            chosen = min(tiers, key=lambda t: (abs(t.tier_rank - target_rank), t.tier_rank))
            rendered = _render_mid_roll(chosen.line, mid_pct)
            results.append(
                {
                    "suggested_mod": rendered,
                    "tier_template": chosen.line,
                    "affix_type": chosen.affix_type,
                    "affix_group": chosen.affix_group,
                    "tier": f"T{chosen.tier_rank}/{chosen.total_tiers}",
                    "ilvl": chosen.level,
                    "roll_pct": round(mid_pct, 2),
                }
            )
            if len(results) >= limit:
                break
        return results


def _render_mid_roll(template_line: str, pct: float) -> str:
    """Replace `(lo-hi)` ranges in a PoB2 mod line with a realistic integer/float roll at `pct`."""

    def _repl(match: re.Match[str]) -> str:
        lo_s, hi_s = match.group(1), match.group(2)
        lo, hi = float(lo_s), float(hi_s)
        val = lo + (hi - lo) * pct
        if "." in lo_s or "." in hi_s:
            return f"{val:.1f}"
        return str(int(round(val)))

    return NUM_RANGE_RE.sub(_repl, template_line)


@lru_cache(maxsize=4)
def get_affix_catalog(db_path_str: str) -> AffixCatalog:
    return AffixCatalog(Path(db_path_str))


def _resolve_db_path(db_path: Path | None) -> Path:
    if db_path is not None:
        return db_path
    return Settings().sqlite_path


def audit_item_realism(
    item: dict[str, Any],
    stage: str = "comfort",
    db_path: Path | None = None,
) -> dict[str, Any]:
    """Audit a single equipped item or jewel for PoE2 affix realism and crafting completeness."""
    stage_key = stage.lower() if stage.lower() in STAGE_GEAR_BUDGETS else "comfort"
    budget = STAGE_GEAR_BUDGETS[stage_key]
    slot = str(item.get("slot") or "")
    rarity = str(item.get("rarity") or "RARE").upper()
    is_jewel = slot.startswith("Jewel:") or "jewel" in slot.lower()
    is_flask_or_charm = slot.startswith(("Flask", "Charm"))

    violations: list[str] = []
    suggestions: list[str] = []
    score = 100

    # Uniques: don't penalize affix counts, only check socketables / anoint
    if rarity in {"UNIQUE", "RELIC"}:
        if slot == "Amulet" and budget["expect_anoint"] and not item.get("anoint"):
            suggestions.append(f"{slot} ({item.get('name')}): missing Anoint for {stage_key} stage")
            score -= 5
        if slot in RUNE_SOCKETABLE_SLOTS and budget["expect_runes"] and not item.get("runes"):
            suggestions.append(f"{slot} ({item.get('name')}): no Runes/Soul Cores socketed")
            score -= 5
        return {
            "slot": slot,
            "name": item.get("name", ""),
            "rarity": rarity,
            "status": "unique",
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

    catalog = get_affix_catalog(str(_resolve_db_path(db_path)))
    explicits: list[str] = list(item.get("explicit_mods") or [])
    matched_mods = [catalog.match_mod_line(ln, slot=slot, is_jewel=is_jewel) for ln in explicits]

    prefixes = sum(1 for m in matched_mods if m["affix_type"] == "Prefix")
    suffixes = sum(1 for m in matched_mods if m["affix_type"] == "Suffix")
    t1_count = sum(1 for m in matched_mods if m["matched"] and m["tier_rank"] == 1 and (m["total_tiers"] or 1) >= 3)
    t2_count = sum(1 for m in matched_mods if m["matched"] and m["tier_rank"] == 2 and (m["total_tiers"] or 1) >= 3)
    over_rolled = [m for m in matched_mods if m.get("over_rolled")]
    roll_pcts = [float(m["roll_pct"]) for m in matched_mods if m["matched"] and m["roll_pct"] is not None]
    avg_roll_pct = round(sum(roll_pcts) / len(roll_pcts), 3) if roll_pcts else None

    # 1. Hard PoE2 mechanical limits
    max_p = 2 if is_jewel else 3
    max_s = 2 if is_jewel else 3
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

    # 2. Stage affix count & T1 mirror-gear guards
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
        violations.append(
            f"{slot}: {t1_count}x T1 + {t2_count}x T2 is too high-end for {stage_key} stage"
        )
        score -= 12
    if avg_roll_pct is not None and len(roll_pcts) >= 3 and avg_roll_pct > budget["max_avg_roll_pct"]:
        violations.append(
            f"{slot}: average roll percentile {int(avg_roll_pct * 100)}% exceeds {stage_key} realistic ceiling ({int(budget['max_avg_roll_pct'] * 100)}%)"
        )
        score -= 15

    # 3. PoE2 crafting ergonomics (Runes, Anoint, Quality)
    if not is_jewel:
        if slot == "Amulet" and budget["expect_anoint"] and not item.get("anoint"):
            suggestions.append(f"Amulet: missing Distilled Emotion Anoint for {stage_key} stage")
            score -= 5
        if slot in RUNE_SOCKETABLE_SLOTS and budget["expect_runes"] and not item.get("runes"):
            suggestions.append(f"{slot}: no Runes/Soul Cores socketed (free power/resists left on table)")
            score -= 4
        if slot in {"Weapon 1", "Body Armour"} and stage_key in {"comfort", "endgame"} and int(item.get("quality") or 0) < 15:
            suggestions.append(f"{slot}: Quality is {item.get('quality', 0)}% (consider 20% via Whetstone/Scrap)")

    score = max(0, min(100, score))
    if score >= 85 and not violations:
        status = "realistic"
    elif score >= 60:
        status = "optimistic"
    else:
        status = "unrealistic_mirror"

    return {
        "slot": slot,
        "name": item.get("name", ""),
        "rarity": rarity,
        "explicit_count": len(explicits),
        "prefixes": prefixes,
        "suffixes": suffixes,
        "t1_count": t1_count,
        "t2_count": t2_count,
        "avg_roll_pct": avg_roll_pct,
        "status": status,
        "realism_score": score,
        "violations": violations,
        "suggestions": suggestions,
    }


def audit_build_gear_realism(
    extracted_patterns: dict[str, Any],
    stage: str = "comfort",
    db_path: Path | None = None,
) -> dict[str, Any]:
    """Audit all equipped items, jewels, flasks, charms, runes, and anoints in a build."""
    stage_key = stage.lower() if stage.lower() in STAGE_GEAR_BUDGETS else "comfort"
    budget = STAGE_GEAR_BUDGETS[stage_key]
    items = list(extracted_patterns.get("items") or [])
    jewels = list(extracted_patterns.get("jewels") or [])

    item_audits = [audit_item_realism(it, stage=stage_key, db_path=db_path) for it in items]
    jewel_audits = [audit_item_realism(jw, stage=stage_key, db_path=db_path) for jw in jewels]

    all_audits = item_audits + jewel_audits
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

    # Compact per-slot output (only list details for non-perfect or rare slots to save tokens)
    violations_all = [v for a in all_audits for v in a["violations"]]
    suggestions_all = [s for a in all_audits for s in a["suggestions"]]
    unrealistic_slots = [
        {
            "slot": a["slot"],
            "status": a["status"],
            "score": a["realism_score"],
            "explicit_count": a.get("explicit_count"),
            "t1_count": a.get("t1_count"),
            "avg_roll_pct": a.get("avg_roll_pct"),
            "violations": a["violations"],
        }
        for a in all_audits
        if a["violations"]
    ]

    overall_status = "realistic"
    if any(a["status"] == "unrealistic_mirror" for a in all_audits) or avg_score < 70:
        overall_status = "unrealistic_mirror"
    elif violations_all or avg_score < 85:
        overall_status = "optimistic"

    return {
        "stage": stage_key,
        "stage_label": budget["label"],
        "overall_status": overall_status,
        "realism_score": avg_score,
        "rare_items_checked": len(rare_audits),
        "uniques_equipped": len(extracted_patterns.get("uniques") or []),
        "jewels_socketed": len(jewels),
        "violation_count": len(violations_all),
        "flagged_slots": unrealistic_slots,
        "build_warnings": build_warnings,
        "suggestions": suggestions_all[:8],
    }


def suggest_realistic_affix_roll(
    query: str,
    stage: str = "comfort",
    slot: str | None = None,
    is_jewel: bool = False,
    limit: int = 8,
    db_path: Path | None = None,
) -> list[dict[str, Any]]:
    """Return concrete, realistic SQLite-backed PoE2 affix mod lines for a given stat and stage."""
    catalog = get_affix_catalog(str(_resolve_db_path(db_path)))
    return catalog.suggest_rolls(query=query, stage=stage, slot=slot, is_jewel=is_jewel, limit=limit)
