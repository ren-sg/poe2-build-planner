"""Alternative passive tree node advisor (nearby travel pivots + Amulet Anoint candidates).

Designed to surface defense, sustain, anti-stun/ailment, and comfort/mobility pivots
within 1-5 passive points of an existing tree, or zero travel points via Amulet Anoint.
"""

from __future__ import annotations

from collections import deque
from pathlib import Path
from typing import Any

from poe2_workbench.graphs.tree_graph import PassiveTreeGraph

GOAL_PATTERNS: dict[str, list[tuple[str, float]]] = {
    "stun_ailment": [
        ("stun threshold", 3.0),
        ("stun recovery", 2.0),
        ("freeze threshold", 3.0),
        ("ailment threshold", 3.0),
        ("avoid being stunned", 3.0),
        ("avoid elemental ailments", 3.0),
        ("unaffected by", 2.8),
        ("reduced effect of", 2.0),
        ("chance to avoid", 1.8),
        ("ignited", 1.2),
        ("frozen", 1.5),
        ("chilled", 1.4),
        ("shocked", 1.4),
    ],
    "phys_mitigation": [
        ("physical damage from hits taken as", 3.5),
        ("maximum energy shield", 2.4),
        ("evasion rating", 2.0),
        ("armour", 2.0),
        ("deflect", 2.6),
        ("block chance", 2.5),
        ("maximum life", 2.2),
        ("damage is taken from mana before life", 3.0),
        ("faster start of energy shield recharge", 2.4),
        ("energy shield recharge rate", 2.2),
        ("additional physical damage reduction", 3.0),
    ],
    "chaos_dot": [
        ("chaos resistance", 3.2),
        ("maximum all elemental resistances", 3.2),
        ("maximum fire resistance", 2.5),
        ("maximum cold resistance", 2.5),
        ("maximum lightning resistance", 2.5),
        ("all elemental resistances", 2.4),
        ("taken as life", 2.2),
        ("recouped", 2.4),
        ("life regeneration", 2.2),
        ("leech", 2.0),
        ("poison", 1.4),
        ("bleeding", 1.4),
    ],
    "mana_spirit": [
        ("mana regeneration", 2.8),
        ("mana on kill", 3.0),
        ("mana per enemy killed", 3.0),
        ("mana cost", 2.8),
        ("cost efficiency", 2.6),
        ("spirit", 3.2),
        ("reservation efficiency", 3.2),
        ("maximum mana", 1.8),
        ("mana leech", 2.6),
        ("mana flask", 1.5),
    ],
    "comfort_mobility": [
        ("movement speed", 3.2),
        ("area of effect", 2.8),
        ("weapon swap speed", 2.6),
        ("skill speed", 2.4),
        ("attack speed", 2.0),
        ("cast speed", 2.0),
        ("presence area", 2.2),
        ("charm", 2.2),
        ("flask charges", 2.0),
        ("skill effect duration", 1.8),
        ("onslaught", 2.6),
    ],
    "offense_pivot": [
        ("critical hit chance", 2.4),
        ("critical damage bonus", 2.6),
        ("penetrates", 2.8),
        ("exposure", 2.6),
        ("gain ", 2.0),
        ("extra ", 2.2),
        ("lucky", 2.8),
        ("ailment magnitude", 2.2),
        ("freeze buildup", 2.4),
        ("shock magnitude", 2.4),
        ("curse", 2.0),
        ("mark", 2.2),
    ],
}


def _multi_source_bfs(
    tree: PassiveTreeGraph,
    sources: set[int],
    max_depth: int,
) -> tuple[dict[int, int], dict[int, int | None]]:
    """Compute shortest unweighted travel cost (in passive points) from any allocated node."""
    dist: dict[int, int] = {}
    parent: dict[int, int | None] = {}
    q: deque[int] = deque()

    for s in sources:
        if s in tree.graph:
            dist[s] = 0
            parent[s] = None
            q.append(s)

    while q:
        u = q.popleft()
        d = dist[u]
        if d >= max_depth:
            continue
        u_asc = bool(tree.nodes_by_id[u]["ascendancy_name"])
        for v in tree.graph.neighbors(u):
            if v in dist:
                continue
            # Never bridge across ascendancy subtrees during normal tree travel
            if bool(tree.nodes_by_id[v]["ascendancy_name"]) != u_asc:
                continue
            dist[v] = d + 1
            parent[v] = u
            q.append(v)
    return dist, parent


