"""Unique item mechanics discovery & experimentation helper with current-league / non-legacy filtering."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

FOCUS_PROFILES: dict[str, list[tuple[str, float]]] = {
    "defense": [
        ("energy shield", 2.2), ("converted to energy shield", 3.2), ("taken as", 3.2),
        ("maximum all elemental resistances", 3.2), ("maximum fire resistance", 2.4),
        ("maximum cold resistance", 2.4), ("maximum lightning resistance", 2.4),
        ("chaos resistance", 2.5), ("chaos damage does not bypass", 3.4),
        ("block", 2.2), ("evasion", 1.8), ("armour", 1.8), ("deflect", 2.6),
        ("recouped", 2.5), ("guard", 2.4), ("ward", 2.4),
        ("from mana before life", 3.0), ("less damage taken", 3.0),
    ],
    "comfort": [
        ("movement speed", 3.0), ("shatter", 3.2), ("explode", 3.2), ("chilled", 1.6),
        ("area of effect", 2.6), ("mana on kill", 2.8), ("life on kill", 2.4),
        ("onslaught", 2.8), ("tailwind", 2.8), ("cannot be slowed", 3.0),
        ("presence", 2.0), ("flask", 1.8), ("charm", 2.2), ("skill speed", 2.4),
    ],
    "budget_enabler": [
        ("converted to", 2.6), ("shatter", 2.8), ("spirit", 2.5), ("energy shield", 2.0),
        ("all elemental resistances", 2.4), ("movement speed", 2.2), ("mana", 1.8),
        ("leech", 2.2), ("ignore", 2.6), ("extra ", 2.0),
    ],
    "spirit": [
        ("spirit", 3.6), ("reservation", 3.4), ("aura", 2.4),
        ("herald", 2.8), ("presence", 2.2), ("persistent", 2.6),
    ],
    "ailment_immunity": [
        ("cannot be frozen", 3.5), ("cannot be chilled", 3.0), ("cannot be shocked", 3.2),
        ("cannot be ignited", 3.0), ("cannot be stunned", 3.5), ("unaffected by", 3.2),
        ("avoid", 2.2), ("stun threshold", 2.6), ("ailment threshold", 2.6),
        ("freeze threshold", 2.6), ("bleed", 1.8), ("poison", 1.8),
    ],
    "offense_synergy": [
        ("ignores elemental resistances", 3.6), ("penetrates", 2.8), ("gain ", 2.2),
        ("as extra", 2.8), ("critical", 2.4), ("lucky", 3.0),
        ("power charge", 2.6), ("frenzy charge", 2.6), ("endurance charge", 2.4),
        ("exposure", 2.6), ("shock", 2.0), ("freeze", 2.0), ("more damage", 2.8),
    ],
}

CHASE_UNIQUE_NAMES = {
    "astramentis", "headhunter", "ingenuity", "kalandra's touch", "temporalis",
    "morior invictus", "dream fragments", "the adorned", "against the darkness",
    "controlled metamorphosis", "from nothing", "megalomaniac", "rite of passage",
}


class UniqueAdvisor:
    """Discovers and ranks obtainable, non-legacy PoE2 uniques by defense, comfort, budget, or synergy."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path

    @staticmethod
    def classify_roles(text_low: str) -> list[str]:
        roles: list[str] = []
        if any(k in text_low for k in ("energy shield", "taken as", "maximum ", "block", "armour", "evasion", "chaos resistance", "recouped", "cannot be frozen", "cannot be stunned")):
            roles.append("defense")
        if any(k in text_low for k in ("movement speed", "shatter", "explode", "area of effect", "onslaught", "mana on kill", "charm", "flask", "cannot be slowed")):
            roles.append("comfort")
        if any(k in text_low for k in ("spirit", "reservation", "herald", "presence")):
            roles.append("spirit")
        if any(k in text_low for k in ("critical", "as extra", "ignores", "penetrates", "more damage", "charge", "attack speed", "cast speed")):
            roles.append("offense")
        return roles or ["utility"]

    @staticmethod
    def infer_tier_hint(name: str, level_req: int, roles: list[str]) -> str:
        if name.lower() in CHASE_UNIQUE_NAMES:
            return "endgame_chase"
        if level_req <= 36:
            return "budget_utility"
        if "defense" in roles or "comfort" in roles:
            return "comfort_enabler"
        return "mid_to_endgame"

    def find_candidates(
        self,
        *,
        focus: str = "defense",
        slot: str | None = None,
        keywords: list[str] | None = None,
        include_unsupported: bool = True,
        include_generated: bool = False,
        only_obtainable: bool = True,
        league: str | None = None,
        max_level_req: int | None = None,
        max_divines: float | None = None,
        mechanic_first: bool = True,
        exclude_names: set[str] | None = None,
        limit: int = 12,
    ) -> dict[str, Any]:
        con = sqlite3.connect(str(self.db_path))
        con.row_factory = sqlite3.Row
        cols = {row[1] for row in con.execute("PRAGMA table_info(entities)").fetchall()}
        has_obt_col = "is_obtainable" in cols
        has_league_col = "league" in cols

        select_extra = ""
        if has_obt_col:
            select_extra += ", is_obtainable"
        if has_league_col:
            select_extra += ", league"

        sql = f"""
            SELECT id, name, slot, base_name, summary_mods, support_status,
                   supported_mod_count, partial_mod_count, unsupported_mod_count, data_json{select_extra}
            FROM entities
            WHERE entity_type = 'unique'
        """
        params: list[Any] = []
        if only_obtainable and has_obt_col:
            sql += " AND is_obtainable = 1"
        if league and has_league_col:
            sql += " AND (league = '' OR lower(league) = lower(?))"
            params.append(league.strip())
        if slot:
            sql += " AND lower(slot) LIKE ?"
            params.append(f"%{slot.strip().lower()}%")
        elif not include_generated:
            sql += " AND lower(slot) != 'generated'"
        if not include_unsupported:
            sql += " AND support_status != 'UNSUPPORTED_EXPLICIT'"

        rows = con.execute(sql, params).fetchall()
        # Load cached unique prices (if table exists in SQLite v4) for price-aware ranking
        price_by_name: dict[str, dict[str, Any]] = {}
        try:
            tbl_ok = con.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='unique_prices_current'"
            ).fetchone()
            if tbl_ok:
                p_rows = con.execute(
                    "SELECT name, COALESCE(manual_override_div, divine_value) AS div_v, price_weight, price_tier, source FROM unique_prices_current"
                ).fetchall()
                for pr in p_rows:
                    price_by_name[str(pr[0]).lower()] = {
                        "divine_value": float(pr[1] or 0.0),
                        "price_weight": float(pr[2] or 0.0),
                        "price_tier": str(pr[3] or "budget"),
                        "price_source": str(pr[4] or "baseline"),
                    }
        except sqlite3.Error:
            pass
        con.close()

        focus_key = focus.strip().lower()
        patterns = FOCUS_PROFILES.get(focus_key, [])
        extra_kws = [k.strip().lower() for k in (keywords or []) if k.strip()]
        if not patterns and focus_key:
            extra_kws.append(focus_key)
        excluded_low = {n.lower() for n in (exclude_names or set())}

        candidates: list[dict[str, Any]] = []
        for r in rows:
            name = str(r["name"])
            if name.lower() in excluded_low:
                continue
            try:
                data = json.loads(r["data_json"] or "{}")
            except json.JSONDecodeError:
                data = {}
            is_obt = bool(r["is_obtainable"]) if has_obt_col else bool(data.get("is_obtainable", True))
            if only_obtainable and not is_obt:
                continue

            lvl_req = int(data.get("level_req") or data.get("level") or (data.get("requirements") or {}).get("level") or 0)
            if max_level_req is not None and lvl_req > max_level_req:
                continue

            summary = str(r["summary_mods"] or "")
            text_low = f"{name}\n{r['base_name']}\n{summary}".lower()
            kw_hits = [kw for kw in extra_kws if kw in text_low]
            if extra_kws and not kw_hits:
                continue

            score = 0.0
            matched_signals: list[str] = []
            for kw in kw_hits:
                score += 5.0
                matched_signals.append(kw)
            for kw, weight in patterns:
                if kw in text_low:
                    score += weight
                    if kw not in matched_signals:
                        matched_signals.append(kw)

            if score <= 0:
                continue

            roles = self.classify_roles(text_low)
            tier_hint = self.infer_tier_hint(name, lvl_req, roles)
            p_info = price_by_name.get(name.lower())
            est_div = p_info["divine_value"] if p_info else (25.0 if tier_hint == "endgame_chase" else 0.5)
            p_weight = p_info["price_weight"] if p_info else round(est_div, 4)
            if max_divines is not None and est_div > max_divines:
                continue

            if mechanic_first:
                # Prioritize mechanic-enabling synergies & non-standard defense/DPS over basic resistance sticks
                if any(k in text_low for k in ("converted", "as extra", "taken as", "ignores", "lucky", "trigger", "shatter", "explode", "spirit", "charge")):
                    score += 2.2
                elif "resistance" in text_low and not any(r in roles for r in ("offense", "spirit")):
                    score *= 0.82

            if focus_key == "budget_enabler":
                if tier_hint == "budget_utility" or est_div <= 1.0:
                    score += 2.0
                elif tier_hint == "endgame_chase" or est_div > 10.0:
                    score -= 3.5

            if score <= 0:
                continue

            mod_lines = [ln.strip() for ln in summary.splitlines() if ln.strip()]
            item_league = str(r["league"]) if has_league_col else str(data.get("league") or "")
            candidates.append(
                {
                    "entity_id": str(r["id"]),
                    "name": name,
                    "slot": str(r["slot"]),
                    "base_name": str(r["base_name"]),
                    "league": item_league or "Core",
                    "is_obtainable": is_obt,
                    "tier_hint": tier_hint,
                    "roles": roles,
                    "score": round(score, 2),
                    "divine_value": round(est_div, 4),
                    "price_weight": round(p_weight, 4),
                    "price_tier": p_info["price_tier"] if p_info else tier_hint,
                    "price_source": p_info["price_source"] if p_info else "tier_hint",
                    "matched_signals": matched_signals[:6],
                    "support_status": str(r["support_status"]),
                    "red_mod_count": int(r["unsupported_mod_count"] or 0),
                    "key_mods": mod_lines[:6],
                }
            )

        candidates.sort(key=lambda c: (c["score"], -c["red_mod_count"]), reverse=True)
        return {
            "focus": focus_key,
            "available_focus_profiles": sorted(FOCUS_PROFILES.keys()),
            "slot_filter": slot,
            "keywords": extra_kws,
            "only_obtainable": only_obtainable,
            "league_filter": league,
            "total_matched": len(candidates),
            "candidates": candidates[:limit],
        }


def find_unique_candidates(
    db_path: Path,
    focus: str = "defense",
    slot: str | None = None,
    keywords: list[str] | None = None,
    include_unsupported: bool = True,
    include_generated: bool = False,
    only_obtainable: bool = True,
    league: str | None = None,
    max_level_req: int | None = None,
    limit: int = 12,
) -> dict[str, Any]:
    """Backward-compatible facade for UniqueAdvisor.find_candidates."""
    return UniqueAdvisor(db_path=db_path).find_candidates(
        focus=focus,
        slot=slot,
        keywords=keywords,
        include_unsupported=include_unsupported,
        include_generated=include_generated,
        only_obtainable=only_obtainable,
        league=league,
        max_level_req=max_level_req,
        limit=limit,
    )
