"""Structural diff engine comparing two SQLite workbench snapshots across PoB2 patches."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class ModTransition:
    entity_id: str
    entity_name: str
    entity_type: str
    mod_text: str
    old_status: str
    new_status: str


@dataclass
class EntityChange:
    entity_id: str
    entity_type: str
    name: str
    old_support: str
    new_support: str
    added_mods: list[str] = field(default_factory=list)
    removed_mods: list[str] = field(default_factory=list)


@dataclass
class PatchDiffReport:
    old_commit: str
    new_commit: str
    old_tree_version: str
    new_tree_version: str
    added_entities: list[dict[str, str]]
    removed_entities: list[dict[str, str]]
    modified_entities: list[EntityChange]
    red_to_green: list[ModTransition]
    green_to_red: list[ModTransition]
    stale_ledger_ids: list[int] = field(default_factory=list)

    def to_markdown(self, max_items: int = 50) -> str:
        lines = [
            "# PoE2 Workbench Patch Diff Report",
            "",
            f"- **From:** `{self.old_tree_version}` (`{self.old_commit}`)",
            f"- **To:** `{self.new_tree_version}` (`{self.new_commit}`)",
            f"- **Added entities:** `{len(self.added_entities)}`",
            f"- **Removed entities:** `{len(self.removed_entities)}`",
            f"- **Modified entities:** `{len(self.modified_entities)}`",
            f"- **Newly supported mods (Red → Green):** `{len(self.red_to_green)}`",
            f"- **Regressed mods (Green → Red):** `{len(self.green_to_red)}`",
            f"- **Marked stale in research_ledger:** `{len(self.stale_ledger_ids)}`",
            "",
        ]
        if self.red_to_green:
            lines.extend(["## Newly Supported Mods (Red → Green)", ""])
            for t in self.red_to_green[:max_items]:
                lines.append(f"- **{t.entity_name}** (`{t.entity_type}`): `{t.old_status} → {t.new_status}` — {t.mod_text}")
            lines.append("")
        if self.green_to_red:
            lines.extend(["## Regressed Mods (Green → Red)", ""])
            for t in self.green_to_red[:max_items]:
                lines.append(f"- **{t.entity_name}** (`{t.entity_type}`): `{t.old_status} → {t.new_status}` — {t.mod_text}")
            lines.append("")
        if self.added_entities:
            lines.extend(["## Added Entities", ""])
            for e in self.added_entities[:max_items]:
                lines.append(f"- `{e['entity_type']}` **{e['name']}** (`{e['id']}`)")
            if len(self.added_entities) > max_items:
                lines.append(f"- *... and {len(self.added_entities) - max_items} more*")
            lines.append("")
        if self.removed_entities:
            lines.extend(["## Removed Entities", ""])
            for e in self.removed_entities[:max_items]:
                lines.append(f"- `{e['entity_type']}` **{e['name']}** (`{e['id']}`)")
            if len(self.removed_entities) > max_items:
                lines.append(f"- *... and {len(self.removed_entities) - max_items} more*")
            lines.append("")
        if self.modified_entities:
            lines.extend(["## Modified Entities (Sample)", ""])
            for ch in self.modified_entities[:max_items]:
                lines.append(f"- **{ch.name}** (`{ch.entity_type}`, support `{ch.old_support} → {ch.new_support}`)")
                for m in ch.removed_mods[:5]:
                    lines.append(f"  - `- {m}`")
                for m in ch.added_mods[:5]:
                    lines.append(f"  - `+ {m}`")
            if len(self.modified_entities) > max_items:
                lines.append(f"- *... and {len(self.modified_entities) - max_items} more*")
            lines.append("")
        return "\n".join(lines)


class SnapshotDiffer:
    """Compares two SQLite workbench snapshots and marks stale research_ledger entries."""

    def __init__(self, old_db: Path, new_db: Path) -> None:
        self.old_db = old_db
        self.new_db = new_db

    @staticmethod
    def _load_entities_index(con: sqlite3.Connection) -> dict[str, dict[str, Any]]:
        rows = con.execute("SELECT id, entity_type, name, support_status, content_hash FROM entities").fetchall()
        return {r["id"]: dict(r) for r in rows}

    @staticmethod
    def _load_entity_mods(con: sqlite3.Connection, entity_ids: set[str]) -> dict[str, dict[str, str]]:
        if not entity_ids:
            return {}
        result: dict[str, dict[str, str]] = {}
        id_list = list(entity_ids)
        for i in range(0, len(id_list), 500):
            chunk = id_list[i : i + 500]
            placeholders = ",".join("?" for _ in chunk)
            rows = con.execute(
                f"SELECT entity_id, text, support_status FROM entity_mods WHERE section != 'description' AND entity_id IN ({placeholders})",
                chunk,
            ).fetchall()
            for r in rows:
                result.setdefault(r["entity_id"], {})[r["text"]] = r["support_status"]
        return result

    def diff(self, *, mark_stale_in_new: bool = True) -> PatchDiffReport:
        old_con = sqlite3.connect(str(self.old_db))
        old_con.row_factory = sqlite3.Row
        new_con = sqlite3.connect(str(self.new_db))
        new_con.row_factory = sqlite3.Row
        try:
            old_meta = {r["key"]: r["value"] for r in old_con.execute("SELECT key, value FROM meta")}
            new_meta = {r["key"]: r["value"] for r in new_con.execute("SELECT key, value FROM meta")}
            old_idx = self._load_entities_index(old_con)
            new_idx = self._load_entities_index(new_con)

            old_ids, new_ids = set(old_idx.keys()), set(new_idx.keys())
            added_ids = sorted(new_ids - old_ids)
            removed_ids = sorted(old_ids - new_ids)
            changed_ids = {eid for eid in (old_ids & new_ids) if old_idx[eid]["content_hash"] != new_idx[eid]["content_hash"]}

            old_mods = self._load_entity_mods(old_con, changed_ids)
            new_mods = self._load_entity_mods(new_con, changed_ids)

            modified_entities: list[EntityChange] = []
            red_to_green: list[ModTransition] = []
            green_to_red: list[ModTransition] = []

            for eid in sorted(changed_ids):
                o, n = old_idx[eid], new_idx[eid]
                om, nm = old_mods.get(eid, {}), new_mods.get(eid, {})
                modified_entities.append(
                    EntityChange(
                        entity_id=eid,
                        entity_type=n["entity_type"],
                        name=n["name"],
                        old_support=o["support_status"],
                        new_support=n["support_status"],
                        added_mods=sorted(set(nm) - set(om)),
                        removed_mods=sorted(set(om) - set(nm)),
                    )
                )
                for mod_text in set(om) & set(nm):
                    os_st, ns_st = om[mod_text], nm[mod_text]
                    if os_st != ns_st:
                        tr = ModTransition(eid, n["name"], n["entity_type"], mod_text, os_st, ns_st)
                        if ns_st == "SUPPORTED" and os_st != "SUPPORTED":
                            red_to_green.append(tr)
                        elif os_st == "SUPPORTED" and ns_st != "SUPPORTED":
                            green_to_red.append(tr)

            affected_ids = set(added_ids) | set(removed_ids) | changed_ids
            stale_ids: list[int] = []
            if mark_stale_in_new and affected_ids:
                for r in new_con.execute("SELECT id, entity_ids_json FROM research_ledger WHERE is_stale = 0").fetchall():
                    try:
                        refs = set(json.loads(r["entity_ids_json"] or "[]"))
                    except Exception:
                        refs = set()
                    if refs & affected_ids:
                        stale_ids.append(int(r["id"]))
                if stale_ids:
                    with new_con:
                        new_con.executemany(
                            "UPDATE research_ledger SET is_stale = 1 WHERE id = ?",
                            [(lid,) for lid in stale_ids],
                        )

            return PatchDiffReport(
                old_commit=old_meta.get("pob2_commit", "unknown"),
                new_commit=new_meta.get("pob2_commit", "unknown"),
                old_tree_version=old_meta.get("pob2_tree_version", "unknown"),
                new_tree_version=new_meta.get("pob2_tree_version", "unknown"),
                added_entities=[{"id": eid, "entity_type": new_idx[eid]["entity_type"], "name": new_idx[eid]["name"]} for eid in added_ids],
                removed_entities=[{"id": eid, "entity_type": old_idx[eid]["entity_type"], "name": old_idx[eid]["name"]} for eid in removed_ids],
                modified_entities=modified_entities,
                red_to_green=red_to_green,
                green_to_red=green_to_red,
                stale_ledger_ids=stale_ids,
            )
        finally:
            old_con.close()
            new_con.close()


def diff_sqlite_snapshots(old_db: Path, new_db: Path, mark_stale_in_new: bool = True) -> PatchDiffReport:
    """Backward-compatible facade for SnapshotDiffer."""
    return SnapshotDiffer(old_db=old_db, new_db=new_db).diff(mark_stale_in_new=mark_stale_in_new)