def _reconstruct_path(node_id: int, parent: dict[int, int | None]) -> list[int]:
    path: list[int] = []
    cur: int | None = node_id
    while cur is not None and parent.get(cur) is not None:
        path.append(cur)
        cur = parent.get(cur)
    path.reverse()
    return path


def _score_node(mods: list[str], goals: list[str]) -> tuple[float, list[str]]:
    text = " \n ".join(mods).lower()
    if not text:
        return 0.0, []
    total = 0.0
    matched_goals: list[str] = []
    for g in goals:
        g_key = g.strip().lower()
        patterns = GOAL_PATTERNS.get(g_key)
        g_score = 0.0
        if patterns:
            for kw, w in patterns:
                if kw in text:
                    g_score += w
        else:
            # Allow arbitrary custom keyword goal (e.g. "freeze", "quarterstaff", "herald")
            if g_key and g_key in text:
                g_score += 3.0
        if g_score > 0:
            total += g_score
            matched_goals.append(g_key)
    return total, matched_goals


def find_alternative_nodes(
    db_path: Path,
    allocated_node_ids: list[int] | None = None,
    goals: list[str] | None = None,
    max_travel_points: int = 5,
    include_anoints: bool = True,
    limit: int = 12,
    tree: PassiveTreeGraph | None = None,
) -> dict[str, Any]:
    """Recommend swappable nearby passive nodes (1-N travel points) and Amulet Anoint candidates."""
    tg = tree or PassiveTreeGraph(db_path)
    active_goals = goals or ["stun_ailment", "phys_mitigation", "mana_spirit", "comfort_mobility"]
    allocated_set = {int(n) for n in (allocated_node_ids or []) if int(n) in tg.nodes_by_id}

    nearby_candidates: list[dict[str, Any]] = []
    anoint_candidates: list[dict[str, Any]] = []

    if allocated_set:
        dist, parent = _multi_source_bfs(tg, allocated_set, max_depth=max(1, min(max_travel_points, 8)))
        for nid, travel in dist.items():
            if travel == 0 or nid in allocated_set:
                continue
            nd = tg.nodes_by_id[nid]
            if nd["node_type"] not in {"notable", "keystone", "jewel_socket"}:
                continue
            if nd["ascendancy_name"]:
                continue
            raw_score, matched = _score_node(nd["mods"], active_goals)
            if nd["node_type"] == "jewel_socket" and raw_score == 0:
                continue
            if raw_score <= 0:
                continue
            # Efficiency: reward strong goal match with low point investment
            efficiency = round(raw_score / (travel + 0.5), 3)
            nearby_candidates.append(
                {
                    "node_id": nid,
                    "name": nd["name"],
                    "node_type": nd["node_type"],
                    "travel_points": travel,
                    "path_node_ids": _reconstruct_path(nid, parent),
                    "efficiency_score": efficiency,
                    "matched_goals": matched,
                    "anoint_recipe": nd["recipe"],
                    "support_status": nd["support_status"],
                    "mods": nd["mods"],
                }
            )
        nearby_candidates.sort(key=lambda c: (c["efficiency_score"], -c["travel_points"]), reverse=True)

    if include_anoints:
        for nid, nd in tg.nodes_by_id.items():
            if nid in allocated_set:
                continue
            if nd["node_type"] != "notable" or nd["ascendancy_name"]:
                continue
            raw_score, matched = _score_node(nd["mods"], active_goals)
            if raw_score <= 0:
                continue
            anoint_candidates.append(
                {
                    "node_id": nid,
                    "name": nd["name"],
                    "anoint_recipe": nd["recipe"],
                    "score": round(raw_score, 2),
                    "matched_goals": matched,
                    "support_status": nd["support_status"],
                    "mods": nd["mods"],
                }
            )
        anoint_candidates.sort(key=lambda c: c["score"], reverse=True)

    return {
        "goals": active_goals,
        "available_goal_presets": sorted(GOAL_PATTERNS.keys()),
        "allocated_nodes_count": len(allocated_set),
        "max_travel_points": max_travel_points,
        "nearby_alternatives": nearby_candidates[:limit],
        "anoint_alternatives": anoint_candidates[: min(limit, 8)] if include_anoints else [],
    }
