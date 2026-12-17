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
    sqlite_path: Path = Field(default=Path("data/poe2_workbench.db"))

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
