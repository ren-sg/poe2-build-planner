"""Unit tests for root settings.yaml, SynergyLab, BenchmarkRigCatalog, and poe2_synergies revalidation."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from poe2_workbench.config import Settings, load_project_settings
from poe2_workbench.economy.weights import EconomyWeightsManager
from poe2_workbench.synergies.lab import SynergyLab
from poe2_workbench.synergies.rigs import BenchmarkRigCatalog
from poe2_workbench.synergies.store import SynergyKnowledgeStore, SynergyRecord
from poe2_workbench.synthesis.models import BuildTargets


@dataclass
class _FakePoint:
    id: str
    score: float
    payload: dict[str, Any]


class _FakeQueryResp:
    def __init__(self, points: list[_FakePoint]) -> None:
        self.points = points


class _FakeCol:
    def __init__(self, name: str) -> None:
        self.name = name


class _FakeColsResp:
    def __init__(self, names: set[str]) -> None:
        self.collections = [_FakeCol(n) for n in names]


class _FakeQdrant:
    def __init__(self) -> None:
        self.collections: set[str] = set()
        self.points: dict[str, dict[str, dict[str, Any]]] = {}

    def get_collections(self) -> _FakeColsResp:
        return _FakeColsResp(self.collections)

    def create_collection(self, collection_name: str, **kwargs: Any) -> None:
        self.collections.add(collection_name)
        self.points.setdefault(collection_name, {})

    def create_payload_index(self, **kwargs: Any) -> None:
        pass

    def upsert(self, collection_name: str, points: list[Any], **kwargs: Any) -> None:
        self.collections.add(collection_name)
        bucket = self.points.setdefault(collection_name, {})
        for pt in points:
            bucket[str(pt.id)] = dict(pt.payload)

    def retrieve(self, collection_name: str, ids: list[str], **kwargs: Any) -> list[_FakePoint]:
        bucket = self.points.get(collection_name, {})
        out: list[_FakePoint] = []
        for pid in ids:
            if str(pid) in bucket:
                out.append(_FakePoint(id=str(pid), score=1.0, payload=dict(bucket[str(pid)])))
        return out

    def set_payload(self, collection_name: str, payload: dict[str, Any], points: list[str], **kwargs: Any) -> None:
        bucket = self.points.setdefault(collection_name, {})
        for pid in points:
            bucket[str(pid)] = dict(payload)

    def query_points(self, collection_name: str, limit: int = 10, **kwargs: Any) -> _FakeQueryResp:
        bucket = self.points.get(collection_name, {})
        pts = [_FakePoint(id=k, score=0.92, payload=dict(v)) for k, v in list(bucket.items())[:limit]]
        return _FakeQueryResp(pts)

    def scroll(self, collection_name: str, limit: int = 500, **kwargs: Any) -> tuple[list[_FakePoint], None]:
        bucket = self.points.get(collection_name, {})
        pts = [_FakePoint(id=k, score=1.0, payload=dict(v)) for k, v in list(bucket.items())[:limit]]
        return pts, None

    def close(self) -> None:
        pass


class _FakeEmb:
    def embed_query(self, text: str) -> list[float]:
        return [0.1, 0.2, 0.3, 0.4]

    def embed_passages(self, texts: list[str]) -> list[list[float]]:
        return [[0.1, 0.2, 0.3, 0.4] for _ in texts]

    def close(self) -> None:
        pass


class _FakePool:
    def call(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        assert method == "probe_mechanic"

        def _sc(dps: float, ehp: float, phys: float) -> dict[str, Any]:
            return {
                "offence": {"full_dps": dps, "combined_dps": dps},
                "defence": {"total_ehp": ehp, "phys_max_hit": phys},
                "resources": {"spirit_unreserved": 25},
                "unparsed_mod_count": 0,
            }

        # Baseline 100k DPS; Comp A +10%, Comp B +10%, Combined A+B +45% -> SynergyBonus = +25%!
        cases_out = []
        for c in params["cases"]:
            lbl = c["label"]
            if lbl == "COMBINED":
                cases_out.append({"label": lbl, "scorecard": _sc(145_000.0, 22_000.0, 7_000.0)})
            else:
                cases_out.append({"label": lbl, "scorecard": _sc(110_000.0, 20_500.0, 6_600.0)})
        return {"baseline": {"scorecard": _sc(100_000.0, 20_000.0, 6_500.0)}, "cases": cases_out}


class _FakeManager:
    def __init__(self) -> None:
        self.pool = _FakePool()


def test_root_settings_yaml_and_budget_inheritance() -> None:
    raw = load_project_settings()
    assert raw["stage_budgets"]["budget"]["max_build_div"] == 10.0
    assert raw["stage_budgets"]["comfort"]["max_build_div"] == 25.0
    assert raw["stage_budgets"]["endgame"]["max_build_div"] == 150.0
    assert raw["synergies"]["recall_mode"] == "hints_only"
    assert raw["synergies"]["require_live_recheck"] is True

    wm = EconomyWeightsManager()
    assert wm.stage_budget("budget")["max_build_div"] == 10.0
    assert wm.stage_budget("comfort")["max_build_div"] == 25.0
    assert wm.stage_budget("endgame")["max_build_div"] == 150.0

    t_comfort = BuildTargets.for_stage("comfort")
    assert t_comfort.max_build_budget_divines == 25.0
    assert t_comfort.require_chaos_res is False
    t_end = BuildTargets.for_stage("endgame")
    assert t_end.max_build_budget_divines == 150.0
    assert t_end.require_chaos_res is True
    assert t_end.min_chaos_res == 50.0


def test_benchmark_rig_catalog_covers_all_four_broad_archetypes(tmp_path: Path) -> None:
    cat = BenchmarkRigCatalog()
    for arch in ("melee", "range", "caster", "summon"):
        rigs = cat.list_rigs(archetype=arch)
        assert len(rigs) >= 2, f"Expected >=2 rigs for {arch}"
        for r in rigs:
            assert r.setup_ops
            assert r.main_skill
            assert r.source_file.endswith(".yaml")

    # Verify save_rig_spec writes modular per-archetype YAML cleanly without editing Python
    iso_cat = BenchmarkRigCatalog(rigs_dir=tmp_path)
    res = iso_cat.save_rig_spec(
        {
            "name": "melee_dual_claw",
            "archetype": "melee",
            "class_name": "Huntress",
            "ascendancy_name": "Amazon",
            "main_skill": "Shadow Assault",
            "supports": ["Martial Tempo"],
            "weapon_types": ["Claw"],
            "damage_types": ["Physical"],
            "gear_preset": "evasion",
            "weapons": [{"slot": "Weapon 1", "base_name": "Honed Dagger", "mods": ["120% increased Physical Damage"]}],
        }
    )
    assert res["saved"] is True
    assert (tmp_path / "melee.yaml").is_file()
    assert iso_cat.get("melee_dual_claw").main_skill == "Shadow Assault"


def test_synergy_store_freshness_price_drift_and_closed_loop_revalidation() -> None:
    cfg = Settings()
    fake_q = _FakeQdrant()
    store = SynergyKnowledgeStore(cfg, qdrant_client=fake_q, embedding_client=_FakeEmb())  # type: ignore[arg-type]

    rec = SynergyRecord(
        synergy_id="syn:melee:original_sin_wither:test1",
        title="Original Sin + Withering Disintegration",
        role="offense_core",
        archetype="melee",
        rig_name="melee_quarterstaff",
        entities=["Original Sin", "Withering Disintegration"],
        unique_names=["Original Sin"],
        delta_dps_pct=47.6,
        synergy_bonus_pct=30.0,
        cost_divines=1.0,
        price_tier="budget",
        pob2_commit="old_commit",
        league="OldLeague",
        summary="Chaos conversion + hit wither scaling",
    )
    store.upsert_synergy(rec)

    # Query with new commit, new league, jumped live price (1 -> 12 Div), and cross archetype (caster)
    hits = store.query_synergies(
        "chaos wither melee",
        archetype="caster",
        current_commit="new_commit",
        active_league="Conquerors of Wraeclast",
        live_price_resolver=lambda names: 12.0,
    )
    assert len(hits) == 1
    h = hits[0]
    assert h["live_cost_divines"] == 12.0
    assert h["requires_live_recheck"] is True
    for expected_flag in ("STALE_PATCH", "STALE_LEAGUE", "PRICE_DRIFTED", "CROSS_ARCHETYPE"):
        assert expected_flag in h["freshness_flags"]

    # Revalidation in a DIFFERENT archetype (caster) fails -> marks incompatible_archetypes WITHOUT degrading native melee record!
    rv_cross = store.revalidate(
        rec.synergy_id,
        observed_delta_dps_pct=2.0,
        tested_archetype="caster",
        note="Does not fit spell caster",
    )
    assert rv_cross["action_taken"] == "marked_cross_archetype_incompatible"
    assert rv_cross["status"] == "ACTIVE"
    assert "caster" in rv_cross["incompatible_archetypes"]

    # Now caster query filters it out automatically!
    assert store.query_synergies("chaos", archetype="caster") == []

    # Revalidation in NATIVE archetype (melee) with huge drop (< 50% of 47.6%) -> demotes to DEGRADED
    rv_deg = store.revalidate(
        rec.synergy_id,
        observed_delta_dps_pct=12.0,
        tested_archetype="melee",
        current_commit="new_commit",
        note="Nerfed in patch",
    )
    assert rv_deg["action_taken"] == "demoted_to_degraded"
    assert rv_deg["status"] == "DEGRADED"


def test_synergy_lab_probe_synergy_bonus_and_commit(tmp_path: Path) -> None:
    cfg = Settings(sqlite_path=tmp_path / "test_lab.db")
    fake_q = _FakeQdrant()
    fake_e = _FakeEmb()
    s_store = SynergyKnowledgeStore(cfg, qdrant_client=fake_q, embedding_client=fake_e)  # type: ignore[arg-type]
    from poe2_workbench.search.collections import QdrantKnowledgeStore

    k_store = QdrantKnowledgeStore(cfg, qdrant_client=fake_q, embedding_client=fake_e)  # type: ignore[arg-type]
    lab = SynergyLab(cfg, manager=_FakeManager(), synergy_store=s_store, knowledge_store=k_store)  # type: ignore[arg-type]

    res = lab.probe_combo(
        rig_name="melee_quarterstaff",
        title="Test Synergy A+B",
        components=[
            {"label": "Comp A", "ops": [{"op": "add_custom_mod", "text": "+10% more Damage"}]},
            {"label": "Comp B", "ops": [{"op": "add_custom_mod", "text": "+10% more Damage"}]},
        ],
        entities=["Comp A", "Comp B"],
        decompose_components=True,
    )
    assert res["delta_dps_pct"] == 45.0
    assert res["synergy_bonus_pct"] == 25.0
    assert res["gate"]["passes_gate"] is True
    assert res["gate"]["suggested_verdict"] == "VERIFIED"

    c_res = lab.commit(
        [
            {
                **res,
                "verdict": "VERIFIED",
                "summary": "Verified multiplicative test synergy.",
                "also_save_gear_combo": True,
                "slot": "Ring 1",
                "repair_deficit_kind": "dps_deficit",
            }
        ]
    )
    assert c_res["saved_count"] == 1
    routed = c_res["saved"][0]["routed"]
    assert "poe2_synergies" in routed
    assert "poe2_gear_combos" in routed
    assert "poe2_repair_patterns" in routed
    assert "research_ledger" in routed


def test_defense_policy_pure_life_and_diminishing_returns() -> None:
    from poe2_workbench.hypotheses.dynamic_weights import DynamicBuildWeightProfile

    cfg = Settings()
    dpol = cfg.defense_policy()
    assert dpol["pool_mode"] == "auto_no_hybrid"
    assert dpol["diminishing_returns"]["evade_chance_pct"]["soft_cap"] == 72.0

    # Melee attack build with hybrid ES (45%) and NO ES recovery -> auto_no_hybrid forces pure_life & excludes energy shield!
    sc_low_ev = {
        "character": {"class_name": "Huntress", "ascendancy_name": "Amazon", "main_skill": "Shadow Assault"},
        "offence": {"full_dps": 200_000, "crit_chance": 45.0},
        "defence": {"life": 2000, "energy_shield": 1600, "evasion": 5000, "evade_chance": 50.0, "armour": 0, "total_ehp": 18000, "phys_max_hit": 7000, "fire_res": 75, "cold_res": 75, "lightning_res": 75, "chaos_res": 0, "es_regen": 0},
        "resources": {"mana_regen": 40, "mana_leech_rate": 60, "mana_cost_per_sec": 50, "req_dex": 150, "req_int": 110, "req_str": 80, "dex": 160, "int": 120, "str": 90},
    }
    p1 = DynamicBuildWeightProfile.from_build(sc_low_ev, {"skills": [{"active": "Shadow Assault", "supports": []}], "uniques": [], "keystones": []})
    assert "energy shield" in p1.excluded_domains

    # Same build with 85% Evade Chance (> hard_cap 84%) -> diminishing returns slashes evasion stat weight dramatically!
    sc_high_ev = {**sc_low_ev, "defence": {**sc_low_ev["defence"], "evasion": 24000, "evade_chance": 85.0}}
    p2 = DynamicBuildWeightProfile.from_build(sc_high_ev, {"skills": [{"active": "Shadow Assault", "supports": []}], "uniques": [], "keystones": []})
    assert p2.stat_weights["evasion"] < p1.stat_weights["evasion"] * 0.25

    # Range/Caster build with 55% ES (not committed to Pure ES) also defaults to Pure Life under auto_no_hybrid!
    sc_caster_life = {
        "character": {"class_name": "Sorceress", "ascendancy_name": "Stormweaver", "main_skill": "Spark"},
        "offence": {"full_dps": 300_000, "crit_chance": 30.0},
        "defence": {"life": 2200, "energy_shield": 2600, "evasion": 0, "evade_chance": 0.0, "armour": 0, "total_ehp": 18000, "phys_max_hit": 6000, "fire_res": 75, "cold_res": 75, "lightning_res": 75, "chaos_res": 10, "es_regen": 0},
        "resources": {"mana_regen": 120, "mana_leech_rate": 0, "mana_cost_per_sec": 90, "req_dex": 0, "req_int": 160, "req_str": 0, "dex": 20, "int": 200, "str": 20},
    }
    p_caster = DynamicBuildWeightProfile.from_build(sc_caster_life, {"skills": [{"active": "Spark", "supports": []}], "uniques": [], "keystones": []})
    assert "energy shield" in p_caster.excluded_domains

    # Committed Pure ES build (>=75% ES + Essentia Sanguis ES Leech) resolves to Pure ES!
    sc_pure_es = {
        **sc_low_ev,
        "defence": {**sc_low_ev["defence"], "life": 1300, "energy_shield": 5200, "evasion": 9000, "evade_chance": 60.0},
    }
    p_es = DynamicBuildWeightProfile.from_build(
        sc_pure_es,
        {"skills": [{"active": "Shadow Assault", "supports": []}, {"active": "Ghost Dance", "supports": []}], "uniques": [{"name": "Essentia Sanguis"}], "keystones": []},
    )
    assert "maximum energy shield" in p_es.stat_weights
    assert "energy shield" not in p_es.excluded_domains
