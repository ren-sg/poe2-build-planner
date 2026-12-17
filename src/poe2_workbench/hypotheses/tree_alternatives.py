"""Alternative passive tree node advisor (nearby travel pivots, anoints, and dead-end auditor)."""

from __future__ import annotations

from collections import deque
from pathlib import Path
from typing import Any

from poe2_workbench.graphs.tree_graph import PassiveTreeGraph

GOAL_PATTERNS: dict[str, list[tuple[str, float]]] = {
    "stun_ailment": [
        ("stun threshold", 3.0), ("stun recovery", 2.0), ("freeze threshold", 3.0),
        ("ailment threshold", 3.0), ("avoid being stunned", 3.0), ("avoid elemental ailments", 3.0),
        ("unaffected by", 2.8), ("reduced effect of", 2.0), ("chance to avoid", 1.8),
        ("ignited", 1.2), ("frozen", 1.5), ("chilled", 1.4), ("shocked", 1.4),
    ],
    "phys_mitigation": [
        ("physical damage from hits taken as", 3.5), ("maximum energy shield", 2.4),
        ("evasion rating", 2.0), ("armour", 2.0), ("deflect", 2.6), ("block chance", 2.5),
        ("maximum life", 2.2), ("damage is taken from mana before life", 3.0),
        ("faster start of energy shield recharge", 2.4), ("energy shield recharge rate", 2.2),
        ("additional physical damage reduction", 3.0),
    ],
    "chaos_dot": [
        ("chaos resistance", 3.2), ("maximum all elemental resistances", 3.2),
        ("maximum fire resistance", 2.5), ("maximum cold resistance", 2.5),
        ("maximum lightning resistance", 2.5), ("all elemental resistances", 2.4),
        ("taken as life", 2.2), ("recouped", 2.4), ("life regeneration", 2.2),
        ("leech", 2.0), ("poison", 1.4), ("bleeding", 1.4),
    ],
    "mana_spirit": [
        ("mana regeneration", 2.8), ("mana on kill", 3.0), ("mana per enemy killed", 3.0),
        ("mana cost", 2.8), ("cost efficiency", 2.6), ("spirit", 3.2),
        ("reservation efficiency", 3.2), ("maximum mana", 1.8), ("mana leech", 2.6), ("mana flask", 1.5),
    ],
    "comfort_mobility": [
        ("movement speed", 3.2), ("area of effect", 2.8), ("weapon swap speed", 2.6),
        ("skill speed", 2.4), ("attack speed", 2.0), ("cast speed", 2.0),
        ("presence area", 2.2), ("charm", 2.2), ("flask charges", 2.0),
        ("skill effect duration", 1.8), ("onslaught", 2.6),
    ],
    "offense_pivot": [
        ("critical hit chance", 2.4), ("critical damage bonus", 2.6), ("penetrates", 2.8),
        ("exposure", 2.6), ("gain ", 2.0), ("extra ", 2.2), ("lucky", 2.8),
        ("ailment magnitude", 2.2), ("freeze buildup", 2.4), ("shock magnitude", 2.4),
        ("curse", 2.0), ("mark", 2.2),
    ],
}


