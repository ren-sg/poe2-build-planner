"""Phase 7 tests: OOP architecture, <=1000-line file cap, non-legacy unique filter, and BuildStateMachine backtracking."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

from poe2_workbench.config import get_settings
from poe2_workbench.db.schema import WorkbenchDatabase
from poe2_workbench.hypotheses.unique_experiments import UniqueAdvisor
from poe2_workbench.search.collections import (
    DEFAULT_REPAIR_PATTERNS,
    BuildStateRecord,
    QdrantKnowledgeStore,
    RepairPatternRecord,
)
from poe2_workbench.synthesis.models import (
    BuildBlueprint,
    BuildStage,
    BuildTargets,
    DiagnosisItem,
    DiagnosisSeverity,
    EvaluationResult,
    StageRepairOption,
)
from poe2_workbench.synthesis.state_machine import BuildStateMachine


def test_all_source_and_lua_files_under_1000_lines() -> None:
    """Enforce senior modular file-size discipline (<= 1000 lines per file)."""
    root = Path(__file__).resolve().parents[1]
    offenders: list[tuple[str, int]] = []
    for base in (root / "src", root / "engine" / "lua"):
        for path in base.rglob("*"):
            if path.is_file() and path.suffix in {".py", ".lua"}:
                lines = len(path.read_text(encoding="utf-8").splitlines())
                if lines > 1000:
                    offenders.append((str(path.relative_to(root)), lines))
    assert not offenders, f"Files exceeding 1000 lines: {offenders}"


def test_non_legacy_unique_filter_excludes_unobtainable(tmp_path: Path) -> None:
    """UniqueAdvisor with only_obtainable=True must exclude 'No longer obtainable' legacy uniques."""
    db_path = tmp_path / "u.db"
    db = WorkbenchDatabase(db_path)
    db.ensure_schema()
    with db as con:
        con.execute(
            """
            INSERT INTO entities (
                id, entity_type, name, slot, sub_type, base_name, tags_json,
                search_text, summary_mods, support_status,
                supported_mod_count, partial_mod_count, unsupported_mod_count,
                data_json, content_hash, embed_eligible, dedup_group,
                is_obtainable, league
            ) VALUES
            ('unique:legacy_helm', 'unique', 'The Deepest Tower', 'helmet', '', 'Spiritbone Crown', '["legacy_unobtainable"]',
             'The Deepest Tower energy shield chaos resistance', '+100 to maximum Energy Shield\n+20% to Chaos Resistance',
             'SUPPORTED', 2, 0, 0, '{"is_obtainable": false, "source": "No longer obtainable"}', 'h1', 0, '', 0, ''),
            ('unique:active_helm', 'unique', 'Atziri''s Disdain', 'helmet', '', 'Gold Circlet', '[]',
             'Atziri''s Disdain energy shield maximum life', 'Gain 25% of Maximum Life as Extra Maximum Energy Shield',
             'SUPPORTED', 1, 0, 0, '{"is_obtainable": true}', 'h2', 1, '', 1, '')
            """
        )

    adv = UniqueAdvisor(db_path)
    active_only = adv.find_candidates(focus="defense", only_obtainable=True)
    names_active = [c["name"] for c in active_only["candidates"]]
    assert "Atziri's Disdain" in names_active
    assert "The Deepest Tower" not in names_active

    including_legacy = adv.find_candidates(focus="defense", only_obtainable=False)
    names_all = [c["name"] for c in including_legacy["candidates"]]
    assert "The Deepest Tower" in names_all


def test_build_targets_presets_and_unique_cap() -> None:
    eg = BuildTargets.for_stage("endgame")
    assert eg.min_full_dps == 1_000_000.0
    assert eg.target_full_dps >= 5_000_000.0
    assert eg.max_unique_items == 3
    assert eg.require_obtainable_uniques is True

    bg = BuildTargets.for_stage("budget")
    assert bg.min_full_dps < eg.min_full_dps
    assert bg.max_unique_items <= eg.max_unique_items


def test_default_repair_patterns_and_state_record() -> None:
    assert len(DEFAULT_REPAIR_PATTERNS) >= 10
    rec = BuildStateRecord(
        state_id="run1:final",
        run_id="run1",
        build_name="TestInvoker",
        archetype="invoker_ice_strike",
        stage="FINALIZE",
        stage_preset="endgame",
        class_name="Monk",
        ascendancy_name="Invoker",
        main_skill="Ice Strike",
        triad_score=84.5,
        dps_score=86.0,
        defense_score=82.0,
        comfort_score=85.0,
        full_dps=4_200_000.0,
        total_ehp=42_000.0,
        phys_max_hit=12_500.0,
        passed_hard_gates=True,
        unique_count=2,
        uniques=["Atziri's Disdain", "Ingenuity"],
    )
    txt = rec.to_embedding_text()
    assert "TestInvoker" in txt
    assert "4,200,000" in txt


class _DummySession:
    def __init__(self, sid: str, name: str) -> None:
        self.session_id = sid
        self.name = name
        self.xml = "<PathOfBuilding2/>"
        self.scorecard: dict[str, Any] = {
            "character": {"level": 92, "class_name": "Monk", "ascendancy_name": "Invoker", "main_skill": "Ice Strike", "active_buttons": 2, "unspent_passive_points": 0, "uses_weapon_swap": False},
            "offence": {"full_dps": 400_000.0, "combined_dps": 400_000.0, "speed": 2.5, "aoe_radius": 2.0},
            "defence": {
                "life": 2400, "energy_shield": 2200, "life_regen": 120, "life_leech_rate": 250,
                "armour": 1500, "phys_dr": 15, "evasion": 9000, "evade_chance": 68, "deflect_chance": 20,
                "block_chance": 0, "ward": 0, "total_ehp": 18_000.0,
                "phys_max_hit": 6_500.0, "fire_max_hit": 20_000.0, "cold_max_hit": 20_000.0,
                "lightning_max_hit": 20_000.0, "chaos_max_hit": 9_000.0,
                "fire_res": 60, "cold_res": 75, "lightning_res": 75, "chaos_res": 25,
            },
            "resources": {
                "mana": 900, "mana_regen": 80, "mana_leech_rate": 60, "mana_cost": 30, "mana_cost_per_sec": 75,
                "spirit": 160, "spirit_unreserved": 40, "move_speed_mod": 1.35,
                "str": 100, "dex": 200, "int": 180, "req_str": 80, "req_dex": 160, "req_int": 140,
            },
            "unparsed_mod_count": 0,
        }


class _MockManager:
    def __init__(self, db_path: Path) -> None:
        self.settings = get_settings()
        self.settings.sqlite_path = db_path
        self.sessions: dict[str, _DummySession] = {}
        self._xml_seq = 0

    def create(self, **kwargs: Any) -> _DummySession:
        s = _DummySession("s_mock", kwargs.get("name", "Mock"))
        self.sessions[s.session_id] = s
        return s

    def get(self, sid: str) -> _DummySession:
        return self.sessions[sid]

    def patch(self, sid: str, ops: list[dict[str, Any]], return_mode: str = "delta") -> dict[str, Any]:
        s = self.sessions[sid]
        self._xml_seq += 1
        s.xml = f"<PathOfBuilding2 rev='{self._xml_seq}'/>"
        for op in ops:
            tag = op.get("mock_effect")
            if tag == "fix_res_and_ehp":
                s.scorecard["defence"]["fire_res"] = 75
                s.scorecard["defence"]["total_ehp"] = 48_000.0
                s.scorecard["defence"]["phys_max_hit"] = 13_500.0
                s.scorecard["defence"]["fire_max_hit"] = 45_000.0
                s.scorecard["defence"]["cold_max_hit"] = 45_000.0
                s.scorecard["defence"]["lightning_max_hit"] = 45_000.0
            elif tag == "boost_dps":
                s.scorecard["offence"]["full_dps"] = 5_800_000.0
                s.scorecard["offence"]["combined_dps"] = 5_800_000.0
        return {"delta": {}}

    def validate_skills(self, sid: str) -> dict[str, Any]:
        return {"valid": True, "issue_count": 0, "issues": []}

    def extract_patterns(self, sid: str, include_allocated_ids: bool = False) -> dict[str, Any]:
        return {
            "items": [
                {"slot": "Flask 1", "rarity": "MAGIC", "explicit_mods": []},
                {"slot": "Charm 1", "rarity": "MAGIC", "explicit_mods": []},
                {"slot": "Amulet", "rarity": "RARE", "anoint": "Breath of Lightning", "explicit_mods": []},
            ],
            "jewels": [],
            "uniques": [{"slot": "Helmet", "name": "Atziri's Disdain", "is_obtainable": True}],
            "jewel_sockets_allocated": 0,
            "allocated_node_ids": [],
            "skills": [{"index": 1, "supports": []}],
        }

    def sweep(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        return {"ranked": []}


def test_state_machine_backtracks_and_converges(tmp_path: Path) -> None:
    """Verify FSM detects uncapped resist + low DPS, backtracks to GEAR & SKILLS, repairs, and converges."""
    db_path = tmp_path / "fsm.db"
    WorkbenchDatabase(db_path).ensure_schema()

    mgr = _MockManager(db_path)
    bp = BuildBlueprint(
        name="MockInvoker",
        archetype="invoker_ice_strike",
        class_name="Monk",
        ascendancy_name="Invoker",
        repair_options=[
            StageRepairOption(
                name="fix_gear_def",
                stage=BuildStage.GEAR,
                repair_tags=["res_deficit", "ehp_deficit", "phys_max_hit"],
                description="Cap fire resist & fortify EHP/MaxHit",
                ops=[{"op": "noop", "mock_effect": "fix_res_and_ehp"}],
            ),
            StageRepairOption(
                name="boost_skills_dps",
                stage=BuildStage.SKILLS,
                repair_tags=["dps_deficit"],
                description="Upgrade 6-link supports to reach 5.8M DPS",
                ops=[{"op": "noop", "mock_effect": "boost_dps"}],
            ),
            StageRepairOption(
                name="boost_gear_dps",
                stage=BuildStage.GEAR,
                repair_tags=["dps_deficit"],
                description="Upgrade weapon to reach 5.8M DPS",
                ops=[{"op": "noop", "mock_effect": "boost_dps"}],
            ),
        ],
    )
    targets = BuildTargets.for_stage("endgame", min_full_dps=1_000_000.0, target_full_dps=5_500_000.0)
    fsm = BuildStateMachine(mgr, db_path=db_path, max_iterations=8)  # type: ignore[arg-type]
    res = fsm.run(bp, targets=targets, persist_to_db=True, persist_to_qdrant=False)

    assert res.status == "CONVERGED"
    assert res.backtracks_count >= 2
    assert res.final_evaluation.passed_hard_gates is True
    assert res.final_evaluation.passed_all_targets is True
    assert res.final_evaluation.full_dps >= 5_500_000.0
    assert res.final_evaluation.total_ehp >= 45_000.0
    assert any(t.to_stage == BuildStage.BACKTRACK for t in res.transitions)


def test_state_machine_never_loops_infinitely_when_repairs_unavailable(tmp_path: Path) -> None:
    """Anti-loop protection must cleanly terminate via stagnation or budget exhaustion."""
    db_path = tmp_path / "fsm_stop.db"
    WorkbenchDatabase(db_path).ensure_schema()

    mgr = _MockManager(db_path)
    bp = BuildBlueprint(
        name="ImpossibleBuild",
        archetype="test_impossible",
        class_name="Monk",
        ascendancy_name="Invoker",
    )
    targets = BuildTargets.for_stage("endgame", min_full_dps=10_000_000.0)
    fsm = BuildStateMachine(mgr, db_path=db_path, max_iterations=6, stagnation_limit=2)  # type: ignore[arg-type]
    res = fsm.run(bp, targets=targets, persist_to_db=True, persist_to_qdrant=False)

    assert res.status in {"BEST_EFFORT_STAGNATED", "BEST_EFFORT_BUDGET_EXHAUSTED"}
    assert res.iterations <= 6


class _FakeEmbClient:
    def embed_query(self, text: str) -> list[float]:
        return [0.1, 0.2, 0.3, 0.4]

    def embed_passages(self, texts: list[str]) -> list[list[float]]:
        return [[0.1, 0.2, 0.3, 0.4] for _ in texts]


class _FakeQdrantClient:
    def __init__(self, query_points_result: list[Any] | None = None) -> None:
        self._query_points = query_points_result or []
        self.stored: dict[str, dict[str, Any]] = {}

    def get_collections(self) -> Any:
        return SimpleNamespace(
            collections=[
                SimpleNamespace(name="poe2_build_states"),
                SimpleNamespace(name="poe2_repair_patterns"),
            ]
        )

    def retrieve(self, collection_name: str, ids: list[str], with_payload: bool = True) -> list[Any]:
        out = []
        for pid in ids:
            if pid in self.stored:
                out.append(SimpleNamespace(id=pid, payload=dict(self.stored[pid])))
        return out

    def upsert(self, collection_name: str, points: list[Any], wait: bool = True) -> None:
        for pt in points:
            self.stored[str(pt.id)] = dict(pt.payload or {})

    def query_points(self, **kwargs: Any) -> Any:
        return SimpleNamespace(points=list(self._query_points))


def test_qdrant_repair_patterns_novelty_decay_dedup_and_staleness() -> None:
    """Verify anti-comfort-trap reranking: dedup, usage_count novelty decay, stale-commit penalty, and in-place refresh."""
    pts = [
        # Overused comfort crutch with high raw similarity (0.95) but usage_count=10 -> 0.95 / 2.5 = 0.38
        SimpleNamespace(
            score=0.95,
            payload={
                "pattern_id": "crutch_1",
                "action_summary": "Equip Atziri's Disdain for ES buffer",
                "usage_count": 10,
                "pob2_commit": "01b8050",
            },
        ),
        # Duplicate action_summary that must be deduplicated when diversify=True
        SimpleNamespace(
            score=0.93,
            payload={
                "pattern_id": "crutch_1_dup",
                "action_summary": "Equip Atziri's Disdain for ES buffer",
                "usage_count": 0,
                "pob2_commit": "01b8050",
            },
        ),
        # Stale patch pattern from an older PoB2 commit (0.88 * 0.80 = 0.704)
        SimpleNamespace(
            score=0.88,
            payload={
                "pattern_id": "stale_1",
                "action_summary": "Use legacy Armour break synergy",
                "usage_count": 0,
                "pob2_commit": "old_commit_999",
            },
        ),
        # Fresh untested mechanic on current commit (0.85 * 1.0 * 1.0 = 0.85 -> wins #1!)
        SimpleNamespace(
            score=0.85,
            payload={
                "pattern_id": "fresh_1",
                "action_summary": "Route Deflect + Wind Dancer hybrid evasion wheel",
                "usage_count": 0,
                "pob2_commit": "01b8050",
            },
        ),
    ]
    fake_q = _FakeQdrantClient(query_points_result=pts)
    store = QdrantKnowledgeStore(qdrant_client=fake_q, embedding_client=_FakeEmbClient())  # type: ignore[arg-type]

    hits = store.query_repair_patterns("low ehp", current_commit="01b8050", diversify=True, limit=5)
    # Duplicate action_summary removed -> 3 distinct patterns remain
    assert len(hits) == 3
    # Fresh pattern ranks #1 above stale and overused comfort crutch
    assert hits[0]["pattern_id"] == "fresh_1"
    assert hits[0]["is_stale_commit"] is False
    # Stale pattern flagged and downweighted (0.88 * 0.80 = 0.704)
    stale_hit = next(h for h in hits if h["pattern_id"] == "stale_1")
    assert stale_hit["is_stale_commit"] is True
    assert abs(stale_hit["adjusted_score"] - 0.704) < 0.002
    # Overused crutch penalized to last place (0.95 / (1 + 1.5) = 0.38)
    assert hits[-1]["pattern_id"] == "crutch_1"
    assert abs(hits[-1]["adjusted_score"] - 0.38) < 0.002

    # In-place refresh via upsert_repair_pattern increments usage_count without creating duplicates
    rec = RepairPatternRecord(
        pattern_id="learned:test:gear:ehp:abc12345",
        deficit_kind="ehp_deficit",
        target_stage="GEAR",
        archetype="test",
        symptom="Low EHP",
        action_summary="Upgrade chest ES",
        pob2_commit="01b8050",
    )
    pid1 = store.upsert_repair_pattern(rec)
    assert fake_q.stored[pid1]["usage_count"] == 0
    pid2 = store.upsert_repair_pattern(rec)
    assert pid1 == pid2
    assert len(fake_q.stored) == 1
    assert fake_q.stored[pid2]["usage_count"] == 1
    assert fake_q.stored[pid2]["pob2_commit"] == "01b8050"


def test_state_machine_refreshes_learned_repair_in_place_with_commit(tmp_path: Path) -> None:
    """Verify BuildStateMachine._record_learned_repair uses deterministic pattern_id and attaches pob2_commit."""
    db_path = tmp_path / "fsm_learn.db"
    db = WorkbenchDatabase(db_path)
    db.ensure_schema()
    with db as con:
        con.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('pob2_commit', '01b8050')")

    fake_q = _FakeQdrantClient()
    store = QdrantKnowledgeStore(qdrant_client=fake_q, embedding_client=_FakeEmbClient())  # type: ignore[arg-type]
    mgr = _MockManager(db_path)
    fsm = BuildStateMachine(mgr, db_path=db_path, knowledge_store=store)  # type: ignore[arg-type]

    bp = BuildBlueprint(name="LearnTest", archetype="invoker_ice_strike", class_name="Monk", ascendancy_name="Invoker")
    diag = DiagnosisItem(
        code="EHP_BELOW_FLOOR",
        severity=DiagnosisSeverity.HARD_FAIL,
        message="EHP too low",
        current_value=20_000.0,
        target_value=25_000.0,
        deficit_ratio=0.2,
        target_stage=BuildStage.GEAR,
        repair_tag="ehp_deficit",
    )
    ev = EvaluationResult(
        passed_hard_gates=True,
        passed_all_targets=True,
        triad_score=80.0,
        dps_score=82.0,
        defense_score=78.0,
        comfort_score=80.0,
        full_dps=2_000_000.0,
        combined_dps=2_000_000.0,
        total_ehp=35_000.0,
        phys_max_hit=10_000.0,
        ele_max_hit=30_000.0,
        chaos_max_hit=12_000.0,
        uniques_equipped=[],
        legacy_uniques=[],
        diagnoses=[],
        invariants={},
        defense_architecture={},
        skill_audit={},
        gear_audit={},
        tree_audit={},
    )

    fsm._record_learned_repair(bp, diag, BuildStage.GEAR, "Upgrade ES chest", 70.0, 1_800_000.0, 20_000.0, ev)
    fsm._record_learned_repair(bp, diag, BuildStage.GEAR, "Upgrade ES chest", 72.0, 1_900_000.0, 25_000.0, ev)

    # Same fix recorded twice -> refreshed in-place (1 unique point, usage_count incremented to 1, commit tagged)
    assert len(fake_q.stored) == 1
    payload = next(iter(fake_q.stored.values()))
    assert payload["pob2_commit"] == "01b8050"
    assert payload["usage_count"] == 1
    assert payload["pattern_id"].startswith("learned:invoker_ice_strike:GEAR:EHP_BELOW_FLOOR:")
