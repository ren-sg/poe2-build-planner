"""Phase 8 tests: Economy valuation, 2-3 affix combo realism, continuous price_weight, soft-lock guard, and UNIQUE_GEAR -> RARE_GEAR FSM."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import networkx as nx

from poe2_workbench.config import Settings, get_settings
from poe2_workbench.db.schema import WorkbenchDatabase
from poe2_workbench.economy import (
    CurrencyRates,
    EconomyRepository,
    EconomyWeightsManager,
    ItemEconomyValuator,
    Poe2ScoutProvider,
    PoeNinjaEconomyProvider,
    RateLimitGovernor,
    Trade2LiveProvider,
    detect_affix_economy_tags,
)
from poe2_workbench.engine.gear_realism import GearRealismAuditor
from poe2_workbench.hypotheses.dynamic_weights import DynamicBuildWeightProfile
from poe2_workbench.search.collections import GearComboRecord
from poe2_workbench.synthesis.models import BuildBlueprint, BuildStage, BuildTargets
from poe2_workbench.synthesis.state_machine import BuildStateMachine


def _seed_minimal_db(db_path: Path) -> None:
    db = WorkbenchDatabase(db_path)
    db.ensure_schema()
    with db as con:
        # Insert sample caster weapon affixes with weight_vals & sample obtainable uniques
        con.execute(
            """
            INSERT INTO entities (
                id, entity_type, name, slot, sub_type, base_name, tags_json,
                search_text, summary_mods, support_status,
                supported_mod_count, partial_mod_count, unsupported_mod_count,
                data_json, content_hash, embed_eligible, dedup_group, is_obtainable, league
            ) VALUES
            ('affix:item:spell_lvl_5', 'affix', 'of the Archmage', 'Item', '', '', '["Suffix","Item"]',
             'to level of all spell skills', '+5 to Level of all Spell Skills', 'SUPPORTED', 1, 0, 0,
             '{"mod_id":"SpellSkills5","affix_group":"AllSpellSkillLevel","affix_type":"Suffix","category":"Item","level":81,"weight_keys":["wand","staff"],"weight_vals":[60,60]}',
             'a1', 0, '', 1, ''),
            ('affix:item:spell_lvl_3', 'affix', 'of the Mage', 'Item', '', '', '["Suffix","Item"]',
             'to level of all spell skills', '+3 to Level of all Spell Skills', 'SUPPORTED', 1, 0, 0,
             '{"mod_id":"SpellSkills3","affix_group":"AllSpellSkillLevel","affix_type":"Suffix","category":"Item","level":62,"weight_keys":["wand","staff"],"weight_vals":[350,350]}',
             'a2', 0, '', 1, ''),
            ('affix:item:spell_dmg_t1', 'affix', 'Runic', 'Item', '', '', '["Prefix","Item"]',
             'increased spell damage', '(150-179)% increased Spell Damage', 'SUPPORTED', 1, 0, 0,
             '{"mod_id":"SpellDmg1","affix_group":"SpellDamage","affix_type":"Prefix","category":"Item","level":82,"weight_keys":["wand","staff"],"weight_vals":[120,120]}',
             'a3', 0, '', 1, ''),
            ('affix:item:spell_dmg_t3', 'affix', 'Glyphic', 'Item', '', '', '["Prefix","Item"]',
             'increased spell damage', '(70-89)% increased Spell Damage', 'SUPPORTED', 1, 0, 0,
             '{"mod_id":"SpellDmg3","affix_group":"SpellDamage","affix_type":"Prefix","category":"Item","level":55,"weight_keys":["wand","staff"],"weight_vals":[900,900]}',
             'a4', 0, '', 1, ''),
            ('affix:item:extra_t1', 'affix', 'Stormforged', 'Item', '', '', '["Prefix","Item"]',
             'gain damage as extra lightning', 'Gain (42-52)% of Damage as Extra Lightning Damage', 'SUPPORTED', 1, 0, 0,
             '{"mod_id":"ExtraLight1","affix_group":"GainExtraLightning","affix_type":"Prefix","category":"Item","level":80,"weight_keys":["wand","staff"],"weight_vals":[100,100]}',
             'a5', 0, '', 1, ''),
            ('unique:atziri', 'unique', 'Atziri''s Disdain', 'helmet', '', 'Gold Circlet', '[]',
             'Atziri Disdain energy shield maximum life', 'Gain 25% of Maximum Life as Extra Maximum Energy Shield', 'SUPPORTED', 1, 0, 0,
             '{"is_obtainable": true}', 'u1', 1, '', 1, ''),
            ('unique:astramentis', 'unique', 'Astramentis', 'amulet', '', 'Stellar Amulet', '[]',
             'Astramentis all attributes', '+100 to all Attributes', 'SUPPORTED', 1, 0, 0,
             '{"is_obtainable": true}', 'u2', 1, '', 1, '')
            """
        )


def test_caster_weapon_jackpot_rejected_in_comfort_and_budget(tmp_path: Path) -> None:
    """User's exact example (+5 skills + 170% spell dmg + 50% extra dmg) must fail comfort & budget realism."""
    db_path = tmp_path / "econ.db"
    _seed_minimal_db(db_path)

    auditor = GearRealismAuditor(db_path=db_path)
    jackpot_wand = {
        "slot": "Weapon 1",
        "name": "Mirror Caster Wand",
        "rarity": "RARE",
        "quality": 20,
        "runes": ["Mind Rune"],
        "explicit_mods": [
            "+5 to Level of all Spell Skills",
            "170% increased Spell Damage",
            "Gain 50% of Damage as Extra Lightning Damage",
            "20% increased Cast Speed",
        ],
    }

    comfort_audit = auditor.audit_item(jackpot_wand, stage="comfort")
    assert comfort_audit["status"] == "unrealistic_mirror"
    assert len(comfort_audit["forbidden_combos"]) >= 1
    assert comfort_audit["estimated_divines"] >= 30.0
    assert comfort_audit["price_weight"] >= 30.0
    assert any("forbidden" in v.lower() or "jackpot" in v.lower() for v in comfort_audit["violations"])

    budget_audit = auditor.audit_item(jackpot_wand, stage="budget")
    assert budget_audit["status"] == "unrealistic_mirror"
    assert len(budget_audit["forbidden_combos"]) >= 1

    # Meanwhile a realistic comfort wand (+3 skills + 78% spell + 16% cast speed) passes!
    realistic_wand = {
        "slot": "Weapon 1",
        "name": "Comfort Caster Wand",
        "rarity": "RARE",
        "quality": 20,
        "runes": ["Mind Rune"],
        "explicit_mods": [
            "+3 to Level of all Spell Skills",
            "78% increased Spell Damage",
            "16% increased Cast Speed",
            "34% increased Mana Regeneration Rate",
        ],
    }
    ok_audit = auditor.audit_item(realistic_wand, stage="comfort")
    assert ok_audit["status"] == "realistic", f"Unexpected violations: {ok_audit['violations']}"
    assert not ok_audit["forbidden_combos"]
    assert ok_audit["estimated_divines"] <= 6.0


