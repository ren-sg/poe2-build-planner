"""Load LuaJIT-exported JSONL files into SQLite + FTS5 + JSON1 and generate ModParser audit."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import time
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from poe2_workbench.db.schema import WorkbenchDatabase


@dataclass
class LoadStats:
    entities_loaded: int
    mods_loaded: int
    tree_nodes_loaded: int
    tree_edges_loaded: int
    embed_eligible_count: int
    elapsed_seconds: float
    entity_type_counts: dict[str, int]
    mod_status_counts: dict[str, int]
    unobtainable_uniques_count: int = 0


class SqliteGameDataLoader:
    """Atomically refreshes game-data tables in SQLite from LuaJIT JSONL exports."""

    def __init__(self, raw_dir: Path, db_path: Path, pob2_commit: str = "unknown") -> None:
        self.raw_dir = raw_dir
        self.db_path = db_path
        self.pob2_commit = pob2_commit
        self._entity_rows: list[tuple[Any, ...]] = []
        self._fts_rows: list[tuple[Any, ...]] = []
        self._mod_rows: list[tuple[Any, ...]] = []
        self._tree_node_rows: list[tuple[Any, ...]] = []
        self._tree_edge_rows: list[tuple[int, int]] = []
        self._entity_type_counts: Counter[str] = Counter()
        self._mod_status_counts: Counter[str] = Counter()
        self._seen_affix_groups: set[str] = set()
        self._seen_entity_ids: dict[str, int] = {}
        self._embed_eligible_count = 0
        self._unobtainable_uniques = 0

    @staticmethod
    def canonical_hash(payload: dict[str, Any]) -> str:
        raw = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    @staticmethod
    def aggregate_support_status(mods: list[dict[str, Any]]) -> tuple[str, int, int, int]:
        sup = part = unsup = 0
        for m in mods:
            if m.get("section") == "description":
                continue
            st = m.get("support_status", "SUPPORTED")
            if st == "SUPPORTED":
                sup += 1
            elif st == "PARTIAL":
                part += 1
            else:
                unsup += 1
        total = sup + part + unsup
        if total == 0:
            return "NONE", 0, 0, 0
        if unsup == 0 and part == 0:
            return "SUPPORTED", sup, part, unsup
        if sup == 0 and part == 0:
            return "UNSUPPORTED", sup, part, unsup
        return "PARTIAL", sup, part, unsup

    @staticmethod
    def build_search_and_summary(rec: dict[str, Any], mods: list[dict[str, Any]]) -> tuple[str, str]:
        readable_lines: list[str] = []
        stat_keys: list[str] = []
        for m in mods:
            sec = m.get("section", "")
            txt = str(m.get("text", "")).strip()
            if not txt:
                continue
            if sec == "skill_stat":
                stat_keys.append(txt)
            elif sec != "base_mods":
                readable_lines.append(txt)
        if not readable_lines and stat_keys:
            readable_lines = stat_keys[:12]

        summary_mods = "\n".join(readable_lines)
        parts: list[str] = [
            str(rec.get("name", "")),
            str(rec.get("base_name", "")),
            str(rec.get("slot", "")),
            str(rec.get("sub_type") or rec.get("ascendancy_name") or rec.get("category") or ""),
            str(rec.get("league") or ""),
            str(rec.get("description") or ""),
            " ".join(str(t) for t in (rec.get("tags") or [])),
            summary_mods,
        ]
        if stat_keys:
            parts.append(" ".join(stat_keys))
        return "\n".join(p for p in parts if p).strip(), summary_mods

    @staticmethod
    def iter_jsonl(path: Path) -> Iterator[dict[str, Any]]:
        if not path.is_file():
            return
        with path.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line:
                    yield json.loads(line)

    def _register_entity(self, rec: dict[str, Any], *, embed_eligible: bool, dedup_group: str = "") -> None:
        raw_eid = str(rec["id"])
        if raw_eid in self._seen_entity_ids:
            self._seen_entity_ids[raw_eid] += 1
            eid = f"{raw_eid}__{self._seen_entity_ids[raw_eid]}"
        else:
            self._seen_entity_ids[raw_eid] = 1
            eid = raw_eid

        etype = str(rec["entity_type"])
        name = str(rec.get("name", eid))
        slot = str(rec.get("slot") or rec.get("category") or "")
        sub_type = str(
            rec.get("sub_type")
            or rec.get("affix_type")
            or rec.get("ascendancy_name")
            or rec.get("node_type")
            or ""
        )
        base_name = str(rec.get("base_name") or "")
        tags = rec.get("tags") or []
        mods = rec.get("mods") or []
        is_obtainable = 1 if rec.get("is_obtainable", True) else 0
        league = str(rec.get("league") or "")
        if etype == "unique" and not is_obtainable:
            self._unobtainable_uniques += 1

        agg_status, sup_c, part_c, unsup_c = self.aggregate_support_status(mods)
        search_text, summary_mods = self.build_search_and_summary(rec, mods)

        extra_data = {
            k: v
            for k, v in rec.items()
            if k not in {"id", "entity_type", "name", "slot", "sub_type", "base_name", "tags", "mods"}
            and v is not None
            and v != []
            and v != {}
        }
        data_json = json.dumps(extra_data, ensure_ascii=False, separators=(",", ":"))
        tags_json = json.dumps(tags, ensure_ascii=False, separators=(",", ":"))

        chash = self.canonical_hash(
            {
                "id": eid,
                "entity_type": etype,
                "name": name,
                "slot": slot,
                "sub_type": sub_type,
                "base_name": base_name,
                "tags": tags,
                "summary_mods": summary_mods,
                "is_obtainable": is_obtainable,
                "league": league,
                "mods": [(m.get("section"), m.get("text"), m.get("support_status")) for m in mods],
                "data": extra_data,
            }
        )

        if embed_eligible:
            self._embed_eligible_count += 1

        self._entity_rows.append(
            (
                eid,
                etype,
                name,
                slot,
                sub_type,
                base_name,
                tags_json,
                search_text,
                summary_mods,
                agg_status,
                sup_c,
                part_c,
                unsup_c,
                data_json,
                chash,
                1 if embed_eligible else 0,
                dedup_group,
                is_obtainable,
                league,
            )
        )
        self._fts_rows.append((eid, etype, name, slot, " ".join(str(t) for t in tags), search_text))
        self._entity_type_counts[etype] += 1

        for idx, m in enumerate(mods):
            st = str(m.get("support_status", "SUPPORTED"))
            sec = str(m.get("section", ""))
            if sec != "description":
                self._mod_status_counts[st] += 1
            self._mod_rows.append(
                (
                    eid,
                    sec,
                    idx,
                    str(m.get("text", "")),
                    st,
                    m.get("unparsed_extra"),
                    json.dumps(m.get("parsed_mods") or [], ensure_ascii=False, separators=(",", ":")),
                )
            )

    def _stage_all_jsonl(self) -> None:
        for rec in self.iter_jsonl(self.raw_dir / "uniques.jsonl"):
            # Only embed obtainable uniques by default so legacy items never pollute semantic recall
            self._register_entity(rec, embed_eligible=bool(rec.get("is_obtainable", True)))

        for rec in self.iter_jsonl(self.raw_dir / "bases.jsonl"):
            self._register_entity(rec, embed_eligible=bool(rec.get("mods")))

        for rec in self.iter_jsonl(self.raw_dir / "skills.jsonl"):
            etype = rec.get("entity_type", "")
            eligible = etype in {"active_skill", "support_gem"} or bool(rec.get("description"))
            self._register_entity(rec, embed_eligible=eligible)

        for rec in self.iter_jsonl(self.raw_dir / "affixes.jsonl"):
            etype = rec.get("entity_type", "affix")
            if etype in {"rune_or_soulcore", "liquid_emotion"}:
                self._register_entity(rec, embed_eligible=True)
            else:
                cat = str(rec.get("category") or "")
                grp = str(rec.get("affix_group") or rec.get("name") or rec["id"])
                dedup_key = f"{cat}:{grp}"
                eligible = dedup_key not in self._seen_affix_groups and bool(rec.get("mods"))
                self._seen_affix_groups.add(dedup_key)
                self._register_entity(rec, embed_eligible=eligible, dedup_group=dedup_key)

        for rec in self.iter_jsonl(self.raw_dir / "tree_nodes.jsonl"):
            etype = rec.get("entity_type", "passive_small")
            eligible = etype in {"keystone", "notable", "ascendancy_node"}
            self._register_entity(rec, embed_eligible=eligible)
            self._tree_node_rows.append(
                (
                    int(rec["node_id"]),
                    str(rec["id"]),
                    str(rec.get("node_type", "small")),
                    str(rec.get("name", "")),
                    rec.get("ascendancy_name"),
                    rec.get("class_start_index"),
                    rec.get("x"),
                    rec.get("y"),
                    rec.get("group_id"),
                    rec.get("orbit"),
                    rec.get("orbit_index"),
                    json.dumps(rec.get("recipe"), ensure_ascii=False) if rec.get("recipe") else None,
                    1 if rec.get("is_multiple_choice") else 0,
                    1 if rec.get("unknown_flag") else 0,
                    1 if rec.get("extra_flag") else 0,
                )
            )

        for rec in self.iter_jsonl(self.raw_dir / "tree_edges.jsonl"):
            self._tree_edge_rows.append((int(rec["src"]), int(rec["dst"])))

    def load(self) -> LoadStats:
        t0 = time.perf_counter()
        manifest_path = self.raw_dir / "manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.is_file() else {}

        db = WorkbenchDatabase(self.db_path)
        db.ensure_schema()
        self._stage_all_jsonl()

        with db as con:
            con.execute("DELETE FROM tree_edges")
            con.execute("DELETE FROM tree_nodes")
            con.execute("DELETE FROM entity_mods")
            con.execute("DELETE FROM entities_fts")
            con.execute("DELETE FROM entities")

            con.executemany(
                """
                INSERT INTO entities (
                    id, entity_type, name, slot, sub_type, base_name, tags_json,
                    search_text, summary_mods, support_status,
                    supported_mod_count, partial_mod_count, unsupported_mod_count,
                    data_json, content_hash, embed_eligible, dedup_group,
                    is_obtainable, league
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                self._entity_rows,
            )
            con.executemany(
                """
                INSERT INTO entity_mods (
                    entity_id, section, line_index, text, support_status,
                    unparsed_extra, parsed_mods_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                self._mod_rows,
            )
            con.executemany(
                """
                INSERT INTO tree_nodes (
                    node_id, entity_id, node_type, name, ascendancy_name, class_start_index,
                    x, y, group_id, orbit, orbit_index, recipe_json,
                    is_multiple_choice, unknown_flag, extra_flag
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                self._tree_node_rows,
            )
            con.executemany("INSERT OR IGNORE INTO tree_edges (src, dst) VALUES (?, ?)", self._tree_edge_rows)
            con.executemany(
                """
                INSERT INTO entities_fts (entity_id, entity_type, name, slot, tags, search_text)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                self._fts_rows,
            )

            now = datetime.now(timezone.utc).isoformat()
            meta_items = {
                "pob2_commit": self.pob2_commit,
                "pob2_tree_version": str(manifest.get("pob2_tree_version", "unknown")),
                "pob2_live_target_version": str(manifest.get("pob2_live_target_version", "")),
                "lua_export_seconds": str(manifest.get("export_seconds", "")),
                "synced_at": now,
                "entities_count": str(len(self._entity_rows)),
                "embed_eligible_count": str(self._embed_eligible_count),
                "unobtainable_uniques_count": str(self._unobtainable_uniques),
            }
            con.executemany(
                "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
                list(meta_items.items()),
            )

        return LoadStats(
            entities_loaded=len(self._entity_rows),
            mods_loaded=len(self._mod_rows),
            tree_nodes_loaded=len(self._tree_node_rows),
            tree_edges_loaded=len(self._tree_edge_rows),
            embed_eligible_count=self._embed_eligible_count,
            elapsed_seconds=time.perf_counter() - t0,
            entity_type_counts=dict(self._entity_type_counts),
            mod_status_counts=dict(self._mod_status_counts),
            unobtainable_uniques_count=self._unobtainable_uniques,
        )


class ModParserAuditGenerator:
    """Generates a Markdown coverage report of PoB2 ModParser support status."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path

    def generate(self, out_path: Path) -> str:
        con = sqlite3.connect(str(self.db_path))
        con.row_factory = sqlite3.Row

        meta = {r["key"]: r["value"] for r in con.execute("SELECT key, value FROM meta")}
        by_type = con.execute(
            """
            SELECT
                e.entity_type,
                COUNT(DISTINCT e.id) AS entities,
                SUM(CASE WHEN m.support_status = 'SUPPORTED' THEN 1 ELSE 0 END) AS supported,
                SUM(CASE WHEN m.support_status = 'PARTIAL' THEN 1 ELSE 0 END) AS partial,
                SUM(CASE WHEN m.support_status = 'UNSUPPORTED_EXPLICIT' THEN 1 ELSE 0 END) AS unsup_explicit,
                SUM(CASE WHEN m.support_status = 'UNSUPPORTED_UNPARSED' THEN 1 ELSE 0 END) AS unsup_unparsed
            FROM entities e
            LEFT JOIN entity_mods m
                ON m.entity_id = e.id AND m.section != 'description'
            GROUP BY e.entity_type
            ORDER BY entities DESC
            """
        ).fetchall()

        top_unparsed_uniques = con.execute(
            """
            SELECT e.name, e.slot, m.text, m.support_status
            FROM entity_mods m
            JOIN entities e ON e.id = m.entity_id
            WHERE e.entity_type IN ('unique', 'keystone', 'ascendancy_node')
              AND e.is_obtainable = 1
              AND m.support_status IN ('UNSUPPORTED_UNPARSED', 'UNSUPPORTED_EXPLICIT', 'PARTIAL')
            ORDER BY e.entity_type, e.name
            LIMIT 30
            """
        ).fetchall()
        con.close()

        lines = [
            "# PoB2 ModParser Coverage & Red-Mod Audit Report",
            "",
            f"- **PoB2 Commit:** `{meta.get('pob2_commit', 'unknown')}`",
            f"- **Tree Version:** `{meta.get('pob2_tree_version', 'unknown')}`",
            f"- **Synced At:** `{meta.get('synced_at', '')}`",
            f"- **Total Entities:** `{meta.get('entities_count', '0')}` "
            f"(Embed-eligible for Qdrant: `{meta.get('embed_eligible_count', '0')}` | "
            f"Legacy unobtainable uniques excluded: `{meta.get('unobtainable_uniques_count', '0')}`)",
            "",
            "## Coverage by Entity Type",
            "",
            "| Entity Type | Entities | Supported | Partial | Unsup (Explicit) | Unsup (Unparsed) | Support % |",
            "|---|---:|---:|---:|---:|---:|---:|",
        ]
        for r in by_type:
            sup, part = r["supported"] or 0, r["partial"] or 0
            u_exp, u_unp = r["unsup_explicit"] or 0, r["unsup_unparsed"] or 0
            total = sup + part + u_exp + u_unp
            pct = f"{(sup / total * 100.0):.1f}%" if total > 0 else "—"
            lines.append(
                f"| `{r['entity_type']}` | {r['entities']} | {sup} | {part} | {u_exp} | {u_unp} | {pct} |"
            )

        lines.extend(
            [
                "",
                "## Sample Red / Partial Mods (Obtainable Uniques, Keystones, Ascendancies — First 30)",
                "",
                "| Entity | Slot | Status | Mod Text |",
                "|---|---|---|---|",
            ]
        )
        for r in top_unparsed_uniques:
            txt = str(r["text"]).replace("|", "\\|").replace("\n", " ")
            lines.append(f"| {r['name']} | `{r['slot']}` | `{r['support_status']}` | {txt} |")

        content = "\n".join(lines) + "\n"
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(content, encoding="utf-8")
        return content


def load_export_into_sqlite(raw_dir: Path, db_path: Path, pob2_commit: str = "unknown") -> LoadStats:
    """Backward-compatible facade for SqliteGameDataLoader."""
    return SqliteGameDataLoader(raw_dir=raw_dir, db_path=db_path, pob2_commit=pob2_commit).load()


def generate_modparser_audit_markdown(db_path: Path, out_path: Path) -> str:
    """Backward-compatible facade for ModParserAuditGenerator."""
    return ModParserAuditGenerator(db_path=db_path).generate(out_path)
