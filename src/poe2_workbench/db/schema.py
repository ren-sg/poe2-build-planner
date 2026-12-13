"""SQLite + FTS5 + JSON1 schema for PoE2 Research Workbench."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

SCHEMA_VERSION = "2"

DEFAULT_HYPOTHESIS_MODULES: list[tuple[str, int, str]] = [
    (
        "tree_alternatives",
        1,
        "Recommend nearby (1-5 travel pts) or anointable passive nodes for defense, sustain, and comfort pivots.",
    ),
    (
        "unique_experiments",
        1,
        "Discover & test budget, optimal, and defense/comfort-boosting off-meta uniques (with red-mod awareness).",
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
        1,
        "Explore Weapon Set II curse/mark/exposure/debuff swap combos and cross-weapon skill synergies.",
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
    "target_full_dps": 1_000_000,
    "target_phys_max_hit": 6_000,
    "target_ele_max_hit": 18_000,
    "max_active_buttons": 4,
    "prefer_auto_clear": True,
    "min_spirit_margin": 0,
    "avoid_flask_piano": True,
    "require_ele_res_cap": True,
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
    dedup_group TEXT NOT NULL DEFAULT ''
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
"""


def connect_db(db_path: Path) -> sqlite3.Connection:
    """Open SQLite connection with WAL mode and Row factory."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(db_path))
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode = WAL;")
    con.execute("PRAGMA synchronous = NORMAL;")
    con.execute("PRAGMA foreign_keys = ON;")
    return con


def ensure_schema(con: sqlite3.Connection) -> None:
    """Create all tables, indexes, FTS5 table, migrations, default comfort profile, and hypothesis flags."""
    con.executescript(DDL)

    # Idempotent migration for existing DBs created under schema_version 1
    rl_cols = {row[1] for row in con.execute("PRAGMA table_info(research_ledger)").fetchall()}
    if "category" not in rl_cols:
        con.execute("ALTER TABLE research_ledger ADD COLUMN category TEXT NOT NULL DEFAULT 'mechanic'")
    con.execute("CREATE INDEX IF NOT EXISTS idx_research_ledger_category ON research_ledger(category)")

    now = datetime.now(timezone.utc).isoformat()
    for mod_name, default_enabled, desc in DEFAULT_HYPOTHESIS_MODULES:
        con.execute(
            """
            INSERT OR IGNORE INTO hypothesis_flags (module_name, enabled, description, updated_at)
            VALUES (?, ?, ?, ?)
            """,
            (mod_name, default_enabled, desc, now),
        )
    con.execute(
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
    con.execute(
        "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
        ("schema_version", SCHEMA_VERSION),
    )
    con.commit()