def test_continuous_price_weight_and_currency_conversion(tmp_path: Path) -> None:
    """Verify 100 Divine = 100.0 float price_weight anchor and multi-currency (Chaos/Exalted/Alchemy) conversion."""
    db_path = tmp_path / "rates.db"
    _seed_minimal_db(db_path)

    wm = EconomyWeightsManager(db_path)
    assert wm.anchor_divines == 100.0
    assert wm.divines_to_price_weight(100.0) == 100.0
    assert wm.divines_to_price_weight(1.0) == 1.0
    assert wm.divines_to_price_weight(0.05) == 0.05
    assert wm.divines_to_price_weight(150.0) == 150.0

    rates = CurrencyRates(
        league="TestLeague",
        per_divine={"Divine Orb": 1.0, "Exalted Orb": 200.0, "Chaos Orb": 50.0, "Orb of Alchemy": 400.0},
    )
    assert abs(rates.to_divines(25.0, "Chaos Orb") - 0.5) < 1e-6
    assert abs(rates.to_divines(10.0, "Exalted Orb") - 0.05) < 1e-6
    assert abs(rates.to_divines(40.0, "alchemy") - 0.1) < 1e-6
    assert abs(wm.divines_to_price_weight(rates.to_divines(10.0, "Chaos Orb")) - 0.2) < 1e-6


