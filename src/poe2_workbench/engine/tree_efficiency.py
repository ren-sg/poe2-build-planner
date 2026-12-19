"""Live PoB2 Tree Efficiency Auditor & Iterative Reward/Penalty Optimizer with Qdrant Strategy Memory."""

from __future__ import annotations

import hashlib
import math
import sqlite3
from collections import deque
from pathlib import Path
from typing import Any

import networkx as nx

from poe2_workbench.config import Settings, get_settings
from poe2_workbench.engine.sessions import BuildSessionManager
from poe2_workbench.graphs.tree_algorithms import (
    BridgeShortcutRerouter,
    KnapsackBranchSwapper,
    StarterComfortScorer,
    SubtreeBranchExtractor,
    TreeOptimizationConfig,
)
from poe2_workbench.graphs.tree_graph import PassiveTreeGraph
from poe2_workbench.graphs.tree_optimizer import PassiveTreeOptimizer
from poe2_workbench.hypotheses.dynamic_weights import DynamicBuildWeightProfile
from poe2_workbench.search.collections import QdrantKnowledgeStore, RepairPatternRecord


class TreeEfficiencyEngine:
    """Measures real live-PoB2 branch power, optimizes passive trees dynamically, and records strategies safely."""

    def __init__(
        self,
        manager: BuildSessionManager,
        *,
        db_path: Path | None = None,
        tree_graph: PassiveTreeGraph | None = None,
        knowledge_store: QdrantKnowledgeStore | None = None,
        settings: Settings | None = None,
    ) -> None:
        self.manager = manager
        self.settings = settings or getattr(manager, "settings", None) or get_settings()
        self.db_path = db_path or self.settings.sqlite_path
        self._tree_graph = tree_graph
        self.knowledge_store = knowledge_store

    @property
    def tree_graph(self) -> PassiveTreeGraph:
        if self._tree_graph is None:
            self._tree_graph = PassiveTreeGraph(self.db_path)
        return self._tree_graph

    def _current_pob2_commit(self) -> str:
        try:
            con = sqlite3.connect(str(self.db_path))
            row = con.execute("SELECT value FROM meta WHERE key = 'pob2_commit'").fetchone()
            con.close()
            return str(row[0]) if row else ""
        except Exception:
            return ""

    def _infer_start_id(self, main_alloc: set[int], all_alloc: set[int], class_name: str = "") -> int | None:
        tg = self.tree_graph
        for nid in all_alloc:
            if nid in tg.nodes_by_id and tg.nodes_by_id[nid]["node_type"] == "class_start":
                return nid
        for nid in main_alloc:
            for nb in tg.graph.neighbors(nid):
                if tg.nodes_by_id[nb]["node_type"] == "class_start":
                    return nb
        if class_name:
            return tg.resolve_node(class_name)
        return None

    def _compute_removable_branches(
        self,
        main_alloc: set[int],
        start_id: int,
        *,
        protected_ids: set[int] | None = None,
        profile: DynamicBuildWeightProfile | None = None,
    ) -> list[dict[str, Any]]:
        """Extract removable leaf branches AND collapsed dead-corridor subtrees (e.g. dead notable -> Jewel Socket)."""
        cfg = TreeOptimizationConfig.from_settings(self.settings)
        return SubtreeBranchExtractor(self.tree_graph, cfg).extract_removable_branches(
            main_alloc, start_id, profile=profile, protected_ids=protected_ids
        )

    def _find_reachable_candidates(
        self,
        allocated_main: set[int],
        start_id: int,
        profile: DynamicBuildWeightProfile,
        *,
        max_travel_points: int = 5,
        batch_size: int = 36,
        exploration_ratio: float = 0.30,
        overused_names: set[str] | None = None,
        forbidden_ids: set[int] | None = None,
        allow_keystones: bool = False,
    ) -> tuple[list[dict[str, Any]], int]:
        """BFS reachable unallocated notables/sockets with 70/30 Exploitation-vs-Exploration batch selection."""
        tg = self.tree_graph
        opt = PassiveTreeOptimizer(tg)
        sources = set(allocated_main) | {start_id}
        forb = forbidden_ids or set()
        overused = {n.lower() for n in (overused_names or set())}

        dist: dict[int, int] = {s: 0 for s in sources if s in tg.graph}
        parent: dict[int, int | None] = {s: None for s in dist}
        q: deque[int] = deque(dist.keys())
        while q:
            u = q.popleft()
            d = dist[u]
            if d >= max_travel_points:
                continue
            for v in tg.graph.neighbors(u):
                if v in dist or tg.nodes_by_id[v]["ascendancy_name"]:
                    continue
                dist[v] = d + 1
                parent[v] = u
                q.append(v)

        allowed_types = {"notable", "jewel_socket"} | ({"keystone"} if allow_keystones else set())
        scored: list[dict[str, Any]] = []
        for nid, travel in dist.items():
            if travel <= 0 or nid in sources or nid in forb:
                continue
            nd = tg.nodes_by_id[nid]
            if nd["node_type"] not in allowed_types or nd["ascendancy_name"]:
                continue
            # Reconstruct exact path
            path: list[int] = []
            cur: int | None = nid
            while cur is not None and parent.get(cur) is not None:
                path.append(cur)
                cur = parent.get(cur)
            path.reverse()
            if not path:
                continue
            attr_hops = sum(1 for p in path[:-1] if opt.is_attribute_travel(tg.nodes_by_id[p]))
            dead_bridges = sum(
                1 for p in path[:-1]
                if tg.nodes_by_id[p]["node_type"] == "notable"
                and (
                    profile.is_node_off_archetype(tg.nodes_by_id[p]["mods"], name=tg.nodes_by_id[p]["name"])[0]
                    or profile.prefilter_score_node(tg.nodes_by_id[p]["mods"], node_type="notable", name=tg.nodes_by_id[p]["name"]) <= 0.35
                )
            )
            tree_cfg = TreeOptimizationConfig.from_settings(self.settings)
            if nd["node_type"] == "jewel_socket" and len(path) > tree_cfg.socket_max_travel_points:
                continue
            pre_score = profile.prefilter_score_node(nd["mods"], node_type=nd["node_type"], name=nd["name"])
            if nd["node_type"] == "jewel_socket":
                pre_score = min(pre_score, tree_cfg.socket_static_reward) - (tree_cfg.socket_dead_bridge_penalty * dead_bridges)
            elif dead_bridges > 0:
                pre_score -= 1.5 * dead_bridges
            if pre_score <= -5.0:
                continue
            is_novel = nd["name"].lower() not in overused
            scored.append(
                {
                    "target_id": nid,
                    "label": nd["name"],
                    "node_type": nd["node_type"],
                    "travel_points": len(path),
                    "path_node_ids": path,
                    "add_ids": path,
                    "attr_hops": attr_hops,
                    "dead_bridge_notables": dead_bridges,
                    "prefilter_roi": round((pre_score - 0.35 * attr_hops) / len(path), 3),
                    "is_novel": is_novel,
                }
            )

        # Guarantee ALL 1..guarantee_nearby_hops reachable non-socket notables enter the live PoB2 batch
        # so 1-point starter/comfort gems (like Primal Instinct) are NEVER starved out by distant clusters!
        tree_cfg = TreeOptimizationConfig.from_settings(self.settings)
        exploit_k = max(1, int(round(batch_size * (1.0 - exploration_ratio))))
        explore_k = max(1, batch_size - exploit_k)

        by_roi = sorted(scored, key=lambda c: (c["prefilter_roi"], -c["travel_points"]), reverse=True)
        chosen: list[dict[str, Any]] = []
        chosen_ids: set[int] = set()
        for c in sorted(
            (x for x in scored if x["travel_points"] <= tree_cfg.guarantee_nearby_hops and x["node_type"] != "jewel_socket" and x["prefilter_roi"] > -1.0),
            key=lambda x: (x["travel_points"], -x["prefilter_roi"]),
        ):
            if len(chosen) >= max(4, exploit_k // 2):
                break
            chosen.append(c)
            chosen_ids.add(c["target_id"])
        for c in by_roi:
            if len(chosen) >= exploit_k:
                break
            if c["target_id"] not in chosen_ids:
                chosen.append(c)
                chosen_ids.add(c["target_id"])

        novel_pool = [
            c for c in scored
            if c["target_id"] not in chosen_ids and c["is_novel"] and c["prefilter_roi"] > -0.5
        ]
        # Prefer close, diverse novel candidates for live PoB2 discovery
        novel_pool.sort(key=lambda c: (c["prefilter_roi"] >= 0.0, -c["travel_points"], c["prefilter_roi"]), reverse=True)
        novel_added = 0
        for c in novel_pool[:explore_k]:
            chosen.append(c)
            chosen_ids.add(c["target_id"])
            novel_added += 1

        # Top up if pool smaller than batch_size
        for c in by_roi:
            if len(chosen) >= batch_size:
                break
            if c["target_id"] not in chosen_ids:
                chosen.append(c)
                chosen_ids.add(c["target_id"])

        return chosen, novel_added

    def _call_pob2_tree_power(
        self,
        session_id: str,
        *,
        remove_branches: list[dict[str, Any]] | None = None,
        add_branches: list[dict[str, Any]] | None = None,
        inspect_nodes: list[int] | None = None,
        default_attribute: str | None = None,
        include_allocated_info: bool = True,
    ) -> dict[str, Any]:
        sess = self.manager.get(session_id)
        return self.manager.pool.call(
            "evaluate_tree_power",
            {
                "base_xml": sess.xml,
                "remove_branches": remove_branches or [],
                "add_branches": add_branches or [],
                "inspect_nodes": inspect_nodes or [],
                "default_attribute": default_attribute,
                "include_allocated_info": include_allocated_info,
            },
        )

    def _recall_qdrant_strategies(
        self,
        profile: DynamicBuildWeightProfile,
    ) -> tuple[list[dict[str, Any]], dict[str, int]]:
        """Recall prior PASSIVE_TREE strategies with novelty decay & extract overused notable usage counts."""
        if self.knowledge_store is None:
            return [], {}
        try:
            hits = self.knowledge_store.query_repair_patterns(
                f"tree strategy {profile.archetype_signature} {' '.join(profile.primary_elements)}",
                target_stage="PASSIVE_TREE",
                current_commit=self._current_pob2_commit() or None,
                diversify=True,
                limit=5,
            )
            usage_by_notable: dict[str, int] = {}
            for h in hits:
                u = max(1, int(h.get("usage_count", 0) or 0) + 1)
                for tag in (h.get("tags") or []):
                    t = str(tag)
                    if t.startswith("notable:"):
                        name = t[8:].strip().lower()
                        usage_by_notable[name] = usage_by_notable.get(name, 0) + u
            return hits, usage_by_notable
        except Exception:
            return [], {}

    def _record_tree_strategy(
        self,
        profile: DynamicBuildWeightProfile,
        summary_action: str,
        top_notables: list[str],
        dps_pct: float,
        ehp_pct: float,
        eff_delta: float,
    ) -> str | None:
        if self.knowledge_store is None:
            return None
        try:
            sig = hashlib.sha1(f"{profile.archetype_signature}:{summary_action.lower()}".encode()).hexdigest()[:8]
            tags = [
                "tree_strategy",
                profile.archetype_signature,
                *[f"notable:{n}" for n in top_notables[:6]],
            ]
            rec = RepairPatternRecord(
                pattern_id=f"tree_strategy:{profile.archetype_signature}:{sig}",
                deficit_kind="tree_efficiency",
                target_stage="PASSIVE_TREE",
                archetype=profile.archetype_signature,
                symptom=f"Dynamic live-PoB2 tree optimization for {profile.archetype_signature}",
                action_summary=summary_action,
                source="tree_strategy",
                pob2_commit=self._current_pob2_commit(),
                delta_dps_pct=round(dps_pct, 2),
                delta_ehp_pct=round(ehp_pct, 2),
                delta_triad=round(eff_delta, 2),
                tags=tags,
            )
            return self.knowledge_store.upsert_repair_pattern(rec)
        except Exception:
            return None

    def audit(
        self,
        session_id: str,
        *,
        triad_weights: dict[str, float] | None = None,
        stage: str = "comfort",
    ) -> dict[str, Any]:
        """Run a full live-PoB2 Tree Efficiency Audit: topology + class-resolved mods + real branch power."""
        sess = self.manager.get(session_id)
        sc = sess.scorecard
        patterns = self.manager.extract_patterns(session_id, include_allocated_ids=True)
        tg = self.tree_graph
        opt = PassiveTreeOptimizer(tg)

        target_map = {
            "budget": (500_000.0, 25_000.0, 7_500.0, 0.0),
            "comfort": (1_500_000.0, 32_000.0, 10_000.0, 25.0),
            "endgame": (5_000_000.0, 48_000.0, 14_000.0, 40.0),
        }
        tdps, tehp, tphys, tchaos = target_map.get(stage, target_map["comfort"])
        profile = DynamicBuildWeightProfile.from_build(
            sc,
            patterns,
            db_path=self.db_path,
            triad_weights=triad_weights,
            target_full_dps=tdps,
            target_ehp=tehp,
            target_phys_mh=tphys,
            target_chaos_res=tchaos,
        )

        all_alloc = {int(n) for n in (patterns.get("allocated_node_ids") or []) if int(n) in tg.nodes_by_id}
        main_alloc = {
            n for n in all_alloc
            if not tg.nodes_by_id[n]["ascendancy_name"]
            and tg.nodes_by_id[n]["node_type"] not in {"class_start", "ascendancy_start"}
        }
        ch = sc.get("character") or {}
        start_id = self._infer_start_id(main_alloc, all_alloc, str(ch.get("class_name") or ""))
        if start_id is None:
            return {"error": "Could not determine class_start node for passive tree audit"}

        dead_ids, cycle_ids = opt.find_removable_small_nodes(main_alloc, start_id)
        attr_count = sum(1 for n in main_alloc if opt.is_attribute_travel(tg.nodes_by_id[n]))
        unspent = int(ch.get("unspent_passive_points", 0) or 0)

        # Compute removable branches (including collapsed dead-corridor subtrees!) and evaluate EVERY ONE in live PoB2!
        rem_branches = self._compute_removable_branches(main_alloc, start_id, profile=profile)
        power = self._call_pob2_tree_power(
            session_id,
            remove_branches=rem_branches,
            include_allocated_info=True,
        )

        # Inspect LIVE PoB2 class-resolved allocated nodes (catches Witch Living Death / Minion nodes!)
        live_alloc_nodes = power.get("allocated_nodes") or []
        off_archetype_nodes: list[dict[str, Any]] = []
        for nd in live_alloc_nodes:
            is_off, reason = profile.is_node_off_archetype(nd.get("mods") or [], name=str(nd.get("name") or ""))
            if is_off:
                off_archetype_nodes.append(
                    {
                        "node_id": nd["node_id"],
                        "name": nd["name"],
                        "node_type": nd["node_type"],
                        "reason": reason,
                        "mods": (nd.get("mods") or [])[:2],
                    }
                )

        tree_cfg = TreeOptimizationConfig.from_settings(self.settings)
        comfort_scorer = StarterComfortScorer(tg, start_id, tree_cfg)
        meta_by_key = {(int(b["target_id"]), tuple(b["remove_ids"])): b for b in rem_branches}
        scored_branches: list[dict[str, Any]] = []
        dead_weight_branches: list[dict[str, Any]] = []
        for row in power.get("remove_results") or []:
            tid = int(row["target_id"])
            rem_ids = [int(x) for x in (row.get("remove_ids") or [tid])]
            pts = max(1, int(row.get("marginal_points", len(rem_ids))))
            bmeta = meta_by_key.get((tid, tuple(sorted(rem_ids))), {})
            rpp = profile.score_live_pob2_delta(
                dps_pct=float(row.get("dps_contrib_pct", 0.0)),
                ehp_pct=float(row.get("ehp_contrib_pct", 0.0)),
                phys_mh_pct=float(row.get("phys_mh_contrib_pct", 0.0)),
                ele_mh_pct=float(row.get("ele_mh_contrib_pct", 0.0)),
                mana_regen_delta=float(row.get("mana_regen_contrib", 0.0)),
                ele_res_delta=float(row.get("ele_res_contrib", 0.0)),
                chaos_res_delta=float(row.get("chaos_res_contrib", 0.0)),
                points=pts,
                attr_hops=int(bmeta.get("attr_hops", 0)),
            )
            adj_roi = comfort_scorer.adjust_live_roi(
                node_id=tid,
                node_type=str(row.get("node_type") or bmeta.get("node_type") or ""),
                raw_roi=rpp,
                points=pts,
                mods=list(row.get("mods") or []),
                dead_bridge_notables=int(bmeta.get("dead_bridge_notables", 0)),
            )
            entry = {
                "node_id": tid,
                "name": str(bmeta.get("label") or row["name"]),
                "node_type": row["node_type"],
                "marginal_points": pts,
                "remove_ids": rem_ids,
                "dps_contrib_pct": row["dps_contrib_pct"],
                "ehp_contrib_pct": row["ehp_contrib_pct"],
                "phys_mh_contrib_pct": row["phys_mh_contrib_pct"],
                "mana_regen_contrib": row["mana_regen_contrib"],
                "reward_per_point": rpp,
                "adjusted_roi": adj_roi,
                "dead_bridge_notables": int(bmeta.get("dead_bridge_notables", 0)),
                "is_collapsed_corridor": bool(bmeta.get("is_collapsed_corridor", False)),
                "mods": (row.get("mods") or [])[:2],
            }
            scored_branches.append(entry)
            is_jewel = str(row.get("node_type")) == "Jewel"
            if (rpp <= 0.15 and not is_jewel) or (entry["is_collapsed_corridor"] and adj_roi <= 0.45):
                dead_weight_branches.append(entry)

        scored_branches.sort(key=lambda b: b["reward_per_point"])
        dead_weight_branches.sort(key=lambda b: b["reward_per_point"])

        total_main = max(len(main_alloc), 1)
        attr_ratio = round(attr_count / total_main, 3)

        # True PoB2-calibrated Reward-vs-Penalty Efficiency Score (0-100)
        penalties: dict[str, float] = {}
        eff = 100.0
        if dead_ids:
            p = 15.0 * len(dead_ids)
            penalties["dead_end_stubs"] = -p
            eff -= p
        if cycle_ids:
            p = 12.0 * len(cycle_ids)
            penalties["redundant_cycles"] = -p
            eff -= p
        if dead_weight_branches:
            p = min(40.0, 7.5 * len(dead_weight_branches))
            penalties["dead_weight_branches"] = -p
            eff -= p
        if off_archetype_nodes:
            p = min(25.0, 3.5 * len(off_archetype_nodes))
            penalties["off_archetype_nodes"] = -p
            eff -= p
        if unspent > 1:
            p = 5.0 * (unspent - 1)
            penalties["unspent_points"] = -p
            eff -= p
        if attr_ratio > 0.24:
            p = min(18.0, round((attr_ratio - 0.24) * 120.0, 1))
            penalties["attribute_highway_tax"] = -p
            eff -= p
        eff = round(max(0.0, min(100.0, eff)), 1)

        return {
            "session_id": session_id,
            "live_efficiency_score": eff,
            "clean_tree": (len(dead_ids) == 0 and len(cycle_ids) == 0 and len(dead_weight_branches) == 0 and len(off_archetype_nodes) == 0),
            "dynamic_profile": profile.to_summary_dict(),
            "baseline_metrics": power.get("baseline") or {},
            "topology": {
                "main_points_allocated": len(main_alloc),
                "unspent_passive_points": unspent,
                "dead_end_points": len(dead_ids),
                "dead_end_ids": dead_ids,
                "redundant_cycle_points": len(cycle_ids),
                "redundant_cycle_ids": cycle_ids,
                "attribute_travel_nodes": attr_count,
                "attribute_travel_ratio": attr_ratio,
            },
            "penalties": penalties,
            "dead_weight_count": len(dead_weight_branches),
            "dead_weight_branches": dead_weight_branches[:12],
            "off_archetype_count": len(off_archetype_nodes),
            "off_archetype_nodes": off_archetype_nodes[:12],
            "lowest_roi_branches": scored_branches[:8],
            "highest_roi_branches": list(reversed(scored_branches[-8:])),
        }

    def _try_switch_off_archetype_start_branch(
        self,
        session_id: str,
        start_id: int,
        off_archetype_nodes: list[dict[str, Any]],
        main_alloc: set[int],
        profile: DynamicBuildWeightProfile,
    ) -> list[str]:
        """If the tree exits class_start through an off-archetype branch (e.g., Witch Minion exit on a Spell Lich),
        open the clean alternate exit from class_start and prune the obsolete off-archetype start branch."""
        tg = self.tree_graph
        off_ids = {int(n["node_id"]) for n in off_archetype_nodes}
        start_neighbors = list(tg.graph.neighbors(start_id))
        if len(start_neighbors) < 2:
            return []

        # Check if any direct neighbor of class_start is allocated AND off-archetype (or leads only through off-archetype nodes)
        alloc_exits = [nb for nb in start_neighbors if nb in main_alloc]
        unalloc_exits = [nb for nb in start_neighbors if nb not in main_alloc and not tg.nodes_by_id[nb]["ascendancy_name"]]
        if not alloc_exits or not unalloc_exits:
            return []

        bad_exit = next((nb for nb in alloc_exits if nb in off_ids), None)
        if bad_exit is None:
            return []

        # Inspect unallocated exits in live PoB2 to confirm one is clean for this build
        insp = self._call_pob2_tree_power(session_id, inspect_nodes=unalloc_exits, include_allocated_info=False)
        clean_exit = None
        for nd in insp.get("inspected_nodes") or []:
            is_off, _ = profile.is_node_off_archetype(nd.get("mods") or [], name=str(nd.get("name") or ""))
            if not is_off:
                clean_exit = int(nd["node_id"])
                break
        if clean_exit is None:
            return []

        # Find shortest path from clean_exit to any ALREADY allocated non-off-archetype node in main_alloc
        good_anchors = main_alloc - off_ids
        if not good_anchors:
            return []
        try:
            lengths, paths = nx.single_source_dijkstra(tg.graph, clean_exit, weight="weight")
        except Exception:
            return []
        best_anchor = min((a for a in good_anchors if a in lengths), key=lambda a: lengths[a], default=None)
        if best_anchor is None or len(paths[best_anchor]) > 8:
            return []

        bridge_path = list(paths[best_anchor])
        # Allocate the clean exit bridge, then drop all off-archetype start-branch nodes that no longer disconnect the tree!
        to_drop: list[int] = []
        trial_set = (main_alloc | set(bridge_path) | {start_id})
        for oid in sorted(off_ids):
            if oid not in trial_set or oid in bridge_path:
                continue
            rem = trial_set - {oid}
            if start_id in rem:
                comp = nx.node_connected_component(tg.graph.subgraph(rem), start_id)
                important_good = {
                    n for n in good_anchors
                    if tg.nodes_by_id[n]["node_type"] in {"notable", "keystone", "jewel_socket"}
                }
                if important_good.issubset(comp):
                    trial_set = rem
                    to_drop.append(oid)

        if not to_drop:
            return []

        ops: list[dict[str, Any]] = [
            {"op": "allocate_nodes", "nodes": bridge_path, "attribute_cycle": [profile.default_attribute]},
            {"op": "deallocate_nodes", "nodes": to_drop},
        ]
        self.manager.patch(session_id, ops, return_mode="delta")
        return [
            f"Switched class-start exit from off-archetype branch ({len(to_drop)} node(s) removed) to clean exit via node {clean_exit} ({len(bridge_path)} pts)"
        ]

    def optimize(
        self,
        session_id: str,
        *,
        triad_weights: dict[str, float] | None = None,
        stage: str = "comfort",
        max_iterations: int = 5,
        max_travel_points: int = 4,
        candidate_batch_size: int = 36,
        exploration_ratio: float = 0.30,
        min_swap_gain: float = 0.35,
        persist_strategy: bool = True,
    ) -> dict[str, Any]:
        """Iteratively optimize a build's passive tree using REAL live PoB2 branch power & 70/30 exploration."""
        tg = self.tree_graph
        opt = PassiveTreeOptimizer(tg)

        before_audit = self.audit(session_id, triad_weights=triad_weights, stage=stage)
        if "error" in before_audit:
            return before_audit
        before_base = dict(before_audit["baseline_metrics"])
        before_eff = float(before_audit["live_efficiency_score"])

        sess = self.manager.get(session_id)
        patterns = self.manager.extract_patterns(session_id, include_allocated_ids=True)
        target_map = {
            "budget": (500_000.0, 25_000.0, 7_500.0, 0.0),
            "comfort": (1_500_000.0, 32_000.0, 10_000.0, 25.0),
            "endgame": (5_000_000.0, 48_000.0, 14_000.0, 40.0),
        }
        tdps, tehp, tphys, tchaos = target_map.get(stage, target_map["comfort"])
        profile = DynamicBuildWeightProfile.from_build(
            sess.scorecard,
            patterns,
            db_path=self.db_path,
            triad_weights=triad_weights,
            target_full_dps=tdps,
            target_ehp=tehp,
            target_phys_mh=tphys,
            target_chaos_res=tchaos,
        )

        # Recall Qdrant strategy memory (with novelty decay!) to avoid repeating overused crutches
        qdrant_hits, usage_by_notable = self._recall_qdrant_strategies(profile)
        overused_names = {k for k, cnt in usage_by_notable.items() if cnt >= 2}

        actions_log: list[str] = []
        novel_tested_total = 0
        novel_adopted: list[str] = []
        tried_drops: set[int] = set()
        tried_adds: set[int] = set()

        def _get_main_and_start() -> tuple[set[int], int]:
            pat = self.manager.extract_patterns(session_id, include_allocated_ids=True)
            all_a = {int(n) for n in (pat.get("allocated_node_ids") or []) if int(n) in tg.nodes_by_id}
            main_a = {
                n for n in all_a
                if not tg.nodes_by_id[n]["ascendancy_name"]
                and tg.nodes_by_id[n]["node_type"] not in {"class_start", "ascendancy_start"}
            }
            sid = self._infer_start_id(main_a, all_a, str((self.manager.get(session_id).scorecard.get("character") or {}).get("class_name") or ""))
            assert sid is not None
            return main_a, sid

        tree_cfg = TreeOptimizationConfig.from_settings(self.settings)

        def _protected_socket_ids() -> set[int]:
            if tree_cfg.allow_drop_socketed_in_optimize:
                return set()
            pat = self.manager.extract_patterns(session_id)
            return {int(j["node_id"]) for j in (pat.get("jewels") or []) if j.get("node_id")}

        # Phase 1: Fix off-archetype class-start branch (e.g. Witch Minion exit on Spell Lich!)
        main_alloc, start_id = _get_main_and_start()
        if before_audit.get("off_archetype_nodes"):
            sw_logs = self._try_switch_off_archetype_start_branch(
                session_id, start_id, before_audit["off_archetype_nodes"], main_alloc, profile
            )
            actions_log.extend(sw_logs)

        # Phase 2: Prune dead-end stubs, redundant loops, AND live-PoB2 dead-weight branches (<= 0.15 reward/pt)
        for _ in range(2):
            cur_audit = self.audit(session_id, triad_weights=triad_weights, stage=stage)
            topo = cur_audit["topology"]
            to_drop: set[int] = set(topo.get("dead_end_ids") or []) | set(topo.get("redundant_cycle_ids") or [])
            prot_socks = _protected_socket_ids()
            dropped_names: list[str] = []
            for dw in cur_audit.get("dead_weight_branches") or []:
                tid = int(dw["node_id"])
                if tid in prot_socks:
                    continue
                to_drop.update(int(x) for x in (dw.get("remove_ids") or [tid]))
                dropped_names.append(f"{dw['name']} ({dw['reward_per_point']:+.2f}/pt)")
                tried_drops.add(tid)
            if not to_drop:
                break
            self.manager.patch(session_id, [{"op": "deallocate_nodes", "nodes": sorted(to_drop)}], return_mode="delta")
            actions_log.append(
                f"Pruned {len(to_drop)} wasted/dead-weight node(s)"
                + (f": {', '.join(dropped_names[:6])}" if dropped_names else "")
            )

        # Phase 2.5: 2-Opt Bridge-Shortcut Rerouting (compress long forks / unlock starter notables!)
        if tree_cfg.bridge_enabled:
            main_alloc, start_id = _get_main_and_start()
            rerouter = BridgeShortcutRerouter(tg, tree_cfg)
            shortcuts = rerouter.find_shortcuts(
                main_alloc, start_id, profile=profile, protected_ids=_protected_socket_ids()
            )
            for prop in shortcuts[:4]:
                cur_s = self.manager.get(session_id)
                pre_off = cur_s.scorecard.get("offence") or {}
                pre_def = cur_s.scorecard.get("defence") or {}
                pre_dps = max(float(pre_off.get("full_dps", 0) or 0), float(pre_off.get("combined_dps", 0) or 0))
                pre_ehp = float(pre_def.get("total_ehp", 0) or 0)
                pre_unspent = int((cur_s.scorecard.get("character") or {}).get("unspent_passive_points", 0) or 0)
                if prop.net_point_delta > pre_unspent:
                    continue
                backup_xml = cur_s.xml
                backup_sc = dict(cur_s.scorecard)
                try:
                    self.manager.patch(
                        session_id,
                        [
                            {"op": "allocate_nodes", "nodes": prop.add_ids, "attribute_cycle": [profile.default_attribute]},
                            {"op": "deallocate_nodes", "nodes": prop.remove_ids},
                        ],
                        return_mode="delta",
                    )
                    post_s = self.manager.get(session_id)
                    post_off = post_s.scorecard.get("offence") or {}
                    post_def = post_s.scorecard.get("defence") or {}
                    post_dps = max(float(post_off.get("full_dps", 0) or 0), float(post_off.get("combined_dps", 0) or 0))
                    post_ehp = float(post_def.get("total_ehp", 0) or 0)
                    dps_chg = ((post_dps - pre_dps) / max(pre_dps, 1.0)) * 100.0
                    ehp_chg = ((post_ehp - pre_ehp) / max(pre_ehp, 1.0)) * 100.0
                    # Accept strict point compression without hurting DPS/EHP, OR +1 pt reroute with real gain!
                    accept = (prop.net_point_delta < 0 and dps_chg >= -1.5 and ehp_chg >= -1.5) or (
                        dps_chg * profile.w_dps + ehp_chg * profile.w_ehp > 1.5
                    )
                    if accept:
                        actions_log.append(
                            f"Phase 2.5 [2-OPT BRIDGE {prop.net_point_delta:+d}pts]: +{len(prop.add_ids)}/-{len(prop.remove_ids)} "
                            f"(+{', '.join(prop.useful_bridge_notables) or 'shortcut'}, DPS {dps_chg:+.1f}%, EHP {ehp_chg:+.1f}%)"
                        )
                        break
                    cur_s.xml = backup_xml
                    cur_s.scorecard = backup_sc
                except Exception:
                    cur_s.xml = backup_xml
                    cur_s.scorecard = backup_sc

        # Phase 3: Iterative Live-PoB2 Budget Fill + k-for-m Knapsack Multi-Branch Swaps (bounded by max_iterations)
        for it in range(1, max(1, max_iterations) + 1):
            # Re-prune topology first so zero loops survive
            main_alloc, start_id = _get_main_and_start()
            pr = opt.prune_tree(main_alloc, start=start_id)
            pr_drop = sorted(set(pr.get("dead_ends_removed") or []) | set(pr.get("cycle_nodes_removed") or []))
            if pr_drop:
                self.manager.patch(session_id, [{"op": "deallocate_nodes", "nodes": pr_drop}], return_mode="delta")
                main_alloc, start_id = _get_main_and_start()

            cur_sess = self.manager.get(session_id)
            cur_pat = self.manager.extract_patterns(session_id, include_allocated_ids=True)
            profile = DynamicBuildWeightProfile.from_build(
                cur_sess.scorecard,
                cur_pat,
                db_path=self.db_path,
                triad_weights=triad_weights,
                target_full_dps=tdps,
                target_ehp=tehp,
                target_phys_mh=tphys,
                target_chaos_res=tchaos,
            )
            unspent = int((cur_sess.scorecard.get("character") or {}).get("unspent_passive_points", 0) or 0)

            # Build 70/30 Exploration candidate batch & evaluate ALL in ONE live PoB2 RPC call!
            cands, n_novel = self._find_reachable_candidates(
                main_alloc,
                start_id,
                profile,
                max_travel_points=max_travel_points,
                batch_size=candidate_batch_size,
                exploration_ratio=exploration_ratio,
                overused_names=overused_names,
                forbidden_ids=tried_drops | tried_adds,
            )
            novel_tested_total += n_novel
            prot_socks = _protected_socket_ids()
            rem_branches = self._compute_removable_branches(
                main_alloc, start_id, protected_ids=prot_socks, profile=profile
            )
            comfort_scorer = StarterComfortScorer(tg, start_id, tree_cfg)
            power = self._call_pob2_tree_power(
                session_id,
                remove_branches=rem_branches if unspent <= 2 else [],
                add_branches=cands,
                default_attribute=profile.default_attribute,
                include_allocated_info=False,
            )

            cand_meta = {int(c["target_id"]): c for c in cands}
            scored_adds: list[dict[str, Any]] = []
            for row in power.get("add_results") or []:
                tid = int(row["target_id"])
                meta = cand_meta.get(tid, {})
                pts = max(1, int(row.get("travel_points", 1)))
                rpp = profile.score_live_pob2_delta(
                    dps_pct=float(row.get("dps_gain_pct", 0.0)),
                    ehp_pct=float(row.get("ehp_gain_pct", 0.0)),
                    phys_mh_pct=float(row.get("phys_mh_gain_pct", 0.0)),
                    ele_mh_pct=float(row.get("ele_mh_gain_pct", 0.0)),
                    mana_regen_delta=float(row.get("mana_regen_gain", 0.0)),
                    ele_res_delta=float(row.get("ele_res_gain", 0.0)),
                    chaos_res_delta=float(row.get("chaos_res_gain", 0.0)),
                    points=pts,
                    attr_hops=int(meta.get("attr_hops", 0)),
                )
                adj_roi = comfort_scorer.adjust_live_roi(
                    node_id=tid,
                    node_type=str(meta.get("node_type") or row.get("node_type") or ""),
                    raw_roi=rpp,
                    points=pts,
                    mods=list(tg.nodes_by_id.get(tid, {}).get("mods") or []),
                    dead_bridge_notables=int(meta.get("dead_bridge_notables", 0)),
                )
                if adj_roi <= 0.20:
                    continue
                ucb = 0.25 / math.sqrt(1.0 + usage_by_notable.get(str(row["name"]).lower(), 0))
                scored_adds.append(
                    {
                        "node_id": tid,
                        "name": row["name"],
                        "travel_points": pts,
                        "path_node_ids": row.get("path_node_ids") or meta.get("path_node_ids") or [tid],
                        "dps_gain_pct": row["dps_gain_pct"],
                        "ehp_gain_pct": row["ehp_gain_pct"],
                        "reward_per_point": rpp,
                        "adjusted_roi": adj_roi,
                        "rank_score": round(adj_roi + ucb, 3),
                        "is_novel": bool(meta.get("is_novel", True)),
                    }
                )
            scored_adds.sort(key=lambda x: x["rank_score"], reverse=True)

            # Mode A: Spend unspent points on top live-PoB2 candidates!
            if unspent >= 1:
                fit = [c for c in scored_adds if c["travel_points"] <= unspent]
                if fit:
                    pick = fit[0]
                    self.manager.patch(
                        session_id,
                        [{"op": "allocate_nodes", "nodes": pick["path_node_ids"], "attribute_cycle": [profile.default_attribute]}],
                        return_mode="delta",
                    )
                    tried_adds.add(pick["node_id"])
                    if pick["is_novel"]:
                        novel_adopted.append(pick["name"])
                    actions_log.append(
                        f"Iter {it} [FILL +{pick['travel_points']}pts]: Allocated '{pick['name']}' "
                        f"(DPS {pick['dps_gain_pct']:+.1f}%, EHP {pick['ehp_gain_pct']:+.1f}%, ROI={pick['reward_per_point']:.2f}/pt)"
                    )
                    continue

            # Mode B: k-for-m Knapsack Multi-Branch Swap (can drop 1-2 low-ROI/dead-corridor branches -> add 1-4 compact clusters!)
            if not power.get("remove_results") or not scored_adds:
                break
            bmeta_map = {(int(b["target_id"]), tuple(sorted(b["remove_ids"]))): b for b in rem_branches}
            alloc_scored: list[dict[str, Any]] = []
            for row in power.get("remove_results") or []:
                tid = int(row["target_id"])
                rem_ids = [int(x) for x in (row.get("remove_ids") or [tid])]
                pts = max(1, int(row.get("marginal_points", len(rem_ids))))
                bmeta = bmeta_map.get((tid, tuple(sorted(rem_ids))), {})
                if str(row.get("node_type")) == "Jewel" and not tree_cfg.allow_drop_socketed_in_optimize:
                    continue
                rpp = profile.score_live_pob2_delta(
                    dps_pct=float(row.get("dps_contrib_pct", 0.0)),
                    ehp_pct=float(row.get("ehp_contrib_pct", 0.0)),
                    phys_mh_pct=float(row.get("phys_mh_contrib_pct", 0.0)),
                    ele_mh_pct=float(row.get("ele_mh_contrib_pct", 0.0)),
                    mana_regen_delta=float(row.get("mana_regen_contrib", 0.0)),
                    ele_res_delta=float(row.get("ele_res_contrib", 0.0)),
                    chaos_res_delta=float(row.get("chaos_res_contrib", 0.0)),
                    points=pts,
                    attr_hops=int(bmeta.get("attr_hops", 0)),
                )
                adj_roi = comfort_scorer.adjust_live_roi(
                    node_id=tid,
                    node_type=str(row.get("node_type") or bmeta.get("node_type") or ""),
                    raw_roi=rpp,
                    points=pts,
                    mods=list(row.get("mods") or []),
                    dead_bridge_notables=int(bmeta.get("dead_bridge_notables", 0)),
                )
                alloc_scored.append(
                    {
                        "node_id": tid,
                        "name": str(bmeta.get("label") or row["name"]),
                        "marginal_points": pts,
                        "remove_ids": rem_ids,
                        "reward_per_point": rpp,
                        "adjusted_roi": adj_roi,
                    }
                )
            alloc_scored.sort(key=lambda x: x["adjusted_roi"])
            if not alloc_scored:
                break

            swapped = False
            plan = KnapsackBranchSwapper(tree_cfg).find_best_swap(
                alloc_branches=alloc_scored,
                add_candidates=scored_adds,
                unspent_points=unspent,
                min_gain=max(min_swap_gain, tree_cfg.knapsack_min_total_gain),
            )
            if plan is not None:
                backup_xml = cur_sess.xml
                backup_sc = dict(cur_sess.scorecard)
                try:
                    self.manager.patch(
                        session_id,
                        [
                            {"op": "deallocate_nodes", "nodes": plan["drop_ids"]},
                            {"op": "allocate_nodes", "nodes": plan["add_ids"], "attribute_cycle": [profile.default_attribute]},
                        ],
                        return_mode="delta",
                    )
                    m2, s2 = _get_main_and_start()
                    pr2 = opt.prune_tree(m2, start=s2)
                    pdrop2 = sorted(set(pr2.get("dead_ends_removed") or []) | set(pr2.get("cycle_nodes_removed") or []))
                    if pdrop2:
                        self.manager.patch(session_id, [{"op": "deallocate_nodes", "nodes": pdrop2}], return_mode="delta")
                    for d in plan["drops"]:
                        tried_drops.add(int(d["node_id"]))
                    for a in plan["adds"]:
                        tried_adds.add(int(a["node_id"]))
                        if a.get("is_novel"):
                            novel_adopted.append(a["name"])
                    drop_lbl = " + ".join(f"{d['name']}({d['marginal_points']}p)" for d in plan["drops"])
                    add_lbl = " + ".join(f"{a['name']}({a['travel_points']}p)" for a in plan["adds"])
                    actions_log.append(
                        f"Iter {it} [KNAPSACK {len(plan['drops'])}->{len(plan['adds'])}]: "
                        f"Dropped [{drop_lbl}] -> Added [{add_lbl}] (net ROI +{plan['net_reward_gain']:.2f})"
                    )
                    swapped = True
                except Exception:
                    cur_sess.xml = backup_xml
                    cur_sess.scorecard = backup_sc
            if not swapped:
                break

        # Final topology cleanup + post-audit
        main_alloc, start_id = _get_main_and_start()
        pr_fin = opt.prune_tree(main_alloc, start=start_id)
        fin_drop = sorted(set(pr_fin.get("dead_ends_removed") or []) | set(pr_fin.get("cycle_nodes_removed") or []))
        if fin_drop:
            self.manager.patch(session_id, [{"op": "deallocate_nodes", "nodes": fin_drop}], return_mode="delta")

        after_audit = self.audit(session_id, triad_weights=triad_weights, stage=stage)
        after_base = dict(after_audit["baseline_metrics"])
        after_eff = float(after_audit["live_efficiency_score"])

        dps_delta_pct = ((after_base.get("dps", 0) - before_base.get("dps", 0)) / max(before_base.get("dps", 1), 1.0)) * 100.0
        ehp_delta_pct = ((after_base.get("ehp", 0) - before_base.get("ehp", 0)) / max(before_base.get("ehp", 1), 1.0)) * 100.0
        eff_delta = round(after_eff - before_eff, 1)

        recorded_pid = None
        if persist_strategy and (eff_delta > 0 or dps_delta_pct > 1.0 or ehp_delta_pct > 1.0):
            top_adopted = novel_adopted[:6] or [b["name"] for b in (after_audit.get("highest_roi_branches") or [])[:5]]
            summary_action = (
                f"Live-PoB2 dynamic optimize ({profile.archetype_signature}): "
                f"eff {before_eff:.1f}->{after_eff:.1f}, DPS {dps_delta_pct:+.1f}%, EHP {ehp_delta_pct:+.1f}%; "
                f"key notables={', '.join(top_adopted[:5])}"
            )
            recorded_pid = self._record_tree_strategy(
                profile, summary_action, top_adopted, dps_delta_pct, ehp_delta_pct, eff_delta
            )

        return {
            "session_id": session_id,
            "archetype_signature": profile.archetype_signature,
            "before": {
                "live_efficiency_score": before_eff,
                "dps": round(before_base.get("dps", 0), 1),
                "ehp": round(before_base.get("ehp", 0), 1),
                "phys_max_hit": round(before_base.get("phys_mh", 0), 1),
                "dead_weight_count": before_audit["dead_weight_count"],
                "off_archetype_count": before_audit["off_archetype_count"],
                "unspent_passive_points": before_audit["topology"]["unspent_passive_points"],
            },
            "after": {
                "live_efficiency_score": after_eff,
                "dps": round(after_base.get("dps", 0), 1),
                "ehp": round(after_base.get("ehp", 0), 1),
                "phys_max_hit": round(after_base.get("phys_mh", 0), 1),
                "dead_weight_count": after_audit["dead_weight_count"],
                "off_archetype_count": after_audit["off_archetype_count"],
                "unspent_passive_points": after_audit["topology"]["unspent_passive_points"],
                "dead_end_points": after_audit["topology"]["dead_end_points"],
                "redundant_cycle_points": after_audit["topology"]["redundant_cycle_points"],
            },
            "deltas": {
                "efficiency_delta": eff_delta,
                "dps_delta_pct": round(dps_delta_pct, 2),
                "ehp_delta_pct": round(ehp_delta_pct, 2),
            },
            "exploration": {
                "novel_candidates_evaluated_in_pob2": novel_tested_total,
                "novel_notables_adopted": novel_adopted,
                "qdrant_strategies_consulted": len(qdrant_hits),
                "overused_notables_penalized": sorted(overused_names)[:10],
                "strategy_recorded_id": recorded_pid,
            },
            "actions_log": actions_log,
            "after_audit": after_audit,
        }
