"""Reward-vs-Penalty Passive Tree Optimizer (PCST) & Cycle-Free Pruner for PoE2."""

from __future__ import annotations

import heapq
from typing import Any

import networkx as nx
from networkx.algorithms.approximation import steiner_tree

from poe2_workbench.graphs.tree_graph import PassiveTreeGraph

# First-principles PoE2 keyword reward profiles for tree optimization
TREE_GOAL_PROFILES: dict[str, list[tuple[str, float]]] = {
    "fire_spell": [
        ("fire damage", 3.4), ("spell damage", 3.0), ("elemental damage", 2.6),
        ("extra fire damage", 4.2), ("penetrate", 3.2), ("fire exposure", 3.2),
        ("exposure", 2.4), ("cast speed", 3.2), ("skill speed", 2.4),
        ("ignite magnitude", 1.6), ("area of effect", 1.8), ("projectile speed", 1.6),
    ],
    "cold_spell": [
        ("cold damage", 3.4), ("spell damage", 3.0), ("elemental damage", 2.6),
        ("extra cold damage", 4.2), ("freeze buildup", 2.6), ("cast speed", 3.2),
        ("exposure", 2.4), ("penetrate", 3.2),
    ],
    "lightning_spell": [
        ("lightning damage", 3.4), ("spell damage", 3.0), ("elemental damage", 2.6),
        ("extra lightning damage", 4.2), ("shock magnitude", 2.8), ("cast speed", 3.2),
        ("exposure", 2.4), ("penetrate", 3.2),
    ],
    "chaos_spell": [
        ("extra chaos damage", 4.5), ("chaos damage", 3.4), ("spell damage", 2.8),
        ("withered", 3.4), ("cast speed", 3.0), ("curse", 2.2),
    ],
    "spell_damage": [
        ("spell damage", 3.2), ("elemental damage", 2.5), ("cast speed", 3.2),
        ("gain ", 2.6), ("extra ", 3.0), ("skill speed", 2.4),
    ],
    "cast_speed": [
        ("cast speed", 4.0), ("skill speed", 3.0), ("projectile speed", 1.8),
        ("onslaught", 2.8),
    ],
    "crit_spell": [
        ("critical hit chance for spells", 3.6), ("critical hit chance", 3.0),
        ("critical damage bonus", 3.6), ("spell damage", 2.2),
    ],
    "melee_phys": [
        ("physical damage", 3.2), ("melee damage", 3.2), ("attack damage", 2.8),
        ("two handed", 2.8), ("mace", 2.8), ("quarterstaff", 2.8),
        ("attack speed", 3.0), ("armour break", 2.6), ("rage", 2.8),
    ],
    "slam_aoe": [
        ("slam", 3.6), ("aftershock", 3.8), ("area damage", 3.0),
        ("area of effect", 2.8), ("warcry", 3.0), ("stun buildup", 2.2),
    ],
    "bow_projectile": [
        ("bow", 3.4), ("projectile damage", 3.2), ("attack damage", 2.6),
        ("attack speed", 3.0), ("projectile speed", 2.2), ("lightning damage", 2.8),
        ("chain", 2.8), ("pierce", 2.2), ("mark", 2.4),
    ],
    "minion": [
        ("minions deal", 4.0), ("minions have", 3.2), ("minion", 3.0),
        ("revive", 2.6), ("spirit", 3.0),
    ],
    "es_defense": [
        ("maximum energy shield", 3.8), ("energy shield from equipped", 3.4),
        ("energy shield recharge rate", 2.8), ("faster start of energy shield recharge", 3.2),
        ("energy shield to your stun threshold", 2.8), ("energy shield to your ailment threshold", 2.6),
        ("intelligence", 1.2),
    ],
    "life_defense": [
        ("maximum life", 3.6), ("life regeneration", 2.8), ("life leech", 2.8),
        ("recouped as life", 2.6), ("strength", 1.2),
    ],
    "armour_defense": [
        ("armour", 3.2), ("additional physical damage reduction", 3.6),
        ("physical damage from hits taken as", 3.8), ("block chance", 3.0),
        ("maximum all elemental resistances", 3.4),
    ],
    "evasion_defense": [
        ("evasion rating", 3.2), ("deflect", 3.4), ("movement speed", 2.4),
        ("ghost", 2.2), ("maximum energy shield", 2.4),
    ],
    "mana_sustain": [
        ("mana regeneration", 3.6), ("mana cost", 3.2), ("cost efficiency", 3.0),
        ("mana on kill", 2.4), ("mana leech", 2.8), ("maximum mana", 2.0),
        ("spirit", 2.8), ("reservation efficiency", 3.2),
    ],
    "resistances": [
        ("all elemental resistances", 3.0), ("chaos resistance", 3.6),
        ("maximum all elemental resistances", 3.8),
    ],
    "stun_ailment": [
        ("stun threshold", 3.2), ("ailment threshold", 3.2), ("freeze threshold", 2.8),
        ("avoid being stunned", 3.0), ("avoid elemental ailments", 3.0),
    ],
    "comfort_mobility": [
        ("movement speed", 3.4), ("area of effect", 2.6), ("cast speed", 2.6),
        ("attack speed", 2.6), ("skill speed", 2.6), ("skill effect duration", 1.8),
    ],
    "curse_debuff": [
        ("curse", 2.6), ("exposure", 2.8), ("withered", 3.2), ("mark", 2.8),
    ],
}

