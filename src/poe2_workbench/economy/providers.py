"""Multi-provider PoE2 pricing clients: poe.ninja (bulk), poe2scout (fallback), and guarded GGG Trade2 API."""

from __future__ import annotations

import statistics
from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote

import httpx

from poe2_workbench.config import Settings, get_settings
from poe2_workbench.economy.models import CurrencyRates, UniquePriceEntry
from poe2_workbench.economy.rate_limiter import RateLimitGovernor
from poe2_workbench.economy.weights import EconomyWeightsManager


def _unpack_entity_entry(entry: tuple[str, ...] | None, fallback_name: str, fallback_slot: str) -> tuple[str, str, str]:
    if entry and len(entry) >= 3:
        return str(entry[0]), str(entry[1]), str(entry[2])
    if entry and len(entry) == 2:
        return str(entry[0]), fallback_name, str(entry[1])
    return f"unique:{fallback_name.lower().replace(' ', '_')}", fallback_name, fallback_slot


POENINJA_UNIQUE_TYPES = (
    "UniqueWeapon",
    "UniqueArmour",
    "UniqueAccessory",
    "UniqueFlask",
    "UniqueCharm",
    "UniqueJewel",
)


class PoeNinjaEconomyProvider:
    """Tier 1 bulk snapshot provider via poe.ninja PoE2 economy JSON endpoints (~7 requests total)."""

    BASE = "https://poe.ninja/poe2/api/economy"

    def __init__(
        self,
        governor: RateLimitGovernor,
        weights: EconomyWeightsManager,
        *,
        settings: Settings | None = None,
        client: httpx.Client | None = None,
        timeout: float = 8.0,
    ) -> None:
        self.governor = governor
        self.weights = weights
        self.settings = settings or get_settings()
        self._client = client
        self.timeout = timeout

    def _get_json(self, url: str, params: dict[str, str] | None = None) -> Any | None:
        dec = self.governor.can_request("poeninja")
        if not dec.allowed:
            return None
        self.governor.throttle_spacing("poeninja")
        headers = {"User-Agent": self.settings.poe2_trade_user_agent, "Accept": "application/json"}
        owns = self._client is None
        cli = self._client or httpx.Client(timeout=self.timeout, follow_redirects=True)
        try:
            resp = cli.get(url, params=params, headers=headers)
            self.governor.record_response("poeninja", resp.status_code, resp.headers)
            if resp.status_code != 200:
                return None
            return resp.json()
        except Exception:
            return None
        finally:
            if owns:
                cli.close()

    def discover_active_league(self) -> str:
        """Query poe.ninja active PoE2 leagues; defaults to Standard if unavailable."""
        data = self._get_json(f"{self.BASE}/leagues")
        if isinstance(data, list) and data:
            # Prefer first non-HC/non-SSF active challenge league
            for entry in data:
                if not isinstance(entry, dict):
                    continue
                lid = str(entry.get("id") or entry.get("name") or "").strip()
                low = lid.lower()
                if lid and "ssf" not in low and "hardcore" not in low and "hc" not in low:
                    return lid
            first = data[0]
            if isinstance(first, dict):
                return str(first.get("id") or first.get("name") or "Standard")
        return "Standard"

    def fetch_currency_rates(self, league: str) -> CurrencyRates:
        """Fetch live Currency Exchange overview and normalize to units per 1 Divine Orb."""
        now = datetime.now(timezone.utc).isoformat()
        per_div = dict(self.weights.default_currency_rates())
        data = self._get_json(
            f"{self.BASE}/exchange/current/overview",
            params={"league": league, "type": "Currency"},
        )
        if not isinstance(data, dict):
            return CurrencyRates(league=league, per_divine=per_div, source="baseline", updated_at=now)

        # Support both poe.ninja exchange schema (`items`+`lines`) and classic `lines` schema
        items_by_id: dict[str, str] = {}
        for it in (data.get("items") or []):
            if isinstance(it, dict) and it.get("id") and it.get("name"):
                items_by_id[str(it["id"])] = str(it["name"])

        primary_val_by_name: dict[str, float] = {}
        for ln in (data.get("lines") or []):
            if not isinstance(ln, dict):
                continue
            cname = str(
                ln.get("currencyTypeName")
                or ln.get("name")
                or items_by_id.get(str(ln.get("id") or ""), "")
            ).strip()
            val = ln.get("primaryValue")
            if val is None:
                val = ln.get("chaosEquivalent") or ln.get("divineValue")
            try:
                fval = float(val) if val is not None else 0.0
            except (TypeError, ValueError):
                fval = 0.0
            if cname and fval > 0:
                primary_val_by_name[cname] = fval

        div_ref = primary_val_by_name.get("Divine Orb")
        if div_ref and div_ref > 0:
            per_div["Divine Orb"] = 1.0
            for cname, val in primary_val_by_name.items():
                if cname != "Divine Orb" and val > 0:
                    per_div[cname] = round(div_ref / val, 4)
        return CurrencyRates(league=league, per_divine=per_div, source="poeninja", updated_at=now)

    def fetch_all_uniques(
        self,
        league: str,
        rates: CurrencyRates,
        entity_lookup: dict[str, tuple[str, ...]],
    ) -> list[UniquePriceEntry]:
        """Bulk-fetch all unique item categories from poe.ninja (~6 HTTP requests)."""
        now = datetime.now(timezone.utc).isoformat()
        results: dict[str, UniquePriceEntry] = {}
        for cat in POENINJA_UNIQUE_TYPES:
            data = self._get_json(
                f"{self.BASE}/stash/current/item/overview",
                params={"league": league, "type": cat},
            )
            if not isinstance(data, dict):
                continue
            for ln in (data.get("lines") or []):
                if not isinstance(ln, dict):
                    continue
                name = str(ln.get("name") or "").strip()
                if not name:
                    continue
                div_v = ln.get("divineValue")
                chaos_v = ln.get("chaosValue")
                exalt_v = ln.get("exaltedValue")
                divines = 0.0
                if div_v is not None and float(div_v or 0) > 0:
                    divines = float(div_v)
                elif chaos_v is not None and float(chaos_v or 0) > 0:
                    divines = rates.to_divines(float(chaos_v), "Chaos Orb")
                elif exalt_v is not None and float(exalt_v or 0) > 0:
                    divines = rates.to_divines(float(exalt_v), "Exalted Orb")
                if divines <= 0:
                    continue

                conv = rates.from_divines(divines)
                listings = int(ln.get("listingCount") or ln.get("count") or 0)
                spark = ln.get("sparkline") or {}
                trend = float(spark.get("totalChange", 0.0) or 0.0) if isinstance(spark, dict) else 0.0
                eid, orig_name, slot = _unpack_entity_entry(entity_lookup.get(name.lower()), name, cat)
                base_info = self.weights.classify_unique_baseline(orig_name)
                pweight = self.weights.divines_to_price_weight(divines)

                # Keep the most liquid / lowest non-corrupted listing if duplicate base variants exist
                prev = results.get(name.lower())
                if prev is not None and prev.listing_count > listings:
                    continue
                results[name.lower()] = UniquePriceEntry(
                    entity_id=eid,
                    name=orig_name,
                    slot=slot,
                    league=league,
                    divine_value=conv["divine_value"],
                    exalt_value=conv["exalt_value"],
                    chaos_value=conv["chaos_value"],
                    price_weight=pweight,
                    listing_count=listings,
                    price_tier=self.weights.classify_price_tier(divines),
                    base_weight_pct=base_info["base_weight_pct"],
                    trend_7d_pct=round(trend, 2),
                    confidence=0.92 if listings >= 10 else 0.72,
                    source="poeninja",
                    updated_at=now,
                )
        return list(results.values())


