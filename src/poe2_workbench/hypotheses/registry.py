"""SQLite-backed toggleable registry for Hypothesis Lab modules."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from poe2_workbench.db.schema import connect_db, ensure_schema


class HypothesisRegistry:
    """Enable/disable experimental hypothesis & advisor modules independently without touching core engine."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        con = connect_db(db_path)
        try:
            ensure_schema(con)
        finally:
            con.close()

    def list_modules(self) -> list[dict[str, Any]]:
        con = connect_db(self.db_path)
        try:
            rows = con.execute(
                """
                SELECT module_name, enabled, description, updated_at
                FROM hypothesis_flags
                ORDER BY module_name
                """
            ).fetchall()
            return [
                {
                    "module": str(r["module_name"]),
                    "enabled": bool(r["enabled"]),
                    "description": str(r["description"]),
                    "updated_at": str(r["updated_at"]),
                }
                for r in rows
            ]
        finally:
            con.close()

    def is_enabled(self, module_name: str) -> bool:
        con = connect_db(self.db_path)
        try:
            row = con.execute(
                "SELECT enabled FROM hypothesis_flags WHERE module_name = ?",
                (module_name,),
            ).fetchone()
            return bool(row["enabled"]) if row is not None else False
        finally:
            con.close()

    def set_enabled(
        self,
        module_name: str,
        enabled: bool,
        description: str | None = None,
    ) -> dict[str, Any]:
        now = datetime.now(timezone.utc).isoformat()
        con = connect_db(self.db_path)
        try:
            row = con.execute(
                "SELECT description FROM hypothesis_flags WHERE module_name = ?",
                (module_name,),
            ).fetchone()
            final_desc = description if description is not None else (str(row["description"]) if row else "Custom hypothesis module")
            con.execute(
                """
                INSERT INTO hypothesis_flags (module_name, enabled, description, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(module_name) DO UPDATE SET
                    enabled = excluded.enabled,
                    description = excluded.description,
                    updated_at = excluded.updated_at
                """,
                (module_name, 1 if enabled else 0, final_desc, now),
            )
            con.commit()
            return {
                "module": module_name,
                "enabled": bool(enabled),
                "description": final_desc,
                "updated_at": now,
            }
        finally:
            con.close()