# Built-in mechanical downsides penalized unless explicitly bypassed
DEFAULT_DOWNSIDE_PENALTIES: list[tuple[str, float]] = [
    ("reduced mana regeneration rate while stationary", 6.5),
    ("reduced spell area damage", 4.5),
    ("reduced spell damage", 4.5),
    ("reduced area of effect", 4.0),
    ("less area of effect", 4.5),
    ("reduced movement speed", 5.0),
    ("reduced cast speed", 4.5),
    ("when on low life", 5.5),
    ("while on low life", 5.5),
    ("reduced attack speed", 4.5),
    ("slower start of energy shield recharge", 3.0),
    ("reduced maximum mana", 3.0),
    ("reduced maximum life", 4.5),
    ("bypasses energy shield", 2.0),
    ("increased mana cost", 3.0),
    ("increased life cost", 4.0),
    ("converted to life cost", 4.5),
    ("less damage", 4.0),
]


class PassiveTreeOptimizer:
    """Reward-vs-Penalty passive tree optimizer and exact cycle/dead-end pruner."""

    def __init__(self, tree: PassiveTreeGraph) -> None:
        self.tree = tree

    @staticmethod
    def is_attribute_travel(node_info: dict[str, Any]) -> bool:
        """True if this node is a pure '+5 Attribute' highway travel node."""
        if node_info.get("node_type") != "small":
            return False
        name = str(node_info.get("name", "")).strip().lower()
        if name == "attribute":
            return True
        mods = node_info.get("mods") or []
        return len(mods) == 1 and "+5 to" in mods[0].lower()

    def score_node_reward(
        self,
        nid: int,
        goals: list[str],
        *,
        exclude_keywords: list[str] | None = None,
        jewel_socket_reward: float | None = None,
    ) -> float:
        """Compute net reward (positives minus downsides/off-theme penalties) for a single passive node."""
        info = self.tree.nodes_by_id.get(nid)
        if not info or info.get("ascendancy_name"):
            return 0.0
        ntype = info.get("node_type")
        if ntype == "jewel_socket":
            if jewel_socket_reward is None:
                from poe2_workbench.graphs.tree_algorithms import TreeOptimizationConfig

                jewel_socket_reward = TreeOptimizationConfig.from_settings().socket_static_reward
            return float(jewel_socket_reward)
        if ntype == "class_start":
            return 0.0

        mods = info.get("mods") or []
        text = " \n ".join(mods).lower()
        if not text:
            return 0.0

        # Explicit exclusion keywords
        for ex in exclude_keywords or []:
            ek = ex.strip().lower()
            if ek and ek in text:
                return -12.0

        # Off-archetype filters when those archetypes are not requested
        norm_goals = [g.strip().lower() for g in goals if g.strip()]
        wants_minion = any("minion" in g for g in norm_goals)
        wants_totem = any("totem" in g for g in norm_goals)
        wants_crit = any("crit" in g for g in norm_goals)
        wants_shapeshift = any("shapeshift" in g or "druid" in g for g in norm_goals)
        wants_armour = any("armour" in g or "melee" in g or "slam" in g for g in norm_goals)
        if not wants_minion and "minion" in text:
            non_minion_lines = [m for m in mods if "minion" not in m.lower()]
            if not non_minion_lines:
                return -8.0
            text = " \n ".join(non_minion_lines).lower()
        if not wants_totem and "totem" in text:
            non_totem_lines = [m for m in mods if "totem" not in m.lower()]
            if not non_totem_lines:
                return -8.0
            text = " \n ".join(non_totem_lines).lower()
        if not wants_crit and "dealt a critical hit recently" in text:
            return -6.0
        if not wants_shapeshift and "while shapeshifted" in text:
            non_shape = [m for m in mods if "shapeshift" not in m.lower()]
            if not non_shape:
                return -6.0
            text = " \n ".join(non_shape).lower()
        if not wants_armour and ("of armour also applies" in text or "increased armour" in text):
            non_arm = [m for m in mods if "armour" not in m.lower()]
            if not non_arm:
                return -6.0
            text = " \n ".join(non_arm).lower()

        raw_pos = 0.0
        for g in norm_goals:
            patterns = TREE_GOAL_PROFILES.get(g)
            if patterns:
                for kw, w in patterns:
                    if kw in text:
                        raw_pos += w
            elif g in text:
                raw_pos += 3.2

        # Downsides penalty
        penalty = 0.0
        for dkw, pen in DEFAULT_DOWNSIDE_PENALTIES:
            if dkw in text:
                penalty += pen

        if ntype == "small":
            if self.is_attribute_travel(info):
                return 0.0
            # Small cluster passives are scaled down relative to notables
            return max(-4.0, (raw_pos * 0.42) - (penalty * 0.5))

        # Notables & keystones
        return raw_pos - penalty

    def find_removable_small_nodes(
        self,
        allocated: set[int],
        start_id: int,
        protected: set[int] | None = None,
    ) -> tuple[list[int], list[int]]:
        """Identify (dead_end_small_ids, redundant_cycle_small_ids) in an allocated main tree.

        A small node is a `dead_end` if peeling degree-1 small leaves removes it.
        After dead-ends are peeled, any remaining `small` node that can be deleted without
        disconnecting any protected terminal (notable/keystone/jewel_socket/class_start)
        from `start_id` is a `redundant_cycle` node!
        """
        tg = self.tree
        sub_nodes = set(allocated) | {start_id}
        prot = set(protected) if protected is not None else {
            nid for nid in sub_nodes
            if tg.nodes_by_id.get(nid, {}).get("node_type") in {"class_start", "notable", "keystone", "jewel_socket"}
        }
        prot.add(start_id)

        # 1. Peel degree-1 small leaves
        adj: dict[int, set[int]] = {u: {v for v in tg.graph.neighbors(u) if v in sub_nodes} for u in sub_nodes}
        dead_ends: set[int] = set()
        changed = True
        while changed:
            changed = False
            for u in list(sub_nodes - dead_ends):
                if u in prot or tg.nodes_by_id.get(u, {}).get("node_type") != "small":
                    continue
                deg = sum(1 for v in adj[u] if v not in dead_ends)
                if deg <= 1:
                    dead_ends.add(u)
                    changed = True

        # 2. Detect redundant small nodes inside cycles (removing node keeps all `prot` connected to start_id)
        remaining = sub_nodes - dead_ends
        if start_id not in remaining or len(prot) <= 1:
            return sorted(dead_ends), []

        # Only small nodes belonging to at least one cycle (biconnected edge/cycle basis) can be redundant
        rem_graph = tg.graph.subgraph(remaining)
        cycle_nodes_union: set[int] = set()
        for cyc in nx.cycle_basis(rem_graph):
            cycle_nodes_union.update(cyc)

        redundant_cycle: list[int] = []
        for u in sorted(cycle_nodes_union):
            if u in prot or tg.nodes_by_id.get(u, {}).get("node_type") != "small":
                continue
            test_set = remaining - {u}
            tsub = tg.graph.subgraph(test_set)
            if start_id in tsub:
                comp = nx.node_connected_component(tsub, start_id)
                if prot.issubset(comp):
                    redundant_cycle.append(u)

        return sorted(dead_ends), redundant_cycle

    def prune_tree(
        self,
        allocated_node_ids: list[int] | set[int],
        *,
        start: int | str | None = None,
        goals: list[str] | None = None,
        protected_node_ids: set[int] | None = None,
    ) -> dict[str, Any]:
        """Eliminate ALL dead-end small stubs AND ALL redundant travel-loop small nodes.

        When breaking cycles, prunes pure '+5 Attribute' nodes FIRST, then lowest-value small nodes,
        preserving higher-value cluster passives whenever a loop can be cut in multiple ways.
        """
        tg = self.tree
        valid = {int(n) for n in allocated_node_ids if int(n) in tg.nodes_by_id}
        asc_nodes = {n for n in valid if tg.nodes_by_id[n]["ascendancy_name"]}
        main_nodes = {
            n for n in valid
            if not tg.nodes_by_id[n]["ascendancy_name"]
            and tg.nodes_by_id[n]["node_type"] not in {"class_start", "ascendancy_start"}
        }

        if isinstance(start, int) and start in tg.nodes_by_id:
            start_id: int | None = start
        else:
            start_id = tg.resolve_node(start) if (start is not None and hasattr(tg, "resolve_node")) else None
        if start_id is None:
            for n in valid:
                if tg.nodes_by_id[n]["node_type"] == "class_start":
                    start_id = n
                    break
        if start_id is None and main_nodes:
            for n in main_nodes:
                for nb in tg.graph.neighbors(n):
                    if tg.nodes_by_id[nb]["node_type"] == "class_start":
                        start_id = nb
                        break
                if start_id is not None:
                    break

        if start_id is None:
            return {"error": "Could not infer class_start node for pruning"}

        working = set(main_nodes) | {start_id}
        prot = set(protected_node_ids) if protected_node_ids is not None else {
            n for n in working
            if tg.nodes_by_id[n]["node_type"] in {"class_start", "notable", "keystone", "jewel_socket"}
        }
        prot.add(start_id)

        dead_removed: list[int] = []
        cycle_removed: list[int] = []

        def keep_value(nid: int) -> tuple[int, float, int]:
            info = tg.nodes_by_id[nid]
            # 0 = pure +5 Attribute (prune FIRST!), 1 = regular small passive
            is_non_attr = 0 if self.is_attribute_travel(info) else 1
            rew = self.score_node_reward(nid, goals or []) if goals else 0.0
            return (is_non_attr, rew, -nid)

        while True:
            dead_ids, cyc_ids = self.find_removable_small_nodes(working, start_id, prot)
            if dead_ids:
                for d in dead_ids:
                    if d in working and d != start_id:
                        working.remove(d)
                        dead_removed.append(d)
                continue
            if cyc_ids:
                # Remove the single lowest-value redundant cycle node, then re-check (breaks loop cleanly!)
                worst = min(cyc_ids, key=keep_value)
                working.remove(worst)
                cycle_removed.append(worst)
                continue
            break

        # Keep only nodes still connected to start_id
        comp = nx.node_connected_component(tg.graph.subgraph(working), start_id)
        final_main = sorted(comp - {start_id})
        final_all = sorted(comp | asc_nodes)

        return {
            "start": tg.nodes_by_id[start_id]["name"],
            "points_before": len(main_nodes),
            "points_after": len(final_main),
            "points_saved": len(main_nodes) - len(final_main),
            "dead_ends_removed": sorted(set(dead_removed)),
            "cycle_nodes_removed": sorted(set(cycle_removed)),
            "allocated_node_ids": final_all,
            "main_node_ids": final_main,
        }

    def compute_branch_costs(
        self,
        main_nodes: set[int],
        start_id: int,
    ) -> list[dict[str, Any]]:
        """Compute marginal point cost for every notable/keystone/jewel_socket in `main_nodes`."""
        tg = self.tree
        sub_nodes = set(main_nodes) | {start_id}
        important = [
            n for n in main_nodes
            if tg.nodes_by_id[n]["node_type"] in {"notable", "keystone", "jewel_socket"}
        ]
        results: list[dict[str, Any]] = []
        for target in important:
            rem = sub_nodes - {target}
            # Count nodes disconnected from start OR peeled as dead-end small stubs if `target` is removed
            rem_g = tg.graph.subgraph(rem)
            if start_id not in rem_g:
                continue
            comp = nx.node_connected_component(rem_g, start_id)
            disconnected_important = [
                x for x in important if x != target and x not in comp
            ]
            # If removing this node disconnects OTHER notables, it's a bridge node -> marginal cost is just 1 (itself)
            if disconnected_important:
                marginal = 1
                attr_in_branch = 0
            else:
                dead_ids, _ = self.find_removable_small_nodes(comp, start_id)
                marginal = 1 + len(dead_ids)
                attr_in_branch = sum(1 for d in dead_ids if self.is_attribute_travel(tg.nodes_by_id[d]))
            info = tg.nodes_by_id[target]
            results.append(
                {
                    "node_id": target,
                    "name": info["name"],
                    "node_type": info["node_type"],
                    "marginal_points": marginal,
                    "attribute_nodes_in_branch": attr_in_branch,
                    "is_bridge": bool(disconnected_important),
                    "mods": info["mods"][:2],
                }
            )
        results.sort(key=lambda r: (r["marginal_points"], r["attribute_nodes_in_branch"]), reverse=True)
        return results

    def _edge_entry_cost(
        self,
        nid: int,
        goals: list[str],
        exclude_keywords: list[str] | None,
        attribute_cost: float,
    ) -> float:
        info = self.tree.nodes_by_id[nid]
        if info.get("ascendancy_name"):
            return 100.0
        if self.is_attribute_travel(info):
            return attribute_cost
        if info["node_type"] == "small":
            rew = self.score_node_reward(nid, goals, exclude_keywords=exclude_keywords)
            if rew < 0:
                return 2.5
            if rew >= 1.2:
                return 0.65
            if rew >= 0.4:
                return 0.85
            return 1.05
        # Penalize walking through dead/off-archetype notables instead of treating every notable as 0.9!
        if info["node_type"] == "notable":
            from poe2_workbench.graphs.tree_algorithms import TreeOptimizationConfig

            cfg = TreeOptimizationConfig.from_settings()
            rew = self.score_node_reward(nid, goals, exclude_keywords=exclude_keywords)
            if rew <= 0.0:
                return 1.0 + cfg.dead_notable_traversal_penalty
            if rew >= 2.5:
                return max(0.55, 1.0 - cfg.useful_node_discount)
        return 0.95

    def _multi_source_dijkstra(
        self,
        sources: set[int],
        allowed_comp: set[int],
        node_cost: dict[int, float],
        max_hops: int,
    ) -> tuple[dict[int, float], dict[int, int], dict[int, int | None]]:
        """Weighted multi-source Dijkstra returning (weighted_dist, hop_count, parent)."""
        tg = self.tree
        wdist: dict[int, float] = {}
        hops: dict[int, int] = {}
        parent: dict[int, int | None] = {}
        pq: list[tuple[float, int, int]] = []
        for s in sources:
            if s in allowed_comp:
                wdist[s] = 0.0
                hops[s] = 0
                parent[s] = None
                heapq.heappush(pq, (0.0, 0, s))

        while pq:
            wd, h, u = heapq.heappop(pq)
            if wd > wdist.get(u, float("inf")) + 1e-9:
                continue
            if h >= max_hops:
                continue
            for v in tg.graph.neighbors(u):
                if v not in allowed_comp:
                    continue
                if tg.nodes_by_id[v]["ascendancy_name"]:
                    continue
                nh = h + 1
                nwd = wd + node_cost.get(v, 1.0)
                if nwd < wdist.get(v, float("inf")) - 1e-9:
                    wdist[v] = nwd
                    hops[v] = nh
                    parent[v] = u
                    heapq.heappush(pq, (nwd, nh, v))
        return wdist, hops, parent

    @staticmethod
    def _reconstruct(nid: int, parent: dict[int, int | None]) -> list[int]:
        path: list[int] = []
        cur: int | None = nid
        while cur is not None and parent.get(cur) is not None:
            path.append(cur)
            cur = parent.get(cur)
        path.reverse()
        return path

    def optimize_tree(
        self,
        *,
        start: int | str,
        point_budget: int = 115,
        goals: list[str] | None = None,
        required_targets: list[int | str] | None = None,
        exclude_keywords: list[str] | None = None,
        min_jewel_sockets: int = 2,
        max_jewel_sockets: int = 4,
        max_branch_cost: int = 6,
        attribute_travel_penalty: float = 0.55,
    ) -> dict[str, Any]:
        """Build a budget-exact, cycle-free passive tree maximizing Reward / Travel-Penalty ROI."""
        tg = self.tree
        start_id = tg.resolve_node(start)
        if start_id is None:
            return {"error": f"Could not resolve start={start!r}"}

        active_goals = goals or ["spell_damage", "es_defense", "mana_sustain", "comfort_mobility"]
        comp_all = nx.node_connected_component(tg.graph, start_id)
        main_comp = {n for n in comp_all if not tg.nodes_by_id[n]["ascendancy_name"]}

        from poe2_workbench.graphs.tree_algorithms import GlobalTerminalRerouter, TreeOptimizationConfig

        tcfg = TreeOptimizationConfig.from_settings()
        # Precompute node rewards and weighted entry costs
        node_cost: dict[int, float] = {
            n: self._edge_entry_cost(n, active_goals, exclude_keywords, attribute_cost=1.35)
            for n in main_comp
        }
        base_reward: dict[int, float] = {
            n: self.score_node_reward(n, active_goals, exclude_keywords=exclude_keywords, jewel_socket_reward=tcfg.socket_static_reward)
            for n in main_comp
        }

        wg = nx.Graph()
        wg.add_nodes_from(main_comp)
        for u, v in tg.graph.subgraph(main_comp).edges():
            wg.add_edge(u, v, weight=0.5 * (node_cost[u] + node_cost[v]))
        wg.graph["node_costs"] = node_cost

        # Build weighted graph view for initial Steiner trunk of required targets
        req_ids: set[int] = set()
        unresolved: list[str] = []
        for t in required_targets or []:
            nid = tg.resolve_node(t)
            if nid is None or nid not in main_comp:
                unresolved.append(str(t))
            else:
                req_ids.add(nid)

        current: set[int] = {start_id}
        if req_ids:
            st = steiner_tree(wg, [start_id, *sorted(req_ids)], weight="weight")
            current = set(st.nodes())
            pruned0 = self.prune_tree(current, start=start_id, goals=active_goals, protected_node_ids=req_ids | {start_id})
            current = set(pruned0["main_node_ids"]) | {start_id}
            current = GlobalTerminalRerouter(tg, tcfg).polish_steiner_chains(current, start_id, req_ids | {start_id}, wg)

        # Candidate targets: notables + jewel sockets (never auto-pick unrequested keystones)
        candidate_pool = [
            n for n in main_comp
            if (
                (tg.nodes_by_id[n]["node_type"] == "notable" and base_reward[n] > 1.2)
                or tg.nodes_by_id[n]["node_type"] == "jewel_socket"
            )
        ]

        total_cycle_pruned = 0

        def greedy_expand(nodes: set[int], forbidden: set[int] | None = None) -> tuple[set[int], int]:
            work = set(nodes)
            forb = forbidden or set()
            cyc_pruned = 0
            while True:
                used = len(work) - 1
                rem = point_budget - used
                if rem <= 0:
                    break
                cur_sockets = sum(1 for n in work if tg.nodes_by_id[n]["node_type"] == "jewel_socket")
                _, hops, parent = self._multi_source_dijkstra(work, main_comp, node_cost, max_hops=min(rem, 10))

                best_cand: int | None = None
                best_roi = 0.35
                best_path: list[int] = []

                for cid in candidate_pool:
                    if cid in work or cid in forb:
                        continue
                    h = hops.get(cid)
                    if h is None or h <= 0 or h > rem:
                        continue
                    path = self._reconstruct(cid, parent)
                    if not path or len(path) > rem:
                        continue
                    dead_bridges = sum(
                        1 for p in path[:-1]
                        if tg.nodes_by_id[p]["node_type"] == "notable" and base_reward[p] <= 0.25
                    )
                    ntype = tg.nodes_by_id[cid]["node_type"]
                    if ntype == "jewel_socket":
                        if cur_sockets >= max_jewel_sockets:
                            continue
                        max_sock_hops = 6 if cur_sockets < min_jewel_sockets else tcfg.socket_max_travel_points
                        if len(path) > max_sock_hops or dead_bridges > 0:
                            continue
                        rew = 17.0 if cur_sockets < min_jewel_sockets else tcfg.socket_static_reward
                    else:
                        rew = base_reward[cid] - (tcfg.socket_dead_bridge_penalty * dead_bridges)

                    attr_hops = sum(1 for p in path[:-1] if self.is_attribute_travel(tg.nodes_by_id[p]))
                    small_rew = sum(max(0.0, base_reward[p]) for p in path[:-1])
                    stretch_pen = 1.35 * max(0, len(path) - max_branch_cost)
                    net = rew + 0.65 * small_rew - attribute_travel_penalty * attr_hops - stretch_pen
                    roi = net / len(path)
                    if roi > best_roi:
                        best_roi = roi
                        best_cand = cid
                        best_path = path

                if best_cand is None:
                    break
                work.update(best_path)
                # Immediately prune any redundant travel loops created by the new bridge!
                pr = self.prune_tree(work, start=start_id, goals=active_goals)
                cyc_pruned += len(pr.get("cycle_nodes_removed") or [])
                work = set(pr["main_node_ids"]) | {start_id}
            return work, cyc_pruned

        def tree_score(nodes: set[int]) -> float:
            main = nodes - {start_id}
            sockets = sum(1 for n in main if tg.nodes_by_id[n]["node_type"] == "jewel_socket")
            attr_cnt = sum(1 for n in main if self.is_attribute_travel(tg.nodes_by_id[n]))
            notable_rew = sum(
                (9.5 if tg.nodes_by_id[n]["node_type"] == "jewel_socket" else base_reward[n])
                for n in main
                if tg.nodes_by_id[n]["node_type"] in {"notable", "keystone", "jewel_socket"}
            )
            small_rew = sum(base_reward[n] for n in main if tg.nodes_by_id[n]["node_type"] == "small")
            socket_pen = 8.0 * max(0, min_jewel_sockets - sockets)
            unspent_pen = 1.8 * max(0, point_budget - len(main))
            return notable_rew + 0.65 * small_rew - attribute_travel_penalty * attr_cnt - socket_pen - unspent_pen

        current, c0 = greedy_expand(current)
        total_cycle_pruned += c0

        # Global travel-chain polish + refill so zero long detours remain!
        terms_now = {start_id} | {
            n for n in current
            if tg.nodes_by_id[n]["node_type"] in {"notable", "keystone", "jewel_socket"}
            and (tg.nodes_by_id[n]["node_type"] != "notable" or base_reward[n] > 0.25)
        }
        current = GlobalTerminalRerouter(tg, tcfg).polish_steiner_chains(current, start_id, terms_now, wg)
        current, c_pol = greedy_expand(current)
        total_cycle_pruned += c_pol

        # Local 1-swap refinement: drop worst/overpriced non-required branch and refill
        for _ in range(6):
            base_sc = tree_score(current)
            branches = self.compute_branch_costs(current - {start_id}, start_id)
            improved = False
            # Inspect top-cost or lowest-ROI non-required, non-bridge branches
            candidates_drop = [
                b for b in branches
                if b["node_id"] not in req_ids and not b["is_bridge"] and b["marginal_points"] >= 3
            ][:6]
            for b in candidates_drop:
                drop_id = int(b["node_id"])
                trial = set(current) - {drop_id}
                pr = self.prune_tree(trial, start=start_id, goals=active_goals)
                trial = set(pr["main_node_ids"]) | {start_id}
                trial, c_add = greedy_expand(trial, forbidden={drop_id})
                if len(trial) - 1 <= point_budget and tree_score(trial) > base_sc + 0.3:
                    current = trial
                    total_cycle_pruned += c_add
                    improved = True
                    break
            if not improved:
                break

        # Final safety prune
        final_pr = self.prune_tree(current, start=start_id, goals=active_goals)
        total_cycle_pruned += len(final_pr.get("cycle_nodes_removed") or [])
        final_main = set(final_pr["main_node_ids"])

        attr_nodes = [n for n in final_main if self.is_attribute_travel(tg.nodes_by_id[n])]
        small_nodes = [n for n in final_main if tg.nodes_by_id[n]["node_type"] == "small"]
        notables = [
            {
                "id": n,
                "name": tg.nodes_by_id[n]["name"],
                "type": tg.nodes_by_id[n]["node_type"],
                "reward": round(base_reward[n], 2),
                "mods": tg.nodes_by_id[n]["mods"][:2],
            }
            for n in sorted(final_main)
            if tg.nodes_by_id[n]["node_type"] in {"notable", "keystone", "jewel_socket"}
        ]
        branches = self.compute_branch_costs(final_main, start_id)

        return {
            "start": tg.nodes_by_id[start_id]["name"],
            "point_budget": point_budget,
            "total_points": len(final_main),
            "unspent_points": max(0, point_budget - len(final_main)),
            "allocated_node_ids": sorted(final_main | {start_id}),
            "main_node_ids": sorted(final_main),
            "notables_count": sum(1 for x in notables if x["type"] == "notable"),
            "jewel_sockets_count": sum(1 for x in notables if x["type"] == "jewel_socket"),
            "small_nodes_count": len(small_nodes),
            "attribute_travel_nodes": len(attr_nodes),
            "attribute_travel_ratio": round(len(attr_nodes) / max(len(final_main), 1), 3),
            "travel_ratio": round(len(small_nodes) / max(len(final_main), 1), 3),
            "total_reward": round(tree_score(final_main | {start_id}), 2),
            "pruned_cycle_nodes_count": total_cycle_pruned,
            "key_nodes": notables,
            "costliest_branches": branches[:8],
            "unresolved": unresolved,
        }
