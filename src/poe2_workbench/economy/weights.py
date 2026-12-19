"""Editable economy weights manager (YAML + SQLite) with continuous price_weight & sorted rankings."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml

from poe2_workbench.config import load_project_settings
from poe2_workbench.db.schema import WorkbenchDatabase


class EconomyWeightsManager:
    """Loads, persists, and sorts editable PoE2 economy weights, budgets, and 2-3 affix combo rules."""

    DEFAULT_YAML_PATH = Path("config/economy_weights.yaml")

    def __init__(
        self,
        db_path: Path | None = None,
        weights_path: Path | None = None,
        settings_path: Path | None = None,
    ) -> None:
        self.db_path = db_path
        self._explicit_weights_path = weights_path is not None
        self.weights_path = weights_path or self.DEFAULT_YAML_PATH
        self.settings_path = settings_path
        self._data: dict[str, Any] = self._load_yaml()

    def _load_yaml(self) -> dict[str, Any]:
        loaded: dict[str, Any] = {}
        candidates = [self.weights_path]
        if not self.weights_path.is_absolute():
            repo_root = Path(__file__).resolve().parents[3]
            candidates.append(repo_root / self.weights_path)
        for path in candidates:
            if path.is_file():
                raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
                if isinstance(raw, dict):
                    loaded = dict(raw)
                    break
        if not loaded:
            loaded = self._fallback_defaults()

        # Overlay primary user-facing settings from root `settings.yaml` (single source of truth)
        root_cfg = load_project_settings(self.settings_path)
        if root_cfg:
            # Respect explicit keys if a custom test YAML path was passed
            if isinstance(root_cfg.get("stage_budgets"), dict) and (
                not self._explicit_weights_path or "stage_budgets" not in loaded
            ):
                loaded["stage_budgets"] = dict(root_cfg["stage_budgets"])
            league_cfg = root_cfg.get("league") or {}
            if league_cfg.get("phase") and (not self._explicit_weights_path or "league_phase" not in loaded):
                loaded["league_phase"] = str(league_cfg["phase"])
            econ_cfg = root_cfg.get("economy_sync") or {}
            if econ_cfg.get("price_weight_anchor_divines") is not None and (
                not self._explicit_weights_path or "price_weight_anchor_divines" not in loaded
            ):
                loaded["price_weight_anchor_divines"] = float(econ_cfg["price_weight_anchor_divines"])
            synth_cfg = root_cfg.get("synthesis") or {}
            if synth_cfg.get("max_triad_concession") is not None:
                tr = dict(loaded.get("tradeoff_rewards") or {})
                if not self._explicit_weights_path or "max_triad_concession" not in tr:
                    tr["max_triad_concession"] = float(synth_cfg["max_triad_concession"])
                    loaded["tradeoff_rewards"] = tr
        return loaded

    @staticmethod
    def _fallback_defaults() -> dict[str, Any]:
        return {
            "price_weight_anchor_divines": 100.0,
            "league_phase": "mid_league",
            "league_phase_multipliers": {"day1_3": 1.45, "week1_2": 1.25, "mid_league": 1.0, "late_league": 0.75},
            "default_currency_rates_per_divine": {
                "Divine Orb": 1.0,
                "Exalted Orb": 180.0,
                "Chaos Orb": 45.0,
                "Orb of Alchemy": 320.0,
                "Regal Orb": 260.0,
                "Vaal Orb": 90.0,
            },
            "stage_budgets": {
                "budget": {
                    "max_build_div": 10.0, "max_single_item_div": 2.5, "max_unique_div": 2.5,
                    "max_expensive_2mod_combos": 0, "max_expensive_3mod_combos": 0,
                    "require_chaos_res": False, "min_chaos_res": 0.0, "target_chaos_res": 0.0,
                },
                "comfort": {
                    "max_build_div": 25.0, "max_single_item_div": 6.0, "max_unique_div": 6.0,
                    "max_expensive_2mod_combos": 1, "max_expensive_3mod_combos": 0,
                    "require_chaos_res": False, "min_chaos_res": 0.0, "target_chaos_res": 15.0,
                },
                "endgame": {
                    "max_build_div": 150.0, "max_single_item_div": 40.0, "max_unique_div": 45.0,
                    "max_expensive_2mod_combos": 2, "max_expensive_3mod_combos": 1,
                    "require_chaos_res": True, "min_chaos_res": 50.0, "target_chaos_res": 60.0,
                },
            },
            "unique_baseline_tiers": {},
            "rare_affix_weights": {},
            "expensive_affix_combos": [],
            "tradeoff_rewards": {
                "w_economy": 0.15,
                "max_triad_concession": 2.5,
                "min_cost_drop_pct_for_concession": 0.25,
                "cheap_combo_reward_cap": 6.0,
                "cheap_combo_reward_per_discovery": 1.5,
                "unique_resist_weight": 0.25,
                "unique_mechanic_weight": 1.35,
            },
        }

    def sync_to_sqlite(self) -> int:
        """Persist current YAML weight categories into SQLite `economy_weights` for fast queries."""
        if self.db_path is None:
            return 0
        db = WorkbenchDatabase(self.db_path)
        db.ensure_schema()
        now = datetime.now(timezone.utc).isoformat()
        count = 0
        with db as con:
            for key in (
                "price_weight_anchor_divines",
                "league_phase",
                "league_phase_multipliers",
                "stage_budgets",
                "unique_baseline_tiers",
                "rare_affix_weights",
                "expensive_affix_combos",
                "tradeoff_rewards",
            ):
                if key in self._data:
                    con.execute(
                        "INSERT OR REPLACE INTO economy_weights (weight_key, category, payload_json, updated_at) VALUES (?, ?, ?, ?)",
                        (key, key, json.dumps(self._data[key], ensure_ascii=False), now),
                    )
                    count += 1
        return count

    @property
    def anchor_divines(self) -> float:
        return max(1.0, float(self._data.get("price_weight_anchor_divines", 100.0) or 100.0))

    def divines_to_price_weight(self, divines: float) -> float:
        """Continuous float/double price weight anchored so `anchor_divines` Divine = 100.0."""
        return round((max(0.0, float(divines)) / self.anchor_divines) * 100.0, 5)

    def price_weight_to_divines(self, price_weight: float) -> float:
        return round((max(0.0, float(price_weight)) / 100.0) * self.anchor_divines, 4)

    @property
    def league_phase(self) -> str:
        return str(self._data.get("league_phase") or "mid_league")

    @property
    def league_phase_multiplier(self) -> float:
        mults = self._data.get("league_phase_multipliers") or {}
        return float(mults.get(self.league_phase, 1.0) or 1.0)

    def default_currency_rates(self) -> dict[str, float]:
        raw = self._data.get("default_currency_rates_per_divine") or {}
        return {str(k): float(v) for k, v in raw.items() if float(v) > 0}

    def stage_budget(self, stage: str) -> dict[str, Any]:
        budgets = self._data.get("stage_budgets") or {}
        key = stage.strip().lower()
        return dict(budgets.get(key) or budgets.get("comfort") or self._fallback_defaults()["stage_budgets"]["comfort"])

    def tradeoff_rewards(self) -> dict[str, float]:
        raw = self._data.get("tradeoff_rewards") or {}
        base = self._fallback_defaults()["tradeoff_rewards"]
        out = dict(base)
        for k, v in raw.items():
            try:
                out[k] = float(v)
            except (TypeError, ValueError):
                continue
        return out

    def classify_unique_baseline(self, unique_name: str) -> dict[str, Any]:
        """Return editable baseline tier, % weight, and minimum Divine floor for a unique name."""
        low = unique_name.strip().lower()
        tiers = self._data.get("unique_baseline_tiers") or {}
        for tier_name in ("always_chase_meta", "meta_high", "comfort_mid", "budget_common"):
            cfg = tiers.get(tier_name) or {}
            items = {str(n).strip().lower() for n in (cfg.get("items") or [])}
            if low in items:
                pct = float(cfg.get("base_weight_pct", 1.0))
                floor = float(cfg.get("min_div_floor", 0.05))
                est_div = max(floor, self.price_weight_to_divines(pct)) * self.league_phase_multiplier
                return {
                    "tier": tier_name,
                    "base_weight_pct": pct,
                    "min_div_floor": floor,
                    "baseline_divines": round(est_div, 4),
                    "is_always_chase": tier_name == "always_chase_meta",
                }
        cfg = tiers.get("budget_common") or {}
        pct = float(cfg.get("base_weight_pct", 0.25))
        floor = float(cfg.get("min_div_floor", 0.05))
        est_div = max(floor, self.price_weight_to_divines(pct)) * self.league_phase_multiplier
        return {
            "tier": "budget_common",
            "base_weight_pct": pct,
            "min_div_floor": floor,
            "baseline_divines": round(est_div, 4),
            "is_always_chase": False,
        }

    def get_sorted_affix_weights(self, *, slot: str | None = None) -> list[dict[str, Any]]:
        """Return rare affix demand weights sorted descending by weight."""
        raw = self._data.get("rare_affix_weights") or {}
        slot_norm = (slot or "").strip().lower()
        out: list[dict[str, Any]] = []
        for tag, cfg in raw.items():
            if not isinstance(cfg, dict):
                continue
            slots = [str(s).lower() for s in (cfg.get("slots") or [])]
            if slot_norm and slots:
                matched = any(s in slot_norm or slot_norm in s for s in slots)
                if not matched and not (slot_norm.startswith("weapon") and "weapon" in slots):
                    continue
            base_div = float(cfg.get("base_div", 0.3)) * self.league_phase_multiplier
            out.append(
                {
                    "tag": str(tag),
                    "weight": float(cfg.get("weight", 50.0)),
                    "base_divines": round(base_div, 3),
                    "price_weight": self.divines_to_price_weight(base_div),
                    "slots": slots,
                }
            )
        out.sort(key=lambda r: (-r["weight"], -r["base_divines"], r["tag"]))
        return out

    def get_sorted_combo_rules(
        self,
        *,
        slot: str | None = None,
        stage: str | None = None,
    ) -> list[dict[str, Any]]:
        """Return 2-mod and 3-mod affix combination rules sorted descending by cost severity."""
        raw = list(self._data.get("expensive_affix_combos") or [])
        slot_norm = (slot or "").strip().lower()
        stage_norm = (stage or "").strip().lower()
        out: list[dict[str, Any]] = []
        for r in raw:
            if not isinstance(r, dict):
                continue
            slots = [str(s).lower() for s in (r.get("slots") or [])]
            if slot_norm and slots and not any(s == slot_norm or s in slot_norm for s in slots):
                continue
            forbid_in = [str(s).lower() for s in (r.get("forbid_in") or [])]
            min_div = float(r.get("min_divines", 1.0)) * self.league_phase_multiplier
            out.append(
                {
                    "id": str(r.get("id", "")),
                    "label": str(r.get("label", "")),
                    "slots": slots,
                    "required_tags": [str(t) for t in (r.get("required_tags") or [])],
                    "arity": int(r.get("arity", len(r.get("required_tags") or []))),
                    "multiplier": float(r.get("multiplier", 2.0)),
                    "min_divines": round(min_div, 2),
                    "price_weight": self.divines_to_price_weight(min_div),
                    "forbid_in": forbid_in,
                    "allowed_in_stage": (stage_norm not in forbid_in) if stage_norm else True,
                }
            )
        out.sort(key=lambda c: (-c["min_divines"], -c["arity"], -c["multiplier"], c["id"]))
        return out

    def classify_price_tier(self, divines: float) -> str:
        """Map a Divine price to a human-readable tier bucket aligned with stage budgets."""
        d = float(divines)
        if d <= 0.5:
            return "budget"
        if d <= 2.5:
            return "comfort_low"
        if d <= 6.0:
            return "comfort"
        if d <= 20.0:
            return "mid_endgame"
        if d <= 45.0:
            return "high_endgame"
        return "chase_meta"
