"""Tests for Phase 10 advanced passive tree optimization algorithms & settings.yaml -> tree_optimization."""

from __future__ import annotations

import networkx as nx

from poe2_workbench.config import get_settings
from poe2_workbench.graphs.tree_algorithms import (
    ArchetypeWeightedRouter,
    BridgeShortcutRerouter,
    KnapsackBranchSwapper,
    StarterComfortScorer,
    SubtreeBranchExtractor,
    TreeOptimizationConfig,
)


class _DummyProfile:
    """Minimal mock DynamicBuildWeightProfile for pure-graph unit tests."""

    def __init__(self, off_keywords: set[str], good_keywords: set[str]) -> None:
        self.off_keywords = off_keywords
        self.good_keywords = good_keywords

    def is_node_off_archetype(self, mods: list[str], *, name: str = "") -> tuple[bool, str]:
        blob = f"{name} {' '.join(mods)}".lower()
        for kw in self.off_keywords:
            if kw in blob:
                return True, f"off:{kw}"
        return False, ""

    def prefilter_score_node(self, mods: list[str], *, node_type: str = "small", name: str = "") -> float:
        blob = f"{name} {' '.join(mods)}".lower()
        if any(kw in blob for kw in self.off_keywords):
            return -6.0
        if any(kw in blob for kw in self.good_keywords):
            return 4.0 if node_type == "notable" else 1.6
        return 0.0


class _MiniTree:
    """Synthetic PassiveTreeGraph double for deterministic graph-algorithm tests."""

    def __init__(self, nodes: dict[int, dict], edges: list[tuple[int, int]]) -> None:
        self.nodes_by_id = nodes
        self.graph = nx.Graph()
        for nid, nd in nodes.items():
            self.graph.add_node(nid, node_type=nd["node_type"])
        for u, v in edges:
            self.graph.add_edge(u, v, weight=1.0)


def _node(nid: int, ntype: str, name: str, mods: list[str] | None = None) -> dict:
    return {
        "node_id": nid,
        "node_type": ntype,
        "name": name,
        "ascendancy_name": None,
        "mods": mods or [],
    }


def test_tree_optimization_settings_loaded() -> None:
    cfg = TreeOptimizationConfig.from_settings(get_settings())
    assert cfg.socket_static_reward < 8.0
    assert 0.4 <= cfg.socket_live_roi_multiplier <= 0.85
    assert cfg.socket_max_travel_points <= 4
    assert cfg.dead_notable_traversal_penalty >= 1.5
    assert cfg.bridge_enabled is True
    assert cfg.knapsack_enabled is True
    assert cfg.collapse_dead_corridors is True


def test_weighted_router_avoids_dead_notable_corridor() -> None:
    # Start(1) -> Path A via dead Bleed notable(2) -> Target(4)  [2 hops]
    # Start(1) -> Path B via useful Attack Speed smalls(3, 5) -> Target(4) [3 hops]
    nodes = {
        1: _node(1, "class_start", "Ranger"),
        2: _node(2, "notable", "Staggering Wounds", ["15% increased Magnitude of Bleeding"]),
        3: _node(3, "small", "Attack Speed", ["4% increased Attack Speed"]),
        5: _node(5, "small", "Attack Speed 2", ["4% increased Attack Speed"]),
        4: _node(4, "notable", "Blade Flurry", ["8% increased Attack Speed while Dual Wielding"]),
    }
    tree = _MiniTree(nodes, [(1, 2), (2, 4), (1, 3), (3, 5), (5, 4)])
    prof = _DummyProfile(off_keywords={"bleeding"}, good_keywords={"attack speed"})
    router = ArchetypeWeightedRouter(tree)  # type: ignore[arg-type]
    wg = router.build_weighted_subgraph(1, prof, protected_terminals={1, 4})
    path = nx.shortest_path(wg, 1, 4, weight="weight")
    assert 2 not in path, f"Weighted router should avoid dead notable 2, got {path}"
    assert set(path) == {1, 3, 5, 4}


def test_subtree_extractor_collapses_dead_bridge_notable_and_socket() -> None:
    # Trunk: 1(start) - 2(good notable)
    # Dead corridor hanging off 2: 2 - 3(small) - 4(dead Harness notable) - 5(small) - 6(Jewel Socket)
    nodes = {
        1: _node(1, "class_start", "Ranger"),
        2: _node(2, "notable", "Good Core", ["20% increased Physical Damage"]),
        3: _node(3, "small", "Attribute", ["+5 to Dexterity"]),
        4: _node(4, "notable", "Harness the Elements", ["20% increased Damage for each Elemental Ailment"]),
        5: _node(5, "small", "Elemental", ["10% increased Elemental Damage"]),
        6: _node(6, "jewel_socket", "Jewel Socket", []),
    }
    tree = _MiniTree(nodes, [(1, 2), (2, 3), (3, 4), (4, 5), (5, 6)])
    prof = _DummyProfile(off_keywords={"elemental"}, good_keywords={"physical"})
    extractor = SubtreeBranchExtractor(tree)  # type: ignore[arg-type]
    branches = extractor.extract_removable_branches({2, 3, 4, 5, 6}, 1, profile=prof)
    collapsed = [b for b in branches if b["is_collapsed_corridor"]]
    assert len(collapsed) == 1
    assert collapsed[0]["target_id"] == 6
    assert set(collapsed[0]["remove_ids"]) == {3, 4, 5, 6}
    assert collapsed[0]["marginal_points"] == 4
    assert collapsed[0]["dead_bridge_notables"] == 1


