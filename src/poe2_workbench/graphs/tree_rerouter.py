"""Peninsula Cut Decomposition & Global Weighted Re-Steinerization for PoE2 Passive Trees."""

from __future__ import annotations

import heapq
from collections import deque
from typing import TYPE_CHECKING, Any

import networkx as nx
from networkx.algorithms.approximation import steiner_tree

if TYPE_CHECKING:
    from poe2_workbench.graphs.tree_algorithms import TreeOptimizationConfig
    from poe2_workbench.graphs.tree_graph import PassiveTreeGraph


class PeninsulaCutAnalyzer:
    """Decomposes an allocated tree along cut-edges to expose multi-notable highway expeditions (e.g. 13pts for 2 notables)."""

    def __init__(self, tree: PassiveTreeGraph, cfg: TreeOptimizationConfig | None = None) -> None:
        from poe2_workbench.graphs.tree_algorithms import TreeOptimizationConfig as _Cfg

        self.tree = tree
        self.cfg = cfg or _Cfg.from_settings()

    def find_peninsulas(
        self,
        main_alloc: set[int],
        start_id: int,
        profile: Any | None = None,
        *,
        protected_ids: set[int] | None = None,
    ) -> list[dict[str, Any]]:
        """Find multi-node peninsulas behind travel highways so live PoB2 evaluates their TRUE shared-trunk ROI/pt."""
        from poe2_workbench.graphs.tree_optimizer import PassiveTreeOptimizer

        tg = self.tree
        opt = PassiveTreeOptimizer(tg)
        prot = set(protected_ids or set())
        sub_nodes = set(main_alloc) | {start_id}
        sub_g = tg.graph.subgraph(sub_nodes)
        if start_id not in sub_g:
            return []
        comp = nx.node_connected_component(sub_g, start_id)
        sub_g = tg.graph.subgraph(comp)

        bridges = {tuple(sorted(e)) for e in nx.bridges(sub_g)}
        bfs_tree = nx.bfs_tree(sub_g, start_id)
        out: list[dict[str, Any]] = []
        seen_sets: set[tuple[int, ...]] = set()

        for u, v in bfs_tree.edges():
            if tuple(sorted((u, v))) not in bridges:
                continue
            desc = nx.descendants(bfs_tree, v) | {v}
            if desc & prot:
                continue
            pts = len(desc)
            if pts >= len(main_alloc) or pts < self.cfg.peninsula_min_points or pts > self.cfg.peninsula_max_points:
                continue
            if u != start_id and sub_g.degree(u) == 2 and tg.nodes_by_id[u]["node_type"] == "small":
                continue

            notables_in_desc = [
                n for n in desc if tg.nodes_by_id[n]["node_type"] in {"notable", "keystone", "jewel_socket"}
            ]
            if not notables_in_desc:
                continue

            dead_bridges = 0
            good_notables: list[int] = []
            for n in notables_in_desc:
                nd = tg.nodes_by_id[n]
                if nd["node_type"] == "notable" and profile is not None:
                    is_off, _ = profile.is_node_off_archetype(nd["mods"], name=nd["name"])
                    pre = float(profile.prefilter_score_node(nd["mods"], node_type="notable", name=nd["name"]))
                    if is_off or pre <= 0.35:
                        dead_bridges += 1
                        continue
                good_notables.append(n)

            pts_per_good = pts / max(len(good_notables), 1)
            if pts_per_good < self.cfg.peninsula_min_pts_per_notable and dead_bridges == 0 and len(notables_in_desc) <= 1:
                continue

            remove_ids = sorted(desc)
            key = tuple(remove_ids)
            if key in seen_sets:
                continue
            seen_sets.add(key)

            primary_id = good_notables[0] if good_notables else notables_in_desc[0]
            names = [tg.nodes_by_id[n]["name"] for n in notables_in_desc[:3]]
            attr_hops = sum(1 for d in remove_ids if opt.is_attribute_travel(tg.nodes_by_id[d]))
            out.append(
                {
                    "target_id": primary_id,
                    "label": f"Peninsula[{' + '.join(names)}] ({pts}pts)",
                    "node_type": tg.nodes_by_id[primary_id]["node_type"],
                    "remove_ids": remove_ids,
                    "marginal_points": pts,
                    "attr_hops": attr_hops,
                    "dead_bridge_notables": dead_bridges,
                    "is_collapsed_corridor": False,
                    "is_peninsula": True,
                    "notable_count": len(notables_in_desc),
                    "pts_per_notable": round(pts_per_good, 2),
                }
            )
        return out


