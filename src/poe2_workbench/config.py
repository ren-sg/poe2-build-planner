"""Typed settings loaded from environment variables and `.env`."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


def load_project_settings(settings_path: Path | None = None) -> dict[str, Any]:
    """Load root `settings.yaml` (user-facing control panel) with safe empty-dict fallback."""
    target = settings_path or Path("settings.yaml")
    candidates = [target]
    if not target.is_absolute():
        repo_root = Path(__file__).resolve().parents[2]
        candidates.append(repo_root / target)
    for p in candidates:
        if p.is_file():
            try:
                raw = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
                if isinstance(raw, dict):
                    return raw
            except Exception:
                return {}
    return {}


class Settings(BaseSettings):
    """Workbench runtime configuration (secrets & local paths from `.env`, behavior from root `settings.yaml`)."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    settings_yaml_path: Path = Field(default=Path("settings.yaml"))

    qdrant_url: str = Field(default="http://127.0.0.1:6333")
    qdrant_collection: str = Field(default="poe2_entities")
    qdrant_states_collection: str = Field(default="poe2_build_states")
    qdrant_repairs_collection: str = Field(default="poe2_repair_patterns")
    qdrant_gear_combos_collection: str = Field(default="poe2_gear_combos")
    qdrant_synergies_collection: str = Field(default="poe2_synergies")
    sqlite_path: Path = Field(default=Path("data/poe2_workbench.db"))

    # Economy, pricing & Steam/Trade2 authentication (never logged)
    economy_league: str = Field(default="auto")
    economy_weights_path: Path = Field(default=Path("config/economy_weights.yaml"))
    economy_anchors_path: Path = Field(default=Path("config/economy_anchors.yaml"))
    economy_cache_ttl_hours: int = Field(default=12)
    economy_price_weight_anchor_divines: float = Field(default=100.0)
    trade2_live_mode: str = Field(default="cache_only")  # off | cache_only | guarded_live
    trade2_max_live_queries_per_run: int = Field(default=3)
    poe2_trade_poesessid: str | None = Field(default=None)
    poe2_trade_oauth_token: str | None = Field(default=None)
    poe2_trade_cf_clearance: str | None = Field(default=None)
    poe2_trade_user_agent: str = Field(default="OAuth poe2-workbench/0.1 (contact: local-workbench)")

    embedding_base_url: str = Field(default="http://127.0.0.1:8088/v1")
    embedding_model: str = Field(default="intfloat/multilingual-e5-large")
    embedding_api_key: str = Field(default="local")
    embedding_batch_size: int = Field(default=64)
    embedding_query_prefix: str = Field(default="query: ")
    embedding_passage_prefix: str = Field(default="passage: ")

    pob2_repo_dir: Path = Field(default=Path("vendor/PathOfBuilding-PoE2"))
    neversink_repo_dir: Path = Field(default=Path("vendor/NeverSink-Filter-for-PoE2"))

    pob2_win_builds_dir: Path = Field(
        default=Path("/mnt/c/Users/qq/Documents/Path of Building (PoE2)/Builds")
    )
    poe2_win_filter_dir: Path = Field(default=Path("/mnt/c/Users/qq/Documents/My Games/Path of Exile 2"))

    pob2_worker_url: str = Field(default="http://127.0.0.1:7701")
    pob2_pool_size: int = Field(default=2)

    def project_settings(self) -> dict[str, Any]:
        """Return parsed root `settings.yaml` dict (freshly read so edits take effect immediately)."""
        return load_project_settings(self.settings_yaml_path)

    def synergy_policy(self) -> dict[str, Any]:
        """Return compact synergy recall/revalidation/seeding policy from root `settings.yaml`."""
        raw = self.project_settings().get("synergies") or {}
        freshness = raw.get("freshness") or {}
        seeding = raw.get("seeding") or {}
        quota = raw.get("fresh_exploration_quota") or {}
        return {
            "enabled": bool(raw.get("enabled", True)),
            "recall_mode": str(raw.get("recall_mode", "hints_only")),
            "require_live_recheck": bool(raw.get("require_live_recheck", True)),
            "auto_update_on_recheck": bool(raw.get("auto_update_on_recheck", True)),
            "novelty_decay_alpha": float(raw.get("novelty_decay_alpha", 0.15)),
            "fresh_exploration_quota": {
                "min_graph_queries": int(quota.get("min_graph_queries", 1)),
                "min_isolated_probes": int(quota.get("min_isolated_probes", 1)),
                "min_novel_candidates": int(quota.get("min_novel_candidates", 2)),
            },
            "freshness": {
                "max_age_days": int(freshness.get("max_age_days", 14)),
                "stale_patch_penalty": float(freshness.get("stale_patch_penalty", 0.65)),
                "price_drift_warn_pct": float(freshness.get("price_drift_warn_pct", 50.0)),
                "degrade_ratio": float(freshness.get("degrade_ratio", 0.50)),
            },
            "seeding": {
                "max_candidates_per_run": int(seeding.get("max_candidates_per_run", 24)),
                "max_save_per_run": int(seeding.get("max_save_per_run", 10)),
                "min_dps_gain_pct": float(seeding.get("min_dps_gain_pct", 10.0)),
                "min_ehp_gain_pct": float(seeding.get("min_ehp_gain_pct", 12.0)),
                "min_synergy_bonus_pct": float(seeding.get("min_synergy_bonus_pct", 5.0)),
                "store_rejected_traps": bool(seeding.get("store_rejected_traps", True)),
                "price_tier_caps_divines": dict(
                    seeding.get("price_tier_caps_divines")
                    or {"budget": 5.0, "comfort": 15.0, "endgame": 50.0, "chase": 150.0}
                ),
                "archetype_rigs": dict(
                    seeding.get("archetype_rigs")
                    or {
                        "melee": ["melee_quarterstaff", "melee_2h_mace", "melee_1h_shield", "melee_spear"],
                        "range": ["range_bow", "range_crossbow"],
                        "caster": ["caster_elemental", "caster_chaos"],
                        "summon": ["summon_minion", "summon_totem"],
                    }
                ),
            },
        }

    def defense_policy(self) -> dict[str, Any]:
        """Return pool_mode (Life vs ES, no uncontrolled hybrid) and diminishing-returns thresholds from settings.yaml."""
        raw = self.project_settings().get("defense_policy") or {}
        dr = raw.get("diminishing_returns") or {}
        rng = raw.get("hybrid_forbidden_es_share_range") or [0.22, 0.72]
        return {
            "pool_mode": str(raw.get("pool_mode", "auto_no_hybrid")).strip().lower(),
            "hybrid_forbidden_es_share_range": [float(rng[0]), float(rng[1])] if len(rng) == 2 else [0.22, 0.72],
            "require_es_recovery_for_melee_es": bool(raw.get("require_es_recovery_for_melee_es", True)),
            "allow_base_compromise_for_affixes": bool(raw.get("allow_base_compromise_for_affixes", True)),
            "diminishing_returns": {
                "soft_mult": float(dr.get("soft_mult", 0.45)),
                "hard_mult": float(dr.get("hard_mult", 0.12)),
                "evade_chance_pct": dict(dr.get("evade_chance_pct") or {"soft_cap": 72.0, "hard_cap": 84.0}),
                "armour": dict(dr.get("armour") or {"soft_cap": 15000.0, "hard_cap": 28000.0}),
                "pure_life": dict(
                    dr.get("pure_life")
                    or {
                        "budget": {"soft_cap": 2200.0, "hard_cap": 3000.0},
                        "comfort": {"soft_cap": 2600.0, "hard_cap": 3500.0},
                        "endgame": {"soft_cap": 3400.0, "hard_cap": 4500.0},
                    }
                ),
                "pure_es": dict(
                    dr.get("pure_es")
                    or {
                        "budget": {"soft_cap": 4000.0, "hard_cap": 6000.0},
                        "comfort": {"soft_cap": 5500.0, "hard_cap": 8000.0},
                        "endgame": {"soft_cap": 8500.0, "hard_cap": 12000.0},
                    }
                ),
                "defense_tree_share": dict(dr.get("defense_tree_share") or {"soft_cap": 0.38, "hard_cap": 0.48}),
            },
        }

    def tree_optimization(self) -> dict[str, Any]:
        """Return passive tree optimization algorithm settings from root settings.yaml."""
        raw = self.project_settings().get("tree_optimization") or {}
        js = raw.get("jewel_sockets") or {}
        rt = raw.get("routing") or {}
        sc = raw.get("starter_and_comfort") or {}
        br = raw.get("bridge_shortcuts") or {}
        ks = raw.get("knapsack_swaps") or {}
        return {
            "jewel_sockets": {
                "static_reward": float(js.get("static_reward", 6.2)),
                "live_roi_multiplier": float(js.get("live_roi_multiplier", 0.65)),
                "max_travel_points": int(js.get("max_travel_points", 3)),
                "dead_bridge_notable_penalty": float(js.get("dead_bridge_notable_penalty", 2.5)),
                "allow_drop_socketed_in_optimize": bool(js.get("allow_drop_socketed_in_optimize", True)),
            },
            "routing": {
                "dead_notable_traversal_penalty": float(rt.get("dead_notable_traversal_penalty", 2.4)),
                "attr_highway_penalty": float(rt.get("attr_highway_penalty", 0.25)),
                "useful_node_discount": float(rt.get("useful_node_discount", 0.35)),
                "starter_zone_discount": float(rt.get("starter_zone_discount", 0.20)),
            },
            "starter_and_comfort": {
                "starter_radius_hops": int(sc.get("starter_radius_hops", 6)),
                "starter_node_bonus": float(sc.get("starter_node_bonus", 0.40)),
                "one_point_bonus": float(sc.get("one_point_bonus", 0.50)),
                "comfort_stat_bonus": float(sc.get("comfort_stat_bonus", 0.30)),
                "guarantee_nearby_hops": int(sc.get("guarantee_nearby_hops", 2)),
            },
            "bridge_shortcuts": {
                "enabled": bool(br.get("enabled", True)),
                "max_bridge_points": int(br.get("max_bridge_points", 3)),
                "min_existing_tree_distance": int(br.get("min_existing_tree_distance", 6)),
                "max_net_extra_points": int(br.get("max_net_extra_points", 1)),
                "max_candidates_per_pass": int(br.get("max_candidates_per_pass", 10)),
            },
            "knapsack_swaps": {
                "enabled": bool(ks.get("enabled", True)),
                "max_drop_branches": int(ks.get("max_drop_branches", 2)),
                "max_add_branches": int(ks.get("max_add_branches", 4)),
                "max_budget_points": int(ks.get("max_budget_points", 10)),
                "min_total_gain": float(ks.get("min_total_gain", 0.45)),
                "collapse_dead_corridors": bool(ks.get("collapse_dead_corridors", True)),
            },
        }


def get_settings() -> Settings:
    """Return a freshly loaded Settings instance."""
    return Settings()
