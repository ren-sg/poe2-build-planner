"""First-Principles Context-Aware Passive Tree Builder & Exact Attribute Deficit Solver.

Builds a complete, human-grade PoE2 passive tree from `class_start` tailored to the exact build context:
- Active skill tags & weapon family exclusions (no Poison/Projectile/Bow leaks on Melee Sword Cyclone!)
- Equipped unique & gear synergies (e.g. Beacon of Azis crit res-ignore, Cloak of Flame phys-as-fire, stat stackers)
- Parallel live-PoB2 isolated notable benchmarking across the class's reachable tree horizon (70/30 exploration)
- Comfort & utility valuation (Area of Effect, Movement/Attack/Cast/Skill Speed, Strike Range, Slowing Potency)
- Wheel-pair cluster synergy + Iterative Global Weighted Steiner & 2-Tree Cut-and-Reconnect (zero detour scars!)
- Jewel socket discipline (only 1-3 hop clean sockets matching real jewel count)
- Exact STR / DEX / INT requirement solver over flexible `+5 Attribute` travel nodes
"""

from __future__ import annotations

import heapq
import math
from typing import Any

import networkx as nx

from poe2_workbench.config import Settings, get_settings
from poe2_workbench.engine.sessions import BuildSessionManager
from poe2_workbench.graphs.tree_algorithms import (
    ArchetypeWeightedRouter,
    GlobalTerminalRerouter,
    StarterComfortScorer,
    TreeOptimizationConfig,
)
from poe2_workbench.graphs.tree_graph import PassiveTreeGraph
from poe2_workbench.graphs.tree_optimizer import PassiveTreeOptimizer
from poe2_workbench.hypotheses.dynamic_weights import DynamicBuildWeightProfile


class AttributeRequirementSolver:
    """Assigns exact per-node Strength/Dexterity/Intelligence choices on `+5 Attribute` nodes to satisfy gear/gems."""

    @staticmethod
    def solve_and_apply(
        manager: BuildSessionManager,
        session_id: str,
        tree_graph: PassiveTreeGraph,
        *,
        default_attribute: str = "Strength",
    ) -> dict[str, Any]:
        pat = manager.extract_patterns(session_id, include_allocated_ids=True)
        alloc_ids = [int(n) for n in (pat.get("allocated_node_ids") or []) if int(n) in tree_graph.nodes_by_id]
        opt = PassiveTreeOptimizer(tree_graph)
        attr_nodes = sorted(
            n
            for n in alloc_ids
            if not tree_graph.nodes_by_id[n].get("ascendancy_name")
            and opt.is_attribute_travel(tree_graph.nodes_by_id[n])
        )
        if not attr_nodes:
            return {"attr_nodes_total": 0, "overrides_applied": False, "counts": {}}

        # Normalize all flexible attribute nodes to `default_attribute` once if deficits exist, or compute exact base
        sess = manager.get(session_id)
        res0 = sess.scorecard.get("resources") or {}
        has_deficit_now = (
            float(res0.get("str", 0)) < float(res0.get("req_str", 0))
            or float(res0.get("dex", 0)) < float(res0.get("req_dex", 0))
            or float(res0.get("int", 0)) < float(res0.get("req_int", 0))
        )
        # Ensure known uniform baseline before computing exact base stats
        manager.patch(
            session_id,
            [{"op": "allocate_nodes", "nodes": attr_nodes, "attribute_cycle": [default_attribute]}],
            return_mode="delta",
        )
        res = manager.get(session_id).scorecard.get("resources") or {}
        total_n = len(attr_nodes)

        cur_map = {
            "Strength": float(res.get("str", 0.0) or 0.0),
            "Dexterity": float(res.get("dex", 0.0) or 0.0),
            "Intelligence": float(res.get("int", 0.0) or 0.0),
        }
        req_map = {
            "Strength": float(res.get("req_str", 0.0) or 0.0),
            "Dexterity": float(res.get("req_dex", 0.0) or 0.0),
            "Intelligence": float(res.get("req_int", 0.0) or 0.0),
        }
        base_map = dict(cur_map)
        base_map[default_attribute] = base_map.get(default_attribute, 0.0) - (5.0 * total_n)

        need_nodes: dict[str, int] = {}
        for attr in ("Strength", "Dexterity", "Intelligence"):
            gap = max(0.0, req_map[attr] - base_map[attr])
            need_nodes[attr] = int(math.ceil((gap - 1e-6) / 5.0)) if gap > 0 else 0

        # Allocate required nodes cleanly (prioritizing largest deficits first if total_n is tight)
        assigned: dict[str, str] = {}
        counts = {"Strength": 0, "Dexterity": 0, "Intelligence": 0}
        cursor = 0
        for attr in sorted(("Strength", "Dexterity", "Intelligence"), key=lambda a: -(req_map[a] - base_map[a])):
            take = min(need_nodes[attr], total_n - cursor)
            for _ in range(max(0, take)):
                assigned[str(attr_nodes[cursor])] = attr
                counts[attr] += 1
                cursor += 1

        while cursor < total_n:
            assigned[str(attr_nodes[cursor])] = default_attribute
            counts[default_attribute] += 1
            cursor += 1

        needs_mixed = any(v != default_attribute for v in assigned.values())
        if needs_mixed:
            manager.patch(
                session_id,
                [{"op": "allocate_nodes", "nodes": attr_nodes, "attribute_overrides": assigned}],
                return_mode="delta",
            )
        return {
            "attr_nodes_total": total_n,
            "overrides_applied": bool(needs_mixed or has_deficit_now),
            "counts": counts,
        }


