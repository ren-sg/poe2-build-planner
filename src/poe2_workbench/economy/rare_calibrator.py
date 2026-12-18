"""Trade2 stat-ID cache and Market Anchor calibrator for rare 2-3 affix combinations.

Instead of attempting to cache millions of exact rare items, this module calibrates
~6-8 representative Market Anchors per slot category (`caster_weapon`, `attack_weapon`,
`amulet`, `boots`, `armour`) via guarded GGG Trade2 queries, computes live
`slot_market_mult = live_median / analytical_estimate`, and persists anchors into:
  1. SQLite `rare_combo_prices` (with smooth exponential time-decay, never hard-dropped)
  2. SQLite `economy_weights` (`rare_slot_market_multipliers`)
  3. Qdrant `poe2_gear_combos` (for semantic similarity across unseen affix combinations)
"""

from __future__ import annotations

import hashlib
import json
import re
import statistics
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
import yaml

from poe2_workbench.config import Settings, get_settings
from poe2_workbench.economy.models import CurrencyRates
from poe2_workbench.economy.providers import Trade2LiveProvider
from poe2_workbench.economy.store import EconomyRepository
from poe2_workbench.search.collections import GearComboRecord, QdrantKnowledgeStore

_NUM_RE = re.compile(r"\d+(?:\.\d+)?")


@dataclass(frozen=True)
class RareMarketAnchor:
    """Canonical rare market anchor (supports Trade2 equipment_filters + explicit stat_queries)."""

    anchor_id: str
    slot: str
    slot_category: str
    trade2_category: str
    stage: str
    label: str
    affix_tags: tuple[str, ...]
    stat_queries: tuple[tuple[str, float | None], ...] = ()
    sample_mods: tuple[str, ...] = ()
    equipment_filters: dict[str, Any] = field(default_factory=dict)


def load_market_anchors(anchors_path: Path | None = None) -> tuple[list[RareMarketAnchor], float, int]:
    """Load editable market anchors, refresh_hours, and default_batch_size from YAML (with code fallback)."""
    path = anchors_path or Path("config/economy_anchors.yaml")
    candidates = [path]
    if not path.is_absolute():
        candidates.append(Path(__file__).resolve().parents[3] / path)
    for cand in candidates:
        if cand.is_file():
            try:
                raw = yaml.safe_load(cand.read_text(encoding="utf-8")) or {}
                refresh_h = float(raw.get("refresh_hours", 12.0) or 12.0)
                batch_sz = int(raw.get("default_batch_size", 8) or 8)
                loaded: list[RareMarketAnchor] = []
                for entry in (raw.get("anchors") or []):
                    if not isinstance(entry, dict) or not entry.get("anchor_id"):
                        continue
                    sq = tuple(
                        (str(q[0]), float(q[1]) if len(q) > 1 and q[1] is not None else None)
                        for q in (entry.get("stat_queries") or [])
                        if isinstance(q, (list, tuple)) and q
                    )
                    loaded.append(
                        RareMarketAnchor(
                            anchor_id=str(entry["anchor_id"]),
                            slot=str(entry.get("slot") or "Weapon 1"),
                            slot_category=str(entry.get("slot_category") or "armour"),
                            trade2_category=str(entry.get("trade2_category") or ""),
                            stage=str(entry.get("stage") or "comfort"),
                            label=str(entry.get("label") or entry["anchor_id"]),
                            affix_tags=tuple(str(t) for t in (entry.get("affix_tags") or [])),
                            stat_queries=sq,
                            sample_mods=tuple(str(m) for m in (entry.get("sample_mods") or [])),
                            equipment_filters=dict(entry.get("equipment_filters") or {}),
                        )
                    )
                if loaded:
                    return loaded, refresh_h, batch_sz
            except Exception:
                break
    return list(DEFAULT_MARKET_ANCHORS), 12.0, 8


