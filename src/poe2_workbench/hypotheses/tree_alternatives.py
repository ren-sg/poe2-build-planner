"""Alternative passive tree node advisor (nearby travel pivots, anoints, and dead-end auditor)."""

from __future__ import annotations

from collections import deque
from pathlib import Path
from typing import Any

from poe2_workbench.graphs.tree_graph import PassiveTreeGraph
from poe2_workbench.hypotheses.dynamic_weights import DynamicBuildWeightProfile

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
    def score_node(
        mods: list[str],
        goals: list[str],
        *,
        profile: DynamicBuildWeightProfile | None = None,
        node_type: str = "notable",
        name: str = "",
    ) -> tuple[float, list[str]]:
        if profile is not None:
            dyn_score = profile.prefilter_score_node(mods, node_type=node_type, name=name)
            if dyn_score <= 0:
                return 0.0, []
            text = " \n ".join(mods).lower()
            matched = [kw for kw in profile.stat_weights if kw in text][:4]
            return dyn_score, matched or [profile.archetype_signature]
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
        profile: DynamicBuildWeightProfile | None = None,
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
                raw_score, matched = self.score_node(
                    nd["mods"], active_goals, profile=profile, node_type=nd["node_type"], name=nd["name"]
                )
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
                raw_score, matched = self.score_node(
                    nd["mods"], active_goals, profile=profile, node_type=nd["node_type"], name=nd["name"]
                )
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
            "goals": [profile.archetype_signature] if profile is not None else active_goals,
            "weight_mode": "dynamic_build_profile" if profile is not None else "goal_presets_fallback",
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
        profile: DynamicBuildWeightProfile | None = None,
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

        from poe2_workbench.graphs.tree_optimizer import PassiveTreeOptimizer

        opt = PassiveTreeOptimizer(tg)
        start_id = next(iter(starts)) if starts else None
        if start_id is not None:
            dead_ids, cycle_ids = opt.find_removable_small_nodes(main_alloc, start_id)
            branches = opt.compute_branch_costs(main_alloc, start_id)
        else:
            dead_ids, cycle_ids, branches = [], [], []

        dead_end_stubs = [
            {"node_id": nid, "name": tg.nodes_by_id[nid]["name"], "mods": tg.nodes_by_id[nid]["mods"][:2]}
            for nid in dead_ids
        ]
        redundant_cycle_nodes = [
            {
                "node_id": nid,
                "name": tg.nodes_by_id[nid]["name"],
                "is_attribute_travel": opt.is_attribute_travel(tg.nodes_by_id[nid]),
                "mods": tg.nodes_by_id[nid]["mods"][:2],
            }
            for nid in cycle_ids
        ]

        small_count = sum(1 for nid in main_alloc if tg.nodes_by_id[nid]["node_type"] == "small")
        attr_count = sum(1 for nid in main_alloc if opt.is_attribute_travel(tg.nodes_by_id[nid]))
        notable_count = sum(1 for nid in main_alloc if tg.nodes_by_id[nid]["node_type"] == "notable")
        keystone_count = sum(1 for nid in main_alloc if tg.nodes_by_id[nid]["node_type"] == "keystone")
        socket_count = sum(1 for nid in main_alloc if tg.nodes_by_id[nid]["node_type"] == "jewel_socket")

        total_main = max(len(main_alloc), 1)
        travel_ratio = round(small_count / total_main, 3)
        attr_ratio = round(attr_count / total_main, 3)
        overpriced_branches = [
            b for b in branches if not b["is_bridge"] and int(b["marginal_points"]) >= 6
        ]

        # Reward-vs-Penalty tree efficiency score (0-100)
        eff_score = 100.0
        eff_score -= 12.0 * len(dead_end_stubs)
        eff_score -= 10.0 * len(redundant_cycle_nodes)
        eff_score -= 6.0 * len(overpriced_branches)
        if attr_ratio > 0.22:
            eff_score -= min(22.0, (attr_ratio - 0.22) * 140.0)
        if travel_ratio > 0.72:
            eff_score -= min(18.0, (travel_ratio - 0.72) * 120.0)
        if notable_count + keystone_count + socket_count >= int(total_main * 0.24):
            eff_score += 5.0
        eff_score = round(max(0.0, min(100.0, eff_score)), 1)

        audit_goals = goals or ["phys_mitigation", "mana_spirit", "chaos_dot", "comfort_mobility", "offense_pivot"]
        alts = self.find_alternatives(
            allocated_node_ids=list(valid_alloc),
            goals=audit_goals,
            profile=profile,
            max_travel_points=max_travel_points,
            include_anoints=False,
            limit=limit,
        )

        recs: list[str] = []
        if dead_end_stubs:
            recs.append(f"Remove {len(dead_end_stubs)} dead-end travel stub(s).")
        if redundant_cycle_nodes:
            recs.append(
                f"Break redundant travel loop(s): {len(redundant_cycle_nodes)} removable small node(s) (mostly +5 Attribute) do not disconnect any notable/socket — run tree_plan(action='prune')."
            )
        if attr_ratio > 0.22:
            recs.append(
                f"High Attribute-highway tax ({attr_count}/{total_main} = {attr_ratio * 100:.1f}%): re-optimize with tree_plan(action='optimize') to prefer closer high-ROI clusters."
            )
        if overpriced_branches:
            names = ", ".join(f"{b['name']} ({b['marginal_points']}pts)" for b in overpriced_branches[:3])
            recs.append(f"Overpriced far branches (>=6 marginal pts): {names}.")
        if not recs:
            recs.append("Tree is clean (0 dead-ends, 0 redundant loops) with efficient travel ratio.")

        return {
            "clean_tree": len(dead_end_stubs) == 0 and len(redundant_cycle_nodes) == 0,
            "tree_efficiency_score": eff_score,
            "main_points_allocated": len(main_alloc),
            "ascendancy_points_allocated": len(asc_alloc),
            "small_travel_nodes": small_count,
            "attribute_travel_nodes": attr_count,
            "attribute_travel_ratio": attr_ratio,
            "notables_allocated": notable_count,
            "keystones_allocated": keystone_count,
            "jewel_sockets_allocated": socket_count,
            "travel_ratio": travel_ratio,
            "dead_end_points": len(dead_end_stubs),
            "dead_end_stubs": dead_end_stubs[:20],
            "redundant_cycle_points": len(redundant_cycle_nodes),
            "redundant_cycle_nodes": redundant_cycle_nodes[:20],
            "overpriced_branches": overpriced_branches[:8],
            "missed_adjacent_notables": alts.get("nearby_alternatives", [])[:limit],
            "recommendation": " ".join(recs),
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