class Poe2ScoutProvider:
    """Secondary fallback bulk provider via api.poe2scout.com/poe2 v1 API (strictly <= 1.2 req/s)."""

    BASE = "https://api.poe2scout.com/poe2"
    UNIQUE_CATEGORIES = ("weapon", "armour", "accessory", "flask", "jewel")

    def __init__(
        self,
        governor: RateLimitGovernor,
        weights: EconomyWeightsManager,
        *,
        settings: Settings | None = None,
        client: httpx.Client | None = None,
        timeout: float = 8.0,
    ) -> None:
        self.governor = governor
        self.weights = weights
        self.settings = settings or get_settings()
        self._client = client
        self.timeout = timeout
        self.last_category_status: dict[str, str] = {}

    def _get_json(self, path: str, params: dict[str, str] | None = None) -> Any | None:
        dec = self.governor.can_request("poe2scout")
        if not dec.allowed:
            return None
        self.governor.throttle_spacing("poe2scout")
        headers = {
            "User-Agent": self.settings.poe2_trade_user_agent,
            "Accept": "application/json",
            "Accept-Encoding": "gzip, deflate",
        }
        owns = self._client is None
        cli = self._client or httpx.Client(timeout=self.timeout, follow_redirects=True)
        try:
            resp = cli.get(f"{self.BASE}{path}", params=params, headers=headers)
            self.governor.record_response("poe2scout", resp.status_code, resp.headers)
            if resp.status_code != 200:
                return None
            return resp.json()
        except Exception:
            return None
        finally:
            if owns:
                cli.close()

    def discover_active_league(self) -> str:
        data = self._get_json("/Leagues")
        if isinstance(data, list) and data:
            # Prefer current non-HC/non-SSF challenge league
            for prefer_current in (True, False):
                for item in data:
                    if not isinstance(item, dict):
                        continue
                    if prefer_current and not item.get("IsCurrent"):
                        continue
                    name = str(
                        item.get("Value") or item.get("value") or item.get("name") or item.get("id") or ""
                    ).strip()
                    low = name.lower()
                    if name and "ssf" not in low and "hardcore" not in low and not low.startswith("hc "):
                        return name
        return "Standard"

    @staticmethod
    def _compute_trend_7d(price_logs: Any) -> float:
        """Compute 7-day percentage change from poe2scout PriceLogs (newest-first list)."""
        if not isinstance(price_logs, list):
            return 0.0
        valid = [
            float(p["Price"])
            for p in price_logs
            if isinstance(p, dict) and p.get("Price") is not None and float(p.get("Price") or 0) > 0
        ]
        if len(valid) < 2 or valid[-1] <= 0:
            return 0.0
        return round(((valid[0] - valid[-1]) / valid[-1]) * 100.0, 2)

    def fetch_all_uniques(
        self,
        league: str,
        rates: CurrencyRates,
        entity_lookup: dict[str, tuple[str, ...]],
    ) -> list[UniquePriceEntry]:
        now = datetime.now(timezone.utc).isoformat()
        results: dict[str, UniquePriceEntry] = {}
        self.last_category_status = {}
        encoded_league = quote(league, safe="")
        consecutive_cat_timeouts = 0
        for cat in self.UNIQUE_CATEGORIES:
            if consecutive_cat_timeouts >= 2:
                self.last_category_status[cat] = "skipped_network_timeout"
                continue
            per_page = 50
            page = 1
            total_pages = 1
            cat_count = 0
            cat_failed = False
            while page <= total_pages and page <= 15:
                data = self._get_json(
                    f"/Leagues/{encoded_league}/Uniques/ByCategory",
                    params={"category": cat, "page": str(page), "perPage": str(per_page)},
                )
                # Adaptive smaller-page fallback if page 1 timed out (e.g. tight VPN MTU)
                if data is None and page == 1 and per_page > 15:
                    per_page = 15
                    data = self._get_json(
                        f"/Leagues/{encoded_league}/Uniques/ByCategory",
                        params={"category": cat, "page": "1", "perPage": str(per_page)},
                    )
                if isinstance(data, dict):
                    rows = data.get("Items") or data.get("items") or []
                    try:
                        total_pages = max(1, int(data.get("Pages") or data.get("pages") or 1))
                    except (TypeError, ValueError):
                        total_pages = 1
                elif isinstance(data, list):
                    rows = data
                    total_pages = 1
                else:
                    cat_failed = True
                    break
                if not isinstance(rows, list) or not rows:
                    break
                for it in rows:
                    if not isinstance(it, dict):
                        continue
                    name = str(it.get("Name") or it.get("name") or "").strip()
                    if not name:
                        continue
                    cur_price = float(
                        it.get("CurrentPrice") or it.get("currentPrice") or it.get("exaltedPrice") or 0.0
                    )
                    div_price = float(it.get("DivinePrice") or it.get("divinePrice") or 0.0)
                    if div_price > 0:
                        divines = div_price
                    elif cur_price > 0:
                        divines = rates.to_divines(cur_price, "Exalted Orb")
                    else:
                        continue
                    conv = rates.from_divines(divines)
                    listings = int(
                        it.get("CurrentQuantity") or it.get("quantity") or it.get("listingCount") or 0
                    )
                    prev = results.get(name.lower())
                    if prev is not None and prev.listing_count > listings:
                        continue
                    eid, orig_name, slot = _unpack_entity_entry(entity_lookup.get(name.lower()), name, cat)
                    base_info = self.weights.classify_unique_baseline(orig_name)
                    trend_7d = self._compute_trend_7d(it.get("PriceLogs") or it.get("priceLogs"))
                    results[name.lower()] = UniquePriceEntry(
                        entity_id=eid,
                        name=orig_name,
                        slot=slot,
                        league=league,
                        divine_value=conv["divine_value"],
                        exalt_value=conv["exalt_value"],
                        chaos_value=conv["chaos_value"],
                        price_weight=self.weights.divines_to_price_weight(divines),
                        listing_count=listings,
                        price_tier=self.weights.classify_price_tier(divines),
                        base_weight_pct=base_info["base_weight_pct"],
                        trend_7d_pct=trend_7d,
                        confidence=0.88 if listings >= 10 else 0.72,
                        source="poe2scout",
                        updated_at=now,
                    )
                    cat_count += 1
                page += 1
            if cat_failed and cat_count == 0:
                self.last_category_status[cat] = "timeout_or_error"
                consecutive_cat_timeouts += 1
            elif cat_failed:
                self.last_category_status[cat] = f"partial ({cat_count})"
                consecutive_cat_timeouts = 0
            else:
                self.last_category_status[cat] = f"ok ({cat_count})"
                consecutive_cat_timeouts = 0
        return list(results.values())


