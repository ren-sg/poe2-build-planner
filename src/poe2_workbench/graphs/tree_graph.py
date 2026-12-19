"""NetworkX Passive Skill Tree graph: shortest paths, Steiner routing, jewel radii, Weapon Sets."""

from __future__ import annotations

import json
import math
import sqlite3
from pathlib import Path
from typing import Any

import networkx as nx
from networkx.algorithms.approximation import steiner_tree

# Standard PoE2 jewel radii (in tree coordinate units)
JEWEL_RADII = {
    "small": 800.0,
    "medium": 1000.0,
    "large": 1300.0,
    "very_large": 1500.0,
    "massive": 1800.0,
}

# PoB2 TreeData stores internal start-node names; map all PoE2 playable classes to their start slot.
POE2_CLASS_ALIASES = {
    "monk": "six",
    "shadow": "six",
    "warrior": "marauder",
    "huntress": "ranger",
    "mercenary": "duelist",
    "sorceress": "witch",
    "druid": "templar",
}


class PassiveTreeGraph:
    """In-memory undirected NetworkX graph of the PoE2 passive tree."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.graph: nx.Graph = nx.Graph()
        self.nodes_by_id: dict[int, dict[str, Any]] = {}
        self.nodes_by_name: dict[str, list[int]] = {}
        self.class_starts: dict[str, int] = {}
        self._load()

    def _load(self) -> None:
        con = sqlite3.connect(str(self.db_path))
        con.row_factory = sqlite3.Row
        rows = con.execute(
            """
            SELECT t.node_id, t.entity_id, t.node_type, t.name, t.ascendancy_name,
                   t.class_start_index, t.x, t.y, t.recipe_json, t.unknown_flag, t.extra_flag,
                   e.summary_mods, e.support_status
            FROM tree_nodes t
            JOIN entities e ON e.id = t.entity_id
            """
        ).fetchall()

        for r in rows:
            nid = int(r["node_id"])
            info = {
                "node_id": nid,
                "entity_id": str(r["entity_id"]),
                "node_type": str(r["node_type"]),
                "name": str(r["name"]),
                "ascendancy_name": r["ascendancy_name"],
                "class_start_index": r["class_start_index"],
                "x": r["x"],
                "y": r["y"],
                "recipe": json.loads(r["recipe_json"]) if r["recipe_json"] else None,
                "support_status": str(r["support_status"]),
                "mods": [ln.strip() for ln in str(r["summary_mods"] or "").splitlines() if ln.strip()],
            }
            self.nodes_by_id[nid] = info
            self.nodes_by_name.setdefault(info["name"].lower(), []).append(nid)
            self.graph.add_node(nid, node_type=info["node_type"])
            if info["node_type"] == "class_start" and info["name"]:
                self.class_starts[info["name"].lower()] = nid

        for e in con.execute("SELECT src, dst FROM tree_edges"):
            u, v = int(e["src"]), int(e["dst"])
            if u in self.nodes_by_id and v in self.nodes_by_id:
                # Avoid routing through ascendancy subtrees unless explicitly requested
                u_asc = bool(self.nodes_by_id[u]["ascendancy_name"])
                v_asc = bool(self.nodes_by_id[v]["ascendancy_name"])
                if u_asc != v_asc:
                    weight = 100.0
                else:
                    # Slight penalty on pure +5 Attribute highway nodes so Steiner prefers useful cluster passives
                    u_attr = self.nodes_by_id[u]["name"].lower() == "attribute"
                    v_attr = self.nodes_by_id[v]["name"].lower() == "attribute"
                    weight = 1.0 + (0.15 if u_attr else 0.0) + (0.15 if v_attr else 0.0)
                self.graph.add_edge(u, v, weight=weight)
        con.close()

    def resolve_node(self, ref: int | str) -> int | None:
        """Resolve a node_id, `node:123`, class name, or exact node name to an int node_id."""
        if isinstance(ref, int):
            return ref if ref in self.nodes_by_id else None
        s = str(ref).strip()
        if s.startswith("node:") and s[5:].isdigit():
            nid = int(s[5:])
            return nid if nid in self.nodes_by_id else None
        if s.isdigit():
            nid = int(s)
            return nid if nid in self.nodes_by_id else None
        low = s.lower()
        if low in self.class_starts:
            return self.class_starts[low]
        alias = POE2_CLASS_ALIASES.get(low)
        if alias and alias in self.class_starts:
            return self.class_starts[alias]
        cands = self.nodes_by_name.get(low, [])
        if cands:
            return cands[0]
        # Substring fallback on notables/keystones/class_starts
        for name_key, nids in self.nodes_by_name.items():
            if low in name_key:
                for nid in nids:
                    if self.nodes_by_id[nid]["node_type"] in {
                        "keystone",
                        "notable",
                        "class_start",
                        "ascendancy",
                    }:
                        return nid
        return None

    def shortest_path(self, start: int | str, target: int | str) -> dict[str, Any]:
        u = self.resolve_node(start)
        v = self.resolve_node(target)
        if u is None or v is None:
            return {"error": f"Could not resolve start={start!r} ({u}) or target={target!r} ({v})"}
        try:
            path = nx.shortest_path(self.graph, source=u, target=v, weight="weight")
        except nx.NetworkXNoPath:
            return {"error": f"No path between {u} and {v}"}
        return {
            "start": self.nodes_by_id[u]["name"],
            "target": self.nodes_by_id[v]["name"],
            "points": max(len(path) - 1, 0),
            "node_ids": path,
            "highlights": [
                {
                    "id": nid,
                    "name": self.nodes_by_id[nid]["name"],
                    "type": self.nodes_by_id[nid]["node_type"],
                }
                for nid in path
                if self.nodes_by_id[nid]["node_type"] in {"keystone", "notable", "jewel_socket"}
            ],
        }

    def plan_steiner(
        self,
        start: int | str,
        targets: list[int | str],
        *,
        profile: Any | None = None,
    ) -> dict[str, Any]:
        """Connect start node and multiple target notables/keystones with minimal travel points.

        When `profile` (`DynamicBuildWeightProfile`) is supplied, uses `ArchetypeWeightedRouter`
        so Steiner routing avoids dead/off-archetype notables and hugs useful starter/cluster nodes.
        """
        start_id = self.resolve_node(start)
        if start_id is None:
            return {"error": f"Could not resolve start={start!r}"}

        terminals: list[int] = [start_id]
        unresolved: list[str] = []
        for t in targets:
            nid = self.resolve_node(t)
            if nid is None:
                unresolved.append(str(t))
            elif nid not in terminals:
                terminals.append(nid)

        if len(terminals) < 2:
            return {"error": "Need at least 1 valid target node", "unresolved": unresolved}

        # Filter to same connected component as start
        comp = nx.node_connected_component(self.graph, start_id)
        reachable = [nid for nid in terminals if nid in comp]
        unreachable = [self.nodes_by_id[nid]["name"] for nid in terminals if nid not in comp]
        if len(reachable) < 2:
            return {
                "error": "No targets reachable from start node in main passive tree",
                "unreachable": unreachable,
                "unresolved": unresolved,
            }

        if profile is not None:
            from poe2_workbench.graphs.tree_algorithms import ArchetypeWeightedRouter

            alloc_nodes = ArchetypeWeightedRouter(self).plan_weighted_steiner(start_id, reachable, profile)
        else:
            sub = self.graph.subgraph(comp)
            st = steiner_tree(sub, reachable, weight="weight")
            # Guarantee zero dead-ends and zero redundant travel-loop small nodes
            from poe2_workbench.graphs.tree_optimizer import PassiveTreeOptimizer

            pruned = PassiveTreeOptimizer(self).prune_tree(
                list(st.nodes()), start=start_id, protected_node_ids=set(reachable)
            )
            alloc_nodes = sorted(pruned.get("allocated_node_ids") or st.nodes())
        point_cost = max(len(alloc_nodes) - 1, 0)  # exclude class_start itself

        notables = [
            {"id": nid, "name": self.nodes_by_id[nid]["name"], "type": self.nodes_by_id[nid]["node_type"]}
            for nid in alloc_nodes
            if self.nodes_by_id[nid]["node_type"] in {"keystone", "notable", "jewel_socket"}
        ]
        return {
            "start": self.nodes_by_id[start_id]["name"],
            "targets_connected": len(reachable) - 1,
            "total_points": point_cost,
            "allocated_node_ids": alloc_nodes,
            "key_nodes": notables,
            "unreachable": unreachable,
            "unresolved": unresolved,
        }

    def plan_weapon_set_split(
        self,
        start: int | str,
        shared_targets: list[int | str],
        set1_targets: list[int | str],
        set2_targets: list[int | str],
        max_weapon_set_points: int = 24,
    ) -> dict[str, Any]:
        """Plan shared passive trunk + Weapon Set I / Weapon Set II branches (PoE2 split points)."""
        trunk = self.plan_steiner(start, shared_targets) if shared_targets else None
        if trunk and "error" in trunk:
            return trunk
        start_id = self.resolve_node(start)
        if start_id is None:
            return {"error": f"Could not resolve start={start!r}"}

        trunk_nodes = set(trunk["allocated_node_ids"]) if trunk else {start_id}
        comp = nx.node_connected_component(self.graph, start_id)

        def branch_from_trunk(branch_targets: list[int | str]) -> tuple[set[int], list[str]]:
            branch_alloc: set[int] = set()
            unresolved_b: list[str] = []
            current = set(trunk_nodes)
            for t in branch_targets:
                nid = self.resolve_node(t)
                if nid is None or nid not in comp:
                    unresolved_b.append(str(t))
                    continue
                if nid in current:
                    continue
                # Shortest path from any node already in current trunk+branch
                best_path: list[int] | None = None
                lengths, paths = nx.single_source_dijkstra(self.graph, nid, weight="weight")
                best_anchor = min(
                    (a for a in current if a in lengths),
                    key=lambda a: lengths[a],
                    default=None,
                )
                if best_anchor is not None:
                    best_path = paths[best_anchor]
                    for pnode in best_path:
                        if pnode not in trunk_nodes:
                            branch_alloc.add(pnode)
                        current.add(pnode)
            return branch_alloc, unresolved_b

        s1_nodes, s1_unres = branch_from_trunk(set1_targets)
        s2_nodes, s2_unres = branch_from_trunk(set2_targets)
        # Overlap between set1 and set2 can be promoted to shared trunk
        overlap = s1_nodes & s2_nodes
        trunk_nodes |= overlap
        s1_only = sorted(s1_nodes - overlap)
        s2_only = sorted(s2_nodes - overlap)

        max_branch = max(len(s1_only), len(s2_only))
        return {
            "shared_points": max(len(trunk_nodes) - 1, 0),
            "weapon_set_1_points": len(s1_only),
            "weapon_set_2_points": len(s2_only),
            "total_points_required": max(len(trunk_nodes) - 1, 0) + max_branch,
            "within_weapon_set_cap": max_branch <= max_weapon_set_points,
            "max_weapon_set_points": max_weapon_set_points,
            "set1_only_nodes": [self.nodes_by_id[n]["name"] for n in s1_only[:25]],
            "set2_only_nodes": [self.nodes_by_id[n]["name"] for n in s2_only[:25]],
            "unresolved": s1_unres + s2_unres,
        }

    def nodes_in_jewel_radius(
        self, socket_ref: int | str, radius: float | str = "large", limit: int = 30
    ) -> dict[str, Any]:
        """List notables/keystones/small nodes inside a given jewel socket radius."""
        sid = self.resolve_node(socket_ref)
        if sid is None:
            return {"error": f"Could not resolve socket={socket_ref!r}"}
        s_node = self.nodes_by_id[sid]
        sx, sy = s_node.get("x"), s_node.get("y")
        if sx is None or sy is None:
            return {"error": f"Node {sid} has no coordinates"}

        r_val = JEWEL_RADII.get(str(radius).lower(), 1300.0) if isinstance(radius, str) else float(radius)
        hits: list[dict[str, Any]] = []
        for nid, info in self.nodes_by_id.items():
            if nid == sid or info["ascendancy_name"]:
                continue
            nx_, ny_ = info.get("x"), info.get("y")
            if nx_ is None or ny_ is None:
                continue
            dist = math.hypot(nx_ - sx, ny_ - sy)
            if dist <= r_val:
                hits.append(
                    {
                        "id": nid,
                        "name": info["name"],
                        "type": info["node_type"],
                        "dist": round(dist, 1),
                        "support": info["support_status"],
                        "mods": info["mods"][:3],
                    }
                )
        hits.sort(key=lambda x: (0 if x["type"] in {"keystone", "notable"} else 1, x["dist"]))
        return {
            "socket_id": sid,
            "radius": r_val,
            "total_in_radius": len(hits),
            "notables_count": sum(1 for h in hits if h["type"] == "notable"),
            "small_count": sum(1 for h in hits if h["type"] == "small"),
            "nodes": hits[:limit],
        }

    def list_anoints(self, query: str = "", limit: int = 15) -> list[dict[str, Any]]:
        """Search anointable notables (Liquid Emotions recipes)."""
        q = query.lower().strip()
        out: list[dict[str, Any]] = []
        for nid, info in self.nodes_by_id.items():
            if not info.get("recipe"):
                continue
            blob = f"{info['name']} {' '.join(info['mods'])}".lower()
            if q and q not in blob:
                continue
            out.append(
                {
                    "node_id": nid,
                    "name": info["name"],
                    "recipe": info["recipe"],
                    "support": info["support_status"],
                    "mods": info["mods"][:4],
                }
            )
            if len(out) >= limit:
                break
        return out
