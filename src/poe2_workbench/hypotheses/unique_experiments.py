"""Unique item mechanics discovery & experimentation helper.

Surfaces budget enablers, optimal chase uniques, AND sub-optimal-DPS utility uniques
that meaningfully improve defense, comfort, sustain, or mechanical interactions
(including explicit red-mod visibility so unsupported uniques are never overlooked).
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

FOCUS_PROFILES: dict[str, list[tuple[str, float]]] = {
    "defense": [
        ("energy shield", 2.2),
        ("converted to energy shield", 3.2),
        ("taken as", 3.2),
        ("maximum all elemental resistances", 3.2),
        ("maximum fire resistance", 2.4),
        ("maximum cold resistance", 2.4),
        ("maximum lightning resistance", 2.4),
        ("chaos resistance", 2.5),
        ("chaos damage does not bypass", 3.4),
        ("block", 2.2),
        ("evasion", 1.8),
        ("armour", 1.8),
        ("deflect", 2.6),
        ("recouped", 2.5),
        ("guard", 2.4),
        ("ward", 2.4),
        ("from mana before life", 3.0),
        ("less damage taken", 3.0),
    ],
    "comfort": [
        ("movement speed", 3.0),
        ("shatter", 3.2),
        ("explode", 3.2),
        ("chilled", 1.6),
        ("area of effect", 2.6),
        ("mana on kill", 2.8),
        ("life on kill", 2.4),
        ("onslaught", 2.8),
        ("tailwind", 2.8),
        ("cannot be slowed", 3.0),
        ("presence", 2.0),
        ("flask", 1.8),
        ("charm", 2.2),
        ("skill speed", 2.4),
    ],
    "budget_enabler": [
        ("converted to", 2.6),
        ("shatter", 2.8),
        ("spirit", 2.5),
        ("energy shield", 2.0),
        ("all elemental resistances", 2.4),
        ("movement speed", 2.2),
        ("mana", 1.8),
        ("leech", 2.2),
        ("ignore", 2.6),
        ("extra ", 2.0),
    ],
    "spirit": [
        ("spirit", 3.6),
        ("reservation", 3.4),
        ("aura", 2.4),
        ("herald", 2.8),
        ("presence", 2.2),
        ("persistent", 2.6),
    ],
    "ailment_immunity": [
        ("cannot be frozen", 3.5),
        ("cannot be chilled", 3.0),
        ("cannot be shocked", 3.2),
        ("cannot be ignited", 3.0),
        ("cannot be stunned", 3.5),
        ("unaffected by", 3.2),
        ("avoid", 2.2),
        ("stun threshold", 2.6),
        ("ailment threshold", 2.6),
        ("freeze threshold", 2.6),
        ("bleed", 1.8),
        ("poison", 1.8),
    ],
    "offense_synergy": [
        ("ignores elemental resistances", 3.6),
        ("penetrates", 2.8),
        ("gain ", 2.2),
        ("as extra", 2.8),
        ("critical", 2.4),
        ("lucky", 3.0),
        ("power charge", 2.6),
        ("frenzy charge", 2.6),
        ("endurance charge", 2.4),
        ("exposure", 2.6),
        ("shock", 2.0),
        ("freeze", 2.0),
        ("more damage", 2.8),
    ],
}

# Known high-end / chase PoE2 uniques (heuristic tier tagging for Budget vs Endgame guidance)
CHASE_UNIQUE_NAMES = {
    "astramentis",
    "headhunter",
    "ingenuity",
    "kalandra's touch",
    "temporalis",
    "morior invictus",
    "dream fragments",
    "the adorned",
    "against the darkness",
    "controlled metamorphosis",
    "from nothing",
    "megalomaniac",
    "rite of passage",
}


def _classify_roles(text_low: str) -> list[str]:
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


def _infer_tier_hint(name: str, level_req: int, roles: list[str]) -> str:
    if name.lower() in CHASE_UNIQUE_NAMES:
        return "endgame_chase"
    if level_req <= 36:
        return "budget_utility"
    if "defense" in roles or "comfort" in roles:
        return "comfort_enabler"
    return "mid_to_endgame"


def find_unique_candidates(
    db_path: Path,
    focus: str = "defense",
    slot: str | None = None,
    keywords: list[str] | None = None,
    include_unsupported: bool = True,
    include_generated: bool = False,
    max_level_req: int | None = None,
    limit: int = 12,
) -> dict[str, Any]:
    """Discover and rank PoE2 uniques by defense, comfort, budget utility, or mechanic synergy."""
    con = sqlite3.connect(str(db_path))
    con.row_factory = sqlite3.Row
    sql = """
        SELECT id, name, slot, base_name, summary_mods, support_status,
               supported_mod_count, partial_mod_count, unsupported_mod_count, data_json
        FROM entities
        WHERE entity_type = 'unique'
    """
    params: list[Any] = []
    if slot:
        sql += " AND lower(slot) LIKE ?"
        params.append(f"%{slot.strip().lower()}%")
    elif not include_generated:
        # Exclude PoB2 mega-variant 'generated' pool (e.g. Heart of the Well, Megalomaniac) from noisy keyword hits unless requested
        sql += " AND lower(slot) != 'generated'"
    if not include_unsupported:
        sql += " AND support_status != 'UNSUPPORTED_EXPLICIT'"

    rows = con.execute(sql, params).fetchall()
    con.close()

    focus_key = focus.strip().lower()
    patterns = FOCUS_PROFILES.get(focus_key, [])
    extra_kws = [k.strip().lower() for k in (keywords or []) if k.strip()]
    if not patterns and focus_key:
        extra_kws.append(focus_key)

    candidates: list[dict[str, Any]] = []
    for r in rows:
        name = str(r["name"])
        summary = str(r["summary_mods"] or "")
        text_low = f"{name}\n{r['base_name']}\n{summary}".lower()
        try:
            data = json.loads(r["data_json"] or "{}")
        except json.JSONDecodeError:
            data = {}
        lvl_req = int(data.get("level_req") or data.get("level") or 0)
        if max_level_req is not None and lvl_req > max_level_req:
            continue

        # If caller gave explicit keywords, require at least one keyword hit so results stay tightly on-topic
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

        roles = _classify_roles(text_low)
        tier_hint = _infer_tier_hint(name, lvl_req, roles)
        # Budget focus gently rewards lower-level accessible enablers and penalizes chase uniques
        if focus_key == "budget_enabler":
            if tier_hint == "budget_utility":
                score += 2.0
            elif tier_hint == "endgame_chase":
                score -= 3.5

        if score <= 0:
            continue

        mod_lines = [ln.strip() for ln in summary.splitlines() if ln.strip()]
        candidates.append(
            {
                "entity_id": str(r["id"]),
                "name": name,
                "slot": str(r["slot"]),
                "base_name": str(r["base_name"]),
                "tier_hint": tier_hint,
                "roles": roles,
                "score": round(score, 2),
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
        "total_matched": len(candidates),
        "candidates": candidates[:limit],
    }
