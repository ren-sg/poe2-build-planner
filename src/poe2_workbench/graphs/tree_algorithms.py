"""Advanced OOP passive tree optimization & global topology algorithms for PoE2.

Provides seven composable algorithms driven by `settings.yaml -> tree_optimization`:
1. `ArchetypeWeightedRouter`: Dynamic edge weights avoiding dead/off-archetype notables and hugging useful clusters.
2. `SubtreeBranchExtractor`: Collapses dead-corridor subtrees AND shared-trunk peninsulas into atomic removable branches.
3. `PeninsulaCutAnalyzer`: Rooted cut-edge decomposition exposing multi-notable highway expeditions (e.g. 13 pts for 2 notables).
4. `GlobalTerminalRerouter`: Global Weighted Re-Steinerization + Exact 2-Tree Cut-and-Reconnect travel-chain replacement.
5. `BridgeShortcutRerouter`: Local 2-opt graph cycle-bridge rerouting (up to `max_bridge_points`).
6. `KnapsackBranchSwapper`: Exact branch-and-bound `k-for-m` multi-branch swapping over live PoB2 evaluations.
7. `StarterComfortScorer`: Rewards 1-point picks, starter-zone nodes, and Comfort stats (AoE, Speed, Mobility, Range).
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from typing import Any

import networkx as nx
from networkx.algorithms.approximation import steiner_tree

from poe2_workbench.config import Settings, get_settings
from poe2_workbench.graphs.tree_graph import PassiveTreeGraph
from poe2_workbench.graphs.tree_rerouter import GlobalTerminalRerouter, PeninsulaCutAnalyzer

__all__ = [
    "ArchetypeWeightedRouter",
    "BridgeShortcutProposal",
    "BridgeShortcutRerouter",
    "GlobalTerminalRerouter",
    "KnapsackBranchSwapper",
    "PeninsulaCutAnalyzer",
    "StarterComfortScorer",
    "SubtreeBranchExtractor",
    "TreeOptimizationConfig",
]

COMFORT_MOD_KEYWORDS: tuple[str, ...] = (
    "movement speed",
    "attack speed",
    "cast speed",
    "skill speed",
    "area of effect",
    "melee strike range",
    "slowing potency",
    "cost efficiency",
    "faster start of energy shield recharge",
    "mana on kill",
)


@dataclass
class TreeOptimizationConfig:
    """Typed view of `settings.yaml -> tree_optimization`."""

    socket_static_reward: float = 6.2
    socket_live_roi_multiplier: float = 0.65
    socket_max_travel_points: int = 3
    socket_dead_bridge_penalty: float = 2.5
    allow_drop_socketed_in_optimize: bool = True

    dead_notable_traversal_penalty: float = 2.8
    attr_highway_penalty: float = 0.25
    useful_node_discount: float = 0.35
    starter_zone_discount: float = 0.20

    starter_radius_hops: int = 6
    starter_node_bonus: float = 0.40
    one_point_bonus: float = 0.50
    comfort_stat_bonus: float = 0.35
    guarantee_nearby_hops: int = 2

    bridge_enabled: bool = True
    bridge_max_points: int = 4
    bridge_min_tree_distance: int = 5
    bridge_max_net_extra_points: int = 1
    bridge_max_candidates: int = 12

    knapsack_enabled: bool = True
    knapsack_max_drop_branches: int = 2
    knapsack_max_add_branches: int = 5
    knapsack_max_budget_points: int = 16
    knapsack_min_total_gain: float = 0.45
    collapse_dead_corridors: bool = True

    peninsula_min_points: int = 5
    peninsula_max_points: int = 26
    peninsula_min_pts_per_notable: float = 3.4

    @classmethod
    def from_settings(cls, settings: Settings | None = None) -> TreeOptimizationConfig:
        raw = (settings or get_settings()).tree_optimization()
        js = raw["jewel_sockets"]
        rt = raw["routing"]
        sc = raw["starter_and_comfort"]
        br = raw["bridge_shortcuts"]
        ks = raw["knapsack_swaps"]
        return cls(
            socket_static_reward=float(js["static_reward"]),
            socket_live_roi_multiplier=float(js["live_roi_multiplier"]),
            socket_max_travel_points=int(js["max_travel_points"]),
            socket_dead_bridge_penalty=float(js["dead_bridge_notable_penalty"]),
            allow_drop_socketed_in_optimize=bool(js["allow_drop_socketed_in_optimize"]),
            dead_notable_traversal_penalty=float(rt["dead_notable_traversal_penalty"]),
            attr_highway_penalty=float(rt["attr_highway_penalty"]),
            useful_node_discount=float(rt["useful_node_discount"]),
            starter_zone_discount=float(rt["starter_zone_discount"]),
            starter_radius_hops=int(sc["starter_radius_hops"]),
            starter_node_bonus=float(sc["starter_node_bonus"]),
            one_point_bonus=float(sc["one_point_bonus"]),
            comfort_stat_bonus=float(sc["comfort_stat_bonus"]),
            guarantee_nearby_hops=int(sc["guarantee_nearby_hops"]),
            bridge_enabled=bool(br["enabled"]),
            bridge_max_points=int(br["max_bridge_points"]),
            bridge_min_tree_distance=int(br["min_existing_tree_distance"]),
            bridge_max_net_extra_points=int(br["max_net_extra_points"]),
            bridge_max_candidates=int(br["max_candidates_per_pass"]),
            knapsack_enabled=bool(ks["enabled"]),
            knapsack_max_drop_branches=int(ks["knapsack_max_drop_branches"] if "knapsack_max_drop_branches" in ks else ks["max_drop_branches"]),
            knapsack_max_add_branches=int(ks["max_add_branches"]),
            knapsack_max_budget_points=int(ks["max_budget_points"]),
            knapsack_min_total_gain=float(ks["min_total_gain"]),
            collapse_dead_corridors=bool(ks["collapse_dead_corridors"]),
        )


class StarterComfortScorer:
    """Computes starter-zone distances, comfort bonuses, and socket ROI adjustments."""

    def __init__(
        self,
        tree: PassiveTreeGraph,
        start_id: int,
        cfg: TreeOptimizationConfig,
    ) -> None:
        self.tree = tree
        self.start_id = start_id
        self.cfg = cfg
        self._start_dist: dict[int, int] = dict(
            nx.single_source_shortest_path_length(tree.graph, start_id, cutoff=max(1, cfg.starter_radius_hops))
        )

    def is_in_starter_zone(self, node_id: int) -> bool:
        d = self._start_dist.get(node_id)
        return d is not None and 0 < d <= self.cfg.starter_radius_hops

    @staticmethod
    def has_comfort_mods(mods: list[str]) -> bool:
        blob = " ".join(mods).lower()
        return any(kw in blob for kw in COMFORT_MOD_KEYWORDS)

    def adjust_live_roi(
        self,
        *,
        node_id: int,
        node_type: str,
        raw_roi: float,
        points: int,
        mods: list[str],
        dead_bridge_notables: int = 0,
        is_off_archetype: bool = False,
    ) -> float:
        """Apply socket discount, dead-bridge penalty, and starter/1-pt comfort bonus to live ROI/pt."""
        if is_off_archetype:
            return round(min(float(raw_roi), -1.0), 4)
        score = float(raw_roi)
        low_type = str(node_type or "").lower()
        if low_type in {"jewel_socket", "jewel", "socket"}:
            score *= self.cfg.socket_live_roi_multiplier
            if points > self.cfg.socket_max_travel_points:
                score -= 0.90 * (points - self.cfg.socket_max_travel_points)
            if dead_bridge_notables > 0:
                score -= (self.cfg.socket_dead_bridge_penalty * dead_bridge_notables) / max(1, points)
        else:
            if dead_bridge_notables > 0:
                score -= (0.75 * self.cfg.socket_dead_bridge_penalty * dead_bridge_notables) / max(1, points)
            has_comf = self.has_comfort_mods(mods)
            if has_comf and score >= -0.05:
                score += self.cfg.comfort_stat_bonus / max(1.0, float(points))
            if points == 1 and score > 0.0:
                score += self.cfg.one_point_bonus
            if self.is_in_starter_zone(node_id) and score > 0.0:
                score += self.cfg.starter_node_bonus
        return round(score, 4)


class ArchetypeWeightedRouter:
    """Builds an archetype-weighted copy of the passive graph so routing avoids dead notables & long highways."""

    def __init__(self, tree: PassiveTreeGraph, cfg: TreeOptimizationConfig | None = None) -> None:
        self.tree = tree
        self.cfg = cfg or TreeOptimizationConfig.from_settings()

    def node_traversal_cost(
        self,
        nid: int,
        profile: Any | None,
        *,
        protected_terminals: set[int] | None = None,
        starter_nodes: set[int] | None = None,
    ) -> float:
        """Compute traversal cost of stepping onto node `nid`."""
        nd = self.tree.nodes_by_id.get(nid)
        if not nd:
            return 1.0
        if nd.get("ascendancy_name"):
            return 100.0
        ntype = nd.get("node_type")
        if ntype == "class_start" or (protected_terminals and nid in protected_terminals):
            return 0.72
        name = str(nd.get("name") or "")
        mods = nd.get("mods") or []
        is_attr = ntype == "small" and (name.lower() == "attribute" or (len(mods) == 1 and "+5 to" in mods[0].lower()))
        if is_attr:
            if profile is not None and getattr(profile, "is_stat_stacker", False):
                return 0.92
            return 1.0 + self.cfg.attr_highway_penalty

        if profile is None:
            return 1.0

        is_off, _ = profile.is_node_off_archetype(mods, name=name)
        pre = float(profile.prefilter_score_node(mods, node_type=str(ntype or "small"), name=name))
        if is_off or (ntype == "notable" and pre <= 0.0):
            return 1.0 + self.cfg.dead_notable_traversal_penalty
        if ntype == "small" and pre < 0.0:
            return 1.0 + (0.65 * self.cfg.dead_notable_traversal_penalty)

        cost = 1.0
        if pre >= 1.0:
            cost -= min(self.cfg.useful_node_discount, 0.09 * pre)
        if starter_nodes and nid in starter_nodes and pre > 0.0:
            cost -= self.cfg.starter_zone_discount
        return max(0.55, round(cost, 3))

    def build_weighted_subgraph(
        self,
        start_id: int,
        profile: Any | None,
        *,
        protected_terminals: set[int] | None = None,
    ) -> nx.Graph:
        """Create an archetype-weighted main-tree component graph for Steiner / shortest-path routing."""
        comp = nx.node_connected_component(self.tree.graph, start_id)
        main_nodes = [n for n in comp if not self.tree.nodes_by_id[n].get("ascendancy_name")]
        starter_nodes = set(
            nx.single_source_shortest_path_length(
                self.tree.graph, start_id, cutoff=max(1, self.cfg.starter_radius_hops)
            ).keys()
        )
        node_costs = {
            n: self.node_traversal_cost(
                n, profile, protected_terminals=protected_terminals, starter_nodes=starter_nodes
            )
            for n in main_nodes
        }
        g = nx.Graph()
        g.add_nodes_from(main_nodes)
        for u, v in self.tree.graph.subgraph(main_nodes).edges():
            w = 0.5 * (node_costs[u] + node_costs[v])
            g.add_edge(u, v, weight=round(w, 4), entry_cost=node_costs[v])
        g.graph["node_costs"] = node_costs
        return g

    def plan_weighted_steiner(
        self,
        start_id: int,
        terminals: list[int],
        profile: Any | None,
    ) -> list[int]:
        """Connect `start_id` + `terminals` using archetype-weighted Steiner + exact 2-Tree Cut-and-Reconnect."""
        uniq_terms: list[int] = [start_id]
        for t in terminals:
            if t not in uniq_terms and t in self.tree.nodes_by_id:
                uniq_terms.append(t)
        if len(uniq_terms) < 2:
            return uniq_terms
        g = self.build_weighted_subgraph(start_id, profile, protected_terminals=set(uniq_terms))
        reachable = [t for t in uniq_terms if t in g]
        if len(reachable) < 2:
            return reachable
        st = steiner_tree(g, reachable, weight="weight")
        from poe2_workbench.graphs.tree_optimizer import PassiveTreeOptimizer

        prot = set(reachable)
        pruned = PassiveTreeOptimizer(self.tree).prune_tree(
            list(st.nodes()), start=start_id, protected_node_ids=prot
        )
        base_nodes = set(pruned.get("allocated_node_ids") or st.nodes())
        # Polish Steiner approximation with exact 2-Tree Cut-and-Reconnect so zero suboptimal highways survive!
        polished = GlobalTerminalRerouter(self.tree, self.cfg).polish_steiner_chains(
            base_nodes, start_id, prot, g
        )
        return sorted(polished)


class SubtreeBranchExtractor:
    """Extracts leaf branches, collapsed dead-corridor subtrees, AND multi-notable highway peninsulas."""

    def __init__(self, tree: PassiveTreeGraph, cfg: TreeOptimizationConfig | None = None) -> None:
        self.tree = tree
        self.cfg = cfg or TreeOptimizationConfig.from_settings()

    def _is_dead_bridge_notable(self, nid: int, profile: Any | None) -> bool:
        nd = self.tree.nodes_by_id.get(nid)
        if not nd or nd.get("node_type") != "notable" or profile is None:
            return False
        mods = nd.get("mods") or []
        name = str(nd.get("name") or "")
        is_off, _ = profile.is_node_off_archetype(mods, name=name)
        if is_off:
            return True
        return float(profile.prefilter_score_node(mods, node_type="notable", name=name)) <= 0.35

    def extract_removable_branches(
        self,
        main_alloc: set[int],
        start_id: int,
        profile: Any | None = None,
        *,
        protected_ids: set[int] | None = None,
        include_peninsulas: bool = True,
    ) -> list[dict[str, Any]]:
        """Return removable leaf branches + collapsed dead-corridor subtrees + bloated highway peninsulas."""
        from poe2_workbench.graphs.tree_optimizer import PassiveTreeOptimizer

        tg = self.tree
        opt = PassiveTreeOptimizer(tg)
        sub_nodes = set(main_alloc) | {start_id}
        prot = set(protected_ids or set())
        important = [
            n for n in main_alloc if tg.nodes_by_id[n]["node_type"] in {"notable", "keystone", "jewel_socket"}
        ]
        important_set = set(important)

        branches: list[dict[str, Any]] = []
        seen_remove_sets: set[tuple[int, ...]] = set()

        # 1. Standard non-bridge leaves
        for target in sorted(important):
            if target in prot:
                continue
            rem = sub_nodes - {target}
            rem_g = tg.graph.subgraph(rem)
            if start_id not in rem_g:
                continue
            comp = nx.node_connected_component(rem_g, start_id)
            if any(x != target and x not in comp for x in important):
                continue
            dead_ids, _ = opt.find_removable_small_nodes(comp, start_id)
            remove_ids = sorted({target} | set(dead_ids))
            key = tuple(remove_ids)
            if key in seen_remove_sets:
                continue
            seen_remove_sets.add(key)
            branches.append(
                {
                    "target_id": target,
                    "label": tg.nodes_by_id[target]["name"],
                    "node_type": tg.nodes_by_id[target]["node_type"],
                    "remove_ids": remove_ids,
                    "marginal_points": len(remove_ids),
                    "attr_hops": sum(1 for d in dead_ids if opt.is_attribute_travel(tg.nodes_by_id[d])),
                    "dead_bridge_notables": 0,
                    "is_collapsed_corridor": False,
                    "is_peninsula": False,
                }
            )

        # 2. Collapsed dead-corridor subtrees (e.g. dead notable -> Jewel Socket)
        if self.cfg.collapse_dead_corridors:
            for bridge in sorted(important):
                if bridge in prot or not self._is_dead_bridge_notable(bridge, profile):
                    continue
                rem = sub_nodes - {bridge}
                rem_g = tg.graph.subgraph(rem)
                if start_id not in rem_g:
                    continue
                comp = nx.node_connected_component(rem_g, start_id)
                severed = sub_nodes - comp
                severed_important = severed & important_set
                if not severed_important or (severed_important & prot):
                    continue
                non_dead_terminals = [
                    n for n in severed_important if n != bridge and not self._is_dead_bridge_notable(n, profile)
                ]
                if len(non_dead_terminals) > 1:
                    continue
                dead_small, _ = opt.find_removable_small_nodes(comp, start_id)
                remove_ids = sorted(severed | set(dead_small))
                if len(remove_ids) > 12 or len(remove_ids) <= 1:
                    continue
                key = tuple(remove_ids)
                if key in seen_remove_sets:
                    continue
                seen_remove_sets.add(key)
                primary_id = non_dead_terminals[0] if non_dead_terminals else bridge
                dead_bridges_count = sum(1 for n in severed_important if self._is_dead_bridge_notable(n, profile))
                branches.append(
                    {
                        "target_id": primary_id,
                        "label": f"{tg.nodes_by_id[primary_id]['name']} [corridor via {tg.nodes_by_id[bridge]['name']}]",
                        "node_type": tg.nodes_by_id[primary_id]["node_type"],
                        "remove_ids": remove_ids,
                        "marginal_points": len(remove_ids),
                        "attr_hops": sum(
                            1 for d in remove_ids if d != primary_id and opt.is_attribute_travel(tg.nodes_by_id[d])
                        ),
                        "dead_bridge_notables": dead_bridges_count,
                        "is_collapsed_corridor": True,
                        "is_peninsula": False,
                    }
                )

        # 3. Multi-notable highway peninsulas (fixes spending 11-15 travel nodes for 2 mediocre notables!)
        if include_peninsulas:
            for pen in PeninsulaCutAnalyzer(tg, self.cfg).find_peninsulas(
                main_alloc, start_id, profile=profile, protected_ids=prot
            ):
                key = tuple(pen["remove_ids"])
                if key not in seen_remove_sets:
                    seen_remove_sets.add(key)
                    branches.append(pen)

        return branches


@dataclass
class BridgeShortcutProposal:
    """A 2-opt tree reroute proposal: add short bridge `add_ids`, drop longer detour `remove_ids`."""

    add_ids: list[int]
    remove_ids: list[int]
    net_point_delta: int
    bridge_anchor_u: int
    bridge_anchor_v: int
    useful_bridge_notables: list[str] = field(default_factory=list)
    dropped_dead_notables: list[str] = field(default_factory=list)
    heuristic_score: float = 0.0


class BridgeShortcutRerouter:
    """2-opt cycle-bridge rerouting: detects 1..max_bridge_points shortcuts that compress detours or grab starter notables."""

    def __init__(self, tree: PassiveTreeGraph, cfg: TreeOptimizationConfig | None = None) -> None:
        self.tree = tree
        self.cfg = cfg or TreeOptimizationConfig.from_settings()

    def find_shortcuts(
        self,
        main_alloc: set[int],
        start_id: int,
        profile: Any | None = None,
        *,
        protected_ids: set[int] | None = None,
    ) -> list[BridgeShortcutProposal]:
        if not self.cfg.bridge_enabled:
            return []
        tg = self.tree
        sub_nodes = set(main_alloc) | {start_id}
        sub_g = tg.graph.subgraph(sub_nodes)
        if not nx.is_connected(sub_g):
            comp = nx.node_connected_component(sub_g, start_id)
            sub_nodes = set(comp)
            sub_g = tg.graph.subgraph(sub_nodes)

        prot = set(protected_ids or set()) | {start_id}
        keep_terminals = {
            n
            for n in sub_nodes
            if n in prot
            or (
                tg.nodes_by_id[n]["node_type"] in {"notable", "keystone", "jewel_socket"}
                and not self._is_droppable_detour_notable(n, profile)
            )
        }
        tree_dists = dict(nx.all_pairs_shortest_path_length(sub_g))
        proposals: list[BridgeShortcutProposal] = []
        seen_pairs: set[tuple[tuple[int, ...], tuple[int, ...]]] = set()

        boundary = {
            nb
            for u in sub_nodes
            for nb in tg.graph.neighbors(u)
            if nb not in sub_nodes and not tg.nodes_by_id[nb].get("ascendancy_name")
        }

        visited_bridges: set[tuple[int, ...]] = set()
        for b0 in sorted(boundary):
            q: deque[list[int]] = deque([[b0]])
            while q:
                bpath = q.popleft()
                last = bpath[-1]
                start_anchors = [nb for nb in tg.graph.neighbors(bpath[0]) if nb in sub_nodes]
                end_anchors = [nb for nb in tg.graph.neighbors(last) if nb in sub_nodes]
                if start_anchors and end_anchors:
                    for u in start_anchors:
                        for v in end_anchors:
                            if u == v:
                                continue
                            cur_d = tree_dists.get(u, {}).get(v, 0)
                            if cur_d < self.cfg.bridge_min_tree_distance:
                                continue
                            bkey = tuple(sorted(bpath))
                            if bkey in visited_bridges:
                                continue
                            visited_bridges.add(bkey)
                            prop = self._evaluate_bridge(sub_nodes, start_id, u, v, bpath, keep_terminals, profile)
                            if prop is not None:
                                pkey = (tuple(prop.add_ids), tuple(prop.remove_ids))
                                if pkey not in seen_pairs:
                                    seen_pairs.add(pkey)
                                    proposals.append(prop)
                if len(bpath) < self.cfg.bridge_max_points:
                    for nxt in tg.graph.neighbors(last):
                        if nxt not in sub_nodes and nxt not in bpath and not tg.nodes_by_id[nxt].get("ascendancy_name"):
                            q.append(bpath + [nxt])

        proposals.sort(key=lambda p: p.heuristic_score, reverse=True)
        return proposals[: self.cfg.bridge_max_candidates]

    def _is_droppable_detour_notable(self, nid: int, profile: Any | None) -> bool:
        nd = self.tree.nodes_by_id.get(nid)
        if not nd or nd.get("node_type") != "notable" or profile is None:
            return False
        mods = nd.get("mods") or []
        name = str(nd.get("name") or "")
        is_off, _ = profile.is_node_off_archetype(mods, name=name)
        if is_off:
            return True
        return float(profile.prefilter_score_node(mods, node_type="notable", name=name)) <= 0.25

    def _evaluate_bridge(
        self,
        sub_nodes: set[int],
        start_id: int,
        u: int,
        v: int,
        bpath: list[int],
        keep_terminals: set[int],
        profile: Any | None,
    ) -> BridgeShortcutProposal | None:
        tg = self.tree
        sub_g = tg.graph.subgraph(sub_nodes)
        try:
            old_path = nx.shortest_path(sub_g, u, v)
        except nx.NetworkXNoPath:
            return None

        trial_nodes = set(sub_nodes) | set(bpath)
        removed: list[int] = []
        for cand in old_path[1:-1]:
            if cand in keep_terminals or cand in bpath:
                continue
            rem_set = trial_nodes - {cand}
            rem_g = tg.graph.subgraph(rem_set)
            if start_id not in rem_g:
                continue
            comp = nx.node_connected_component(rem_g, start_id)
            if keep_terminals.issubset(comp):
                trial_nodes = rem_set
                removed.append(cand)

        if not removed:
            return None

        from poe2_workbench.graphs.tree_optimizer import PassiveTreeOptimizer

        opt = PassiveTreeOptimizer(tg)
        dead_small, _ = opt.find_removable_small_nodes(trial_nodes, start_id, protected=keep_terminals | set(bpath))
        for d in dead_small:
            if d not in bpath and d not in keep_terminals and d not in removed:
                removed.append(d)

        net_delta = len(bpath) - len(removed)
        useful_notables: list[str] = []
        bridge_bonus = 0.0
        for bn in bpath:
            nd = tg.nodes_by_id[bn]
            if nd["node_type"] == "notable":
                pre = float(profile.prefilter_score_node(nd["mods"], node_type="notable", name=nd["name"])) if profile else 1.0
                if pre > 0.5:
                    useful_notables.append(nd["name"])
                    bridge_bonus += min(4.0, pre * 0.6)
                elif pre < 0.0:
                    return None

        dropped_dead = [tg.nodes_by_id[r]["name"] for r in removed if tg.nodes_by_id[r]["node_type"] == "notable"]
        if net_delta > 0:
            if net_delta > self.cfg.bridge_max_net_extra_points or not useful_notables:
                return None

        h_score = (-net_delta * 2.5) + bridge_bonus + (1.5 * len(dropped_dead))
        if h_score <= 0.0:
            return None
        return BridgeShortcutProposal(
            add_ids=sorted(bpath),
            remove_ids=sorted(removed),
            net_point_delta=net_delta,
            bridge_anchor_u=u,
            bridge_anchor_v=v,
            useful_bridge_notables=useful_notables,
            dropped_dead_notables=dropped_dead,
            heuristic_score=round(h_score, 3),
        )


class KnapsackBranchSwapper:
    """Exact branch-and-bound 0/1 knapsack `k-for-m` swapper supporting large peninsula drops (up to 24 pts)."""

    def __init__(self, cfg: TreeOptimizationConfig | None = None) -> None:
        self.cfg = cfg or TreeOptimizationConfig.from_settings()

    def find_best_swap(
        self,
        *,
        alloc_branches: list[dict[str, Any]],
        add_candidates: list[dict[str, Any]],
        unspent_points: int,
        min_gain: float | None = None,
    ) -> dict[str, Any] | None:
        if not self.cfg.knapsack_enabled or not alloc_branches or not add_candidates:
            return None
        threshold = self.cfg.knapsack_min_total_gain if min_gain is None else float(min_gain)

        worst_pool = sorted(alloc_branches, key=lambda b: float(b["adjusted_roi"]))[:6]
        drop_combos: list[list[dict[str, Any]]] = [[b] for b in worst_pool]
        if self.cfg.knapsack_max_drop_branches >= 2:
            for i in range(len(worst_pool)):
                for j in range(i + 1, len(worst_pool)):
                    s1 = set(worst_pool[i]["remove_ids"])
                    s2 = set(worst_pool[j]["remove_ids"])
                    if s1.isdisjoint(s2):
                        drop_combos.append([worst_pool[i], worst_pool[j]])

        top_adds = sorted(
            [c for c in add_candidates if float(c.get("adjusted_roi", c.get("reward_per_point", 0.0))) > 0.15],
            key=lambda c: float(c.get("adjusted_roi", c.get("reward_per_point", 0.0))),
            reverse=True,
        )[:22]
        if not top_adds:
            return None

        best_plan: dict[str, Any] | None = None
        best_net_gain = threshold

        for drops in drop_combos:
            drop_pts = sum(int(d["marginal_points"]) for d in drops)
            # Dynamically expand budget when dropping a large 12-20pt peninsula so freed points aren't stranded!
            budget = min(24, max(self.cfg.knapsack_max_budget_points, int(unspent_points) + drop_pts))
            budget = min(budget, int(unspent_points) + drop_pts)
            if budget <= 0:
                continue
            max_adds = max(self.cfg.knapsack_max_add_branches, min(7, (budget + 1) // 2))
            drop_total_reward = sum(
                float(d["adjusted_roi"]) * max(1, int(d["marginal_points"])) for d in drops
            )
            dropped_ids = {int(x) for d in drops for x in d["remove_ids"]}

            chosen_adds, add_total_reward, add_pts = self._solve_exact_subset(
                top_adds, budget, max_adds, dropped_ids
            )
            if not chosen_adds:
                continue
            net_gain = add_total_reward - drop_total_reward
            if net_gain > best_net_gain:
                best_net_gain = net_gain
                best_plan = {
                    "drops": drops,
                    "adds": chosen_adds,
                    "drop_ids": sorted(dropped_ids),
                    "add_ids": sorted({int(x) for a in chosen_adds for x in a["path_node_ids"]}),
                    "drop_points": drop_pts,
                    "add_points": add_pts,
                    "drop_total_reward": round(drop_total_reward, 3),
                    "add_total_reward": round(add_total_reward, 3),
                    "net_reward_gain": round(net_gain, 3),
                }
        return best_plan

    @staticmethod
    def _solve_exact_subset(
        candidates: list[dict[str, Any]],
        budget: int,
        max_items: int,
        excluded_ids: set[int],
    ) -> tuple[list[dict[str, Any]], float, int]:
        """Fast upper-bound-pruned branch-and-bound subset selection (sorted by ROI descending)."""
        best_pick: list[dict[str, Any]] = []
        best_val = 0.0
        best_cost = 0

        items: list[tuple[dict[str, Any], set[int], int, float, float]] = []
        for c in candidates:
            pset = {int(x) for x in (c.get("path_node_ids") or [c["node_id"]])}
            if pset & excluded_ids:
                continue
            cost = max(1, int(c.get("travel_points", len(pset))))
            if cost > budget:
                continue
            roi = float(c.get("adjusted_roi", c.get("reward_per_point", 0.0)))
            val = roi * cost
            items.append((c, pset, cost, val, roi))

        items.sort(key=lambda x: x[4], reverse=True)
        n = len(items)

        def dfs(
            idx: int,
            rem_budget: int,
            used_nodes: set[int],
            cur_pick: list[dict[str, Any]],
            cur_val: float,
            cur_cost: int,
        ) -> None:
            nonlocal best_pick, best_val, best_cost
            if cur_val > best_val + 1e-6:
                best_val = cur_val
                best_pick = list(cur_pick)
                best_cost = cur_cost
            if idx >= n or len(cur_pick) >= max_items or rem_budget <= 0:
                return
            # Fractional knapsack upper bound: items are sorted by ROI/pt descending!
            if cur_val + (rem_budget * items[idx][4]) <= best_val + 1e-6:
                return
            for i in range(idx, n):
                c, pset, cost, val, roi = items[i]
                if cur_val + (rem_budget * roi) <= best_val + 1e-6:
                    break
                if cost > rem_budget or (pset & used_nodes):
                    continue
                cur_pick.append(c)
                dfs(i + 1, rem_budget - cost, used_nodes | pset, cur_pick, cur_val + val, cur_cost + cost)
                cur_pick.pop()

        dfs(0, budget, set(), [], 0.0, 0)
        return best_pick, best_val, best_cost
