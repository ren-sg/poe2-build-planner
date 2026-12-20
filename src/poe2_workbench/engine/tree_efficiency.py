"""Live PoB2 Tree Efficiency Auditor, Global Rerouter & Context-Aware Builder with Qdrant Practice Memory."""

from __future__ import annotations

import math
from collections import deque
from pathlib import Path
from typing import Any

from poe2_workbench.config import Settings, get_settings
from poe2_workbench.engine.context_tree_builder import AttributeRequirementSolver, ContextTreeBuilder
from poe2_workbench.engine.sessions import BuildSessionManager
from poe2_workbench.engine.tree_practice_store import TreePracticeMemory
from poe2_workbench.graphs.tree_algorithms import (
    BridgeShortcutRerouter,
    GlobalTerminalRerouter,
    KnapsackBranchSwapper,
    StarterComfortScorer,
    SubtreeBranchExtractor,
    TreeOptimizationConfig,
)
from poe2_workbench.graphs.tree_graph import PassiveTreeGraph
from poe2_workbench.graphs.tree_optimizer import PassiveTreeOptimizer
from poe2_workbench.hypotheses.dynamic_weights import DynamicBuildWeightProfile
from poe2_workbench.search.collections import QdrantKnowledgeStore

STAGE_TARGETS: dict[str, tuple[float, float, float, float]] = {
    "budget": (500_000.0, 25_000.0, 7_500.0, 0.0),
    "comfort": (1_500_000.0, 32_000.0, 10_000.0, 25.0),
    "endgame": (5_000_000.0, 48_000.0, 14_000.0, 40.0),
}