DEFAULT_MARKET_ANCHORS: tuple[RareMarketAnchor, ...] = (
    # 1-2. Caster Weapon (comfort + endgame 2-point calibration — current PoE2 uses `% more Spell Damage` on wands!)
    RareMarketAnchor(
        anchor_id="anchor_caster_weapon_comfort",
        slot="Weapon 1",
        slot_category="caster_weapon",
        trade2_category="weapon.wand",
        stage="comfort",
        label="Caster Wand +3 Ele Spell Skills + 25%+ more Spell Dmg",
        affix_tags=("skill_levels_3", "speed"),
        stat_queries=(
            ("# to level of all lightning spell skills", 3.0),
            ("explicit.stat_586295982", 25.0),
        ),
        sample_mods=("+3 to Level of all Lightning Spell Skills", "28% more Spell Damage", "16% increased Cast Speed"),
    ),
    RareMarketAnchor(
        anchor_id="anchor_caster_weapon_endgame",
        slot="Weapon 1",
        slot_category="caster_weapon",
        trade2_category="weapon.wand",
        stage="endgame",
        label="Caster Wand +4 Ele Spell Skills + 35%+ more Spell Dmg + Extra",
        affix_tags=("skill_levels_4", "high_spell_dmg", "gain_extra_dmg"),
        stat_queries=(
            ("# to level of all lightning spell skills", 4.0),
            ("explicit.stat_586295982", 35.0),
            ("gain #% of damage as extra lightning damage", 20.0),
        ),
        sample_mods=("+4 to Level of all Lightning Spell Skills", "40% more Spell Damage", "Gain 24% of Damage as Extra Lightning Damage"),
    ),
    # 3-4. Attack Weapon (comfort Quarterstaff + endgame Bow)
    RareMarketAnchor(
        anchor_id="anchor_attack_weapon_comfort",
        slot="Weapon 1",
        slot_category="attack_weapon",
        trade2_category="weapon.warstaff",
        stage="comfort",
        label="Attack Quarterstaff 130%+ Phys + Local AS + Crit",
        affix_tags=("speed", "crit_chance"),
        stat_queries=(
            ("#% increased physical damage", 130.0),
            ("#% increased attack speed (local)", 14.0),
            ("#% to critical hit chance", 2.0),
        ),
        sample_mods=("135% increased Physical Damage", "16% increased Attack Speed", "+2.5% to Critical Hit Chance"),
    ),
    RareMarketAnchor(
        anchor_id="anchor_attack_weapon_endgame",
        slot="Weapon 1",
        slot_category="attack_weapon",
        trade2_category="weapon.bow",
        stage="endgame",
        label="Endgame Bow 145%+ Phys + +3 Projectile Skills",
        affix_tags=("high_inc_phys", "skill_levels_3"),
        stat_queries=(
            ("#% increased physical damage", 145.0),
            ("# to level of all projectile skills", 3.0),
        ),
        sample_mods=("150% increased Physical Damage", "+3 to Level of all Projectile Skills", "16% increased Attack Speed"),
    ),
    # 5. Minion Sceptre
    RareMarketAnchor(
        anchor_id="anchor_minion_sceptre_endgame",
        slot="Weapon 1",
        slot_category="minion_sceptre",
        trade2_category="weapon.sceptre",
        stage="endgame",
        label="Minion Sceptre +4 Minion Skills + 30%+ Spirit",
        affix_tags=("skill_levels_4", "spirit_high"),
        stat_queries=(
            ("# to level of all minion skills", 4.0),
            ("#% increased spirit", 30.0),
        ),
        sample_mods=("+4 to Level of all Minion Skills", "35% increased Spirit", "+90 to maximum Mana"),
    ),
    # 6-7. Offhand DPS (Focus + Quiver)
    RareMarketAnchor(
        anchor_id="anchor_offhand_focus_comfort",
        slot="Weapon 2",
        slot_category="offhand_focus",
        trade2_category="armour.focus",
        stage="comfort",
        label="Caster Focus +2 Spell Skills + 40%+ Spell/ES",
        affix_tags=("skill_levels_2", "high_es"),
        stat_queries=(
            ("# to level of all spell skills", 2.0),
            ("#% increased energy shield", 60.0),
        ),
        sample_mods=("+2 to Level of all Spell Skills", "75% increased Energy Shield", "+65 to maximum Energy Shield"),
    ),
    RareMarketAnchor(
        anchor_id="anchor_offhand_quiver_endgame",
        slot="Weapon 2",
        slot_category="offhand_quiver",
        trade2_category="armour.quiver",
        stage="endgame",
        label="DPS Quiver +2 Projectile Skills + AS + Crit",
        affix_tags=("skill_levels_2", "speed", "crit_chance"),
        stat_queries=(
            ("# to level of all projectile skills", 2.0),
            ("#% increased attack speed", 10.0),
            ("#% increased critical hit chance", 20.0),
        ),
        sample_mods=("+2 to Level of all Projectile Skills", "12% increased Attack Speed", "24% increased Critical Hit Chance"),
    ),
    # 8-9. Amulet (comfort + endgame)
    RareMarketAnchor(
        anchor_id="anchor_amulet_comfort",
        slot="Amulet",
        slot_category="amulet",
        trade2_category="accessory.amulet",
        stage="comfort",
        label="Comfort Amulet +35 Spirit + 75+ Life",
        affix_tags=("spirit_high", "high_life"),
        stat_queries=(
            ("# to spirit", 35.0),
            ("# to maximum life", 75.0),
        ),
        sample_mods=("+38 to Spirit", "+85 to maximum Life", "+12% to all Elemental Resistances"),
    ),
    RareMarketAnchor(
        anchor_id="anchor_amulet_endgame",
        slot="Amulet",
        slot_category="amulet",
        trade2_category="accessory.amulet",
        stage="endgame",
        label="Endgame Amulet +30 Spirit + +2 Spell Skills",
        affix_tags=("spirit_high", "skill_levels_2"),
        stat_queries=(
            ("# to spirit", 30.0),
            ("# to level of all spell skills", 2.0),
        ),
        sample_mods=("+34 to Spirit", "+2 to Level of all Spell Skills", "+75 to maximum Life"),
    ),
    # 10-11. Ring (comfort + endgame)
    RareMarketAnchor(
        anchor_id="anchor_ring_comfort",
        slot="Ring 1",
        slot_category="ring",
        trade2_category="accessory.ring",
        stage="comfort",
        label="Comfort Ring 75+ Life + Dual 30% Ele Res",
        affix_tags=("high_life",),
        stat_queries=(
            ("# to maximum life", 75.0),
            ("#% to fire resistance", 30.0),
            ("#% to cold resistance", 30.0),
        ),
        sample_mods=("+80 to maximum Life", "+32% to Fire Resistance", "+32% to Cold Resistance"),
    ),
    RareMarketAnchor(
        anchor_id="anchor_ring_endgame",
        slot="Ring 1",
        slot_category="ring",
        trade2_category="accessory.ring",
        stage="endgame",
        label="Endgame Ring 85+ Life + 22%+ Chaos Res + 80+ Mana",
        affix_tags=("high_life", "chaos_res_high"),
        stat_queries=(
            ("# to maximum life", 85.0),
            ("#% to chaos resistance", 22.0),
            ("# to maximum mana", 80.0),
        ),
        sample_mods=("+90 to maximum Life", "+24% to Chaos Resistance", "+88 to maximum Mana"),
    ),
    # 12. Gloves
    RareMarketAnchor(
        anchor_id="anchor_gloves_endgame",
        slot="Gloves",
        slot_category="gloves",
        trade2_category="armour.gloves",
        stage="endgame",
        label="DPS Gloves +2 Melee Skills + 10%+ AS + 75+ Life",
        affix_tags=("skill_levels_2", "speed", "high_life"),
        stat_queries=(
            ("# to level of all melee skills", 2.0),
            ("#% increased attack speed", 10.0),
            ("# to maximum life", 75.0),
        ),
        sample_mods=("+2 to Level of all Melee Skills", "12% increased Attack Speed", "+82 to maximum Life"),
    ),
    # 13-14. Boots (comfort 30% MS + endgame 35% MS)
    RareMarketAnchor(
        anchor_id="anchor_boots_comfort",
        slot="Boots",
        slot_category="boots",
        trade2_category="armour.boots",
        stage="comfort",
        label="Comfort Boots 30% MS + 80+ Life + 30% Ele Res",
        affix_tags=("move_speed_30", "high_life"),
        stat_queries=(
            ("#% increased movement speed", 30.0),
            ("# to maximum life", 80.0),
            ("#% to fire resistance", 30.0),
        ),
        sample_mods=("30% increased Movement Speed", "+85 to maximum Life", "+32% to Fire Resistance"),
    ),
    RareMarketAnchor(
        anchor_id="anchor_boots_endgame",
        slot="Boots",
        slot_category="boots",
        trade2_category="armour.boots",
        stage="endgame",
        label="Endgame Boots 35% MS + 20%+ Chaos Res + 85+ Life",
        affix_tags=("move_speed_35", "chaos_res_high", "high_life"),
        stat_queries=(
            ("#% increased movement speed", 35.0),
            ("#% to chaos resistance", 20.0),
            ("# to maximum life", 85.0),
        ),
        sample_mods=("35% increased Movement Speed", "+22% to Chaos Resistance", "+95 to maximum Life"),
    ),
    # 15. Armour (Body / Helmet)
    RareMarketAnchor(
        anchor_id="anchor_armour_endgame",
        slot="Body Armour",
        slot_category="armour",
        trade2_category="armour.chest",
        stage="endgame",
        label="Endgame Body Armour 100+ Life + 90%+ ES + 20%+ Chaos Res",
        affix_tags=("high_es", "high_life", "chaos_res_high"),
        stat_queries=(
            ("# to maximum life", 100.0),
            ("#% increased energy shield", 90.0),
            ("#% to chaos resistance", 20.0),
        ),
        sample_mods=("+105 to maximum Life", "95% increased Energy Shield", "+22% to Chaos Resistance"),
    ),
    # 16. Rare Jewel
    RareMarketAnchor(
        anchor_id="anchor_jewel_endgame",
        slot="Jewel:1",
        slot_category="jewel",
        trade2_category="jewel",
        stage="endgame",
        label="Endgame Jewel 12%+ Max ES + 15%+ Crit Multi",
        affix_tags=("high_es", "crit_multi"),
        stat_queries=(
            ("#% increased maximum energy shield", 12.0),
            ("#% increased critical damage bonus", 15.0),
        ),
        sample_mods=("14% increased maximum Energy Shield", "18% increased Critical Damage Bonus"),
    ),
)


