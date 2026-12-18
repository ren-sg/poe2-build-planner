"""SQLite + FTS5 + JSON1 schema and Database manager for PoE2 Research Workbench."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCHEMA_VERSION = "4"

DEFAULT_HYPOTHESIS_MODULES: list[tuple[str, int, str]] = [
    (
        "tree_alternatives",
        1,
        "Recommend nearby (1-5 travel pts) or anointable passive nodes for defense, sustain, and comfort pivots.",
    ),
    (
        "unique_experiments",
        1,
        "Discover & test budget, optimal, and defense/comfort-boosting off-meta uniques (with red-mod & league awareness).",
    ),
    (
        "gear_realism_guard",
        1,
        "Validate rare items & jewels against SQLite affix tiers to prevent mirror-tier 6xT1 PoB-warrior gear.",
    ),
    (
        "poeninja_calibration",
        1,
        "Optional calibration helper to extract compact (<600 token) mechanical patterns from poe.ninja reference builds.",
    ),
    (
        "weapon_swap_combos",
        0,
        "Opt-in only (OFF by default per user comfort preference): explore Weapon Set II swap combos.",
    ),
]

DEFAULT_TRIAD_WEIGHTS = {
    "dps": 0.35,
    "defense": 0.35,
    "comfort": 0.30,
}

DEFAULT_COMFORT_WEIGHTS = {
    "button_economy": 0.20,
    "clear_aoe": 0.20,
    "mobility_clear_speed": 0.15,
    "resource_sustain": 0.15,
    "defensive_ergonomics": 0.20,
    "clunk_penalty": 0.10,
}

DEFAULT_COMFORT_CONSTRAINTS = {
    "priority_triad": ["defense", "dps", "comfort"],
    "triad_weights": DEFAULT_TRIAD_WEIGHTS,
    "min_full_dps": 1_000_000,
    "target_full_dps": 5_000_000,
    "target_ehp": 25_000,
    "target_phys_max_hit": 8_000,
    "target_ele_max_hit": 25_000,
    "min_aoe_radius": 1.4,
    "max_active_buttons": 4,
    "max_unique_items": 3,
    "prefer_auto_clear": True,
    "min_spirit_margin": 0,
    "avoid_flask_piano": True,
    "avoid_weapon_swap": True,
    "require_ele_res_cap": True,
    "require_mana_sustain": True,
    "require_non_negative_life_regen": True,
    "min_chaos_res": 0,
    "require_layered_defense": True,
    "prefer_passive_defense": True,
}

DDL = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS entities (
    id TEXT PRIMARY KEY,
    entity_type TEXT NOT NULL,
    name TEXT NOT NULL,
    slot TEXT NOT NULL DEFAULT '',
    sub_type TEXT NOT NULL DEFAULT '',
    base_name TEXT NOT NULL DEFAULT '',
    tags_json TEXT NOT NULL DEFAULT '[]',
    search_text TEXT NOT NULL,
    summary_mods TEXT NOT NULL DEFAULT '',
    support_status TEXT NOT NULL DEFAULT 'NONE',
    supported_mod_count INTEGER NOT NULL DEFAULT 0,
    partial_mod_count INTEGER NOT NULL DEFAULT 0,
    unsupported_mod_count INTEGER NOT NULL DEFAULT 0,
    data_json TEXT NOT NULL DEFAULT '{}',
    content_hash TEXT NOT NULL,
    embed_eligible INTEGER NOT NULL DEFAULT 1,
    dedup_group TEXT NOT NULL DEFAULT '',
    is_obtainable INTEGER NOT NULL DEFAULT 1,
    league TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_entities_type ON entities(entity_type);
CREATE INDEX IF NOT EXISTS idx_entities_slot ON entities(slot);
CREATE INDEX IF NOT EXISTS idx_entities_name ON entities(name);
CREATE INDEX IF NOT EXISTS idx_entities_support ON entities(support_status);
CREATE INDEX IF NOT EXISTS idx_entities_embed ON entities(embed_eligible);

CREATE TABLE IF NOT EXISTS entity_mods (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    entity_id TEXT NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
    section TEXT NOT NULL,
    line_index INTEGER NOT NULL,
    text TEXT NOT NULL,
    support_status TEXT NOT NULL,
    unparsed_extra TEXT,
    parsed_mods_json TEXT NOT NULL DEFAULT '[]'
);

CREATE INDEX IF NOT EXISTS idx_entity_mods_entity ON entity_mods(entity_id);
CREATE INDEX IF NOT EXISTS idx_entity_mods_status ON entity_mods(support_status);
CREATE INDEX IF NOT EXISTS idx_entity_mods_section ON entity_mods(section);

CREATE TABLE IF NOT EXISTS tree_nodes (
    node_id INTEGER PRIMARY KEY,
    entity_id TEXT NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
    node_type TEXT NOT NULL,
    name TEXT NOT NULL,
    ascendancy_name TEXT,
    class_start_index INTEGER,
    x REAL,
    y REAL,
    group_id INTEGER,
    orbit INTEGER,
    orbit_index INTEGER,
    recipe_json TEXT,
    is_multiple_choice INTEGER NOT NULL DEFAULT 0,
    unknown_flag INTEGER NOT NULL DEFAULT 0,
    extra_flag INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_tree_nodes_type ON tree_nodes(node_type);
CREATE INDEX IF NOT EXISTS idx_tree_nodes_asc ON tree_nodes(ascendancy_name);

CREATE TABLE IF NOT EXISTS tree_edges (
    src INTEGER NOT NULL,
    dst INTEGER NOT NULL,
    PRIMARY KEY (src, dst)
);

CREATE VIRTUAL TABLE IF NOT EXISTS entities_fts USING fts5(
    entity_id UNINDEXED,
    entity_type,
    name,
    slot,
    tags,
    search_text,
    tokenize='porter unicode61 remove_diacritics 2'
);

-- Persistent tables preserved across game-data syncs
CREATE TABLE IF NOT EXISTS embedding_cache (
    entity_id TEXT NOT NULL,
    model_id TEXT NOT NULL,
    text_hash TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (entity_id, model_id)
);

CREATE TABLE IF NOT EXISTS research_ledger (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    topic TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT 'mechanic',
    tags_json TEXT NOT NULL DEFAULT '[]',
    entity_ids_json TEXT NOT NULL DEFAULT '[]',
    verdict TEXT NOT NULL,
    summary TEXT NOT NULL,
    details_json TEXT NOT NULL DEFAULT '{}',
    pob2_commit TEXT,
    is_stale INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS hypothesis_flags (
    module_name TEXT PRIMARY KEY,
    enabled INTEGER NOT NULL DEFAULT 1,
    description TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS comfort_profiles (
    name TEXT PRIMARY KEY,
    weights_json TEXT NOT NULL,
    constraints_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS user_feedback (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    target_type TEXT NOT NULL,
    target_id TEXT NOT NULL,
    rating INTEGER,
    tags_json TEXT NOT NULL DEFAULT '[]',
    note TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS patch_notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    version TEXT NOT NULL,
    source_url TEXT,
    title TEXT NOT NULL,
    fetched_at TEXT NOT NULL,
    raw_text TEXT NOT NULL,
    matched_count INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS patch_note_mentions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    patch_note_id INTEGER NOT NULL REFERENCES patch_notes(id) ON DELETE CASCADE,
    section TEXT NOT NULL,
    bullet_text TEXT NOT NULL,
    entity_id TEXT,
    entity_name TEXT,
    status TEXT NOT NULL DEFAULT 'PENDING_IN_POB2'
);

CREATE INDEX IF NOT EXISTS idx_patch_mentions_entity ON patch_note_mentions(entity_id);
CREATE INDEX IF NOT EXISTS idx_patch_mentions_patch ON patch_note_mentions(patch_note_id);

-- State Machine synthesis run & checkpoint persistence
CREATE TABLE IF NOT EXISTS synthesis_runs (
    run_id TEXT PRIMARY KEY,
    build_name TEXT NOT NULL,
    archetype TEXT NOT NULL,
    stage_preset TEXT NOT NULL,
    status TEXT NOT NULL,
    final_stage TEXT NOT NULL,
    iterations INTEGER NOT NULL DEFAULT 0,
    backtracks INTEGER NOT NULL DEFAULT 0,
    triad_score REAL NOT NULL DEFAULT 0.0,
    full_dps REAL NOT NULL DEFAULT 0.0,
    total_ehp REAL NOT NULL DEFAULT 0.0,
    phys_max_hit REAL NOT NULL DEFAULT 0.0,
    summary_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS synthesis_checkpoints (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL REFERENCES synthesis_runs(run_id) ON DELETE CASCADE,
    iteration INTEGER NOT NULL,
    stage TEXT NOT NULL,
    triad_score REAL NOT NULL DEFAULT 0.0,
    full_dps REAL NOT NULL DEFAULT 0.0,
    total_ehp REAL NOT NULL DEFAULT 0.0,
    passed_hard_gates INTEGER NOT NULL DEFAULT 0,
    snapshot_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_synth_ckpt_run ON synthesis_checkpoints(run_id);

-- Economy, pricing, currency rates, combo cache, editable weights & API soft-lock state (Schema v4)
CREATE TABLE IF NOT EXISTS economy_snapshots (
    snapshot_id TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    league TEXT NOT NULL,
    divine_to_exalt REAL NOT NULL DEFAULT 0.0,
    divine_to_chaos REAL NOT NULL DEFAULT 0.0,
    item_count INTEGER NOT NULL DEFAULT 0,
    fetched_at TEXT NOT NULL,
    meta_json TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS currency_rates (
    currency_name TEXT NOT NULL,
    league TEXT NOT NULL,
    divine_value REAL NOT NULL DEFAULT 0.0,
    exalt_value REAL NOT NULL DEFAULT 0.0,
    chaos_value REAL NOT NULL DEFAULT 0.0,
    price_weight REAL NOT NULL DEFAULT 0.0,
    source TEXT NOT NULL DEFAULT 'baseline',
    updated_at TEXT NOT NULL,
    PRIMARY KEY (currency_name, league)
);

CREATE TABLE IF NOT EXISTS unique_prices_current (
    entity_id TEXT NOT NULL,
    name TEXT NOT NULL,
    slot TEXT NOT NULL DEFAULT '',
    league TEXT NOT NULL,
    divine_value REAL NOT NULL DEFAULT 0.0,
    exalt_value REAL NOT NULL DEFAULT 0.0,
    chaos_value REAL NOT NULL DEFAULT 0.0,
    price_weight REAL NOT NULL DEFAULT 0.0,
    listing_count INTEGER NOT NULL DEFAULT 0,
    price_tier TEXT NOT NULL DEFAULT 'budget',
    base_weight_pct REAL NOT NULL DEFAULT 10.0,
    trend_7d_pct REAL NOT NULL DEFAULT 0.0,
    manual_override_div REAL,
    confidence REAL NOT NULL DEFAULT 0.5,
    source TEXT NOT NULL DEFAULT 'baseline',
    updated_at TEXT NOT NULL,
    PRIMARY KEY (name, league)
);

CREATE INDEX IF NOT EXISTS idx_uprice_league_div ON unique_prices_current(league, divine_value);
CREATE INDEX IF NOT EXISTS idx_uprice_slot_div ON unique_prices_current(slot, divine_value);
CREATE INDEX IF NOT EXISTS idx_uprice_tier ON unique_prices_current(price_tier);

CREATE TABLE IF NOT EXISTS unique_price_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    entity_id TEXT NOT NULL DEFAULT '',
    name TEXT NOT NULL,
    league TEXT NOT NULL,
    divine_value REAL NOT NULL DEFAULT 0.0,
    chaos_value REAL NOT NULL DEFAULT 0.0,
    price_weight REAL NOT NULL DEFAULT 0.0,
    listing_count INTEGER NOT NULL DEFAULT 0,
    source TEXT NOT NULL DEFAULT 'poeninja',
    recorded_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_uhist_name_league ON unique_price_history(name, league, recorded_at);

CREATE TABLE IF NOT EXISTS rare_combo_prices (
    combo_key TEXT PRIMARY KEY,
    slot TEXT NOT NULL,
    base_category TEXT NOT NULL DEFAULT '',
    affix_tags_json TEXT NOT NULL DEFAULT '[]',
    tier_bucket TEXT NOT NULL DEFAULT 'comfort',
    league TEXT NOT NULL DEFAULT 'Standard',
    median_div REAL NOT NULL DEFAULT 0.0,
    p25_div REAL NOT NULL DEFAULT 0.0,
    price_weight REAL NOT NULL DEFAULT 0.0,
    sample_count INTEGER NOT NULL DEFAULT 0,
    scarcity_score REAL NOT NULL DEFAULT 0.0,
    source TEXT NOT NULL DEFAULT 'analytical',
    fetched_at TEXT NOT NULL,
    expires_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_rare_combo_slot ON rare_combo_prices(slot, league);

CREATE TABLE IF NOT EXISTS economy_weights (
    weight_key TEXT PRIMARY KEY,
    category TEXT NOT NULL,
    payload_json TEXT NOT NULL DEFAULT '{}',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS api_rate_limit_state (
    provider TEXT PRIMARY KEY,
    blocked_until TEXT NOT NULL DEFAULT '',
    remaining_quota INTEGER NOT NULL DEFAULT 100,
    window_seconds INTEGER NOT NULL DEFAULT 60,
    last_status INTEGER NOT NULL DEFAULT 200,
    auth_status TEXT NOT NULL DEFAULT 'ok',
    last_headers_json TEXT NOT NULL DEFAULT '{}',
    updated_at TEXT NOT NULL
);
"""


