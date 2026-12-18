"""SQLite repository for PoE2 currency rates, unique price lists, price history, and rare combo cache."""

from __future__ import annotations

import json
import math
import sqlite3
import statistics
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from poe2_workbench.config import Settings, get_settings
from poe2_workbench.db.schema import WorkbenchDatabase
from poe2_workbench.economy.models import CurrencyRates, UniquePriceEntry
from poe2_workbench.economy.providers import Poe2ScoutProvider, PoeNinjaEconomyProvider
from poe2_workbench.economy.rate_limiter import RateLimitGovernor
from poe2_workbench.economy.weights import EconomyWeightsManager


class EconomyRepository:
    """Manages SQLite persistence for live/cached prices, multi-currency rates, history, and manual overrides."""

    def __init__(
        self,
        db_path: Path | None = None,
        *,
        settings: Settings | None = None,
        weights: EconomyWeightsManager | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.db_path = db_path or self.settings.sqlite_path
        self.weights = weights or EconomyWeightsManager(self.db_path, self.settings.economy_weights_path)
        self.governor = RateLimitGovernor(self.db_path)

    def _ensure(self) -> WorkbenchDatabase:
        db = WorkbenchDatabase(self.db_path)
        db.ensure_schema()
        return db

    def _entity_unique_lookup(self) -> dict[str, tuple[str, str, str]]:
        """Map lower-cased obtainable unique names from SQLite `entities` -> (entity_id, original_name, slot)."""
        if not self.db_path.is_file():
            return {}
        con = sqlite3.connect(str(self.db_path))
        rows = con.execute(
            "SELECT id, name, slot FROM entities WHERE entity_type = 'unique' AND is_obtainable = 1"
        ).fetchall()
        con.close()
        return {str(r[1]).strip().lower(): (str(r[0]), str(r[1]).strip(), str(r[2] or "")) for r in rows}

    def save_currency_rates(self, rates: CurrencyRates) -> int:
        db = self._ensure()
        now = rates.updated_at or datetime.now(timezone.utc).isoformat()
        ex_per_div = rates.per_divine.get("Exalted Orb", 180.0)
        ch_per_div = rates.per_divine.get("Chaos Orb", 45.0)
        count = 0
        with db as con:
            for cname, units_per_div in rates.per_divine.items():
                if units_per_div <= 0:
                    continue
                div_val = 1.0 / units_per_div
                con.execute(
                    """
                    INSERT OR REPLACE INTO currency_rates
                        (currency_name, league, divine_value, exalt_value, chaos_value, price_weight, source, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        cname,
                        rates.league,
                        round(div_val, 6),
                        round(div_val * ex_per_div, 4),
                        round(div_val * ch_per_div, 4),
                        self.weights.divines_to_price_weight(div_val),
                        rates.source,
                        now,
                    ),
                )
                count += 1
        return count

    def get_currency_rates(self, league: str | None = None) -> CurrencyRates:
        now = datetime.now(timezone.utc).isoformat()
        defaults = self.weights.default_currency_rates()
        if not self.db_path.is_file():
            return CurrencyRates(league=league or "Standard", per_divine=defaults, source="baseline", updated_at=now)
        try:
            con = sqlite3.connect(str(self.db_path))
            con.row_factory = sqlite3.Row
            if league and league != "auto":
                rows = con.execute("SELECT * FROM currency_rates WHERE lower(league) = lower(?)", (league,)).fetchall()
            else:
                rows = con.execute("SELECT * FROM currency_rates ORDER BY updated_at DESC").fetchall()
            con.close()
        except sqlite3.Error:
            return CurrencyRates(league=league or "Standard", per_divine=defaults, source="baseline", updated_at=now)
        if not rows:
            return CurrencyRates(league=league or "Standard", per_divine=defaults, source="baseline", updated_at=now)
        eff_league = str(rows[0]["league"])
        per_div = dict(defaults)
        for r in rows:
            if str(r["league"]) != eff_league:
                continue
            dv = float(r["divine_value"] or 0.0)
            if dv > 0:
                per_div[str(r["currency_name"])] = round(1.0 / dv, 4)
        return CurrencyRates(league=eff_league, per_divine=per_div, source=str(rows[0]["source"]), updated_at=str(rows[0]["updated_at"]))

    def upsert_unique_prices(
        self,
        entries: list[UniquePriceEntry],
        *,
        record_history: bool = True,
    ) -> int:
        db = self._ensure()
        now = datetime.now(timezone.utc).isoformat()
        count = 0
        with db as con:
            for e in entries:
                # Preserve existing manual_override_div & never overwrite an existing live price with baseline!
                prev = con.execute(
                    "SELECT name, manual_override_div, source FROM unique_prices_current WHERE lower(name) = lower(?) AND lower(league) = lower(?) LIMIT 1",
                    (e.name, e.league),
                ).fetchone()
                if prev and e.source == "baseline" and str(prev["source"]) not in {"baseline", ""}:
                    continue
                if prev and str(prev["name"]) != e.name:
                    # Clean up any legacy mis-cased duplicate (e.g. from .title()) before upserting canonical casing
                    con.execute(
                        "DELETE FROM unique_prices_current WHERE name = ? AND lower(league) = lower(?)",
                        (prev["name"], e.league),
                    )
                manual = prev["manual_override_div"] if prev else e.manual_override_div
                eff_div = float(manual) if manual is not None else e.divine_value
                pweight = self.weights.divines_to_price_weight(eff_div)
                con.execute(
                    """
                    INSERT OR REPLACE INTO unique_prices_current
                        (entity_id, name, slot, league, divine_value, exalt_value, chaos_value, price_weight,
                         listing_count, price_tier, base_weight_pct, trend_7d_pct, manual_override_div,
                         confidence, source, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        e.entity_id, e.name, e.slot, e.league,
                        round(e.divine_value, 4), round(e.exalt_value, 2), round(e.chaos_value, 2),
                        pweight, e.listing_count, self.weights.classify_price_tier(eff_div),
                        round(e.base_weight_pct, 2), round(e.trend_7d_pct, 2), manual,
                        round(e.confidence, 2), e.source, e.updated_at or now,
                    ),
                )
                # Only record genuine live prices in history (never pollute history with synthetic baselines)
                if record_history and e.source != "baseline":
                    con.execute(
                        """
                        INSERT INTO unique_price_history
                            (entity_id, name, league, divine_value, chaos_value, price_weight, listing_count, source, recorded_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            e.entity_id, e.name, e.league, round(e.divine_value, 4),
                            round(e.chaos_value, 2), pweight, e.listing_count, e.source, e.updated_at or now,
                        ),
                    )
                count += 1
        return count

    def sync_prices(
        self,
        *,
        source: str = "auto",
        league: str = "auto",
        poeninja_provider: PoeNinjaEconomyProvider | None = None,
        poe2scout_provider: Poe2ScoutProvider | None = None,
    ) -> dict[str, Any]:
        """Hybrid bulk-sync: live currency rates (poe.ninja) + live uniques (poe2scout first in auto, poe.ninja fallback)."""
        self._ensure()
        self.weights.sync_to_sqlite()
        lookup = self._entity_unique_lookup()
        ninja = poeninja_provider or PoeNinjaEconomyProvider(self.governor, self.weights, settings=self.settings)
        scout = poe2scout_provider or Poe2ScoutProvider(self.governor, self.weights, settings=self.settings)

        used_source = "baseline"
        eff_league = league
        rates: CurrencyRates | None = None
        entries: list[UniquePriceEntry] = []
        category_status: dict[str, str] = {}

        # Step 1: Currency rates from poe.ninja (fast & reliable)
        if source in {"auto", "poeninja"}:
            if eff_league == "auto":
                eff_league = ninja.discover_active_league()
            rates = ninja.fetch_currency_rates(eff_league)

        # Step 2: Uniques — in `auto`, try poe2scout first (avoids 6x 404 on poe.ninja stash endpoint),
        # unless user explicitly requested `poeninja` or provided only a mocked poeninja_provider.
        prefer_scout_first = (source == "poe2scout") or (source == "auto" and poeninja_provider is None)
        if prefer_scout_first:
            if eff_league == "auto":
                eff_league = scout.discover_active_league()
            rates = rates or self.get_currency_rates(eff_league)
            entries = scout.fetch_all_uniques(eff_league, rates, lookup)
            category_status = dict(scout.last_category_status)
            if entries:
                used_source = "poe2scout"

        if not entries and source in {"auto", "poeninja"}:
            if eff_league == "auto":
                eff_league = ninja.discover_active_league()
            rates = rates or ninja.fetch_currency_rates(eff_league)
            entries = ninja.fetch_all_uniques(eff_league, rates, lookup)
            if entries:
                used_source = "poeninja"

        if not entries and source == "auto" and not prefer_scout_first:
            if eff_league == "auto":
                eff_league = scout.discover_active_league()
            rates = rates or self.get_currency_rates(eff_league)
            entries = scout.fetch_all_uniques(eff_league, rates, lookup)
            category_status = dict(scout.last_category_status)
            if entries:
                used_source = "poe2scout"

        # Fill ONLY missing obtainable SQLite uniques with editable baseline (using canonical original casing!)
        rates = rates or self.get_currency_rates(eff_league if eff_league != "auto" else "Standard")
        eff_league = rates.league
        seen_low = {e.name.lower() for e in entries}
        live_count = len(entries)
        now = datetime.now(timezone.utc).isoformat()
        baseline_added = 0
        for low_name, (eid, orig_name, slot) in lookup.items():
            if low_name in seen_low:
                continue
            info = self.weights.classify_unique_baseline(orig_name)
            div_est = info["baseline_divines"]
            conv = rates.from_divines(div_est)
            entries.append(
                UniquePriceEntry(
                    entity_id=eid,
                    name=orig_name,
                    slot=slot,
                    league=eff_league,
                    divine_value=conv["divine_value"],
                    exalt_value=conv["exalt_value"],
                    chaos_value=conv["chaos_value"],
                    price_weight=self.weights.divines_to_price_weight(div_est),
                    listing_count=0,
                    price_tier=self.weights.classify_price_tier(div_est),
                    base_weight_pct=info["base_weight_pct"],
                    trend_7d_pct=0.0,
                    confidence=0.35,
                    source="baseline",
                    updated_at=now,
                )
            )
            baseline_added += 1

        self.save_currency_rates(rates)
        saved = self.upsert_unique_prices(entries, record_history=True)
        snap_id = f"econ_{uuid.uuid4().hex[:8]}"
        db = self._ensure()
        with db as con:
            con.execute(
                """
                INSERT INTO economy_snapshots
                    (snapshot_id, source, league, divine_to_exalt, divine_to_chaos, item_count, fetched_at, meta_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    snap_id, used_source, eff_league,
                    rates.per_divine.get("Exalted Orb", 180.0),
                    rates.per_divine.get("Chaos Orb", 45.0),
                    saved, now,
                    json.dumps(
                        {
                            "rates_source": rates.source,
                            "live_count": live_count,
                            "baseline_filled": baseline_added,
                            "category_status": category_status,
                        },
                        ensure_ascii=False,
                    ),
                ),
            )
        return {
            "snapshot_id": snap_id,
            "source": used_source,
            "rates_source": rates.source,
            "league": eff_league,
            "items_synced": saved,
            "live_items": live_count,
            "baseline_filled": baseline_added,
            "category_status": category_status,
            "divine_to_exalt": rates.per_divine.get("Exalted Orb", 180.0),
            "divine_to_chaos": rates.per_divine.get("Chaos Orb", 45.0),
            "anchor_divines": self.weights.anchor_divines,
        }

    def get_unique_price(self, name: str, *, league: str | None = None) -> UniquePriceEntry | None:
        if not self.db_path.is_file():
            return None
        try:
            con = sqlite3.connect(str(self.db_path))
            con.row_factory = sqlite3.Row
            if league and league != "auto":
                row = con.execute(
                    "SELECT * FROM unique_prices_current WHERE lower(name) = lower(?) AND lower(league) = lower(?) LIMIT 1",
                    (name, league),
                ).fetchone()
            else:
                row = con.execute(
                    "SELECT * FROM unique_prices_current WHERE lower(name) = lower(?) ORDER BY updated_at DESC LIMIT 1",
                    (name,),
                ).fetchone()
            con.close()
        except sqlite3.Error:
            return None
        if not row:
            return None
        return UniquePriceEntry(
            entity_id=str(row["entity_id"]),
            name=str(row["name"]),
            slot=str(row["slot"]),
            league=str(row["league"]),
            divine_value=float(row["divine_value"]),
            exalt_value=float(row["exalt_value"]),
            chaos_value=float(row["chaos_value"]),
            price_weight=float(row["price_weight"]),
            listing_count=int(row["listing_count"]),
            price_tier=str(row["price_tier"]),
            base_weight_pct=float(row["base_weight_pct"]),
            trend_7d_pct=float(row["trend_7d_pct"]),
            manual_override_div=row["manual_override_div"],
            confidence=float(row["confidence"]),
            source=str(row["source"]),
            updated_at=str(row["updated_at"]),
        )

    def get_unique_history_median(self, name: str, *, league: str | None = None, days: int = 14) -> float | None:
        if not self.db_path.is_file():
            return None
        cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
        try:
            con = sqlite3.connect(str(self.db_path))
            if league and league != "auto":
                rows = con.execute(
                    "SELECT divine_value FROM unique_price_history WHERE lower(name)=lower(?) AND lower(league)=lower(?) AND recorded_at >= ?",
                    (name, league, cutoff),
                ).fetchall()
            else:
                rows = con.execute(
                    "SELECT divine_value FROM unique_price_history WHERE lower(name)=lower(?) AND recorded_at >= ?",
                    (name, cutoff),
                ).fetchall()
            con.close()
            vals = [float(r[0]) for r in rows if float(r[0] or 0) > 0]
            return round(float(statistics.median(vals)), 4) if vals else None
        except sqlite3.Error:
            return None

    def list_unique_prices(
        self,
        *,
        league: str | None = None,
        slot: str | None = None,
        tier: str | None = None,
        max_divines: float | None = None,
        sort_by: str = "divine_value",
        descending: bool = True,
        limit: int = 40,
    ) -> list[dict[str, Any]]:
        if not self.db_path.is_file():
            return []
        allowed_sorts = {"divine_value", "price_weight", "listing_count", "trend_7d_pct", "name"}
        col = sort_by if sort_by in allowed_sorts else "divine_value"
        order = "DESC" if descending else "ASC"
        sql = "SELECT * FROM unique_prices_current WHERE 1=1"
        params: list[Any] = []
        if league and league != "auto":
            sql += " AND lower(league) = lower(?)"
            params.append(league)
        if slot:
            sql += " AND lower(slot) LIKE ?"
            params.append(f"%{slot.strip().lower()}%")
        if tier and tier != "all":
            sql += " AND lower(price_tier) = lower(?)"
            params.append(tier)
        if max_divines is not None:
            sql += " AND COALESCE(manual_override_div, divine_value) <= ?"
            params.append(float(max_divines))
        sql += f" ORDER BY {col} {order}, name ASC LIMIT ?"
        params.append(limit)
        try:
            con = sqlite3.connect(str(self.db_path))
            con.row_factory = sqlite3.Row
            rows = con.execute(sql, params).fetchall()
            con.close()
            return [dict(r) for r in rows]
        except sqlite3.Error:
            return []

    def set_manual_override(
        self,
        name: str,
        *,
        league: str = "Standard",
        divine_value: float | None = None,
        base_weight_pct: float | None = None,
    ) -> bool:
        db = self._ensure()
        now = datetime.now(timezone.utc).isoformat()
        with db as con:
            row = con.execute(
                "SELECT * FROM unique_prices_current WHERE lower(name) = lower(?) AND lower(league) = lower(?)",
                (name, league),
            ).fetchone()
            if row:
                new_manual = divine_value if divine_value is not None else row["manual_override_div"]
                eff_div = float(new_manual) if new_manual is not None else float(row["divine_value"])
                new_pct = float(base_weight_pct) if base_weight_pct is not None else float(row["base_weight_pct"])
                con.execute(
                    """
                    UPDATE unique_prices_current
                    SET manual_override_div = ?, base_weight_pct = ?, price_weight = ?, price_tier = ?, updated_at = ?
                    WHERE name = ? AND league = ?
                    """,
                    (
                        new_manual, new_pct, self.weights.divines_to_price_weight(eff_div),
                        self.weights.classify_price_tier(eff_div), now, row["name"], row["league"],
                    ),
                )
                return True
            if divine_value is None:
                return False
            rates = self.get_currency_rates(league)
            conv = rates.from_divines(divine_value)
            con.execute(
                """
                INSERT INTO unique_prices_current
                    (entity_id, name, slot, league, divine_value, exalt_value, chaos_value, price_weight,
                     listing_count, price_tier, base_weight_pct, trend_7d_pct, manual_override_div,
                     confidence, source, updated_at)
                VALUES (?, ?, '', ?, ?, ?, ?, ?, 0, ?, ?, 0.0, ?, 1.0, 'manual_override', ?)
                """,
                (
                    f"unique:{name.lower().replace(' ', '_')}", name, league,
                    conv["divine_value"], conv["exalt_value"], conv["chaos_value"],
                    self.weights.divines_to_price_weight(divine_value),
                    self.weights.classify_price_tier(divine_value),
                    float(base_weight_pct or self.weights.divines_to_price_weight(divine_value)),
                    divine_value, now,
                ),
            )
            return True

    def get_rare_combo_cache(self, combo_key: str, *, allow_stale: bool = True) -> dict[str, Any] | None:
        """Return cached rare combo price with smooth exponential time-decay freshness weight.

        - age <= 24h: freshness_weight = 1.0 (fresh)
        - 24h < age <= 168h: exp(-(age - 24) / 72) smooth decay (stale-while-revalidate)
        - age > 168h: floor 0.20 (retained as weak historical prior, never hard-dropped)
        """
        if not self.db_path.is_file():
            return None
        now_dt = datetime.now(timezone.utc)
        try:
            con = sqlite3.connect(str(self.db_path))
            con.row_factory = sqlite3.Row
            if allow_stale:
                row = con.execute("SELECT * FROM rare_combo_prices WHERE combo_key = ?", (combo_key,)).fetchone()
            else:
                row = con.execute(
                    "SELECT * FROM rare_combo_prices WHERE combo_key = ? AND expires_at >= ?",
                    (combo_key, now_dt.isoformat()),
                ).fetchone()
            con.close()
        except sqlite3.Error:
            return None
        if not row:
            return None
        rec = dict(row)
        age_hours = 0.0
        try:
            fetched_dt = datetime.fromisoformat(str(rec.get("fetched_at") or ""))
            age_hours = max(0.0, (now_dt - fetched_dt).total_seconds() / 3600.0)
        except ValueError:
            age_hours = 72.0
        if age_hours <= 24.0:
            fresh_w = 1.0
        elif age_hours <= 168.0:
            fresh_w = max(0.20, math.exp(-(age_hours - 24.0) / 72.0))
        else:
            fresh_w = 0.20
        rec["age_hours"] = round(age_hours, 2)
        rec["freshness_weight"] = round(fresh_w, 3)
        rec["is_stale"] = age_hours > 24.0
        return rec

    def save_slot_market_multipliers(
        self,
        league: str,
        multipliers: dict[str, float],
        divine_to_exalt: float = 180.0,
    ) -> None:
        """Persist Trade2-calibrated slot-category market multipliers into SQLite `economy_weights`."""
        db = self._ensure()
        now = datetime.now(timezone.utc).isoformat()
        key = f"rare_slot_market_multipliers:{league.strip().lower()}"
        payload = {
            "league": league,
            "multipliers": {k: round(float(v), 4) for k, v in multipliers.items()},
            "divine_to_exalt_at_calibration": round(float(divine_to_exalt), 2),
            "calibrated_at": now,
        }
        with db as con:
            con.execute(
                "INSERT OR REPLACE INTO economy_weights (weight_key, category, payload_json, updated_at) VALUES (?, ?, ?, ?)",
                (key, "rare_market_calibration", json.dumps(payload, ensure_ascii=False), now),
            )

    def get_slot_market_multipliers(
        self,
        league: str | None = None,
        *,
        apply_decay: bool = True,
    ) -> dict[str, Any]:
        """Load calibrated slot-category multipliers with smooth decay toward 1.0 when stale."""
        empty = {"league": league or "Standard", "multipliers": {}, "age_hours": None, "freshness_weight": 0.0, "is_stale": True}
        if not self.db_path.is_file():
            return empty
        try:
            con = sqlite3.connect(str(self.db_path))
            con.row_factory = sqlite3.Row
            if league and league != "auto":
                row = con.execute(
                    "SELECT payload_json, updated_at FROM economy_weights WHERE weight_key = ?",
                    (f"rare_slot_market_multipliers:{league.strip().lower()}",),
                ).fetchone()
            else:
                row = con.execute(
                    "SELECT payload_json, updated_at FROM economy_weights WHERE category = 'rare_market_calibration' ORDER BY updated_at DESC LIMIT 1"
                ).fetchone()
            con.close()
        except sqlite3.Error:
            return empty
        if not row:
            return empty
        try:
            payload = json.loads(row["payload_json"] or "{}")
        except json.JSONDecodeError:
            return empty
        raw_mults = {str(k): float(v) for k, v in (payload.get("multipliers") or {}).items() if float(v or 0) > 0}
        now_dt = datetime.now(timezone.utc)
        age_hours = 0.0
        try:
            cal_dt = datetime.fromisoformat(str(payload.get("calibrated_at") or row["updated_at"]))
            age_hours = max(0.0, (now_dt - cal_dt).total_seconds() / 3600.0)
        except ValueError:
            age_hours = 72.0

        # Smooth decay toward neutral 1.0 over 14 days so stale calibration degrades gently instead of breaking
        if not apply_decay or age_hours <= 48.0:
            fresh_w = 1.0
        else:
            fresh_w = max(0.25, math.exp(-(age_hours - 48.0) / 168.0))
        eff_mults = {
            k: round(1.0 + (v - 1.0) * fresh_w, 3) if apply_decay else round(v, 3)
            for k, v in raw_mults.items()
        }
        return {
            "league": str(payload.get("league") or league or "Standard"),
            "multipliers": eff_mults,
            "raw_multipliers": raw_mults,
            "age_hours": round(age_hours, 2),
            "freshness_weight": round(fresh_w, 3),
            "is_stale": age_hours > 48.0,
        }

    def upsert_rare_combo_cache(
        self,
        *,
        combo_key: str,
        slot: str,
        base_category: str,
        affix_tags: list[str],
        tier_bucket: str,
        league: str,
        median_div: float,
        p25_div: float,
        scarcity_score: float,
        sample_count: int = 1,
        source: str = "analytical",
        ttl_hours: int = 24,
    ) -> None:
        db = self._ensure()
        now_dt = datetime.now(timezone.utc)
        exp_dt = now_dt + timedelta(hours=ttl_hours)
        with db as con:
            con.execute(
                """
                INSERT OR REPLACE INTO rare_combo_prices
                    (combo_key, slot, base_category, affix_tags_json, tier_bucket, league,
                     median_div, p25_div, price_weight, sample_count, scarcity_score, source, fetched_at, expires_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    combo_key, slot, base_category, json.dumps(sorted(set(affix_tags))),
                    tier_bucket, league, round(median_div, 4), round(p25_div, 4),
                    self.weights.divines_to_price_weight(median_div),
                    sample_count, round(scarcity_score, 3), source,
                    now_dt.isoformat(), exp_dt.isoformat(),
                ),
            )