class GlobalTerminalRerouter:
    """Global Weighted Re-Steinerization + Exact 2-Tree Cut-and-Reconnect travel-chain replacement."""

    def __init__(self, tree: PassiveTreeGraph, cfg: TreeOptimizationConfig | None = None) -> None:
        from poe2_workbench.graphs.tree_algorithms import TreeOptimizationConfig as _Cfg

        self.tree = tree
        self.cfg = cfg or _Cfg.from_settings()

    def _is_dead_terminal(self, nid: int, profile: Any | None) -> bool:
        nd = self.tree.nodes_by_id.get(nid)
        if not nd or profile is None or nd.get("node_type") != "notable":
            return False
        is_off, _ = profile.is_node_off_archetype(nd.get("mods") or [], name=str(nd.get("name") or ""))
        if is_off:
            return True
        return float(profile.prefilter_score_node(nd.get("mods") or [], node_type="notable", name=str(nd.get("name") or ""))) <= 0.10

    @staticmethod
    def _multi_source_shortest_bridge(
        wg: nx.Graph,
        comp_a: set[int],
        comp_b: set[int],
        node_costs: dict[int, float],
        max_cost: float,
    ) -> tuple[list[int], float] | None:
        dist: dict[int, float] = {}
        parent: dict[int, int | None] = {}
        pq: list[tuple[float, int]] = []
        for s in comp_a:
            if s in wg:
                dist[s] = 0.0
                parent[s] = None
                heapq.heappush(pq, (0.0, s))

        hit_b: int | None = None
        hit_cost = float("inf")
        while pq:
            d, u = heapq.heappop(pq)
            if d > max_cost + 1e-6:
                break
            if u in comp_b:
                hit_b = u
                hit_cost = d
                break
            if d > dist.get(u, float("inf")) + 1e-9:
                continue
            for v in wg.neighbors(u):
                step = 0.0 if v in comp_b else float(node_costs.get(v, 1.0))
                nd = d + step
                if nd < dist.get(v, float("inf")) - 1e-9 and nd <= max_cost + 1e-6:
                    dist[v] = nd
                    parent[v] = u
                    heapq.heappush(pq, (nd, v))

        if hit_b is None:
            return None
        interior: list[int] = []
        cur = parent.get(hit_b)
        while cur is not None and cur not in comp_a:
            if cur not in comp_b:
                interior.append(cur)
            cur = parent.get(cur)
        interior.reverse()
        return interior, hit_cost

    def polish_steiner_chains(
        self,
        tree_nodes: set[int],
        start_id: int,
        terminals: set[int],
        wg: nx.Graph,
    ) -> set[int]:
        from poe2_workbench.graphs.tree_optimizer import PassiveTreeOptimizer

        opt = PassiveTreeOptimizer(self.tree)
        node_costs: dict[int, float] = wg.graph.get("node_costs") or {n: 1.0 for n in wg.nodes()}
        work = set(tree_nodes) | {start_id}
        prot = set(terminals) | {start_id}

        for _ in range(8):
            pr = opt.prune_tree(work, start=start_id, protected_node_ids=prot)
            work = set(pr.get("allocated_node_ids") or work) | {start_id}
            sub = self.tree.graph.subgraph(work)
            if not nx.is_connected(sub):
                break

            visited_chain_nodes: set[int] = set()
            chains: list[list[int]] = []
            for n in sorted(work):
                if n in prot or n in visited_chain_nodes or sub.degree(n) != 2:
                    continue
                chain_set = {n}
                q = deque([n])
                while q:
                    cur = q.popleft()
                    for nb in sub.neighbors(cur):
                        if nb not in prot and nb not in chain_set and sub.degree(nb) == 2:
                            chain_set.add(nb)
                            q.append(nb)
                visited_chain_nodes |= chain_set
                chains.append(sorted(chain_set))

            chains.sort(key=len, reverse=True)
            improved = False
            for ch in chains:
                ch_set = set(ch)
                rem = work - ch_set
                comps = list(nx.connected_components(self.tree.graph.subgraph(rem)))
                if len(comps) != 2:
                    continue
                c_a, c_b = (comps[0], comps[1]) if start_id in comps[0] else (comps[1], comps[0])
                old_cost = sum(float(node_costs.get(x, 1.0)) for x in ch_set)
                res = self._multi_source_shortest_bridge(wg, c_a, c_b, node_costs, max_cost=old_cost - 0.04)
                if res is not None:
                    new_interior, new_cost = res
                    if len(new_interior) < len(ch_set) or (len(new_interior) == len(ch_set) and new_cost < old_cost - 0.08):
                        work = rem | set(new_interior)
                        improved = True
                        break
            if not improved:
                break

        pr_fin = opt.prune_tree(work, start=start_id, protected_node_ids=prot)
        return set(pr_fin.get("allocated_node_ids") or work) | {start_id}

    def reroute_globally(
        self,
        main_alloc: set[int],
        start_id: int,
        profile: Any | None = None,
        *,
        protected_ids: set[int] | None = None,
    ) -> dict[str, Any]:
        from poe2_workbench.graphs.tree_algorithms import ArchetypeWeightedRouter
        from poe2_workbench.graphs.tree_optimizer import PassiveTreeOptimizer

        tg = self.tree
        opt = PassiveTreeOptimizer(tg)
        prot = set(protected_ids or set()) | {start_id}
        terminals: set[int] = set(prot)
        for n in main_alloc:
            nd = tg.nodes_by_id.get(n)
            if not nd:
                continue
            if nd["node_type"] in {"keystone", "jewel_socket"} or (
                nd["node_type"] == "notable" and not self._is_dead_terminal(n, profile)
            ):
                terminals.add(n)

        wg = ArchetypeWeightedRouter(tg, self.cfg).build_weighted_subgraph(start_id, profile, protected_terminals=terminals)
        node_costs: dict[int, float] = wg.graph.get("node_costs") or {}
        cand_polished = self.polish_steiner_chains(set(main_alloc) | {start_id}, start_id, terminals, wg)

        reach_terms = [t for t in sorted(terminals) if t in wg]
        if len(reach_terms) >= 2:
            st = steiner_tree(wg, reach_terms, weight="weight")
            pr_st = opt.prune_tree(list(st.nodes()), start=start_id, protected_node_ids=set(reach_terms))
            cand_steiner = self.polish_steiner_chains(
                set(pr_st.get("allocated_node_ids") or st.nodes()), start_id, set(reach_terms), wg
            )
        else:
            cand_steiner = cand_polished

        best = min(
            (cand_polished, cand_steiner),
            key=lambda nodes: (len(nodes - {start_id}), round(sum(float(node_costs.get(x, 1.0)) for x in (nodes - {start_id})), 4)),
        )
        best_main = best - {start_id}
        return {
            "changed": bool((best_main - set(main_alloc)) or (set(main_alloc) - best_main)),
            "main_node_ids": sorted(best_main),
            "add_ids": sorted(best_main - set(main_alloc)),
            "remove_ids": sorted(set(main_alloc) - best_main),
            "net_point_delta": len(best_main) - len(main_alloc),
            "points_before": len(main_alloc),
            "points_after": len(best_main),
        }