def classify_slot_category(
    slot: str,
    affix_tags: list[str] | tuple[str, ...],
    explicits: list[str] | None = None,
    base_name: str = "",
) -> str:
    """Map any item slot + base + mods into one of the granular calibrated PoE2 rare market categories."""
    sl = slot.strip().lower()
    bn = base_name.strip().lower()
    blob = " ".join(explicits or []).lower()
    tags_s = set(affix_tags)

    if sl.startswith("jewel") or "jewel" in sl:
        return "jewel"
    if sl == "amulet":
        return "amulet"
    if sl.startswith("ring") or sl == "belt":
        return "ring"
    if sl == "gloves":
        return "gloves"
    if sl == "boots":
        return "boots"
    if sl == "weapon 2":
        if "quiver" in bn or "bow" in blob or "projectile" in blob:
            return "offhand_quiver"
        if "focus" in bn or "spell" in blob or "energy shield" in blob:
            return "offhand_focus"
        return "armour"
    if sl.startswith("weapon"):
        if "sceptre" in bn or "minion" in blob:
            return "minion_sceptre"
        if "bow" in bn or "crossbow" in bn or "projectile skills" in blob:
            return "ranged_weapon"
        if "quarterstaff" in bn or "warstaff" in bn:
            return "quarterstaff"
        if "wand" in bn:
            return "caster_1h"
        if "staff" in bn and any(k in blob for k in ("spell", "cast speed", "as extra")):
            return "caster_2h"
        if (tags_s & {"high_spell_dmg", "gain_extra_dmg", "skill_levels_5plus", "skill_levels_4", "skill_levels_3"}) and any(
            k in blob for k in ("spell damage", "spell skills", "cast speed", "as extra")
        ):
            return "caster_1h"
        # Distinguish 2H Melee (Maul, Greathammer, Two-Hand Mace/Axe/Sword, +5/+6/+7 Melee) vs 1H Melee
        if any(k in bn for k in ("greathammer", "maul", "greatmace", "two hand", "two-hand", "greatsword", "greataxe", "sledgehammer", "warhammer", "cultist")) or any(
            k in blob for k in ("+5 to level of all melee", "+6 to level of all melee", "+7 to level of all melee")
        ):
            return "melee_2h"
        return "melee_1h"
    return "armour"