class TreeEfficiencyEngine:
    """Measures real live-PoB2 branch/peninsula power, builds/optimizes trees dynamically, and curates Qdrant practices."""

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
        self.practice_memory = TreePracticeMemory(knowledge_store, self.db_path)

    @property
    def tree_graph(self) -> PassiveTreeGraph:
        if self._tree_graph is None:
            self._tree_graph = PassiveTreeGraph(self.db_path)
        return self._tree_graph

    def _build_profile(
        self,
        session_id: str,
        *,
        stage: str = "comfort",
        triad_weights: dict[str, float] | None = None,
        patterns: dict[str, Any] | None = None,
    ) -> tuple[DynamicBuildWeightProfile, dict[str, Any]]:
        sess = self.manager.get(session_id)
        pat = patterns or self.manager.extract_patterns(session_id, include_allocated_ids=True)
        tdps, tehp, tphys, tchaos = STAGE_TARGETS.get(stage, STAGE_TARGETS["comfort"])
        prof = DynamicBuildWeightProfile.from_build(
            sess.scorecard,
            pat,
            db_path=self.db_path,
            triad_weights=triad_weights,
            target_full_dps=tdps,
            target_ehp=tehp,
            target_phys_mh=tphys,
            target_chaos_res=tchaos,
        )
        return prof, pat

    def _infer_start_id(self, main_alloc: set[int], all_alloc: set[int], class_name: str = "") -> int | None:
        tg = self.tree_graph
        for nid in all_alloc:
            if nid in tg.nodes_by_id and tg.nodes_by_id[nid]["node_type"] == "class_start":
                return nid
        for nid in main_alloc:
            for nb in tg.graph.neighbors(nid):
                if tg.nodes_by_id[nb]["node_type"] == "class_start":
                    return nb
        return tg.resolve_node(class_name) if class_name else None

    def _compute_removable_branches(
        self,
        main_alloc: set[int],
        start_id: int,
        *,
        protected_ids: set[int] | None = None,
        profile: DynamicBuildWeightProfile | None = None,
        include_peninsulas: bool = True,
    ) -> list[dict[str, Any]]:
        cfg = TreeOptimizationConfig.from_settings(self.settings)
        return SubtreeBranchExtractor(self.tree_graph, cfg).extract_removable_branches(
            main_alloc,
            start_id,
            profile=profile,
            protected_ids=protected_ids,
            include_peninsulas=include_peninsulas,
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
        hint_names: set[str] | None = None,
        overused_names: set[str] | None = None,
        forbidden_ids: set[int] | None = None,
        allow_keystones: bool = False,
    ) -> tuple[list[dict[str, Any]], int]:
        """BFS reachable unallocated notables/sockets with 70/30 Exploitation-vs-Exploration batch selection."""
        tg = self.tree_graph
        opt = PassiveTreeOptimizer(tg)
        tree_cfg = TreeOptimizationConfig.from_settings(self.settings)
        sources = set(allocated_main) | {start_id}
        forb = forbidden_ids or set()
        overused = {n.lower() for n in (overused_names or set())}
        hints_low = {n.lower() for n in (hint_names or set())}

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
            is_off, _ = profile.is_node_off_archetype(nd["mods"], name=nd["name"])
            if is_off:
                continue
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
                1
                for p in path[:-1]
                if tg.nodes_by_id[p]["node_type"] == "notable"
                and (
                    profile.is_node_off_archetype(tg.nodes_by_id[p]["mods"], name=tg.nodes_by_id[p]["name"])[0]
                    or profile.prefilter_score_node(tg.nodes_by_id[p]["mods"], node_type="notable", name=tg.nodes_by_id[p]["name"]) <= 0.35
                )
            )
            if nd["node_type"] == "jewel_socket" and (len(path) > tree_cfg.socket_max_travel_points or dead_bridges > 0):
                continue
            pre_score = profile.prefilter_score_node(nd["mods"], node_type=nd["node_type"], name=nd["name"])
            if nd["node_type"].lower() in hints_low or nd["name"].lower() in hints_low:
                pre_score += 0.85
            if nd["node_type"] == "jewel_socket":
                pre_score = min(pre_score, tree_cfg.socket_static_reward)
            elif dead_bridges > 0:
                pre_score -= 1.8 * dead_bridges
            if pre_score <= -3.5:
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
                    "prefilter_roi": round((pre_score - profile.attribute_hop_penalty * attr_hops) / len(path), 3),
                    "is_novel": is_novel,
                }
            )

        exploit_k = max(1, int(round(batch_size * (1.0 - exploration_ratio))))
        explore_k = max(1, batch_size - exploit_k)

        by_roi = sorted(scored, key=lambda c: (c["prefilter_roi"], -c["travel_points"]), reverse=True)
        chosen: list[dict[str, Any]] = []
        chosen_ids: set[int] = set()
        for c in sorted(
            (
                x
                for x in scored
                if x["travel_points"] <= tree_cfg.guarantee_nearby_hops
                and x["node_type"] != "jewel_socket"
                and x["prefilter_roi"] > -0.5
            ),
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

        novel_pool = [c for c in scored if c["target_id"] not in chosen_ids and c["is_novel"] and c["prefilter_roi"] > -0.25]
        novel_pool.sort(key=lambda c: (c["prefilter_roi"] >= 0.2, -c["travel_points"], c["prefilter_roi"]), reverse=True)
        novel_added = 0
        for c in novel_pool[:explore_k]:
            chosen.append(c)
            chosen_ids.add(c["target_id"])
            novel_added += 1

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
        return self.manager.pool.parallel_tree_power(
            sess.xml,
            remove_branches=remove_branches,
            add_branches=add_branches,
            inspect_nodes=inspect_nodes,
            default_attribute=default_attribute,
            include_allocated_info=include_allocated_info,
        )

    def _recall_qdrant_strategies(
        self,
        profile: DynamicBuildWeightProfile,
    ) -> tuple[list[dict[str, Any]], dict[str, int], set[str]]:
        return self.practice_memory.recall(profile)

    def _record_verified_tree_practice(
        self,
        profile: DynamicBuildWeightProfile,
        after_audit: dict[str, Any],
        dps_pct: float,
        ehp_pct: float,
        eff_delta: float,
    ) -> str | None:
        return self.practice_memory.record_if_clean(profile, after_audit, dps_pct, ehp_pct, eff_delta)

    def audit(
        self,
        session_id: str,
        *,
        triad_weights: dict[str, float] | None = None,
        stage: str = "comfort",
    ) -> dict[str, Any]:
        """Run a full live-PoB2 Tree Efficiency Audit: topology + weapon/ailment context + peninsulas + branch ROI."""
        sess = self.manager.get(session_id)
        sc = sess.scorecard
        profile, patterns = self._build_profile(session_id, stage=stage, triad_weights=triad_weights)
        tg = self.tree_graph
        opt = PassiveTreeOptimizer(tg)

        all_alloc = {int(n) for n in (patterns.get("allocated_node_ids") or []) if int(n) in tg.nodes_by_id}
        main_alloc = {
            n
            for n in all_alloc
            if not tg.nodes_by_id[n]["ascendancy_name"]
            and tg.nodes_by_id[n]["node_type"] not in {"class_start", "ascendancy_start"}
        }
        ch = sc.get("character") or {}
        res = sc.get("resources") or {}
        start_id = self._infer_start_id(main_alloc, all_alloc, str(ch.get("class_name") or ""))
        if start_id is None:
            return {"error": "Could not determine class_start node for passive tree audit"}

        dead_ids, cycle_ids = opt.find_removable_small_nodes(main_alloc, start_id)
        attr_count = sum(1 for n in main_alloc if opt.is_attribute_travel(tg.nodes_by_id[n]))
        unspent = int(ch.get("unspent_passive_points", 0) or 0)
        attrs_ok = (
            float(res.get("str", 0)) >= float(res.get("req_str", 0))
            and float(res.get("dex", 0)) >= float(res.get("req_dex", 0))
            and float(res.get("int", 0)) >= float(res.get("req_int", 0))
        )

        rem_branches = self._compute_removable_branches(main_alloc, start_id, profile=profile, include_peninsulas=True)
        power = self._call_pob2_tree_power(
            session_id,
            remove_branches=rem_branches,
            include_allocated_info=True,
        )

        live_alloc_nodes = power.get("allocated_nodes") or []
        off_archetype_nodes: list[dict[str, Any]] = []
        for nd in live_alloc_nodes:
            if str(nd.get("node_type") or "") == "Normal" and nd.get("is_attribute"):
                continue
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
        meta_by_key = {(int(b["target_id"]), tuple(sorted(b["remove_ids"]))): b for b in rem_branches}
        scored_branches: list[dict[str, Any]] = []
        dead_weight_branches: list[dict[str, Any]] = []
        bloated_peninsulas: list[dict[str, Any]] = []

        for row in power.get("remove_results") or []:
            tid = int(row["target_id"])
            rem_ids = sorted(int(x) for x in (row.get("remove_ids") or [tid]))
            pts = max(1, int(row.get("marginal_points", len(rem_ids))))
            bmeta = meta_by_key.get((tid, tuple(rem_ids)), {})
            is_pen = bool(bmeta.get("is_peninsula", False))
            mods = list(row.get("mods") or []) if not is_pen else []
            is_off_t, _ = profile.is_node_off_archetype(mods, name=str(row.get("name") or "")) if not is_pen else (False, "")

            rpp = profile.score_live_pob2_delta(
                dps_pct=float(row.get("dps_contrib_pct", 0.0)),
                ehp_pct=float(row.get("ehp_contrib_pct", 0.0)),
                phys_mh_pct=float(row.get("phys_mh_contrib_pct", 0.0)),
                ele_mh_pct=float(row.get("ele_mh_contrib_pct", 0.0)),
                mana_regen_delta=float(row.get("mana_regen_contrib", 0.0)),
                ele_res_delta=float(row.get("ele_res_contrib", 0.0)),
                chaos_res_delta=float(row.get("chaos_res_contrib", 0.0)),
                aoe_pct=float(row.get("aoe_contrib_pct", 0.0)),
                move_speed_pct=float(row.get("move_speed_contrib_pct", 0.0)),
                points=pts,
                attr_hops=int(bmeta.get("attr_hops", 0)),
                mods=mods,
            )
            adj_roi = comfort_scorer.adjust_live_roi(
                node_id=tid,
                node_type="notable" if is_pen else str(row.get("node_type") or bmeta.get("node_type") or ""),
                raw_roi=rpp,
                points=pts,
                mods=mods,
                dead_bridge_notables=int(bmeta.get("dead_bridge_notables", 0)),
                is_off_archetype=is_off_t,
            )
            entry = {
                "node_id": tid,
                "name": str(bmeta.get("label") or row["name"]),
                "node_type": "Peninsula" if is_pen else row["node_type"],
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
                "is_peninsula": is_pen,
                "mods": mods[:2],
            }
            scored_branches.append(entry)
            is_jewel = str(row.get("node_type")) == "Jewel" and not is_pen
            if is_pen:
                if adj_roi <= 0.55 and pts >= 7:
                    bloated_peninsulas.append(entry)
            elif (adj_roi <= 0.12 and not is_jewel) or (entry["is_collapsed_corridor"] and adj_roi <= 0.45):
                dead_weight_branches.append(entry)

        scored_branches.sort(key=lambda b: b["adjusted_roi"])
        dead_weight_branches.sort(key=lambda b: b["adjusted_roi"])

        # Check if GlobalTerminalRerouter sees reducible detour highways!
        rr_check = GlobalTerminalRerouter(tg, tree_cfg).reroute_globally(main_alloc, start_id, profile=profile)
        detour_waste_pts = max(0, -int(rr_check.get("net_point_delta", 0)))

        total_main = max(len(main_alloc), 1)
        attr_ratio = round(attr_count / total_main, 3)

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
        if detour_waste_pts > 0:
            p = min(20.0, 3.5 * detour_waste_pts)
            penalties["suboptimal_highway_detours"] = -p
            eff -= p
        if dead_weight_branches:
            p = min(40.0, 7.5 * len(dead_weight_branches))
            penalties["dead_weight_branches"] = -p
            eff -= p
        if bloated_peninsulas:
            p = min(22.0, 6.0 * len(bloated_peninsulas))
            penalties["bloated_highway_peninsulas"] = -p
            eff -= p
        if off_archetype_nodes:
            p = min(28.0, 4.0 * len(off_archetype_nodes))
            penalties["off_archetype_nodes"] = -p
            eff -= p
        if not attrs_ok:
            penalties["attribute_deficit"] = -12.0
            eff -= 12.0
        if unspent > 1:
            p = 5.0 * (unspent - 1)
            penalties["unspent_points"] = -p
            eff -= p
        if attr_ratio > 0.24 and not profile.is_stat_stacker:
            p = min(20.0, round((attr_ratio - 0.24) * 130.0, 1))
            penalties["attribute_highway_tax"] = -p
            eff -= p
        eff = round(max(0.0, min(100.0, eff)), 1)

        non_pen_branches = [b for b in scored_branches if not b["is_peninsula"]]
        return {
            "session_id": session_id,
            "live_efficiency_score": eff,
            "clean_tree": (
                len(dead_ids) == 0
                and len(cycle_ids) == 0
                and detour_waste_pts == 0
                and len(dead_weight_branches) == 0
                and len(off_archetype_nodes) == 0
                and attrs_ok
            ),
            "dynamic_profile": profile.to_summary_dict(),
            "baseline_metrics": power.get("baseline") or {},
            "topology": {
                "main_points_allocated": len(main_alloc),
                "unspent_passive_points": unspent,
                "dead_end_points": len(dead_ids),
                "dead_end_ids": dead_ids,
                "redundant_cycle_points": len(cycle_ids),
                "redundant_cycle_ids": cycle_ids,
                "reducible_detour_points": detour_waste_pts,
                "attribute_travel_nodes": attr_count,
                "attribute_travel_ratio": attr_ratio,
                "attributes_ok": attrs_ok,
            },
            "penalties": penalties,
            "dead_weight_count": len(dead_weight_branches),
            "dead_weight_branches": dead_weight_branches[:10],
            "bloated_peninsulas": bloated_peninsulas[:6],
            "off_archetype_count": len(off_archetype_nodes),
            "off_archetype_nodes": off_archetype_nodes[:10],
            "lowest_roi_branches": non_pen_branches[:8],
            "highest_roi_branches": list(reversed(non_pen_branches[-8:])),
        }

    @staticmethod
    def _summarize_audit(aud: dict[str, Any], *, full_topo: bool = False) -> dict[str, Any]:
        base = aud.get("baseline_metrics") or {}
        topo = aud.get("topology") or {}
        d: dict[str, Any] = {
            "live_efficiency_score": float(aud["live_efficiency_score"]),
            "dps": round(float(base.get("dps", 0)), 1),
            "ehp": round(float(base.get("ehp", 0)), 1),
            "phys_max_hit": round(float(base.get("phys_mh", 0)), 1),
            "dead_weight_count": aud["dead_weight_count"],
            "off_archetype_count": aud["off_archetype_count"],
            "unspent_passive_points": topo["unspent_passive_points"],
            "attribute_travel_ratio": topo["attribute_travel_ratio"],
            "attributes_ok": topo["attributes_ok"],
        }
        if full_topo:
            d["dead_end_points"] = topo["dead_end_points"]
            d["redundant_cycle_points"] = topo["redundant_cycle_points"]
            d["reducible_detour_points"] = topo["reducible_detour_points"]
        return d

    def build(
        self,
        session_id: str,
        *,
        triad_weights: dict[str, float] | None = None,
        stage: str = "comfort",
        point_budget: int | None = None,
        required_targets: list[int | str] | None = None,
        candidate_batch_size: int = 58,
        exploration_ratio: float = 0.30,
        polish_iterations: int = 1,
        persist_strategy: bool = True,
        compact: bool = True,
    ) -> dict[str, Any]:
        """Build a brand-new context-aware passive tree from `class_start`, then polish & verify in live PoB2."""
        before_audit = self.audit(session_id, triad_weights=triad_weights, stage=stage)
        if "error" in before_audit:
            return before_audit
        before_base = dict(before_audit["baseline_metrics"])
        before_eff = float(before_audit["live_efficiency_score"])

        profile, _ = self._build_profile(session_id, stage=stage, triad_weights=triad_weights)
        qdrant_hits, usage_by_notable, hint_names = self._recall_qdrant_strategies(profile)
        overused_names = {k for k, cnt in usage_by_notable.items() if cnt >= 2}

        builder = ContextTreeBuilder(self.manager, self.tree_graph, settings=self.settings)
        build_meta = builder.build_tree_for_session(
            session_id,
            profile,
            point_budget=point_budget,
            required_targets=required_targets,
            candidate_batch_size=candidate_batch_size,
            exploration_ratio=exploration_ratio,
            hint_notable_names=hint_names,
            overused_names=overused_names,
        )
        if "error" in build_meta:
            return build_meta

        # Polish assembled tree with live-PoB2 interactions (catches diminishing-return overlaps & fills last points)
        opt_res = self.optimize(
            session_id,
            triad_weights=triad_weights,
            stage=stage,
            max_iterations=max(1, polish_iterations),
            max_travel_points=5,
            candidate_batch_size=40,
            exploration_ratio=exploration_ratio,
            persist_strategy=False,
            compact=False,
        )
        after_audit = opt_res["after_audit"]
        after_base = dict(after_audit["baseline_metrics"])
        after_eff = float(after_audit["live_efficiency_score"])

        dps_delta_pct = ((after_base.get("dps", 0) - before_base.get("dps", 0)) / max(before_base.get("dps", 1), 1.0)) * 100.0
        ehp_delta_pct = ((after_base.get("ehp", 0) - before_base.get("ehp", 0)) / max(before_base.get("ehp", 1), 1.0)) * 100.0
        eff_delta = round(after_eff - before_eff, 1)

        recorded_pid = None
        if persist_strategy:
            recorded_pid = self._record_verified_tree_practice(profile, after_audit, dps_delta_pct, ehp_delta_pct, eff_delta)

        novel_all = list(dict.fromkeys([*(build_meta.get("novel_notables_adopted") or []), *(opt_res["exploration"].get("novel_notables_adopted") or [])]))
        out: dict[str, Any] = {
            "session_id": session_id,
            "mode": "context_build",
            "archetype_signature": profile.archetype_signature,
            "gear_synergy_tags": profile.gear_synergy_tags,
            "before": self._summarize_audit(before_audit, full_topo=False),
            "after": self._summarize_audit(after_audit, full_topo=True),
            "deltas": {"efficiency_delta": eff_delta, "dps_delta_pct": round(dps_delta_pct, 2), "ehp_delta_pct": round(ehp_delta_pct, 2)},
            "exploration": {
                "candidates_benchmarked_in_pob2": build_meta["candidates_benchmarked_in_pob2"],
                "novel_candidates_evaluated_in_pob2": build_meta["novel_candidates_tested"] + opt_res["exploration"]["novel_candidates_evaluated_in_pob2"],
                "novel_notables_adopted": novel_all[:10],
                "qdrant_strategies_consulted": len(qdrant_hits),
                "strategy_recorded_id": recorded_pid,
            },
            "attribute_solution": opt_res.get("attribute_solution") or build_meta.get("attribute_solution"),
            "top_clusters": [
                {"name": b["name"], "pts": b["marginal_points"], "roi": b["adjusted_roi"], "dps_pct": b["dps_contrib_pct"], "ehp_pct": b["ehp_contrib_pct"]}
                for b in (after_audit.get("highest_roi_branches") or [])[:6]
            ],
            "actions_log": [f"Synthesized {build_meta['built_points']}/{build_meta['point_budget']}pt context tree", *(opt_res.get("actions_log") or [])[:6]],
        }
        if not compact:
            out["after_audit"] = after_audit
        return out

    def optimize(
        self,
        session_id: str,
        *,
        triad_weights: dict[str, float] | None = None,
        stage: str = "comfort",
        max_iterations: int = 5,
        max_travel_points: int = 5,
        candidate_batch_size: int = 38,
        exploration_ratio: float = 0.30,
        min_swap_gain: float = 0.35,
        persist_strategy: bool = True,
        compact: bool = False,
    ) -> dict[str, Any]:
        """Optimize an existing tree via Global Re-Steiner, Peninsula Cut Pruning, Parallel PoB2 Knapsack & Attr Solver."""
        tg = self.tree_graph
        opt = PassiveTreeOptimizer(tg)
        tree_cfg = TreeOptimizationConfig.from_settings(self.settings)

        before_audit = self.audit(session_id, triad_weights=triad_weights, stage=stage)
        if "error" in before_audit:
            return before_audit
        before_base = dict(before_audit["baseline_metrics"])
        before_eff = float(before_audit["live_efficiency_score"])

        profile, _ = self._build_profile(session_id, stage=stage, triad_weights=triad_weights)
        qdrant_hits, usage_by_notable, hint_names = self._recall_qdrant_strategies(profile)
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
                n
                for n in all_a
                if not tg.nodes_by_id[n]["ascendancy_name"]
                and tg.nodes_by_id[n]["node_type"] not in {"class_start", "ascendancy_start"}
            }
            sid = self._infer_start_id(main_a, all_a, str((self.manager.get(session_id).scorecard.get("character") or {}).get("class_name") or ""))
            assert sid is not None
            return main_a, sid

        def _protected_socket_ids() -> set[int]:
            if tree_cfg.allow_drop_socketed_in_optimize:
                return set()
            pat = self.manager.extract_patterns(session_id)
            return {int(j["node_id"]) for j in (pat.get("jewels") or []) if j.get("node_id")}

        # Phase 1: Prune dead-end stubs, redundant loops, AND off-archetype / zero-ROI dead-weight branches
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
                dropped_names.append(f"{dw['name']} ({dw['adjusted_roi']:+.2f}/pt)")
                tried_drops.add(tid)
            if not to_drop:
                break
            self.manager.patch(session_id, [{"op": "deallocate_nodes", "nodes": sorted(to_drop)}], return_mode="delta")
            actions_log.append(f"Pruned {len(to_drop)} wasted/off-context node(s): {', '.join(dropped_names[:5])}")

        # Phase 2: Global Weighted Re-Steiner + Exact 2-Tree Cut-and-Reconnect (collapses 1,2->3, 5, 7-10->11!)
        main_alloc, start_id = _get_main_and_start()
        rr = GlobalTerminalRerouter(tg, tree_cfg).reroute_globally(
            main_alloc, start_id, profile=profile, protected_ids=_protected_socket_ids()
        )
        if rr["changed"] and rr["net_point_delta"] <= 0:
            ops_rr: list[dict[str, Any]] = []
            if rr["add_ids"]:
                ops_rr.append({"op": "allocate_nodes", "nodes": rr["add_ids"], "attribute_cycle": [profile.default_attribute]})
            if rr["remove_ids"]:
                ops_rr.append({"op": "deallocate_nodes", "nodes": rr["remove_ids"]})
            if ops_rr:
                self.manager.patch(session_id, ops_rr, return_mode="delta")
                actions_log.append(
                    f"Global Steiner reroute ({rr['net_point_delta']:+d}pts): +{len(rr['add_ids'])}/-{len(rr['remove_ids'])} travel nodes"
                )

        # Phase 2.5: Local 2-opt Bridge Shortcuts picking up +1pt strong bridge notables
        if tree_cfg.bridge_enabled:
            main_alloc, start_id = _get_main_and_start()
            for prop in BridgeShortcutRerouter(tg, tree_cfg).find_shortcuts(
                main_alloc, start_id, profile=profile, protected_ids=_protected_socket_ids()
            )[:3]:
                cur_s = self.manager.get(session_id)
                pre_unspent = int((cur_s.scorecard.get("character") or {}).get("unspent_passive_points", 0) or 0)
                if prop.net_point_delta > pre_unspent:
                    continue
                pre_off = cur_s.scorecard.get("offence") or {}
                pre_def = cur_s.scorecard.get("defence") or {}
                pre_dps = max(float(pre_off.get("full_dps", 0) or 0), float(pre_off.get("combined_dps", 0) or 0))
                pre_ehp = float(pre_def.get("total_ehp", 0) or 0)
                b_xml, b_sc = cur_s.xml, dict(cur_s.scorecard)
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
                    p_off, p_def = post_s.scorecard.get("offence") or {}, post_s.scorecard.get("defence") or {}
                    p_dps = max(float(p_off.get("full_dps", 0) or 0), float(p_off.get("combined_dps", 0) or 0))
                    p_ehp = float(p_def.get("total_ehp", 0) or 0)
                    dps_chg = ((p_dps - pre_dps) / max(pre_dps, 1.0)) * 100.0
                    ehp_chg = ((p_ehp - pre_ehp) / max(pre_ehp, 1.0)) * 100.0
                    if (prop.net_point_delta < 0 and dps_chg >= -1.2 and ehp_chg >= -1.2) or (
                        dps_chg * profile.w_dps + ehp_chg * profile.w_ehp > 1.4
                    ):
                        actions_log.append(f"Bridge shortcut ({prop.net_point_delta:+d}pts): +{', '.join(prop.useful_bridge_notables) or 'bridge'}")
                        break
                    cur_s.xml, cur_s.scorecard = b_xml, b_sc
                except Exception:
                    cur_s.xml, cur_s.scorecard = b_xml, b_sc

        # Phase 3: Iterative Parallel Live-PoB2 Budget Fill + Peninsula-Aware Knapsack Swaps
        for it in range(1, max(1, max_iterations) + 1):
            main_alloc, start_id = _get_main_and_start()
            pr = opt.prune_tree(main_alloc, start=start_id)
            pr_drop = sorted(set(pr.get("dead_ends_removed") or []) | set(pr.get("cycle_nodes_removed") or []))
            if pr_drop:
                self.manager.patch(session_id, [{"op": "deallocate_nodes", "nodes": pr_drop}], return_mode="delta")
                main_alloc, start_id = _get_main_and_start()

            profile, cur_pat = self._build_profile(session_id, stage=stage, triad_weights=triad_weights)
            cur_sess = self.manager.get(session_id)
            unspent = int((cur_sess.scorecard.get("character") or {}).get("unspent_passive_points", 0) or 0)

            cands, n_novel = self._find_reachable_candidates(
                main_alloc,
                start_id,
                profile,
                max_travel_points=max(max_travel_points, min(7, unspent)) if unspent > 3 else max_travel_points,
                batch_size=candidate_batch_size,
                exploration_ratio=exploration_ratio,
                hint_names=hint_names,
                overused_names=overused_names,
                forbidden_ids=tried_drops | tried_adds,
            )
            novel_tested_total += n_novel
            prot_socks = _protected_socket_ids()
            rem_branches = self._compute_removable_branches(
                main_alloc, start_id, protected_ids=prot_socks, profile=profile, include_peninsulas=True
            )
            comfort_scorer = StarterComfortScorer(tg, start_id, tree_cfg)
            power = self._call_pob2_tree_power(
                session_id,
                remove_branches=rem_branches if unspent <= 3 else [],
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
                mods_add = list(row.get("mods") or tg.nodes_by_id.get(tid, {}).get("mods") or [])
                rpp = profile.score_live_pob2_delta(
                    dps_pct=float(row.get("dps_gain_pct", 0.0)),
                    ehp_pct=float(row.get("ehp_gain_pct", 0.0)),
                    phys_mh_pct=float(row.get("phys_mh_gain_pct", 0.0)),
                    ele_mh_pct=float(row.get("ele_mh_gain_pct", 0.0)),
                    mana_regen_delta=float(row.get("mana_regen_gain", 0.0)),
                    ele_res_delta=float(row.get("ele_res_gain", 0.0)),
                    chaos_res_delta=float(row.get("chaos_res_gain", 0.0)),
                    aoe_pct=float(row.get("aoe_gain_pct", 0.0)),
                    move_speed_pct=float(row.get("move_speed_gain_pct", 0.0)),
                    points=pts,
                    attr_hops=int(meta.get("attr_hops", 0)),
                    mods=mods_add,
                )
                adj_roi = comfort_scorer.adjust_live_roi(
                    node_id=tid,
                    node_type=str(meta.get("node_type") or row.get("node_type") or ""),
                    raw_roi=rpp,
                    points=pts,
                    mods=mods_add,
                    dead_bridge_notables=int(meta.get("dead_bridge_notables", 0)),
                )
                if adj_roi <= 0.18:
                    continue
                ucb = 0.22 / math.sqrt(1.0 + usage_by_notable.get(str(row["name"]).lower(), 0))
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

            # Mode A: Spend unspent points (can pack multiple disjoint clusters in 1 iteration!)
            if unspent >= 1:
                fit = [c for c in scored_adds if c["travel_points"] <= unspent]
                if fit:
                    used_set: set[int] = set()
                    batch_picks: list[dict[str, Any]] = []
                    rem_u = unspent
                    for cand_f in fit:
                        p_ids = {int(x) for x in cand_f["path_node_ids"]}
                        if len(p_ids) <= rem_u and p_ids.isdisjoint(used_set):
                            batch_picks.append(cand_f)
                            used_set |= p_ids
                            rem_u -= cand_f["travel_points"]
                            if rem_u <= 0 or len(batch_picks) >= 4:
                                break
                    if batch_picks:
                        all_new_nodes = [x for p in batch_picks for x in p["path_node_ids"]]
                        self.manager.patch(
                            session_id,
                            [{"op": "allocate_nodes", "nodes": all_new_nodes, "attribute_cycle": [profile.default_attribute]}],
                            return_mode="delta",
                        )
                        for p in batch_picks:
                            tried_adds.add(p["node_id"])
                            if p["is_novel"] and p["name"] not in novel_adopted:
                                novel_adopted.append(p["name"])
                        lbls = ", ".join(f"{p['name']}({p['travel_points']}p)" for p in batch_picks)
                        actions_log.append(f"Iter {it} [FILL]: Allocated {lbls}")
                        continue

            # Mode B: Peninsula-Aware k-for-m Knapsack Swap
            if not power.get("remove_results") or not scored_adds:
                break
            bmeta_map = {(int(b["target_id"]), tuple(sorted(b["remove_ids"]))): b for b in rem_branches}
            alloc_scored: list[dict[str, Any]] = []
            for row in power.get("remove_results") or []:
                tid = int(row["target_id"])
                rem_ids = sorted(int(x) for x in (row.get("remove_ids") or [tid]))
                pts = max(1, int(row.get("marginal_points", len(rem_ids))))
                bmeta = bmeta_map.get((tid, tuple(rem_ids)), {})
                is_pen = bool(bmeta.get("is_peninsula", False))
                if str(row.get("node_type")) == "Jewel" and not is_pen and not tree_cfg.allow_drop_socketed_in_optimize:
                    continue
                mods_rem = list(row.get("mods") or []) if not is_pen else []
                rpp = profile.score_live_pob2_delta(
                    dps_pct=float(row.get("dps_contrib_pct", 0.0)),
                    ehp_pct=float(row.get("ehp_contrib_pct", 0.0)),
                    phys_mh_pct=float(row.get("phys_mh_contrib_pct", 0.0)),
                    ele_mh_pct=float(row.get("ele_mh_contrib_pct", 0.0)),
                    mana_regen_delta=float(row.get("mana_regen_contrib", 0.0)),
                    ele_res_delta=float(row.get("ele_res_contrib", 0.0)),
                    chaos_res_delta=float(row.get("chaos_res_contrib", 0.0)),
                    aoe_pct=float(row.get("aoe_contrib_pct", 0.0)),
                    move_speed_pct=float(row.get("move_speed_contrib_pct", 0.0)),
                    points=pts,
                    attr_hops=int(bmeta.get("attr_hops", 0)),
                    mods=mods_rem,
                )
                adj_roi = comfort_scorer.adjust_live_roi(
                    node_id=tid,
                    node_type="notable" if is_pen else str(row.get("node_type") or bmeta.get("node_type") or ""),
                    raw_roi=rpp,
                    points=pts,
                    mods=mods_rem,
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

            plan = KnapsackBranchSwapper(tree_cfg).find_best_swap(
                alloc_branches=alloc_scored,
                add_candidates=scored_adds,
                unspent_points=unspent,
                min_gain=max(min_swap_gain, tree_cfg.knapsack_min_total_gain),
            )
            if plan is None:
                break

            b_xml, b_sc = cur_sess.xml, dict(cur_sess.scorecard)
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
                rr2 = GlobalTerminalRerouter(tg, tree_cfg).reroute_globally(m2, s2, profile=profile, protected_ids=prot_socks)
                if rr2["changed"] and rr2["net_point_delta"] <= 0:
                    ops2: list[dict[str, Any]] = []
                    if rr2["add_ids"]:
                        ops2.append({"op": "allocate_nodes", "nodes": rr2["add_ids"], "attribute_cycle": [profile.default_attribute]})
                    if rr2["remove_ids"]:
                        ops2.append({"op": "deallocate_nodes", "nodes": rr2["remove_ids"]})
                    if ops2:
                        self.manager.patch(session_id, ops2, return_mode="delta")
                for d in plan["drops"]:
                    tried_drops.add(int(d["node_id"]))
                for a in plan["adds"]:
                    tried_adds.add(int(a["node_id"]))
                    if a.get("is_novel") and a["name"] not in novel_adopted:
                        novel_adopted.append(a["name"])
                drop_lbl = " + ".join(f"{d['name']}({d['marginal_points']}p)" for d in plan["drops"])
                add_lbl = " + ".join(f"{a['name']}({a['travel_points']}p)" for a in plan["adds"])
                actions_log.append(f"Iter {it} [SWAP]: Dropped [{drop_lbl}] -> Added [{add_lbl}] (+{plan['net_reward_gain']:.2f} ROI)")
            except Exception:
                cur_sess.xml, cur_sess.scorecard = b_xml, b_sc
                break

        # Phase 4: Final Global Reroute + Prune + Exact STR/DEX/INT Requirement Solver!
        main_alloc, start_id = _get_main_and_start()
        rr_fin = GlobalTerminalRerouter(tg, tree_cfg).reroute_globally(
            main_alloc, start_id, profile=profile, protected_ids=_protected_socket_ids()
        )
        if rr_fin["changed"] and rr_fin["net_point_delta"] <= 0:
            ops_f: list[dict[str, Any]] = []
            if rr_fin["add_ids"]:
                ops_f.append({"op": "allocate_nodes", "nodes": rr_fin["add_ids"], "attribute_cycle": [profile.default_attribute]})
            if rr_fin["remove_ids"]:
                ops_f.append({"op": "deallocate_nodes", "nodes": rr_fin["remove_ids"]})
            if ops_f:
                self.manager.patch(session_id, ops_f, return_mode="delta")

        pref_attr = "Intelligence" if profile.resolved_pool == "pure_es" else ("Strength" if profile.resolved_pool == "pure_life" else profile.default_attribute)
        attr_sol = AttributeRequirementSolver.solve_and_apply(self.manager, session_id, tg, default_attribute=pref_attr)

        after_audit = self.audit(session_id, triad_weights=triad_weights, stage=stage)
        after_base = dict(after_audit["baseline_metrics"])
        after_eff = float(after_audit["live_efficiency_score"])

        dps_delta_pct = ((after_base.get("dps", 0) - before_base.get("dps", 0)) / max(before_base.get("dps", 1), 1.0)) * 100.0
        ehp_delta_pct = ((after_base.get("ehp", 0) - before_base.get("ehp", 0)) / max(before_base.get("ehp", 1), 1.0)) * 100.0
        eff_delta = round(after_eff - before_eff, 1)

        recorded_pid = None
        if persist_strategy:
            recorded_pid = self._record_verified_tree_practice(profile, after_audit, dps_delta_pct, ehp_delta_pct, eff_delta)

        out: dict[str, Any] = {
            "session_id": session_id,
            "mode": "optimize",
            "archetype_signature": profile.archetype_signature,
            "gear_synergy_tags": profile.gear_synergy_tags,
            "before": self._summarize_audit(before_audit, full_topo=False),
            "after": self._summarize_audit(after_audit, full_topo=True),
            "deltas": {"efficiency_delta": eff_delta, "dps_delta_pct": round(dps_delta_pct, 2), "ehp_delta_pct": round(ehp_delta_pct, 2)},
            "exploration": {
                "novel_candidates_evaluated_in_pob2": novel_tested_total,
                "novel_notables_adopted": novel_adopted[:10],
                "qdrant_strategies_consulted": len(qdrant_hits),
                "overused_notables_penalized": sorted(overused_names)[:10],
                "strategy_recorded_id": recorded_pid,
            },
            "attribute_solution": attr_sol,
            "actions_log": actions_log,
        }
        if not compact:
            out["after_audit"] = after_audit
        return out