class WorkbenchDatabase:
    """Managed SQLite connection with WAL mode, migrations, and schema bootstrapping."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self._conn: sqlite3.Connection | None = None

    def connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(str(self.db_path))
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA journal_mode = WAL;")
        con.execute("PRAGMA synchronous = NORMAL;")
        con.execute("PRAGMA foreign_keys = ON;")
        return con

    def ensure_schema(self, con: sqlite3.Connection | None = None) -> None:
        owns = con is None
        conn = con or self.connect()
        try:
            conn.executescript(DDL)

            rl_cols = {row[1] for row in conn.execute("PRAGMA table_info(research_ledger)").fetchall()}
            if "category" not in rl_cols:
                conn.execute("ALTER TABLE research_ledger ADD COLUMN category TEXT NOT NULL DEFAULT 'mechanic'")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_research_ledger_category ON research_ledger(category)")

            ent_cols = {row[1] for row in conn.execute("PRAGMA table_info(entities)").fetchall()}
            if "is_obtainable" not in ent_cols:
                conn.execute("ALTER TABLE entities ADD COLUMN is_obtainable INTEGER NOT NULL DEFAULT 1")
            if "league" not in ent_cols:
                conn.execute("ALTER TABLE entities ADD COLUMN league TEXT NOT NULL DEFAULT ''")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_entities_obtainable ON entities(is_obtainable)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_entities_league ON entities(league)")

            now = datetime.now(timezone.utc).isoformat()
            for mod_name, default_enabled, desc in DEFAULT_HYPOTHESIS_MODULES:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO hypothesis_flags (module_name, enabled, description, updated_at)
                    VALUES (?, ?, ?, ?)
                    """,
                    (mod_name, default_enabled, desc, now),
                )
            conn.execute(
                """
                INSERT OR IGNORE INTO comfort_profiles (name, weights_json, constraints_json, updated_at)
                VALUES (?, ?, ?, ?)
                """,
                (
                    "default",
                    json.dumps(DEFAULT_COMFORT_WEIGHTS),
                    json.dumps(DEFAULT_COMFORT_CONSTRAINTS),
                    now,
                ),
            )
            conn.execute(
                "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
                ("schema_version", SCHEMA_VERSION),
            )
            conn.commit()
        finally:
            if owns:
                conn.close()

    def __enter__(self) -> sqlite3.Connection:
        self._conn = self.connect()
        return self._conn

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        if self._conn is not None:
            if exc_type is None:
                self._conn.commit()
            else:
                self._conn.rollback()
            self._conn.close()
            self._conn = None


def connect_db(db_path: Path) -> sqlite3.Connection:
    """Open SQLite connection with WAL mode and Row factory."""
    return WorkbenchDatabase(db_path).connect()


def ensure_schema(con: sqlite3.Connection) -> None:
    """Create all tables, indexes, FTS5 table, migrations, default comfort profile, and hypothesis flags."""
    WorkbenchDatabase(Path(":memory:")).ensure_schema(con)