class PassiveTreeAdvisor:
    """BFS-based passive tree pivot recommender, anoint finder, and dead-end stub auditor."""

    def __init__(self, db_path: Path, tree: PassiveTreeGraph | None = None) -> None:
        self.db_path = db_path
        self.tree = tree or PassiveTreeGraph(db_path)

    def _multi_source_bfs(self, sources: set[int], max_depth: int) -> tuple[dict[int, int], dict[int, int | None]]:
        dist: dict[int, int] = {}
        parent: dict[int, int | None] = {}
        q: deque[int] = deque()
        for s in sources:
            if s in self.tree.graph:
                dist[s] = 0
                parent[s] = None
                q.append(s)
        while q:
            u = q.popleft()
            d = dist[u]
            if d >= max_depth:
                continue
            u_asc = bool(self.tree.nodes_by_id[u]["ascendancy_name"])
            for v in self.tree.graph.neighbors(u):
                if v in dist or bool(self.tree.nodes_by_id[v]["ascendancy_name"]) != u_asc:
                    continue
                dist[v] = d + 1
                parent[v] = u
                q.append(v)
        return dist, parent

    @staticmethod
    def _reconstruct_path(node_id: int, parent: dict[int, int | None]) -> list[int]:
        path: list[int] = []
        cur: int | None = node_id
        while cur is not None and parent.get(cur) is not None:
            path.append(cur)
            cur = parent.get(cur)
        path.reverse()
        return path

    @staticmethod
    def score_node(mods: list[str], goals: list[str]) -> tuple[float, list[str]]:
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
            elif g_key and g_key in text:
                g_score += 3.0
            if g_score > 0:
                total += g_score
                matched_goals.append(g_key)
        return total, matched_goals

    def find_alternatives(
        self,
        allocated_node_ids: list[int] | None = None,
        *,
        goals: list[str] | None = None,
        max_travel_points: int = 5,
        include_anoints: bool = True,
        limit: int = 12,
    ) -> dict[str, Any]:
        tg = self.tree
        active_goals = goals or ["stun_ailment", "phys_mitigation", "mana_spirit", "comfort_mobility"]
        allocated_set = {int(n) for n in (allocated_node_ids or []) if int(n) in tg.nodes_by_id}

        nearby_candidates: list[dict[str, Any]] = []
        anoint_candidates: list[dict[str, Any]] = []

        if allocated_set:
            dist, parent = self._multi_source_bfs(allocated_set, max_depth=max(1, min(max_travel_points, 8)))
            for nid, travel in dist.items():
                if travel == 0 or nid in allocated_set:
                    continue
                nd = tg.nodes_by_id[nid]
                if nd["node_type"] not in {"notable", "keystone", "jewel_socket"} or nd["ascendancy_name"]:
                    continue
                raw_score, matched = self.score_node(nd["mods"], active_goals)
                if raw_score <= 0:
                    continue
                nearby_candidates.append(
                    {
                        "node_id": nid,
                        "name": nd["name"],
                        "node_type": nd["node_type"],
                        "travel_points": travel,
                        "path_node_ids": self._reconstruct_path(nid, parent),
                        "efficiency_score": round(raw_score / (travel + 0.5), 3),
                        "matched_goals": matched,
                        "anoint_recipe": nd["recipe"],
                        "support_status": nd["support_status"],
                        "mods": nd["mods"],
                    }
                )
            nearby_candidates.sort(key=lambda c: (c["efficiency_score"], -c["travel_points"]), reverse=True)

        if include_anoints:
            for nid, nd in tg.nodes_by_id.items():
                if nid in allocated_set or nd["node_type"] != "notable" or nd["ascendancy_name"]:
                    continue
                raw_score, matched = self.score_node(nd["mods"], active_goals)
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

    def audit_tree(
        self,
        allocated_node_ids: list[int],
        *,
        goals: list[str] | None = None,
        max_travel_points: int = 3,
        limit: int = 12,
    ) -> dict[str, Any]:
        tg = self.tree
        valid_alloc = {int(n) for n in allocated_node_ids if int(n) in tg.nodes_by_id}
        main_alloc = {
            nid for nid in valid_alloc
            if not tg.nodes_by_id[nid]["ascendancy_name"]
            and tg.nodes_by_id[nid]["node_type"] not in {"class_start", "ascendancy_start"}
        }
        starts = {nid for nid in valid_alloc if tg.nodes_by_id[nid]["node_type"] == "class_start"}
        if not starts and main_alloc:
            # Anchor on any class_start directly adjacent to the allocated main tree (extract_patterns omits ClassStart)
            for nid in main_alloc:
                for nb in tg.graph.neighbors(nid):
                    if tg.nodes_by_id[nb]["node_type"] == "class_start":
                        starts.add(nb)
        asc_alloc = {nid for nid in valid_alloc if tg.nodes_by_id[nid]["ascendancy_name"]}

        sub_nodes = main_alloc | starts
        adj: dict[int, set[int]] = {u: {v for v in tg.graph.neighbors(u) if v in sub_nodes} for u in sub_nodes}
        peeled: set[int] = set()
        changed = True
        while changed:
            changed = False
            for u in list(sub_nodes - peeled):
                if tg.nodes_by_id[u]["node_type"] != "small":
                    continue
                if sum(1 for v in adj[u] if v not in peeled) <= 1:
                    peeled.add(u)
                    changed = True

        dead_end_stubs = [
            {"node_id": nid, "name": tg.nodes_by_id[nid]["name"], "mods": tg.nodes_by_id[nid]["mods"][:2]}
            for nid in sorted(peeled)
        ]

        small_count = sum(1 for nid in main_alloc if tg.nodes_by_id[nid]["node_type"] == "small")
        notable_count = sum(1 for nid in main_alloc if tg.nodes_by_id[nid]["node_type"] == "notable")
        keystone_count = sum(1 for nid in main_alloc if tg.nodes_by_id[nid]["node_type"] == "keystone")
        socket_count = sum(1 for nid in main_alloc if tg.nodes_by_id[nid]["node_type"] == "jewel_socket")

        audit_goals = goals or ["phys_mitigation", "mana_spirit", "chaos_dot", "comfort_mobility", "offense_pivot"]
        alts = self.find_alternatives(
            allocated_node_ids=list(valid_alloc),
            goals=audit_goals,
            max_travel_points=max_travel_points,
            include_anoints=False,
            limit=limit,
        )

        return {
            "clean_tree": len(dead_end_stubs) == 0,
            "main_points_allocated": len(main_alloc),
            "ascendancy_points_allocated": len(asc_alloc),
            "small_travel_nodes": small_count,
            "notables_allocated": notable_count,
            "keystones_allocated": keystone_count,
            "jewel_sockets_allocated": socket_count,
            "travel_ratio": round(small_count / max(len(main_alloc), 1), 3),
            "dead_end_points": len(dead_end_stubs),
            "dead_end_stubs": dead_end_stubs[:20],
            "missed_adjacent_notables": alts.get("nearby_alternatives", [])[:limit],
            "recommendation": (
                "Tree has zero dead-end travel stubs."
                if not dead_end_stubs
                else f"Remove {len(dead_end_stubs)} dangling travel point(s) that never reached a notable/keystone/socket and reallocate into nearby high-efficiency notables."
            ),
        }


def find_alternative_nodes(
    db_path: Path,
    allocated_node_ids: list[int] | None = None,
    goals: list[str] | None = None,
    max_travel_points: int = 5,
    include_anoints: bool = True,
    limit: int = 12,
    tree: PassiveTreeGraph | None = None,
) -> dict[str, Any]:
    return PassiveTreeAdvisor(db_path=db_path, tree=tree).find_alternatives(
        allocated_node_ids=allocated_node_ids,
        goals=goals,
        max_travel_points=max_travel_points,
        include_anoints=include_anoints,
        limit=limit,
    )


def audit_passive_tree(
    db_path: Path,
    allocated_node_ids: list[int],
    *,
    goals: list[str] | None = None,
    max_travel_points: int = 3,
    limit: int = 12,
    tree: PassiveTreeGraph | None = None,
) -> dict[str, Any]:
    return PassiveTreeAdvisor(db_path=db_path, tree=tree).audit_tree(
        allocated_node_ids=allocated_node_ids,
        goals=goals,
        max_travel_points=max_travel_points,
        limit=limit,
    )