def test_bridge_shortcut_rerouter_finds_shorter_starter_bridge() -> None:
    # Long 6-hop detour: 1(start) - 10 - 11 - 12 - 13 - 14 - 2(good target)
    # Shortcut 2-hop bridge right near start via useful starter notable 20: 1 - 20 - 2
    nodes = {
        1: _node(1, "class_start", "Ranger"),
        10: _node(10, "small", "Attribute", ["+5 to Dexterity"]),
        11: _node(11, "small", "Attribute", ["+5 to Dexterity"]),
        12: _node(12, "small", "Attribute", ["+5 to Dexterity"]),
        13: _node(13, "small", "Attribute", ["+5 to Dexterity"]),
        14: _node(14, "small", "Attribute", ["+5 to Dexterity"]),
        2: _node(2, "notable", "Shatter Palm", ["30% increased Critical Damage Bonus"]),
        20: _node(20, "notable", "Primal Instinct", ["8% increased Attack Speed", "6% increased Area of Effect"]),
    }
    edges = [(1, 10), (10, 11), (11, 12), (12, 13), (13, 14), (14, 2), (1, 20), (20, 2)]
    tree = _MiniTree(nodes, edges)
    prof = _DummyProfile(off_keywords={"minion"}, good_keywords={"attack speed", "critical"})
    rerouter = BridgeShortcutRerouter(tree)  # type: ignore[arg-type]
    props = rerouter.find_shortcuts({10, 11, 12, 13, 14, 2}, 1, profile=prof)
    assert props, "Expected 2-opt bridge shortcut via Primal Instinct"
    best = props[0]
    assert best.add_ids == [20]
    assert set(best.remove_ids) == {10, 11, 12, 13, 14}
    assert best.net_point_delta == -4
    assert "Primal Instinct" in best.useful_bridge_notables


def test_knapsack_swapper_replaces_1_bloated_socket_with_3_compact_clusters() -> None:
    swapper = KnapsackBranchSwapper()
    alloc_branches = [
        {"node_id": 60735, "name": "Jewel Socket [corridor]", "marginal_points": 6, "remove_ids": [1, 2, 3, 4, 5, 60735], "adjusted_roi": 1.1},
    ]
    add_candidates = [
        {"node_id": 101, "name": "Primal Instinct", "travel_points": 1, "path_node_ids": [101], "adjusted_roi": 5.2, "rank_score": 5.5},
        {"node_id": 102, "name": "Blade Flurry", "travel_points": 2, "path_node_ids": [201, 102], "adjusted_roi": 4.1, "rank_score": 4.3},
        {"node_id": 103, "name": "Flow State", "travel_points": 2, "path_node_ids": [202, 103], "adjusted_roi": 3.5, "rank_score": 3.6},
        {"node_id": 104, "name": "Far Big Node", "travel_points": 6, "path_node_ids": [301, 302, 303, 304, 305, 104], "adjusted_roi": 2.4, "rank_score": 2.5},
    ]
    plan = swapper.find_best_swap(alloc_branches=alloc_branches, add_candidates=add_candidates, unspent_points=0)
    assert plan is not None
    added_names = {a["name"] for a in plan["adds"]}
    # 1+2+2 = 5 pts -> total value 5.2 + 8.2 + 7.0 = 20.4 beats Far Big Node (14.4) and dropped socket (6.6)!
    assert added_names == {"Primal Instinct", "Blade Flurry", "Flow State"}
    assert plan["add_points"] == 5
    assert plan["net_reward_gain"] > 13.0


def test_starter_comfort_scorer_discounts_distant_sockets_and_rewards_1pt_starter() -> None:
    nodes = {
        1: _node(1, "class_start", "Ranger"),
        2: _node(2, "notable", "Primal Instinct", ["8% increased Attack Speed", "6% increased Area of Effect"]),
        3: _node(3, "small", "Travel", []),
        4: _node(4, "jewel_socket", "Jewel Socket", []),
    }
    tree = _MiniTree(nodes, [(1, 2), (2, 3), (3, 4)])
    cfg = TreeOptimizationConfig.from_settings(get_settings())
    scorer = StarterComfortScorer(tree, 1, cfg)  # type: ignore[arg-type]

    starter_adj = scorer.adjust_live_roi(
        node_id=2, node_type="notable", raw_roi=3.0, points=1, mods=nodes[2]["mods"]
    )
    far_socket_adj = scorer.adjust_live_roi(
        node_id=4, node_type="jewel_socket", raw_roi=3.0, points=5, mods=[], dead_bridge_notables=1
    )
    assert starter_adj > 3.8  # +one_point_bonus + starter_node_bonus + comfort_stat_bonus
    assert far_socket_adj < 1.0  # discounted by socket_live_roi_multiplier + over-travel + dead_bridge