class ContextTreeBuilder:
    """Synthesizes an entire passive tree from `class_start` using parallel live-PoB2 & global Steiner routing."""

    def __init__(
        self,
        manager: BuildSessionManager,
        tree_graph: PassiveTreeGraph,
        *,
        settings: Settings | None = None,
    ) -> None:
        self.manager = manager
        self.tree = tree_graph
        self.settings = settings or getattr(manager, "settings", None) or get_settings()
        self.cfg = TreeOptimizationConfig.from_settings(self.settings)

    def _select_preferred_surplus_attribute(self, profile: DynamicBuildWeightProfile) -> str:
        """Choose best surplus `+5 Attribute` stat once gear/gem requirements are met."""
        if profile.resolved_pool == "pure_es":
            return "Intelligence"
        if profile.resolved_pool == "pure_life":
            return "Strength"
        return profile.default_attribute

    @staticmethod
    def _multi_source_dijkstra(
        wg: nx.Graph,
        sources: set[int],
        node_costs: dict[int, float],
        max_hops: int,
    ) -> tuple[dict[int, float], dict[int, int], dict[int, int | None]]:
        wdist: dict[int, float] = {}
        hops: dict[int, int] = {}
        parent: dict[int, int | None] = {}
        pq: list[tuple[float, int, int]] = []
        for s in sources:
            if s in wg:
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
            for v in wg.neighbors(u):
                nh = h + 1
                nwd = wd + float(node_costs.get(v, 1.0))
                if nwd < wdist.get(v, float("inf")) - 1e-9:
                    wdist[v] = nwd
                    hops[v] = nh
                    parent[v] = u
                    heapq.heappush(pq, (nwd, nh, v))
        return wdist, hops, parent

    @staticmethod
    def _reconstruct_path(nid: int, parent: dict[int, int | None]) -> list[int]:
        out: list[int] = []
        cur: int | None = nid
        while cur is not None and parent.get(cur) is not None:
            out.append(cur)
            cur = parent.get(cur)
        out.reverse()
        return out

    def _shortlist_horizon_notables(
        self,
        start_id: int,
        profile: DynamicBuildWeightProfile,
        *,
        live_nodes: dict[int, dict[str, Any]] | None = None,
        max_horizon_hops: int = 20,
        batch_size: int = 64,
        exploration_ratio: float = 0.30,
        hint_notable_names: set[str] | None = None,
        overused_names: set[str] | None = None,
    ) -> tuple[list[dict[str, Any]], int]:
        """Shortlist reachable notables around `start_id` using live class-resolved PoB2 mods."""
        tg = self.tree
        start_dists = dict(nx.single_source_shortest_path_length(tg.graph, start_id, cutoff=max_horizon_hops))
        hints_low = {h.lower() for h in (hint_notable_names or set())}
        overused_low = {o.lower() for o in (overused_names or set())}

        pool: list[dict[str, Any]] = []
        for nid, d in start_dists.items():
            if d <= 0:
                continue
            nd = tg.nodes_by_id.get(nid)
            if not nd or nd.get("ascendancy_name") or nd.get("node_type") != "notable":
                continue
            live_nd = (live_nodes or {}).get(nid)
            mods = list((live_nd.get("mods") if live_nd else None) or nd.get("mods") or [])
            name = str((live_nd.get("name") if live_nd else None) or nd.get("name") or "")
            is_off, _ = profile.is_node_off_archetype(mods, name=name)
            if is_off:
                continue
            pre = profile.prefilter_score_node(mods, node_type="notable", name=name)
            is_hint = name.lower() in hints_low
            if pre <= 0.15 and not is_hint and d > self.cfg.starter_radius_hops:
                continue
            if pre < -1.5:
                continue
            # Distance-discounted pre-rank so nearby & mid-range clusters take priority over 20-hop treks
            dist_factor = math.sqrt(max(1.5, float(d)))
            hint_boost = 0.85 if is_hint else 0.0
            rank_pre = (pre + hint_boost) / dist_factor
            pool.append(
                {
                    "target_id": nid,
                    "label": name,
                    "node_type": "notable",
                    "add_ids": [nid],
                    "isolated": True,
                    "hops_from_start": d,
                    "prefilter_score": pre,
                    "rank_pre": round(rank_pre, 4),
                    "is_hint": is_hint,
                    "is_novel": (name.lower() not in overused_low) and not is_hint,
                }
            )

        exploit_k = max(1, int(round(batch_size * (1.0 - exploration_ratio))))
        explore_k = max(1, batch_size - exploit_k)

        pool.sort(key=lambda c: (c["hops_from_start"] <= self.cfg.starter_radius_hops and c["prefilter_score"] > 0.8, c["rank_pre"]), reverse=True)
        chosen: list[dict[str, Any]] = []
        chosen_ids: set[int] = set()

        for c in pool:
            if len(chosen) >= exploit_k:
                break
            chosen.append(c)
            chosen_ids.add(c["target_id"])

        novel_cands = [c for c in pool if c["target_id"] not in chosen_ids and c["is_novel"] and c["prefilter_score"] >= 0.2]
        novel_cands.sort(key=lambda c: (-c["hops_from_start"], c["prefilter_score"]), reverse=True)
        # Interleave close & mid-range novel notables
        novel_cands.sort(key=lambda c: (c["prefilter_score"] / max(2.0, float(c["hops_from_start"]) * 0.7)), reverse=True)
        novel_count = 0
        for c in novel_cands[:explore_k]:
            chosen.append(c)
            chosen_ids.add(c["target_id"])
            novel_count += 1

        for c in pool:
            if len(chosen) >= batch_size:
                break
            if c["target_id"] not in chosen_ids:
                chosen.append(c)
                chosen_ids.add(c["target_id"])

        return chosen, novel_count

    def build_tree_for_session(
        self,
        session_id: str,
        profile: DynamicBuildWeightProfile,
        *,
        point_budget: int | None = None,
        required_targets: list[int | str] | None = None,
        keep_existing_keystones: bool = True,
        max_horizon_hops: int = 18,
        candidate_batch_size: int = 58,
        exploration_ratio: float = 0.30,
        hint_notable_names: set[str] | None = None,
        overused_names: set[str] | None = None,
    ) -> dict[str, Any]:
        """Synthesize a clean, globally routed passive tree from `class_start` for `session_id`."""
        tg = self.tree
        opt = PassiveTreeOptimizer(tg)
        sess = self.manager.get(session_id)
        ch = sess.scorecard.get("character") or {}
        pat = self.manager.extract_patterns(session_id, include_allocated_ids=True)

        all_existing = {int(n) for n in (pat.get("allocated_node_ids") or []) if int(n) in tg.nodes_by_id}
        asc_nodes = sorted(
            n for n in all_existing if tg.nodes_by_id[n].get("ascendancy_name") or tg.nodes_by_id[n]["node_type"] == "ascendancy_start"
        )
        start_id = None
        for n in all_existing:
            if tg.nodes_by_id[n]["node_type"] == "class_start":
                start_id = n
                break
        if start_id is None:
            start_id = tg.resolve_node(str(ch.get("class_name") or ""))
        if start_id is None:
            return {"error": f"Could not resolve class_start for session {session_id}"}

        budget = point_budget if point_budget is not None else int(ch.get("max_passive_points", 115) or 115)
        budget = max(10, min(123, budget))

        # Preserve requested targets & beneficial existing keystones
        req_ids: set[int] = set()
        for t in required_targets or []:
            nid = tg.resolve_node(t)
            if nid is not None and not tg.nodes_by_id[nid].get("ascendancy_name") and nid != start_id:
                req_ids.add(nid)
        if keep_existing_keystones:
            for n in all_existing:
                if tg.nodes_by_id[n]["node_type"] == "keystone":
                    is_off, _ = profile.is_node_off_archetype(tg.nodes_by_id[n]["mods"], name=tg.nodes_by_id[n]["name"])
                    if not is_off:
                        req_ids.add(n)

        # 1. Create clean baseline XML (main tree reset to start_id, preserving Ascendancy + items + skills).
        #    When `profile.uses_crit` is active, attach a mid-build crit calibration mod ONLY for isolated notable
        #    ranking so bilinear Crit Chance x Crit Damage Bonus notables aren't undervalued on a 0-node reset tree!
        reset_ops: list[dict[str, Any]] = [{"op": "reset_tree"}]
        base_keep = [start_id, *asc_nodes]
        reset_ops.append({"op": "allocate_nodes", "nodes": base_keep})
        if profile.uses_crit:
            reset_ops.append(
                {
                    "op": "set_config",
                    "append_custom_mods": "100% increased Critical Hit Chance\n55% increased Critical Damage Bonus",
                }
            )
        probe_res = self.manager.pool.call("patch_build", {"base_xml": sess.xml, "ops": reset_ops, "return_xml": True})
        clean_xml = str(probe_res["xml"])

        # Resolve LIVE class-specific PoB2 node names & mods across the reachable horizon (fixes Huntress/Witch overrides!)
        horizon_ids = [
            nid
            for nid in nx.single_source_shortest_path_length(tg.graph, start_id, cutoff=max_horizon_hops).keys()
            if nid in tg.nodes_by_id and not tg.nodes_by_id[nid].get("ascendancy_name")
        ]
        insp_res = self.manager.pool.call(
            "evaluate_tree_power",
            {"base_xml": clean_xml, "inspect_nodes": horizon_ids, "include_allocated_info": False},
        )
        live_nodes: dict[int, dict[str, Any]] = {
            int(nd["node_id"]): nd for nd in (insp_res.get("inspected_nodes") or []) if nd.get("node_id") is not None
        }

        # 2. Shortlist & benchmark reachable notables in parallel live PoB2!
        shortlist, novel_tested = self._shortlist_horizon_notables(
            start_id,
            profile,
            live_nodes=live_nodes,
            max_horizon_hops=max_horizon_hops,
            batch_size=candidate_batch_size,
            exploration_ratio=exploration_ratio,
            hint_notable_names=hint_notable_names,
            overused_names=overused_names,
        )
        power = self.manager.pool.parallel_tree_power(
            clean_xml,
            add_branches=shortlist,
            default_attribute=profile.default_attribute,
            include_allocated_info=False,
        )

        comfort_scorer = StarterComfortScorer(tg, start_id, self.cfg)
        notable_value: dict[int, float] = {}
        notable_meta: dict[int, dict[str, Any]] = {int(c["target_id"]): c for c in shortlist}

        for row in power.get("add_results") or []:
            tid = int(row["target_id"])
            nd = tg.nodes_by_id.get(tid, {})
            mods = list(row.get("mods") or nd.get("mods") or [])
            is_off, _ = profile.is_node_off_archetype(mods, name=str(row.get("name") or nd.get("name") or ""))
            if is_off:
                continue
            raw_val = profile.score_live_pob2_delta(
                dps_pct=float(row.get("dps_gain_pct", 0.0)),
                ehp_pct=float(row.get("ehp_gain_pct", 0.0)),
                phys_mh_pct=float(row.get("phys_mh_gain_pct", 0.0)),
                ele_mh_pct=float(row.get("ele_mh_gain_pct", 0.0)),
                mana_regen_delta=float(row.get("mana_regen_gain", 0.0)),
                ele_res_delta=float(row.get("ele_res_gain", 0.0)),
                chaos_res_delta=float(row.get("chaos_res_gain", 0.0)),
                aoe_pct=float(row.get("aoe_gain_pct", 0.0)),
                move_speed_pct=float(row.get("move_speed_gain_pct", 0.0)),
                points=1,
                attr_hops=0,
                mods=mods,
            )
            # If naked/zero-DPS build had 0 live delta, blend gentle prefilter fallback
            if abs(raw_val) < 0.05 and float((power.get("baseline") or {}).get("dps", 0.0)) <= 1.0:
                raw_val = float(notable_meta.get(tid, {}).get("prefilter_score", 0.0)) * 0.65
            adj_val = comfort_scorer.adjust_live_roi(
                node_id=tid,
                node_type="notable",
                raw_roi=raw_val,
                points=1,
                mods=mods,
                is_off_archetype=False,
            )
            if adj_val > 0.30:
                notable_value[tid] = adj_val

        # Precompute small-node contextual rewards & sibling wheel pairs (using live class-resolved mods!)
        router = ArchetypeWeightedRouter(tg, self.cfg)
        wg = router.build_weighted_subgraph(start_id, profile, protected_terminals=req_ids | {start_id})
        node_costs: dict[int, float] = wg.graph.get("node_costs") or {}
        # Overlay live class-specific penalties on `wg` so Huntress Companion / Witch Minion starter nodes are avoided!
        for n, lnd in live_nodes.items():
            if n in node_costs and n != start_id and n not in req_ids:
                lmods = list(lnd.get("mods") or [])
                lname = str(lnd.get("name") or "")
                is_off_l, _ = profile.is_node_off_archetype(lmods, name=lname)
                if is_off_l:
                    node_costs[n] = 1.0 + self.cfg.dead_notable_traversal_penalty * 1.35
        for u, v in wg.edges():
            wg[u][v]["weight"] = round(0.5 * (node_costs.get(u, 1.0) + node_costs.get(v, 1.0)), 4)

        rerouter = GlobalTerminalRerouter(tg, self.cfg)

        small_value: dict[int, float] = {}
        for n in wg.nodes():
            nd = tg.nodes_by_id[n]
            if nd["node_type"] == "small":
                lnd = live_nodes.get(n)
                smods = list((lnd.get("mods") if lnd else None) or nd["mods"] or [])
                sname = str((lnd.get("name") if lnd else None) or nd["name"] or "")
                if opt.is_attribute_travel(nd):
                    small_value[n] = 0.25 if profile.is_stat_stacker else 0.0
                else:
                    pre_s = profile.prefilter_score_node(smods, node_type="small", name=sname)
                    small_value[n] = max(-1.5, min(1.35, pre_s * 0.38))

        wheel_siblings: dict[int, list[tuple[int, list[int]]]] = {}
        eval_nids = sorted(notable_value.keys())
        eval_set = set(eval_nids)
        for nid in eval_nids:
            if nid not in wg:
                continue
            lengths, paths = nx.single_source_dijkstra(wg, nid, cutoff=3.8, weight="weight")
            sibs: list[tuple[int, list[int]]] = []
            for other, p in paths.items():
                if other != nid and other in eval_set and 1 <= len(p) - 1 <= 3:
                    # Ensure sibling bridge doesn't step over a dead notable
                    if any(
                        tg.nodes_by_id[x]["node_type"] == "notable" and x not in eval_set
                        for x in p[1:-1]
                    ):
                        continue
                    sibs.append((other, p[1:]))
            wheel_siblings[nid] = sibs

        # 3. Iterative Prize-Collecting Steiner Trunk Assembly with Global Re-Routing
        work: set[int] = {start_id}
        if req_ids:
            work = set(router.plan_weighted_steiner(start_id, sorted(req_ids), profile)) | {start_id}

        chosen_terminals: set[int] = {start_id} | req_ids
        novel_adopted: list[str] = []
        step_idx = 0

        while True:
            used = len(work) - 1
            rem = budget - used
            if rem <= 0:
                break

            _, hops, parent = self._multi_source_dijkstra(wg, work, node_costs, max_hops=min(rem, 11))

            best_nodes: list[int] = []
            best_terms: list[int] = []
            best_roi = 0.28

            for cid in eval_nids:
                if cid in work:
                    continue
                h = hops.get(cid)
                if h is None or h <= 0 or h > rem:
                    continue
                path = self._reconstruct_path(cid, parent)
                if not path or len(path) > rem:
                    continue
                dead_br = sum(
                    1 for p in path[:-1]
                    if tg.nodes_by_id[p]["node_type"] == "notable" and p not in eval_set
                )
                if dead_br > 0 and len(path) > 3:
                    continue
                attr_hops = sum(1 for p in path[:-1] if opt.is_attribute_travel(tg.nodes_by_id[p]))
                s_val = sum(small_value.get(p, 0.0) for p in path[:-1])
                # Also reward any evaluated notable incidentally traversed along `path`!
                inc_val = sum(notable_value.get(p, 0.0) for p in path[:-1] if p in notable_value)
                stretch_pen = 0.55 * max(0, len(path) - 5) + (self.cfg.socket_dead_bridge_penalty * dead_br)
                net_single = notable_value[cid] + inc_val + s_val - (profile.attribute_hop_penalty * attr_hops) - stretch_pen
                roi_single = net_single / len(path)
                if roi_single > best_roi:
                    best_roi = roi_single
                    best_nodes = path
                    best_terms = [cid]

                # Evaluate 2-Notable Wheel Pair (shared travel trunk -> huge anti-highway-6 advantage!)
                for sib_id, sib_ext in wheel_siblings.get(cid, ()):
                    if sib_id in work:
                        continue
                    comb_list = list(dict.fromkeys([*path, *sib_ext]))
                    comb_new = [x for x in comb_list if x not in work]
                    if not comb_new or len(comb_new) > rem:
                        continue
                    attr_2 = sum(1 for p in comb_new if p not in (cid, sib_id) and opt.is_attribute_travel(tg.nodes_by_id[p]))
                    s_val2 = sum(small_value.get(p, 0.0) for p in comb_new if p not in (cid, sib_id))
                    stretch_2 = 0.45 * max(0, len(comb_new) - 7) + (self.cfg.socket_dead_bridge_penalty * dead_br)
                    net_pair = (
                        notable_value[cid]
                        + notable_value[sib_id]
                        + s_val2
                        - (profile.attribute_hop_penalty * attr_2)
                        - stretch_2
                    )
                    roi_pair = net_pair / len(comb_new)
                    if roi_pair > best_roi:
                        best_roi = roi_pair
                        best_nodes = comb_new
                        best_terms = [cid, sib_id]

            if not best_nodes:
                break

            work.update(best_nodes)
            chosen_terminals.update(best_terms)
            for tid in best_terms:
                if notable_meta.get(tid, {}).get("is_novel"):
                    nm = tg.nodes_by_id[tid]["name"]
                    if nm not in novel_adopted:
                        novel_adopted.append(nm)
            step_idx += 1

            # Periodically run Global Re-Steiner + 2-Tree Cut-and-Reconnect to snap earlier paths onto new shortcuts!
            if step_idx % 3 == 0:
                rr = rerouter.reroute_globally(work - {start_id}, start_id, profile=profile, protected_ids=req_ids)
                work = set(rr["main_node_ids"]) | {start_id}

        # 4. Disciplined Jewel Socket Allocation (preserve sockets for actual equipped jewels within <=3 clean hops!)
        equipped_jewels_count = len(pat.get("jewels") or [])
        target_sockets = min(4, max(equipped_jewels_count, 1 if budget >= 95 else 0))
        # Reserve headroom if equipped jewels exist and tree already filled budget before sockets
        rr0 = rerouter.reroute_globally(work - {start_id}, start_id, profile=profile, protected_ids=req_ids)
        work = set(rr0["main_node_ids"]) | {start_id}
        cur_sockets = sum(1 for n in work if tg.nodes_by_id[n]["node_type"] == "jewel_socket")
        if cur_sockets < target_sockets:
            max_sock_hops = min(self.cfg.socket_max_travel_points, 2 if equipped_jewels_count == 0 else 3)
            _, s_hops, s_parent = self._multi_source_dijkstra(wg, work, node_costs, max_hops=max_sock_hops)
            sock_cands: list[tuple[int, list[int]]] = []
            for nid, h in s_hops.items():
                if h <= 0 or h > max_sock_hops or nid in work:
                    continue
                if tg.nodes_by_id[nid]["node_type"] != "jewel_socket":
                    continue
                spath = self._reconstruct_path(nid, s_parent)
                if any(tg.nodes_by_id[p]["node_type"] == "notable" and p not in eval_set for p in spath[:-1]):
                    continue
                sock_cands.append((len(spath), spath))
            sock_cands.sort(key=lambda x: x[0])

            # If budget is full and we have real equipped jewels waiting for 1-2 hop sockets, trim lowest-ROI leaf to fit them
            needed_pts = sum(c for c, _ in sock_cands[: max(0, target_sockets - cur_sockets)])
            rem_s = budget - (len(work) - 1)
            if equipped_jewels_count > cur_sockets and rem_s < needed_pts:
                leaves = [
                    b for b in opt.compute_branch_costs(work - {start_id}, start_id)
                    if not b["is_bridge"] and b["node_type"] == "notable" and b["node_id"] not in req_ids
                ]
                leaves.sort(key=lambda b: notable_value.get(int(b["node_id"]), 0.0) / max(1, int(b["marginal_points"])))
                for lf in leaves:
                    if rem_s >= needed_pts:
                        break
                    work.discard(int(lf["node_id"]))
                    pr_s = opt.prune_tree(work, start=start_id, protected_node_ids=req_ids | {start_id})
                    work = set(pr_s["main_node_ids"]) | {start_id}
                    rem_s = budget - (len(work) - 1)
                # Recompute exact socket paths after trimming
                _, s_hops, s_parent = self._multi_source_dijkstra(wg, work, node_costs, max_hops=max_sock_hops)
                sock_cands = []
                for nid, h in s_hops.items():
                    if h <= 0 or h > max_sock_hops or nid in work or tg.nodes_by_id[nid]["node_type"] != "jewel_socket":
                        continue
                    spath = self._reconstruct_path(nid, s_parent)
                    if any(tg.nodes_by_id[p]["node_type"] == "notable" and p not in eval_set for p in spath[:-1]):
                        continue
                    sock_cands.append((len(spath), spath))
                sock_cands.sort(key=lambda x: x[0])

            for cost_s, spath in sock_cands:
                if cur_sockets >= target_sockets:
                    break
                if cost_s <= rem_s:
                    work.update(spath)
                    rem_s -= cost_s
                    cur_sockets += 1

        # 5. Final Global Re-Steiner Polish & Top-Up any remaining 1-3 unspent points with best adjacent nodes
        rr_final = rerouter.reroute_globally(work - {start_id}, start_id, profile=profile, protected_ids=req_ids)
        work = set(rr_final["main_node_ids"]) | {start_id}

        # Top up remaining 1..3 points with highest-value 1-2 pt notables or useful small cluster nodes
        while (len(work) - 1) < budget:
            rem_fill = budget - (len(work) - 1)
            _, fhops, fparent = self._multi_source_dijkstra(wg, work, node_costs, max_hops=min(rem_fill, 4))
            best_fill: list[int] = []
            best_f_roi = 0.15
            for cid, val in notable_value.items():
                if cid in work or cid not in fhops or fhops[cid] > rem_fill:
                    continue
                fp = self._reconstruct_path(cid, fparent)
                if fp and len(fp) <= rem_fill:
                    r = val / len(fp)
                    if r > best_f_roi:
                        best_f_roi = r
                        best_fill = fp
            if not best_fill and rem_fill >= 1:
                # Pick best adjacent useful non-attribute small node (e.g. Attack Speed / AoE / Life / Evasion)
                adj_smalls = [
                    nb
                    for u in work
                    for nb in wg.neighbors(u)
                    if nb not in work and tg.nodes_by_id[nb]["node_type"] == "small" and small_value.get(nb, 0.0) > 0.25
                ]
                if adj_smalls:
                    pick_s = max(adj_smalls, key=lambda s: small_value.get(s, 0.0))
                    best_fill = [pick_s]
            if not best_fill:
                break
            work.update(best_fill)
            pr_f = opt.prune_tree(work, start=start_id, protected_node_ids=req_ids | {start_id} | {best_fill[-1]})
            work = set(pr_f["main_node_ids"]) | {start_id}
            if best_fill[-1] not in work:
                work.add(best_fill[-1])

        # 6. Apply assembled tree + Ascendancy + Solve Exact Attribute Requirements!
        pref_attr = self._select_preferred_surplus_attribute(profile)
        final_nodes_all = sorted(work | set(asc_nodes))
        self.manager.patch(
            session_id,
            [
                {"op": "reset_tree"},
                {"op": "allocate_nodes", "nodes": final_nodes_all, "attribute_cycle": [pref_attr]},
            ],
            return_mode="delta",
        )
        attr_solve = AttributeRequirementSolver.solve_and_apply(
            self.manager, session_id, tg, default_attribute=pref_attr
        )

        return {
            "built_points": len(work) - 1,
            "point_budget": budget,
            "candidates_benchmarked_in_pob2": len(shortlist),
            "novel_candidates_tested": novel_tested,
            "novel_notables_adopted": novel_adopted,
            "attribute_solution": attr_solve,
        }
