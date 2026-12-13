"""Tests for Phase 1 SQLite+FTS5 ETL loader, ModParser audit, and patch diff engine."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from poe2_workbench.etl.diff import diff_sqlite_snapshots
from poe2_workbench.etl.loader import (
    generate_modparser_audit_markdown,
    load_export_into_sqlite,
)


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    path.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
        encoding="utf-8",
    )


def _create_sample_export(raw_dir: Path, *, unique_supported: bool = False) -> None:
    raw_dir.mkdir(parents=True, exist_ok=True)
    (raw_dir / "manifest.json").write_text(
        json.dumps({"pob2_tree_version": "1_0", "pob2_live_target_version": "0_1", "export_seconds": 1.2}),
        encoding="utf-8",
    )
    _write_jsonl(
        raw_dir / "uniques.jsonl",
        [
            {
                "id": "unique:frost_quarterstaff",
                "entity_type": "unique",
                "name": "Frostbite Pillar",
                "slot": "staff",
                "item_type": "Quarterstaff",
                "base_name": "Gothic Quarterstaff",
                "tags": ["staff", "quarterstaff", "two_hand_weapon"],
                "mods": [
                    {
                        "section": "explicit",
                        "text": "Consume Freeze to gain a Power Charge",
                        "support_status": "SUPPORTED" if unique_supported else "UNSUPPORTED_UNPARSED",
                        "unparsed_extra": None
                        if unique_supported
                        else "Consume Freeze to gain a Power Charge",
                        "parsed_mods": [{"name": "PowerChargeOnFreeze", "type": "FLAG", "value": True}]
                        if unique_supported
                        else [],
                    },
                    {
                        "section": "explicit",
                        "text": "+50 to maximum Life",
                        "support_status": "SUPPORTED",
                        "unparsed_extra": None,
                        "parsed_mods": [{"name": "Life", "type": "BASE", "value": 50}],
                    },
                ],
            }
        ],
    )
    _write_jsonl(
        raw_dir / "bases.jsonl",
        [
            {
                "id": "base:gothic_quarterstaff",
                "entity_type": "base_item",
                "name": "Gothic Quarterstaff",
                "slot": "Quarterstaff",
                "tags": ["quarterstaff"],
                "mods": [],
            }
        ],
    )
    _write_jsonl(
        raw_dir / "skills.jsonl",
        [
            {
                "id": "skill:IceStrike",
                "entity_type": "active_skill",
                "name": "Ice Strike",
                "tags": ["Attack", "Cold", "Melee"],
                "mods": [
                    {
                        "section": "description",
                        "text": "Converts 80% of Physical Damage to Cold Damage",
                        "support_status": "SUPPORTED",
                        "parsed_mods": [],
                    },
                    {
                        "section": "skill_stat",
                        "text": "skill_physical_damage_%_to_convert_to_cold",
                        "support_status": "SUPPORTED",
                        "parsed_mods": [
                            {"name": "SkillPhysicalDamageConvertToCold", "type": "BASE", "value": 80}
                        ],
                    },
                ],
            }
        ],
    )
    _write_jsonl(
        raw_dir / "affixes.jsonl",
        [
            {
                "id": "affix:item:life1",
                "entity_type": "affix",
                "name": "Hale",
                "category": "Item",
                "affix_type": "Prefix",
                "affix_group": "IncreasedLife",
                "tags": ["life", "Prefix"],
                "mods": [
                    {
                        "section": "affix",
                        "text": "+(10-20) to maximum Life",
                        "support_status": "SUPPORTED",
                        "parsed_mods": [{"name": "Life", "type": "BASE", "value": 15}],
                    }
                ],
            },
            {
                "id": "affix:item:life2",
                "entity_type": "affix",
                "name": "Healthy",
                "category": "Item",
                "affix_type": "Prefix",
                "affix_group": "IncreasedLife",
                "tags": ["life", "Prefix"],
                "mods": [
                    {
                        "section": "affix",
                        "text": "+(21-30) to maximum Life",
                        "support_status": "SUPPORTED",
                        "parsed_mods": [{"name": "Life", "type": "BASE", "value": 25}],
                    }
                ],
            },
        ],
    )
    _write_jsonl(
        raw_dir / "tree_nodes.jsonl",
        [
            {
                "id": "node:100",
                "node_id": 100,
                "entity_type": "keystone",
                "node_type": "keystone",
                "name": "Resonance",
                "x": 10.0,
                "y": 20.0,
                "tags": ["keystone"],
                "mods": [
                    {
                        "section": "passive",
                        "text": "Gain Frenzy Charges instead of Power Charges",
                        "support_status": "SUPPORTED",
                        "parsed_mods": [{"name": "PowerToFrenzy", "type": "FLAG", "value": True}],
                    }
                ],
            },
            {
                "id": "node:101",
                "node_id": 101,
                "entity_type": "passive_small",
                "node_type": "small",
                "name": "Strength",
                "x": 15.0,
                "y": 20.0,
                "tags": ["small"],
                "mods": [
                    {
                        "section": "passive",
                        "text": "+5 to Strength",
                        "support_status": "SUPPORTED",
                        "parsed_mods": [{"name": "Str", "type": "BASE", "value": 5}],
                    }
                ],
            },
        ],
    )
    _write_jsonl(raw_dir / "tree_edges.jsonl", [{"src": 100, "dst": 101}])


def test_load_fts5_audit_and_patch_diff(tmp_path: Path) -> None:
    raw_v1 = tmp_path / "raw_v1"
    raw_v2 = tmp_path / "raw_v2"
    db_v1 = tmp_path / "v1.db"
    db_v2 = tmp_path / "v2.db"

    _create_sample_export(raw_v1, unique_supported=False)
    stats1 = load_export_into_sqlite(raw_v1, db_v1, pob2_commit="aaa1111")
    assert stats1.entities_loaded == 7
    assert stats1.tree_nodes_loaded == 2
    assert stats1.tree_edges_loaded == 1
    # Dedup: 1 unique + 0 base (no implicit) + 1 skill + 1 affix family + 1 keystone = 4 embed-eligible
    assert stats1.embed_eligible_count == 4

    # Verify FTS5 search works
    con = sqlite3.connect(str(db_v1))
    hits = con.execute(
        "SELECT entity_id FROM entities_fts WHERE entities_fts MATCH 'Power Charge'"
    ).fetchall()
    assert {h[0] for h in hits} >= {"unique:frost_quarterstaff", "node:100"}

    # Verify default comfort profile seeded
    prof = con.execute("SELECT name FROM comfort_profiles WHERE name = 'default'").fetchone()
    assert prof is not None
    con.close()

    # Audit markdown report
    audit_md = generate_modparser_audit_markdown(db_v1, tmp_path / "audit.md")
    assert "Frostbite Pillar" in audit_md
    assert "UNSUPPORTED_UNPARSED" in audit_md

    # Build v2 where the red mod on Frostbite Pillar becomes SUPPORTED + add a research_ledger row
    _create_sample_export(raw_v2, unique_supported=True)
    load_export_into_sqlite(raw_v2, db_v2, pob2_commit="bbb2222")
    con2 = sqlite3.connect(str(db_v2))
    con2.execute(
        """
        INSERT INTO research_ledger (topic, entity_ids_json, verdict, summary, pob2_commit, created_at, updated_at)
        VALUES ('Freeze Power Charge', '["unique:frost_quarterstaff"]', 'ESTIMATED', 'Red mod test', 'aaa1111', 'now', 'now')
        """
    )
    con2.commit()
    con2.close()

    report = diff_sqlite_snapshots(db_v1, db_v2, mark_stale_in_new=True)
    assert len(report.red_to_green) == 1
    assert report.red_to_green[0].entity_id == "unique:frost_quarterstaff"
    assert len(report.stale_ledger_ids) == 1

    # Confirm research_ledger row was flagged stale
    con2 = sqlite3.connect(str(db_v2))
    is_stale = con2.execute("SELECT is_stale FROM research_ledger").fetchone()[0]
    con2.close()
    assert is_stale == 1
