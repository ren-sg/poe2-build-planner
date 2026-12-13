"""SQLite database connection and schema management."""

from poe2_workbench.db.schema import connect_db, ensure_schema

__all__ = ["connect_db", "ensure_schema"]