def test_rate_limit_governor_soft_lock_and_auth_expiry(tmp_path: Path) -> None:
    """Verify GGG X-Rate-Limit-Ip / Account header parsing, proactive 30% safety stop, 429 & 401 cooldowns."""
    db_path = tmp_path / "rl.db"
    WorkbenchDatabase(db_path).ensure_schema()
    gov = RateLimitGovernor(db_path, safety_margin_ratio=0.30)

    # Healthy quota -> allowed
    d1 = gov.record_response(
        "trade2",
        200,
        {"X-Rate-Limit-Ip": "45:60:120", "X-Rate-Limit-Ip-State": "5:60:0"},
    )
    assert d1.allowed is True
    assert d1.remaining_quota == 40
    assert gov.can_request("trade2", max_run_queries=3).allowed is True

    # Proactive safety margin (35/45 used -> only 10 left <= 30% of 45) -> blocks BEFORE 429!
    d2 = gov.record_response(
        "trade2",
        200,
        {"X-Rate-Limit-Ip": "45:60:120", "X-Rate-Limit-Ip-State": "35:60:0"},
    )
    assert d2.allowed is False
    assert "proactive_safety_margin" in d2.reason
    assert gov.can_request("trade2", max_run_queries=10).allowed is False

    # Per-run cap enforcement on fresh provider
    gov2 = RateLimitGovernor(db_path)
    gov2.record_response("poeninja", 200, {})
    assert gov2.can_request("poeninja", max_run_queries=1).allowed is False

    # 401/403 Steam POESESSID expired -> marks auth_status='expired' in SQLite
    d3 = gov2.record_response("trade2", 401, {})
    assert d3.allowed is False
    st = gov2.get_status("trade2")["trade2"]
    assert st["auth_status"] == "expired"