class Trade2StatsCatalog:
    """7-day local disk cache for official GGG `/api/trade2/data/stats` with stale offline fallback."""

    STATS_URL = "https://www.pathofexile.com/api/trade2/data/stats"

    def __init__(
        self,
        cache_path: Path | None = None,
        *,
        settings: Settings | None = None,
        ttl_days: int = 7,
    ) -> None:
        self.settings = settings or get_settings()
        self.cache_path = cache_path or (self.settings.sqlite_path.parent / "trade2_stats_cache.json")
        self.ttl_days = ttl_days
        self._explicit_by_text: dict[str, str] = {}

    @staticmethod
    def _norm(text: str) -> str:
        s = _NUM_RE.sub("#", text.strip().lower())
        s = re.sub(r"\+#", "#", s)
        return re.sub(r"\s+", " ", s).strip()

    def load(
        self,
        headers: dict[str, str],
        *,
        force_refresh: bool = False,
        client: httpx.Client | None = None,
    ) -> dict[str, str]:
        if self._explicit_by_text and not force_refresh:
            return self._explicit_by_text

        cached_payload: dict[str, Any] | None = None
        cache_fresh = False
        if self.cache_path.is_file():
            try:
                cached_payload = json.loads(self.cache_path.read_text(encoding="utf-8"))
                ts = str(cached_payload.get("fetched_at") or "")
                if ts:
                    age = datetime.now(timezone.utc) - datetime.fromisoformat(ts)
                    cache_fresh = age < timedelta(days=self.ttl_days)
            except Exception:
                cached_payload = None

        if cached_payload and cache_fresh and not force_refresh:
            self._explicit_by_text = dict(cached_payload.get("explicit_by_text") or {})
            return self._explicit_by_text

        # Refresh from official Trade2 stats endpoint (1 call per week)
        owns = client is None
        cli = client or httpx.Client(timeout=12.0, follow_redirects=True)
        try:
            resp = cli.get(self.STATS_URL, headers=headers)
            if resp.status_code == 200:
                raw = resp.json()
                mapping: dict[str, str] = {}
                for group in (raw.get("result") or []):
                    if not isinstance(group, dict):
                        continue
                    g_label = str(group.get("label") or "").lower()
                    if g_label not in {"explicit", "pseudo"}:
                        continue
                    for ent in (group.get("entries") or []):
                        if not isinstance(ent, dict):
                            continue
                        sid = str(ent.get("id") or "")
                        txt = self._norm(str(ent.get("text") or ""))
                        if sid and txt:
                            # Keep FIRST explicit.* entry when duplicate texts exist (e.g. `# to Spirit`)
                            if txt not in mapping or (not mapping[txt].startswith("explicit.") and sid.startswith("explicit.")):
                                mapping[txt] = sid
                if mapping:
                    self._explicit_by_text = mapping
                    self.cache_path.parent.mkdir(parents=True, exist_ok=True)
                    self.cache_path.write_text(
                        json.dumps(
                            {"fetched_at": datetime.now(timezone.utc).isoformat(), "explicit_by_text": mapping},
                            ensure_ascii=False,
                        ),
                        encoding="utf-8",
                    )
                    return self._explicit_by_text
        except Exception:
            pass
        finally:
            if owns:
                cli.close()

        # Graceful stale-while-revalidate fallback if offline!
        if cached_payload:
            self._explicit_by_text = dict(cached_payload.get("explicit_by_text") or {})
        return self._explicit_by_text

    def resolve_stat_id(self, pattern: str) -> str | None:
        raw = pattern.strip()
        if raw.startswith(("explicit.", "pseudo.", "implicit.", "enchant.")):
            return raw
        key = self._norm(raw)
        if key in self._explicit_by_text:
            return self._explicit_by_text[key]
        # Substring fallback for slight wording variations (e.g. local vs global)
        for txt, sid in self._explicit_by_text.items():
            if key in txt and sid.startswith("explicit."):
                return sid
        return None