class Trade2LiveProvider:
    """Optional, strictly rate-governed GGG Trade2 API client for surgical rare 2-3 affix price checks.

    Authentication for Steam-linked PoE2 accounts:
    - Reads `POE2_TRADE_POESESSID` (browser cookie after Steam login to pathofexile.com),
      optional `POE2_TRADE_CF_CLEARANCE`, or `POE2_TRADE_OAUTH_TOKEN` from `.env` / Settings.
    - Never logs credentials. Respects `X-Rate-Limit-Account` and `X-Rate-Limit-Ip` via RateLimitGovernor.
    """

    BASE = "https://www.pathofexile.com/api/trade2"

    def __init__(
        self,
        governor: RateLimitGovernor,
        weights: EconomyWeightsManager,
        *,
        settings: Settings | None = None,
        client: httpx.Client | None = None,
        timeout: float = 12.0,
    ) -> None:
        self.governor = governor
        self.weights = weights
        self.settings = settings or get_settings()
        self._client = client
        self.timeout = timeout
        self._stats_cache: dict[str, str] | None = None

    def auth_configured(self) -> dict[str, Any]:
        """Return safe auth diagnostics without exposing secret values."""
        has_sess = bool(self.settings.poe2_trade_poesessid)
        has_oauth = bool(self.settings.poe2_trade_oauth_token)
        has_cf = bool(self.settings.poe2_trade_cf_clearance)
        mode = "oauth" if has_oauth else ("poesessid_steam" if has_sess else "anonymous_ip_only")
        return {
            "auth_mode": mode,
            "has_poesessid": has_sess,
            "has_oauth_token": has_oauth,
            "has_cf_clearance": has_cf,
        }

    def _build_headers(self) -> dict[str, str]:
        headers = {
            "User-Agent": self.settings.poe2_trade_user_agent,
            "Accept": "application/json",
            "Content-Type": "application/json",
        }
        if self.settings.poe2_trade_oauth_token:
            headers["Authorization"] = f"Bearer {self.settings.poe2_trade_oauth_token}"
        cookie_parts: list[str] = []
        if self.settings.poe2_trade_poesessid:
            cookie_parts.append(f"POESESSID={self.settings.poe2_trade_poesessid}")
        if self.settings.poe2_trade_cf_clearance:
            cookie_parts.append(f"cf_clearance={self.settings.poe2_trade_cf_clearance}")
        if cookie_parts:
            headers["Cookie"] = "; ".join(cookie_parts)
        return headers

    def query_rare_combo_price(
        self,
        *,
        league: str,
        stat_filters: list[dict[str, Any]],
        rates: CurrencyRates,
        category_filter: str | None = None,
        equipment_filters: dict[str, Any] | None = None,
        rarity_filter: str | None = "rare",
        status_option: str = "available",
        max_run_queries: int = 3,
    ) -> dict[str, Any] | None:
        """Perform 1 guarded search + 1 fetch (<= 8 listings) and compute robust median/p25 in Divines."""
        dec = self.governor.can_request("trade2", max_run_queries=max_run_queries)
        if not dec.allowed or (not stat_filters and not equipment_filters):
            return None

        headers = self._build_headers()
        query_obj: dict[str, Any] = {
            "status": {"option": status_option},
        }
        if stat_filters:
            query_obj["stats"] = [{"type": "and", "filters": stat_filters[:3]}]

        filters_obj: dict[str, Any] = {}
        type_flts: dict[str, Any] = {}
        if category_filter:
            type_flts["category"] = {"option": category_filter}
        if rarity_filter:
            type_flts["rarity"] = {"option": rarity_filter}
        if type_flts:
            filters_obj["type_filters"] = {"filters": type_flts}
        if equipment_filters:
            filters_obj["equipment_filters"] = {"filters": dict(equipment_filters)}
        if filters_obj:
            query_obj["filters"] = filters_obj

        payload: dict[str, Any] = {
            "query": query_obj,
            "sort": {"price": "asc"},
        }

        owns = self._client is None
        cli = self._client or httpx.Client(timeout=self.timeout, follow_redirects=True)
        try:
            self.governor.throttle_spacing("trade2")
            s_resp = cli.post(
                f"{self.BASE}/search/poe2/{league}",
                json=payload,
                headers=headers,
            )
            s_dec = self.governor.record_response("trade2", s_resp.status_code, s_resp.headers)
            if s_resp.status_code != 200 or not s_dec.allowed:
                return None
            s_json = s_resp.json()
            qid = str(s_json.get("id") or "")
            ids = list(s_json.get("result") or [])[:10]
            if not qid or not ids:
                return None

            dec2 = self.governor.can_request("trade2", max_run_queries=max_run_queries + 1)
            if not dec2.allowed:
                return None
            self.governor.throttle_spacing("trade2")
            f_resp = cli.get(
                f"{self.BASE}/fetch/{','.join(ids[:8])}",
                params={"query": qid},
                headers=headers,
            )
            self.governor.record_response("trade2", f_resp.status_code, f_resp.headers)
            if f_resp.status_code != 200:
                return None
            f_json = f_resp.json()
            div_prices: list[float] = []
            for entry in (f_json.get("result") or []):
                price = ((entry or {}).get("listing") or {}).get("price") or {}
                amt = price.get("amount")
                cur = str(price.get("currency") or "")
                if amt is not None and float(amt) > 0 and cur:
                    div_prices.append(rates.to_divines(float(amt), cur))

            if not div_prices:
                return None
            div_prices.sort()
            # Drop lowest 2 listings when sample >= 5 to neutralize price-fixers
            cleaned = div_prices[2:] if len(div_prices) >= 5 else div_prices
            median_div = float(statistics.median(cleaned))
            p25_div = float(cleaned[max(0, len(cleaned) // 4)])
            return {
                "median_div": round(median_div, 4),
                "p25_div": round(p25_div, 4),
                "price_weight": self.weights.divines_to_price_weight(median_div),
                "sample_count": len(div_prices),
                "source": "trade2_live",
            }
        except Exception:
            return None
        finally:
            if owns:
                cli.close()