def test_poeninja_sync_history_and_trade2_steam_auth(tmp_path: Path) -> None:
    """Test mocked poe.ninja bulk sync -> SQLite current + history + manual override & Trade2 Steam cookie auth."""
    db_path = tmp_path / "sync.db"
    _seed_minimal_db(db_path)

    def _ninja_handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "/leagues" in url:
            return httpx.Response(200, json=[{"id": "Dawn of the Hunt"}])
        if "/exchange/current/overview" in url:
            return httpx.Response(
                200,
                json={
                    "items": [{"id": "div", "name": "Divine Orb"}, {"id": "ch", "name": "Chaos Orb"}, {"id": "ex", "name": "Exalted Orb"}],
                    "lines": [
                        {"id": "div", "primaryValue": 200.0},
                        {"id": "ch", "primaryValue": 4.0},
                        {"id": "ex", "primaryValue": 1.0},
                    ],
                },
            )
        if "UniqueArmour" in url:
            return httpx.Response(
                200,
                json={
                    "lines": [
                        {"name": "Atziri's Disdain", "divineValue": 0.45, "listingCount": 140, "sparkline": {"totalChange": -8.5}},
                    ]
                },
            )
        if "UniqueAccessory" in url:
            return httpx.Response(
                200,
                json={
                    "lines": [
                        {"name": "Astramentis", "divineValue": 95.0, "listingCount": 18, "sparkline": {"totalChange": 12.0}},
                    ]
                },
            )
        return httpx.Response(200, json={"lines": []})

    mock_client = httpx.Client(transport=httpx.MockTransport(_ninja_handler))
    cfg = Settings(
        sqlite_path=db_path,
        poe2_trade_poesessid="secret_steam_session_xyz",
        poe2_trade_cf_clearance="cf_tok",
    )
    repo = EconomyRepository(db_path, settings=cfg)
    ninja = PoeNinjaEconomyProvider(repo.governor, repo.weights, settings=cfg, client=mock_client)
    res = repo.sync_prices(source="poeninja", league="auto", poeninja_provider=ninja)

    assert res["league"] == "Dawn of the Hunt"
    assert res["source"] == "poeninja"
    assert res["divine_to_exalt"] == 200.0
    assert res["divine_to_chaos"] == 50.0

    listed = repo.list_unique_prices(league="Dawn of the Hunt", sort_by="divine_value", descending=True)
    assert listed[0]["name"] == "Astramentis"
    assert listed[0]["divine_value"] == 95.0
    assert listed[0]["price_weight"] == 95.0

    # History median recorded
    hist_med = repo.get_unique_history_median("Atziri's Disdain", league="Dawn of the Hunt")
    assert hist_med == 0.45

    # Manual override updates effective price & continuous price_weight
    assert repo.set_manual_override("Atziri's Disdain", league="Dawn of the Hunt", divine_value=1.2) is True
    u_rec = repo.get_unique_price("Atziri's Disdain", league="Dawn of the Hunt")
    assert u_rec is not None and u_rec.effective_divines == 1.2 and u_rec.price_weight == 1.2

    # Trade2 Steam auth sends POESESSID cookie without exposing secret in diagnostics
    def _trade_handler(request: httpx.Request) -> httpx.Response:
        assert "POESESSID=secret_steam_session_xyz" in request.headers.get("cookie", "")
        if "/search/" in str(request.url):
            return httpx.Response(
                200,
                json={"id": "q123", "result": ["i1", "i2", "i3", "i4", "i5"]},
                headers={"X-Rate-Limit-Account": "20:60:120", "X-Rate-Limit-Account-State": "1:60:0"},
            )
        return httpx.Response(
            200,
            json={
                "result": [
                    {"listing": {"price": {"amount": 10, "currency": "chaos"}}},  # price fixer outlier
                    {"listing": {"price": {"amount": 15, "currency": "chaos"}}},  # price fixer outlier
                    {"listing": {"price": {"amount": 2, "currency": "divine"}}},
                    {"listing": {"price": {"amount": 2.5, "currency": "divine"}}},
                    {"listing": {"price": {"amount": 3, "currency": "divine"}}},
                ]
            },
            headers={"X-Rate-Limit-Account": "20:60:120", "X-Rate-Limit-Account-State": "2:60:0"},
        )

    t2 = Trade2LiveProvider(
        repo.governor, repo.weights, settings=cfg, client=httpx.Client(transport=httpx.MockTransport(_trade_handler))
    )
    auth_info = t2.auth_configured()
    assert auth_info["auth_mode"] == "poesessid_steam"
    assert "secret_steam_session_xyz" not in json.dumps(auth_info)

    live_q = t2.query_rare_combo_price(
        league="Dawn of the Hunt",
        stat_filters=[{"id": "explicit.stat_1", "value": {"min": 3}}],
        rates=repo.get_currency_rates("Dawn of the Hunt"),
    )
    assert live_q is not None
    assert live_q["median_div"] == 2.5
    assert live_q["price_weight"] == 2.5


