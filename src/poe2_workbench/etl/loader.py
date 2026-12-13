"""Load LuaJIT-exported JSONL files into SQLite + FTS5 + JSON1 and generate ModParser audit."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import time
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from poe2_workbench.db.schema import connect_db, ensure_schema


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


def _canonical_hash(payload: dict[str, Any]) -> str:
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _aggregate_support_status(mods: list[dict[str, Any]]) -> tuple[str, int, int, int]:
    """Compute entity-level support status and counts across auditable mod lines."""
    sup = 0
    part = 0
    unsup = 0
    for m in mods:
        # Ignore purely descriptive human-readable skill lines when counting support coverage;
        # skills are audited via their `skill_stat` / `base_mods` entries.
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


def _build_search_and_summary(rec: dict[str, Any], mods: list[dict[str, Any]]) -> tuple[str, str]:
    """Build compact human-readable summary_mods and full FTS search_text."""
    readable_lines: list[str] = []
    stat_keys: list[str] = []
    for m in mods:
        sec = m.get("section", "")
        txt = str(m.get("text", "")).strip()
        if not txt:
            continue
        if sec == "skill_stat":
            stat_keys.append(txt)
        elif sec == "base_mods":
            continue
        else:
            readable_lines.append(txt)

    if not readable_lines and stat_keys:
        readable_lines = stat_keys[:12]

    summary_mods = "\n".join(readable_lines)
    parts: list[str] = [
        str(rec.get("name", "")),
        str(rec.get("base_name", "")),
        str(rec.get("slot", "")),
        str(rec.get("sub_type") or rec.get("ascendancy_name") or rec.get("category") or ""),
        str(rec.get("description") or ""),
        " ".join(str(t) for t in (rec.get("tags") or [])),
        summary_mods,
    ]
    if stat_keys:
        parts.append(" ".join(stat_keys))
    search_text = "\n".join(p for p in parts if p).strip()
    return search_text, summary_mods


def _iter_jsonl(path: Path):
    if not path.is_file():
        return
    with path.open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                yield json.loads(line)


def load_export_into_sqlite(
    raw_dir: Path,
    db_path: Path,
    pob2_commit: str = "unknown",
) -> LoadStats:
    """Atomically refresh game-data tables in SQLite from LuaJIT JSONL export."""
    t0 = time.perf_counter()
    manifest_path = raw_dir / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.is_file() else {}

    con = connect_db(db_path)
    ensure_schema(con)

    entity_rows: list[tuple[Any, ...]] = []
    fts_rows: list[tuple[Any, ...]] = []
    mod_rows: list[tuple[Any, ...]] = []
    tree_node_rows: list[tuple[Any, ...]] = []
    tree_edge_rows: list[tuple[int, int]] = []

    entity_type_counts: Counter[str] = Counter()
    mod_status_counts: Counter[str] = Counter()
    seen_affix_groups: set[str] = set()
    seen_entity_ids: dict[str, int] = {}
    embed_eligible_count = 0

    def register_entity(rec: dict[str, Any], embed_eligible: bool, dedup_group: str = "") -> None:
        nonlocal embed_eligible_count
        raw_eid = str(rec["id"])
        if raw_eid in seen_entity_ids:
            seen_entity_ids[raw_eid] += 1
            eid = f"{raw_eid}__{seen_entity_ids[raw_eid]}"
        else:
            seen_entity_ids[raw_eid] = 1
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

        agg_status, sup_c, part_c, unsup_c = _aggregate_support_status(mods)
        search_text, summary_mods = _build_search_and_summary(rec, mods)

        # Strip redundant top-level keys from data_json to keep SQLite lean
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

        chash = _canonical_hash(
            {
                "id": eid,
                "entity_type": etype,
                "name": name,
                "slot": slot,
                "sub_type": sub_type,
                "base_name": base_name,
                "tags": tags,
                "summary_mods": summary_mods,
                "mods": [(m.get("section"), m.get("text"), m.get("support_status")) for m in mods],
                "data": extra_data,
            }
        )

        if embed_eligible:
            embed_eligible_count += 1

        entity_rows.append(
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
            )
        )
        fts_rows.append(
            (
                eid,
                etype,
                name,
                slot,
                " ".join(str(t) for t in tags),
                search_text,
            )
        )
        entity_type_counts[etype] += 1

        for idx, m in enumerate(mods):
            st = str(m.get("support_status", "SUPPORTED"))
            sec = str(m.get("section", ""))
            if sec != "description":
                mod_status_counts[st] += 1
            mod_rows.append(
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

    # 1. Uniques (all embed-eligible)
    for rec in _iter_jsonl(raw_dir / "uniques.jsonl"):
        register_entity(rec, embed_eligible=True)

    # 2. Bases (embed-eligible only if they have an implicit or non-trivial stats; keep all in SQLite)
    for rec in _iter_jsonl(raw_dir / "bases.jsonl"):
        has_implicit = bool(rec.get("mods"))
        register_entity(rec, embed_eligible=has_implicit)

    # 3. Skills & Supports (active_skill and support_gem embed-eligible; granted_skill if named & has mods)
    for rec in _iter_jsonl(raw_dir / "skills.jsonl"):
        etype = rec.get("entity_type", "")
        eligible = etype in {"active_skill", "support_gem"} or bool(rec.get("description"))
        register_entity(rec, embed_eligible=eligible)

    # 4. Affixes, Runes, SoulCores, Liquid Emotions (deduplicate multi-tier affixes by category+group)
    for rec in _iter_jsonl(raw_dir / "affixes.jsonl"):
        etype = rec.get("entity_type", "affix")
        if etype in {"rune_or_soulcore", "liquid_emotion"}:
            register_entity(rec, embed_eligible=True)
        else:
            cat = str(rec.get("category") or "")
            grp = str(rec.get("affix_group") or rec.get("name") or rec["id"])
            dedup_key = f"{cat}:{grp}"
            eligible = dedup_key not in seen_affix_groups and bool(rec.get("mods"))
            seen_affix_groups.add(dedup_key)
            register_entity(rec, embed_eligible=eligible, dedup_group=dedup_key)

    # 5. Passive Skill Tree nodes & edges (embed keystones, notables, ascendancy nodes; skip repetitive small travel nodes)
    for rec in _iter_jsonl(raw_dir / "tree_nodes.jsonl"):
        etype = rec.get("entity_type", "passive_small")
        eligible = etype in {"keystone", "notable", "ascendancy_node"}
        register_entity(rec, embed_eligible=eligible)
        tree_node_rows.append(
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

    for rec in _iter_jsonl(raw_dir / "tree_edges.jsonl"):
        tree_edge_rows.append((int(rec["src"]), int(rec["dst"])))

    # Atomic refresh of game tables while preserving research_ledger, comfort_profiles, user_feedback, embedding_cache
    with con:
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
                data_json, content_hash, embed_eligible, dedup_group
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            entity_rows,
        )
        con.executemany(
            """
            INSERT INTO entity_mods (
                entity_id, section, line_index, text, support_status,
                unparsed_extra, parsed_mods_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            mod_rows,
        )
        con.executemany(
            """
            INSERT INTO tree_nodes (
                node_id, entity_id, node_type, name, ascendancy_name, class_start_index,
                x, y, group_id, orbit, orbit_index, recipe_json,
                is_multiple_choice, unknown_flag, extra_flag
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            tree_node_rows,
        )
        con.executemany(
            "INSERT OR IGNORE INTO tree_edges (src, dst) VALUES (?, ?)",
            tree_edge_rows,
        )
        con.executemany(
            """
            INSERT INTO entities_fts (entity_id, entity_type, name, slot, tags, search_text)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            fts_rows,
        )

        now = datetime.now(timezone.utc).isoformat()
        meta_items = {
            "pob2_commit": pob2_commit,
            "pob2_tree_version": str(manifest.get("pob2_tree_version", "unknown")),
            "pob2_live_target_version": str(manifest.get("pob2_live_target_version", "")),
            "lua_export_seconds": str(manifest.get("export_seconds", "")),
            "synced_at": now,
            "entities_count": str(len(entity_rows)),
            "embed_eligible_count": str(embed_eligible_count),
        }
        con.executemany(
            "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
            list(meta_items.items()),
        )

    con.close()
    elapsed = time.perf_counter() - t0
    return LoadStats(
        entities_loaded=len(entity_rows),
        mods_loaded=len(mod_rows),
        tree_nodes_loaded=len(tree_node_rows),
        tree_edges_loaded=len(tree_edge_rows),
        embed_eligible_count=embed_eligible_count,
        elapsed_seconds=elapsed,
        entity_type_counts=dict(entity_type_counts),
        mod_status_counts=dict(mod_status_counts),
    )


def generate_modparser_audit_markdown(db_path: Path, out_path: Path) -> str:
    """Generate a compact Markdown coverage report of PoB2 ModParser support status."""
    con = sqlite3.connect(str(db_path))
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
        f"(Embed-eligible for Qdrant: `{meta.get('embed_eligible_count', '0')}`)",
        "",
        "## Coverage by Entity Type",
        "",
        "| Entity Type | Entities | Supported | Partial | Unsup (Explicit) | Unsup (Unparsed) | Support % |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for r in by_type:
        sup = r["supported"] or 0
        part = r["partial"] or 0
        u_exp = r["unsup_explicit"] or 0
        u_unp = r["unsup_unparsed"] or 0
        total = sup + part + u_exp + u_unp
        pct = f"{(sup / total * 100.0):.1f}%" if total > 0 else "—"
        lines.append(
            f"| `{r['entity_type']}` | {r['entities']} | {sup} | {part} | {u_exp} | {u_unp} | {pct} |"
        )

    lines.extend(
        [
            "",
            "## Sample Red / Partial Mods (Uniques, Keystones, Ascendancies — First 30)",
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