class RareMarketCalibrator:
    """Calibrates slot-category market multipliers & anchor caches using guarded GGG Trade2 queries."""

    def __init__(
        self,
        repo: EconomyRepository,
        *,
        settings: Settings | None = None,
        trade2_provider: Trade2LiveProvider | None = None,
        stats_catalog: Trade2StatsCatalog | None = None,
        knowledge_store: QdrantKnowledgeStore | None = None,
    ) -> None:
        self.repo = repo
        self.settings = settings or repo.settings
        self.trade2 = trade2_provider or Trade2LiveProvider(repo.governor, repo.weights, settings=self.settings)
        self.stats_catalog = stats_catalog or Trade2StatsCatalog(settings=self.settings)
        self.knowledge_store = knowledge_store

    def build_stat_filters_from_mods(
        self,
        mod_lines: list[str],
        *,
        max_filters: int = 3,
    ) -> list[dict[str, Any]]:
        """Translate up to 3 PoE2 rare explicit mod lines into official Trade2 `stat_filters`."""
        self.stats_catalog.load(self.trade2._build_headers())
        filters: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        for line in mod_lines:
            sid = self.stats_catalog.resolve_stat_id(line)
            if not sid or sid in seen_ids:
                continue
            nums = [float(x) for x in _NUM_RE.findall(line)]
            entry: dict[str, Any] = {"id": sid}
            if nums:
                # Use 88% of rolled value as minimum filter so search finds realistic comparable listings
                min_v = round(min(nums) * 0.88, 1) if len(nums) == 1 else round(sum(nums) / len(nums) * 0.88, 1)
                if min_v > 0:
                    entry["value"] = {"min": int(min_v) if min_v >= 10 else min_v}
            filters.append(entry)
            seen_ids.add(sid)
            if len(filters) >= max_filters:
                break
        return filters

    def calibrate_anchors(
        self,
        *,
        league: str | None = None,
        max_anchors: int | None = None,
        anchors: list[RareMarketAnchor] | tuple[RareMarketAnchor, ...] | None = None,
        categories: list[str] | None = None,
        calibrate_all: bool = False,
        persist_to_qdrant: bool = True,
        force_refresh_stats: bool = False,
        skip_fresh_hours: float | None = None,
    ) -> dict[str, Any]:
        """Query stale canonical rare anchors from YAML on Trade2 (equipment_filters + stat_queries).

        - Default: safe quick batch (`default_batch_size=8` stale anchors, skipping fresh < `refresh_hours=12h`).
        - With `calibrate_all=True`: respects Trade2 `X-Rate-Limit-Account` cooldowns by waiting cleanly
          between short windows so all 24 anchors calibrate with zero 429 risk.
        """
        rates = self.repo.get_currency_rates(league)
        eff_league = league if (league and league != "auto") else rates.league
        auth = self.trade2.auth_configured()
        if self.settings.trade2_live_mode == "off":
            return {"calibrated": 0, "skipped_reason": "trade2_live_mode=off", "league": eff_league, "auth": auth}

        yaml_anchors, default_refresh_h, default_batch = load_market_anchors(self.settings.economy_anchors_path)
        anchor_list = list(anchors) if anchors is not None else yaml_anchors
        if categories:
            cat_set = {c.strip().lower() for c in categories if c.strip()}
            anchor_list = [a for a in anchor_list if a.slot_category.lower() in cat_set]

        eff_refresh_h = default_refresh_h if skip_fresh_hours is None else float(skip_fresh_hours)
        eff_max = len(anchor_list) if calibrate_all else int(max_anchors or default_batch)

        stats_map = self.stats_catalog.load(self.trade2._build_headers(), force_refresh=force_refresh_stats)
        if not stats_map:
            return {"calibrated": 0, "skipped_reason": "trade2_stats_unavailable", "league": eff_league, "auth": auth}

        from poe2_workbench.economy.valuator import ItemEconomyValuator

        valuator = ItemEconomyValuator(self.repo.db_path, settings=self.settings, weights=self.repo.weights, repo=self.repo)
        # Allow 2 requests (search + fetch) per anchor under RateLimitGovernor
        max_reqs = max(2, eff_max * 2)
        ratios_by_cat: dict[str, list[float]] = {}
        anchor_results: list[dict[str, Any]] = []
        queried = 0

        for anc in anchor_list:
            if queried >= eff_max:
                break
            combo_key = valuator.build_combo_key(anc.slot, list(anc.affix_tags), anc.stage, eff_league)
            if eff_refresh_h > 0:
                existing_c = self.repo.get_rare_combo_cache(combo_key, allow_stale=True)
                if (
                    existing_c is not None
                    and existing_c.get("source") == "trade2_live"
                    and float(existing_c.get("age_hours", 999.0)) < eff_refresh_h
                ):
                    anchor_results.append(
                        {
                            "anchor": anc.anchor_id,
                            "slot_category": anc.slot_category,
                            "status": f"fresh_cached ({existing_c['age_hours']}h)",
                            "live_median_div": existing_c["median_div"],
                        }
                    )
                    continue

            dec = self.repo.governor.can_request("trade2", max_run_queries=max_reqs)
            if not dec.allowed:
                if calibrate_all and 0 < dec.wait_seconds <= 70.0 and "auth_expired" not in dec.reason:
                    time.sleep(dec.wait_seconds + 1.0)
                    dec = self.repo.governor.can_request("trade2", max_run_queries=max_reqs)
                if not dec.allowed:
                    anchor_results.append({"anchor": anc.anchor_id, "status": f"stopped:{dec.reason}"})
                    break

            stat_filters: list[dict[str, Any]] = []
            for pat, min_v in anc.stat_queries:
                sid = self.stats_catalog.resolve_stat_id(pat)
                if sid:
                    flt: dict[str, Any] = {"id": sid}
                    if min_v is not None:
                        flt["value"] = {"min": min_v}
                    stat_filters.append(flt)
            if not stat_filters and not anc.equipment_filters:
                anchor_results.append({"anchor": anc.anchor_id, "status": "no_stat_or_equip_filter"})
                continue

            queried += 1
            live = self.trade2.query_rare_combo_price(
                league=eff_league,
                stat_filters=stat_filters,
                rates=rates,
                category_filter=anc.trade2_category,
                equipment_filters=anc.equipment_filters or None,
                max_run_queries=max_reqs,
            )
            if not live:
                anchor_results.append({"anchor": anc.anchor_id, "status": "no_listings_or_rate_limited"})
                continue

            # Compare live median against raw uncalibrated analytical estimate
            raw_est = valuator.valuate_rare_item(
                {"slot": anc.slot, "name": anc.label, "rarity": "RARE", "explicit_mods": list(anc.sample_mods)},
                stage=anc.stage,
                league=eff_league,
                allow_qdrant_similar=False,
                use_market_multipliers=False,
                allow_cache=False,
            )
            ratio = float(live["median_div"]) / max(raw_est.estimated_divines, 0.15)
            clamped_ratio = round(max(0.35, min(4.0, ratio)), 3)
            ratios_by_cat.setdefault(anc.slot_category, []).append(clamped_ratio)
            ratios_by_cat.setdefault(f"{anc.slot_category}:{anc.stage}", []).append(clamped_ratio)

            combo_key = valuator.build_combo_key(anc.slot, list(anc.affix_tags), anc.stage, eff_league)
            self.repo.upsert_rare_combo_cache(
                combo_key=combo_key,
                slot=anc.slot,
                base_category=anc.slot_category,
                affix_tags=list(anc.affix_tags),
                tier_bucket=anc.stage,
                league=eff_league,
                median_div=float(live["median_div"]),
                p25_div=float(live["p25_div"]),
                scarcity_score=raw_est.scarcity_score,
                sample_count=int(live["sample_count"]),
                source="trade2_live",
                ttl_hours=72,
            )

            if persist_to_qdrant and self.knowledge_store is not None:
                try:
                    cid = f"anchor:{anc.anchor_id}:{hashlib.sha1(eff_league.encode()).hexdigest()[:6]}"
                    self.knowledge_store.upsert_gear_combo(
                        GearComboRecord(
                            combo_id=cid,
                            item_kind="rare_combo",
                            slot=anc.slot,
                            base_category=anc.slot_category,
                            stage_preset=anc.stage,
                            archetype="market_anchor",
                            league=eff_league,
                            affix_tags=list(anc.affix_tags),
                            mod_lines=list(anc.sample_mods),
                            estimated_divines=float(live["median_div"]),
                            price_weight=float(live["price_weight"]),
                            price_source="trade2_live",
                            notes=f"Calibrated market anchor ({anc.label}, ratio={clamped_ratio}x, n={live['sample_count']})",
                        )
                    )
                except Exception:
                    pass

            anchor_results.append(
                {
                    "anchor": anc.anchor_id,
                    "slot_category": anc.slot_category,
                    "status": "ok",
                    "live_median_div": live["median_div"],
                    "live_p25_div": live["p25_div"],
                    "analytical_div": round(raw_est.estimated_divines, 3),
                    "market_ratio": clamped_ratio,
                    "samples": live["sample_count"],
                }
            )

        # Merge newly calibrated slot multipliers with any existing ones in SQLite
        existing_mults = self.repo.get_slot_market_multipliers(eff_league, apply_decay=False).get("multipliers", {})
        updated_mults = dict(existing_mults)
        for cat, rlist in ratios_by_cat.items():
            updated_mults[cat] = round(float(statistics.median(rlist)), 3)
        if updated_mults:
            self.repo.save_slot_market_multipliers(eff_league, updated_mults, rates.per_divine.get("Exalted Orb", 180.0))

        return {
            "league": eff_league,
            "calibrated": sum(1 for r in anchor_results if r.get("status") == "ok"),
            "slot_market_multipliers": updated_mults,
            "anchors": anchor_results,
            "auth": auth,
            "rate_limit_state": self.repo.governor.get_status("trade2"),
        }
