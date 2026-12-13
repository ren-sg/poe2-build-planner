"""Tests for Phase 2: TreeGraph, MechanicsGraph, Patch Notes, and poe2-mechanics-mcp tools."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from poe2_workbench.etl.loader import load_export_into_sqlite
from poe2_workbench.etl.patch_notes import get_patch_note_alerts, ingest_patch_notes
from poe2_workbench.graphs.mechanics_graph import MechanicsGraph
from poe2_workbench.graphs.tree_graph import PassiveTreeGraph


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    path.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
        encoding="utf-8",
    )


def _build_fixture_db(tmp_path: Path) -> Path:
    raw = tmp_path / "raw"
    raw.mkdir()
    (raw / "manifest.json").write_text(
        json.dumps({"pob2_tree_version": "1_0", "export_seconds": 0.5}),
        encoding="utf-8",
    )
    _write_jsonl(
        raw / "uniques.jsonl",
        [
            {
                "id": "unique:matsya",
                "entity_type": "unique",
                "name": "Matsya",
                "slot": "staff",
                "base_name": "Crescent Quarterstaff",
                "tags": ["staff", "quarterstaff"],
                "mods": [
                    {
                        "section": "explicit",
                        "text": "Freeze you inflict can be Consumed +1 times before being removed",
                        "support_status": "UNSUPPORTED_UNPARSED",
                        "unparsed_extra": "Freeze you inflict can be Consumed +1 times before being removed",
                        "parsed_mods": [],
                    },
                    {
                        "section": "explicit",
                        "text": "20% increased Evasion Rating and Energy Shield",
                        "support_status": "SUPPORTED",
                        "parsed_mods": [{"name": "Evasion", "type": "INC", "value": 20}],
                    },
                ],
            }
        ],
    )
    _write_jsonl(raw / "bases.jsonl", [])
    _write_jsonl(
        raw / "skills.jsonl",
        [
            {
                "id": "skill:CombatFrenzyPlayer",
                "entity_type": "active_skill",
                "name": "Combat Frenzy",
                "description": "Gain a Frenzy Charge when you Freeze, Electrocute, or Pin an enemy.",
                "tags": ["Buff", "Spirit"],
                "mods": [
                    {
                        "section": "description",
                        "text": "Gain a Frenzy Charge when you Freeze an enemy",
                        "support_status": "SUPPORTED",
                        "parsed_mods": [],
                    }
                ],
            }
        ],
    )
    _write_jsonl(raw / "affixes.jsonl", [])
    _write_jsonl(
        raw / "tree_nodes.jsonl",
        [
            {
                "id": "node:1",
                "node_id": 1,
                "entity_type": "passive_small",
                "node_type": "class_start",
                "name": "Monk",
                "x": 0.0,
                "y": 0.0,
                "tags": ["class_start"],
                "mods": [],
            },
            {
                "id": "node:2",
                "node_id": 2,
                "entity_type": "passive_small",
                "node_type": "small",
                "name": "Dexterity",
                "x": 100.0,
                "y": 0.0,
                "tags": ["small"],
                "mods": [
                    {
                        "section": "passive",
                        "text": "+5 to Dexterity",
                        "support_status": "SUPPORTED",
                        "parsed_mods": [],
                    }
                ],
            },
            {
                "id": "node:3",
                "node_id": 3,
                "entity_type": "keystone",
                "node_type": "keystone",
                "name": "Resonance",
                "x": 200.0,
                "y": 0.0,
                "tags": ["keystone"],
                "mods": [
                    {
                        "section": "passive",
                        "text": "Gain Power Charges instead of Frenzy Charges",
                        "support_status": "SUPPORTED",
                        "parsed_mods": [{"name": "PowerCharge", "type": "FLAG", "value": True}],
                    }
                ],
            },
            {
                "id": "node:4",
                "node_id": 4,
                "entity_type": "notable",
                "node_type": "notable",
                "name": "Mending Deflection",
                "x": 100.0,
                "y": 100.0,
                "recipe": ["Distilled Ire", "Distilled Guilt"],
                "tags": ["notable", "anointable"],
                "mods": [
                    {
                        "section": "passive",
                        "text": "+10% chance to Deflect hits and 20% increased Evasion Rating",
                        "support_status": "SUPPORTED",
                        "parsed_mods": [{"name": "Deflection", "type": "BASE", "value": 10}],
                    }
                ],
            },
            {
                "id": "node:5",
                "node_id": 5,
                "entity_type": "jewel_socket",
                "node_type": "jewel_socket",
                "name": "Jewel Socket",
                "x": 150.0,
                "y": 50.0,
                "tags": ["jewel_socket"],
                "mods": [],
            },
        ],
    )
    _write_jsonl(
        raw / "tree_edges.jsonl",
        [
            {"src": 1, "dst": 2},
            {"src": 2, "dst": 3},
            {"src": 2, "dst": 4},
            {"src": 2, "dst": 5},
        ],
    )
    db = tmp_path / "fixture.db"
    load_export_into_sqlite(raw, db, pob2_commit="deadbee")
    return db


def test_tree_graph_operations(tmp_path: Path) -> None:
    db = _build_fixture_db(tmp_path)
    tg = PassiveTreeGraph(db)

    sp = tg.shortest_path("Monk", "Resonance")
    assert sp["points"] == 2
    assert sp["node_ids"] == [1, 2, 3]

    st = tg.plan_steiner("Monk", ["Resonance", "Mending Deflection"])
    assert st["total_points"] == 3

    ws = tg.plan_weapon_set_split(
        "Monk", shared_targets=["Dexterity"], set1_targets=["Resonance"], set2_targets=["Mending Deflection"]
    )
    assert ws["within_weapon_set_cap"] is True
    assert ws["weapon_set_1_points"] == 1
    assert ws["weapon_set_2_points"] == 1

    rad = tg.nodes_in_jewel_radius(5, radius="small")
    assert rad["notables_count"] >= 1

    anoints = tg.list_anoints(query="deflect")
    assert len(anoints) == 1
    assert anoints[0]["name"] == "Mending Deflection"


def test_mechanics_graph_and_red_mod_synergies(tmp_path: Path) -> None:
    db = _build_fixture_db(tmp_path)
    mg = MechanicsGraph(db)

    syn = mg.find_synergy_chains(["Freeze", "Evasion"], include_unsupported=True)
    bridge_ids = {b["id"] for b in syn["bridge_entities"]}
    # Matsya has a RED Freeze mod AND a SUPPORTED Evasion mod -> must appear as bridge!
    assert "unique:matsya" in bridge_ids

    def_hits = mg.query_concept("Deflection")
    assert any(e["name"] == "Mending Deflection" for e in def_hits["entities"])


def test_patch_notes_ingestion_and_stale_flag(tmp_path: Path) -> None:
    db = _build_fixture_db(tmp_path)
    con = sqlite3.connect(str(db))
    con.execute(
        """
        INSERT INTO research_ledger (topic, entity_ids_json, verdict, summary, pob2_commit, created_at, updated_at)
        VALUES ('Matsya Freeze', '["unique:matsya"]', 'ESTIMATED', 'Test note', 'deadbee', 'now', 'now')
        """
    )
    con.commit()
    con.close()

    notes = """
    # Unique Item Balance
    - Matsya now grants +2 to Freeze Consumption instead of +1.
    - Combat Frenzy cooldown reduced from 5 seconds to 3 seconds.
    """
    res = ingest_patch_notes(
        source="https://example.invalid/patch-0.2",
        version="0.2.0",
        db_path=db,
        raw_text_override=notes,
    )
    assert res.unique_entities_affected >= 2
    assert len(res.stale_ledger_ids) == 1

    alerts = get_patch_note_alerts(db, version="0.2.0")
    assert any(a["entity_id"] == "unique:matsya" for a in alerts)


def test_mechanics_mcp_tools_smoke(tmp_path: Path, monkeypatch) -> None:
    db = _build_fixture_db(tmp_path)
    from poe2_workbench.config import Settings
    from poe2_workbench.mcp import mechanics_server as ms

    monkeypatch.setattr(ms, "_cfg", lambda: Settings(sqlite_path=db))
    ms._cache_state.update({"db_mtime": None, "tree_graph": None, "mech_graph": None, "searcher": None})

    # FastMCP decorates tools into FunctionTool or keeps callable; access underlying fn safely
    def call(tool_obj, **kwargs):
        fn = getattr(tool_obj, "fn", tool_obj)
        return fn(**kwargs)

    detail = call(ms.get_entity_detail, entity_id="unique:matsya")
    assert detail["name"] == "Matsya"
    assert detail["support_summary"]["unsupported"] == 1

    audit = call(ms.audit_unsupported_mods, entity_ids=["unique:matsya"])
    assert audit["red_or_partial_count"] == 1

    saved = call(
        ms.research_ledger,
        action="save",
        topic="Matsya test",
        entity_ids=["unique:matsya"],
        verdict="ESTIMATED",
        summary="Double freeze consume",
    )
    assert saved["saved_id"] >= 1

    prof = call(ms.research_ledger, action="get_comfort_profile")
    assert "defensive_ergonomics" in prof["weights"]
    assert prof["constraints"]["priority_triad"] == ["defense", "dps", "comfort"]
