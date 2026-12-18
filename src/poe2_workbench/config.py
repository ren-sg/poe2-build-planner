"""Typed settings loaded from environment variables and `.env`."""

from __future__ import annotations

from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Workbench runtime configuration."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    qdrant_url: str = Field(default="http://127.0.0.1:6333")
    qdrant_collection: str = Field(default="poe2_entities")
    qdrant_states_collection: str = Field(default="poe2_build_states")
    qdrant_repairs_collection: str = Field(default="poe2_repair_patterns")
    qdrant_gear_combos_collection: str = Field(default="poe2_gear_combos")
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


def get_settings() -> Settings:
    """Return a freshly loaded Settings instance."""
    return Settings()