def test_sorted_weights_and_strong_node_combos() -> None:
    """Verify deterministic sorting of rare affix weights, 2-3 combo rules, and strong passive node clusters."""
    wm = EconomyWeightsManager()
    aff = wm.get_sorted_affix_weights(slot="Weapon 1")
    assert aff[0]["weight"] >= aff[-1]["weight"]
    combos = wm.get_sorted_combo_rules(slot="Weapon 1", stage="comfort")
    assert any(not c["allowed_in_stage"] for c in combos)

    # Tiny synthetic tree graph with 3 strong notables to test gear-compensation node combo ranking
    g = nx.Graph()
    g.add_edge(1, 2)
    g.add_edge(2, 3)
    g.add_edge(3, 4)

    class _DummyTree:
        graph = g
        nodes_by_id = {
            1: {"node_type": "notable", "name": "Arcane Surge", "ascendancy_name": "", "mods": ["25% increased Spell Damage", "20% increased Mana Regeneration Rate"]},
            2: {"node_type": "small", "name": "Spell Small", "ascendancy_name": "", "mods": ["10% increased Spell Damage"]},
            3: {"node_type": "notable", "name": "Storm Weaver", "ascendancy_name": "", "mods": ["30% increased Spell Critical Hit Chance", "+15% to all Elemental Resistances"]},
            4: {"node_type": "notable", "name": "Dead Minion", "ascendancy_name": "", "mods": ["Minions deal 25% increased Damage"]},
        }

    prof = DynamicBuildWeightProfile(
        archetype_signature="stormweaver:spark:crit:es",
        stat_weights={"spell damage": 3.2, "critical hit chance": 3.0, "mana regeneration": 2.0, "elemental resistances": 2.5},
        excluded_domains={"minion"},
    )
    ranked = prof.rank_strong_node_combos(_DummyTree(), allocated_ids=[], gear_pressure=["res", "mana"], limit=5)
    names = [n["name"] for n in ranked["top_strong_nodes"]]
    assert "Dead Minion" not in names
    assert len(ranked["top_node_combos"]) >= 1
    assert ranked["top_node_combos"][0]["compensates_gear"] is True


def test_gear_combo_record_and_stage_budget_targets() -> None:
    """Verify GearComboRecord text & user's stage budgets (10 / 25 / 150 Div) + Chaos Res policy."""
    b = BuildTargets.for_stage("budget")
    c = BuildTargets.for_stage("comfort")
    e = BuildTargets.for_stage("endgame")

    assert b.max_build_budget_divines == 10.0 and b.require_chaos_res is False
    assert c.max_build_budget_divines == 25.0 and c.require_chaos_res is False and c.target_chaos_res == 15.0
    assert e.max_build_budget_divines == 150.0 and e.require_chaos_res is True and e.min_chaos_res == 50.0

    rec = GearComboRecord(
        combo_id="rare_combo:weapon_1:abc123",
        item_kind="rare_combo",
        slot="Weapon 1",
        base_category="Attuned Wand",
        stage_preset="comfort",
        archetype="stormweaver_spark",
        affix_tags=["skill_levels_3", "speed"],
        mod_lines=["+3 to Level of all Spell Skills", "16% increased Cast Speed"],
        estimated_divines=1.2,
        price_weight=1.2,
        delta_dps_pct=18.5,
        value_per_divine=15.4,
    )
    txt = rec.to_embedding_text()
    assert "Attuned Wand" in txt and "1.200 Div" in txt


