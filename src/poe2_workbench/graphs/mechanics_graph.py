"""First-Principles Mechanics Interaction Graph (NetworkX MultiDiGraph from SQLite AST + Taxonomy)."""

from __future__ import annotations

import json
import re
import sqlite3
from collections import defaultdict
from pathlib import Path
from typing import Any

import networkx as nx
import yaml

TAXONOMY_PATH = Path(__file__).parent / "mechanics_taxonomy.yaml"


class MechanicsGraph:
    """Bipartite typed directed multigraph connecting PoE2 Entities <-> Mechanic Concepts."""

    def __init__(self, db_path: Path, taxonomy_path: Path | None = None) -> None:
        self.db_path = db_path
        self.taxonomy_path = taxonomy_path or TAXONOMY_PATH
        self.graph: nx.MultiDiGraph = nx.MultiDiGraph()
        self.entities: dict[str, dict[str, Any]] = {}
        self.concepts: dict[str, dict[str, Any]] = {}
        self._compiled_rules: dict[str, dict[str, Any]] = {}
        self._load_taxonomy()
        self._build_from_sqlite()

    def _load_taxonomy(self) -> None:
        raw = yaml.safe_load(self.taxonomy_path.read_text(encoding="utf-8")) or {}
        for cname, spec in (raw.get("concepts") or {}).items():
            self.concepts[cname] = {"name": cname, "category": spec.get("category", "mechanic")}
            self.graph.add_node(f"concept:{cname}", kind="concept", category=spec.get("category", "mechanic"))
            rel_compiled: dict[str, list[re.Pattern[str]]] = {}
            for rel, pats in (spec.get("relations") or {}).items():
                rel_compiled[rel] = [re.compile(p, re.IGNORECASE) for p in pats]
            self._compiled_rules[cname] = {
                "ast_patterns": [p.lower() for p in (spec.get("ast_patterns") or [])],
                "relations": rel_compiled,
            }

    def _build_from_sqlite(self) -> None:
        con = sqlite3.connect(str(self.db_path))
        con.row_factory = sqlite3.Row

        # Focus graph on high-signal entities (uniques, skills, supports, keystones, notables, ascendancies, runes, emotions, bases with implicits)
        ent_rows = con.execute(
            """
            SELECT id, entity_type, name, slot, support_status, summary_mods, tags_json
            FROM entities
            WHERE entity_type IN (
                'unique', 'active_skill', 'support_gem', 'keystone',
                'notable', 'ascendancy_node', 'rune_or_soulcore', 'liquid_emotion', 'base_item'
            )
            """
        ).fetchall()

        eligible_ids: set[str] = set()
        for r in ent_rows:
            eid = str(r["id"])
            if r["entity_type"] == "base_item" and not str(r["summary_mods"] or "").strip():
                continue
            eligible_ids.add(eid)
            self.entities[eid] = {
                "id": eid,
                "entity_type": str(r["entity_type"]),
                "name": str(r["name"]),
                "slot": str(r["slot"] or ""),
                "support_status": str(r["support_status"]),
                "mods": [ln.strip() for ln in str(r["summary_mods"] or "").splitlines() if ln.strip()][:6],
                "tags": json.loads(r["tags_json"] or "[]"),
            }
            self.graph.add_node(eid, kind="entity", entity_type=str(r["entity_type"]))

        mod_rows = con.execute(
            """
            SELECT entity_id, section, text, support_status, parsed_mods_json
            FROM entity_mods
            WHERE section != 'base_mods'
            """
        ).fetchall()
        con.close()

        # Track added (entity_id, concept, relation) to avoid duplicate edges per entity
        added_edges: set[tuple[str, str, str]] = set()

        def add_rel(eid: str, cname: str, rel: str, evidence: str, support: str) -> None:
            key = (eid, cname, rel)
            if key in added_edges:
                return
            added_edges.add(key)
            self.graph.add_edge(
                eid,
                f"concept:{cname}",
                relation=rel,
                evidence=evidence[:140],
                support_status=support,
            )

        for mr in mod_rows:
            eid = str(mr["entity_id"])
            if eid not in eligible_ids:
                continue
            text = str(mr["text"] or "")
            support = str(mr["support_status"] or "SUPPORTED")
            ast_names_lower: list[str] = []
            try:
                ast = json.loads(mr["parsed_mods_json"] or "[]")
                for m in ast:
                    if isinstance(m, dict) and m.get("name"):
                        ast_names_lower.append(str(m["name"]).lower())
            except Exception:
                pass

            for cname, rule in self._compiled_rules.items():
                matched_rel = False
                for rel, patterns in rule["relations"].items():
                    for pat in patterns:
                        if pat.search(text):
                            add_rel(eid, cname, rel, text, support)
                            matched_rel = True
                            break
                if not matched_rel and ast_names_lower:
                    for ap in rule["ast_patterns"]:
                        if any(ap in an for an in ast_names_lower):
                            default_rel = (
                                "DEFENDS_WITH"
                                if self.concepts[cname]["category"] == "defense"
                                else "SCALES_WITH"
                            )
                            add_rel(eid, cname, default_rel, text, support)
                            break

    def list_concepts(self) -> list[dict[str, Any]]:
        out = []
        for cname, meta in sorted(self.concepts.items()):
            cnode = f"concept:{cname}"
            deg = self.graph.in_degree(cnode)
            out.append({"concept": cname, "category": meta["category"], "connected_entities": deg})
        return out

    def resolve_concept(self, name: str) -> str | None:
        low = name.strip().lower().replace(" ", "").replace("_", "")
        for cname in self.concepts:
            if cname.lower() == low:
                return cname
        for cname in self.concepts:
            if low in cname.lower():
                return cname
        return None

    def query_concept(
        self,
        concept: str,
        *,
        relation: str | None = None,
        entity_types: list[str] | None = None,
        include_unsupported: bool = True,
        limit: int = 20,
    ) -> dict[str, Any]:
        cname = self.resolve_concept(concept)
        if not cname:
            return {
                "error": f"Unknown concept {concept!r}",
                "available_concepts": sorted(self.concepts.keys()),
            }
        cnode = f"concept:{cname}"
        allowed_types = set(entity_types) if entity_types else None
        rel_filter = relation.upper() if relation else None

        hits: list[dict[str, Any]] = []
        by_rel: dict[str, int] = defaultdict(int)
        for u, _v, data in self.graph.in_edges(cnode, data=True):
            rel = str(data.get("relation", ""))
            by_rel[rel] += 1
            if rel_filter and rel != rel_filter:
                continue
            ent = self.entities.get(u)
            if not ent:
                continue
            if allowed_types and ent["entity_type"] not in allowed_types:
                continue
            if not include_unsupported and data.get("support_status") != "SUPPORTED":
                continue
            hits.append(
                {
                    "id": u,
                    "type": ent["entity_type"],
                    "name": ent["name"],
                    "slot": ent["slot"],
                    "relation": rel,
                    "mod_support": data.get("support_status"),
                    "entity_support": ent["support_status"],
                    "evidence": data.get("evidence"),
                }
            )

        # Prioritize uniques, keystones, ascendancy_nodes, active/support skills over affixes
        type_rank = {
            "unique": 0,
            "keystone": 1,
            "ascendancy_node": 2,
            "active_skill": 3,
            "support_gem": 4,
            "notable": 5,
            "rune_or_soulcore": 6,
            "base_item": 7,
        }
        hits.sort(key=lambda h: (type_rank.get(h["type"], 9), h["name"]))
        return {
            "concept": cname,
            "category": self.concepts[cname]["category"],
            "relation_counts": dict(by_rel),
            "returned": min(len(hits), limit),
            "total_matches": len(hits),
            "entities": hits[:limit],
        }

    def find_synergy_chains(
        self,
        concepts: list[str],
        *,
        include_unsupported: bool = True,
        limit: int = 15,
    ) -> dict[str, Any]:
        """Find producer->consumer chains and multi-concept bridge entities across 1..N concepts."""
        resolved: list[str] = []
        for c in concepts:
            rc = self.resolve_concept(c)
            if rc and rc not in resolved:
                resolved.append(rc)
        if not resolved:
            return {
                "error": "No valid concepts resolved",
                "available_concepts": sorted(self.concepts.keys()),
            }

        # 1. Producer -> Consumer / Trigger pairs per concept
        producer_consumer: dict[str, dict[str, list[dict[str, Any]]]] = {}
        entity_concept_map: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))

        for cname in resolved:
            cnode = f"concept:{cname}"
            producers: list[dict[str, Any]] = []
            consumers: list[dict[str, Any]] = []
            for u, _v, data in self.graph.in_edges(cnode, data=True):
                if not include_unsupported and data.get("support_status") != "SUPPORTED":
                    continue
                ent = self.entities.get(u)
                if not ent:
                    continue
                rel = str(data.get("relation", ""))
                entity_concept_map[u][cname].append(rel)
                entry = {
                    "id": u,
                    "type": ent["entity_type"],
                    "name": ent["name"],
                    "mod_support": data.get("support_status"),
                    "evidence": data.get("evidence"),
                }
                if rel in {"GENERATES", "CONVERTS_TO"}:
                    producers.append(entry)
                elif rel in {"CONSUMES", "TRIGGERS"}:
                    consumers.append(entry)
            producer_consumer[cname] = {
                "producers_top": producers[:6],
                "consumers_or_triggers_top": consumers[:6],
            }

        # 2. Multi-concept bridge entities (entities touching >= 2 requested concepts)
        bridges: list[dict[str, Any]] = []
        for eid, cmap in entity_concept_map.items():
            if len(resolved) == 1 or len(cmap) >= 2:
                ent = self.entities[eid]
                bridges.append(
                    {
                        "id": eid,
                        "type": ent["entity_type"],
                        "name": ent["name"],
                        "slot": ent["slot"],
                        "support": ent["support_status"],
                        "matched_concepts": len(cmap),
                        "relations": dict(cmap),
                    }
                )
        type_rank = {
            "unique": 0,
            "keystone": 1,
            "ascendancy_node": 2,
            "active_skill": 3,
            "support_gem": 4,
            "notable": 5,
            "rune_or_soulcore": 6,
            "base_item": 7,
        }
        bridges.sort(key=lambda b: (-b["matched_concepts"], type_rank.get(b["type"], 9), b["name"]))

        return {
            "concepts": resolved,
            "bridge_entities_count": len(bridges),
            "bridge_entities": bridges[:limit],
            "producer_consumer_chains": producer_consumer,
        }