def test_split_fsm_unique_first_then_rare_and_mandatory_combo_pass(tmp_path: Path) -> None:
    """Verify FSM runs UNIQUE_GEAR -> RARE_GEAR, patches forbidden caster jackpot rare, and runs combo/price pass every iter."""
    db_path = tmp_path / "split_fsm.db"
    _seed_minimal_db(db_path)

    class _Sess:
        def __init__(self) -> None:
            self.session_id = "s1"
            self.name = "CasterSplitTest"
            self.xml = "<PathOfBuilding2/>"
            self.equipped: dict[str, dict[str, Any]] = {}
            self.scorecard: dict[str, Any] = {
                "character": {"level": 92, "class_name": "Sorceress", "ascendancy_name": "Stormweaver", "main_skill": "Spark", "active_buttons": 2, "unspent_passive_points": 0, "uses_weapon_swap": False},
                "offence": {"full_dps": 1_200_000.0, "combined_dps": 1_200_000.0, "speed": 3.0, "aoe_radius": 2.2},
                "defence": {
                    "life": 1800, "energy_shield": 4500, "life_regen": 80, "life_leech_rate": 0,
                    "armour": 0, "phys_dr": 0, "evasion": 1200, "evade_chance": 20, "deflect_chance": 0,
                    "block_chance": 0, "ward": 0, "total_ehp": 42_000.0,
                    "phys_max_hit": 12_000.0, "fire_max_hit": 40_000.0, "cold_max_hit": 40_000.0,
                    "lightning_max_hit": 40_000.0, "chaos_max_hit": 12_000.0,
                    "fire_res": 75, "cold_res": 75, "lightning_res": 75, "chaos_res": 10,
                },
                "resources": {
                    "mana": 1800, "mana_regen": 220, "mana_leech_rate": 0, "mana_cost": 40, "mana_cost_per_sec": 120,
                    "spirit": 130, "spirit_unreserved": 30, "move_speed_mod": 1.30,
                    "str": 60, "dex": 80, "int": 260, "req_str": 40, "req_dex": 60, "req_int": 200,
                },
                "unparsed_mod_count": 0,
            }

    class _Mgr:
        def __init__(self) -> None:
            self.settings = get_settings()
            self.settings.sqlite_path = db_path
            self.sess = _Sess()
            self.patch_log: list[list[dict[str, Any]]] = []

        def create(self, **kw: Any) -> _Sess:
            return self.sess

        def get(self, sid: str) -> _Sess:
            return self.sess

        def patch(self, sid: str, ops: list[dict[str, Any]], return_mode: str = "delta") -> dict[str, Any]:
            self.patch_log.append(ops)
            for op in ops:
                if op.get("op") == "equip_item":
                    slot = str(op.get("slot") or "")
                    if op.get("unique_name"):
                        self.sess.equipped[slot] = {
                            "slot": slot, "name": op["unique_name"], "rarity": "UNIQUE",
                            "is_obtainable": True, "explicit_mods": [],
                        }
                    else:
                        self.sess.equipped[slot] = {
                            "slot": slot, "name": op.get("item_name", slot), "rarity": op.get("rarity", "RARE"),
                            "quality": op.get("quality", 20), "runes": op.get("runes", ["Mind Rune"]),
                            "anoint": op.get("anoint", "Stormcharged" if slot == "Amulet" else ""),
                            "explicit_mods": list(op.get("mods") or []),
                        }
                        # Downgrading mirror wand slightly lowers DPS (controlled trade-off!) while staying above comfort floor
                        if slot == "Weapon 1":
                            mods = op.get("mods") or []
                            if any("+5 to Level" in m for m in mods):
                                self.sess.scorecard["offence"]["full_dps"] = 2_400_000.0
                                self.sess.scorecard["offence"]["combined_dps"] = 2_400_000.0
                            else:
                                self.sess.scorecard["offence"]["full_dps"] = 2_050_000.0
                                self.sess.scorecard["offence"]["combined_dps"] = 2_050_000.0
            return {"delta": {}}

        def validate_skills(self, sid: str) -> dict[str, Any]:
            return {"valid": True, "issue_count": 0, "issues": []}

        def extract_patterns(self, sid: str, include_allocated_ids: bool = False) -> dict[str, Any]:
            items = list(self.sess.equipped.values())
            uniques = [it for it in items if it.get("rarity") == "UNIQUE"]
            return {
                "items": items,
                "jewels": [],
                "uniques": uniques,
                "jewel_sockets_allocated": 0,
                "allocated_node_ids": [],
                "skills": [{"index": 1, "active": "Spark", "supports": [], "include_in_full_dps": True, "is_async_dps": False}],
            }

        def sweep(self, *a: Any, **kw: Any) -> dict[str, Any]:
            return {"ranked": []}

    bp = BuildBlueprint(
        name="Stormweaver_SplitTest",
        archetype="stormweaver_spell_spark",
        class_name="Sorceress",
        ascendancy_name="Stormweaver",
        level=92,
        unique_candidates=[
            {"op": "equip_item", "slot": "Helmet", "unique_name": "Atziri's Disdain"},
        ],
        gear_ops=[
            # Helmet rare should NOT overwrite Helmet unique equipped in Stage 4a!
            {"op": "equip_item", "slot": "Helmet", "base_name": "Gold Circlet", "item_name": "Fallback Helm", "mods": ["+60 to maximum Energy Shield"]},
            # Deliberately illegal comfort jackpot wand (+5 + 170% spell + 50% extra) to test auto-repair
            {
                "op": "equip_item",
                "slot": "Weapon 1",
                "base_name": "Attuned Wand",
                "item_name": "Illegal Comfort Jackpot Wand",
                "quality": 20,
                "runes": ["Mind Rune"],
                "mods": [
                    "+5 to Level of all Spell Skills",
                    "170% increased Spell Damage",
                    "Gain 50% of Damage as Extra Lightning Damage",
                    "20% increased Cast Speed",
                ],
            },
            {"op": "equip_item", "slot": "Amulet", "base_name": "Solar Amulet", "item_name": "Res Amulet", "anoint": "Stormcharged", "mods": ["+75 to maximum Life", "+12% to all Elemental Resistances"]},
            {"op": "equip_item", "slot": "Flask 1", "base_name": "Ultimate Life Flask", "rarity": "MAGIC", "mods": []},
            {"op": "equip_item", "slot": "Charm 1", "base_name": "Amethyst Charm", "rarity": "MAGIC", "mods": []},
        ],
    )

    mgr = _Mgr()
    targets = BuildTargets.for_stage("comfort", target_chaos_res=0.0)
    fsm = BuildStateMachine(mgr, db_path=db_path, max_iterations=6, max_backtracks_per_stage=3, stagnation_limit=2)  # type: ignore[arg-type]
    res = fsm.run(bp, targets=targets, persist_to_db=True, persist_to_qdrant=False)

    # 1. Verify forward stage order: UNIQUE_GEAR before RARE_GEAR
    stage_seq = [t.to_stage for t in res.transitions[:7]]
    assert stage_seq.index(BuildStage.UNIQUE_GEAR) < stage_seq.index(BuildStage.RARE_GEAR)

    # 2. Verify Atziri's Disdain remained equipped in Helmet (RARE_GEAR did NOT overwrite it)
    assert any(u.get("name") == "Atziri's Disdain" for u in res.final_evaluation.uniques_equipped)

    # 3. Verify illegal +5/170%/50% wand was replaced by a realistic comfort wand within 25 Div budget
    assert not res.final_evaluation.economy_audit["forbidden_combo_slots"]
    assert res.final_evaluation.estimated_total_divines <= 25.0
    assert res.final_evaluation.passed_hard_gates is True
    assert res.final_evaluation.cheap_combo_reward > 0.0

    # 4. Verify mandatory combo+price pass ran & report includes Economy section
    assert any(t.combo_pass_summary for t in res.transitions)
    assert "## Economy & Slot Price Breakdown" in res.report_markdown


def test_rare_time_decay_cache_and_anchor_market_multipliers(tmp_path: Path) -> None:
    """Verify stale rare cache decays smoothly instead of dropping, and slot market multipliers scale unseen combos."""
    import sqlite3
    from datetime import datetime, timedelta, timezone
    from poe2_workbench.economy import ItemEconomyValuator, RareMarketCalibrator, Trade2StatsCatalog

    db_path = tmp_path / "decay.db"
    _seed_minimal_db(db_path)
    repo = EconomyRepository(db_path)
    val = ItemEconomyValuator(db_path, repo=repo)

    # 1. Store a 96-hour-old ("expired") Trade2 combo cache -> must still return with 0.20 < freshness_weight < 0.70
    ckey = val.build_combo_key("Weapon 1", ["skill_levels_3", "speed"], "comfort", "TestLeague")
    repo.upsert_rare_combo_cache(
        combo_key=ckey, slot="Weapon 1", base_category="caster_weapon",
        affix_tags=["skill_levels_3", "speed"], tier_bucket="comfort", league="TestLeague",
        median_div=4.0, p25_div=3.2, scarcity_score=6.0, sample_count=8, source="trade2_live", ttl_hours=24,
    )
    old_ts = (datetime.now(timezone.utc) - timedelta(hours=96)).isoformat()
    con = sqlite3.connect(str(db_path))
    con.execute("UPDATE rare_combo_prices SET fetched_at = ?, expires_at = ? WHERE combo_key = ?", (old_ts, old_ts, ckey))
    con.commit()
    con.close()

    cached = repo.get_rare_combo_cache(ckey, allow_stale=True)
    assert cached is not None
    assert cached["is_stale"] is True
    assert 0.20 <= cached["freshness_weight"] <= 0.50

    wand = {
        "slot": "Weapon 1", "name": "Stale Cached Wand", "rarity": "RARE",
        "explicit_mods": ["+3 to Level of all Spell Skills", "78% increased Spell Damage", "16% increased Cast Speed"],
    }
    res_decayed = val.valuate_rare_item(wand, stage="comfort", league="TestLeague", allow_qdrant_similar=False)
    assert res_decayed.price_source == "sqlite_cache:trade2_live_decayed"
    # Blended between cached 4.0 Div and lower analytical estimate
    assert 1.5 < res_decayed.estimated_divines < 4.0

    # 2. Calibrated slot_market_mult scales ANY unseen combo in that slot category (including 1H vs 2H melee separation!)
    from poe2_workbench.economy.rare_calibrator import classify_slot_category, load_market_anchors

    assert classify_slot_category("Weapon 1", [], ["150% increased Physical Damage", "+5 to Level of all Melee Skills"], base_name="Cultist Greathammer") == "melee_2h"
    assert classify_slot_category("Weapon 1", [], ["130% increased Physical Damage", "+3 to Level of all Melee Skills"], base_name="Expert Warpick") == "melee_1h"
    assert classify_slot_category("Weapon 1", [], ["140% increased Physical Damage"], base_name="Aegis Quarterstaff") == "quarterstaff"
    yaml_anchors, refresh_h, batch_sz = load_market_anchors()
    assert len(yaml_anchors) >= 20 and refresh_h == 12.0 and batch_sz >= 6

    unseen_cold_wand = {
        "slot": "Weapon 1", "name": "Unseen Cold Caster Wand", "base_name": "Attuned Wand", "rarity": "RARE",
        "explicit_mods": ["+3 to Level of all Cold Skills", "82% increased Cold Damage", "22% increased Spell Critical Hit Chance"],
    }
    base_est = val.valuate_rare_item(unseen_cold_wand, stage="comfort", league="TestLeague", allow_qdrant_similar=False)
    repo.save_slot_market_multipliers("TestLeague", {"caster_1h": 2.0}, divine_to_exalt=250.0)
    cal_est = val.valuate_rare_item(unseen_cold_wand, stage="comfort", league="TestLeague", allow_qdrant_similar=False)
    assert cal_est.price_source == "anchor_calibrated"
    assert abs((cal_est.estimated_divines / base_est.estimated_divines) - 2.0) < 0.05

    # 3. Verify Trade2StatsCatalog normalizes & resolves stat IDs from disk cache
    stats_file = tmp_path / "stats.json"
    stats_file.write_text(
        json.dumps(
            {
                "fetched_at": datetime.now(timezone.utc).isoformat(),
                "explicit_by_text": {
                    "# to level of all spell skills": "explicit.stat_111",
                    "#% increased spell damage": "explicit.stat_222",
                },
            }
        ),
        encoding="utf-8",
    )
    sc = Trade2StatsCatalog(cache_path=stats_file)
    sc.load({})
    assert sc.resolve_stat_id("+3 to Level of all Spell Skills") == "explicit.stat_111"
    assert sc.resolve_stat_id("95% increased Spell Damage") == "explicit.stat_222"

