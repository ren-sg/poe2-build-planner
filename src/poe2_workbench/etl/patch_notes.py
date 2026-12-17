"""PoE2 Patch Notes ingestion, entity cross-referencing, and staleness flagging."""

from __future__ import annotations

import html
import json
import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

from poe2_workbench.db.schema import WorkbenchDatabase


@dataclass
class PatchNoteIngestResult:
    patch_note_id: int
    version: str
    title: str
    bullets_parsed: int
    entity_mentions: int
    unique_entities_affected: int
    stale_ledger_ids: list[int]


class PatchNotesIngestor:
    """Parses PoE2 patch notes, cross-references SQLite entities, and flags stale ledger entries."""

    STOP_NAMES = {
        "life", "mana", "fire", "cold", "chaos", "armour", "evasion", "shock",
        "freeze", "ignite", "bleed", "poison", "spirit", "charge", "damage",
        "attack", "spell", "minion", "totem", "curse", "banner", "aura",
        "guard", "ward", "focus", "staff", "shield", "strength", "dexterity",
        "intelligence",
    }

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db = WorkbenchDatabase(db_path)

    @staticmethod
    def html_to_lines(raw_html: str) -> str:
        text = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", "\n", raw_html)
        text = re.sub(r"(?i)</?(p|div|li|br|h[1-6]|tr)[^>]*>", "\n", text)
        text = re.sub(r"<[^>]+>", " ", text)
        text = html.unescape(text)
        lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in text.splitlines()]
        return "\n".join(ln for ln in lines if ln)

    @classmethod
    def fetch_text(cls, source: str) -> tuple[str, str | None]:
        if source.startswith(("http://", "https://")):
            resp = httpx.get(
                source,
                timeout=20.0,
                follow_redirects=True,
                headers={"User-Agent": "poe2-research-workbench/0.2"},
            )
            resp.raise_for_status()
            ctype = resp.headers.get("content-type", "").lower()
            body = resp.text
            if "html" in ctype or "<html" in body[:500].lower():
                return cls.html_to_lines(body), source
            return body, source
        path = Path(source)
        return path.read_text(encoding="utf-8"), str(path)

    @staticmethod
    def split_sections_and_bullets(raw_text: str) -> list[tuple[str, str]]:
        section = "General"
        bullets: list[tuple[str, str]] = []
        heading_re = re.compile(r"^(?:#{1,4}\s+(.+)|([A-Z][A-Za-z0-9 &/\-]{2,45}):?\s*)$")
        bullet_re = re.compile(r"^(?:[-*•]\s+|\d+\.\s+)(.+)$")
        for line in raw_text.splitlines():
            ln = line.strip()
            if not ln:
                continue
            m_b = bullet_re.match(ln)
            if m_b:
                bullets.append((section, m_b.group(1).strip()))
                continue
            m_h = heading_re.match(ln)
            if m_h and len(ln) <= 60 and not ln.endswith("."):
                section = (m_h.group(1) or m_h.group(2) or section).strip(" :#")
                continue
            if len(ln) >= 20:
                bullets.append((section, ln))
        return bullets

    def _load_entity_name_index(self, con: sqlite3.Connection) -> list[tuple[re.Pattern[str], str, str]]:
        rows = con.execute(
            """
            SELECT id, name, entity_type FROM entities
            WHERE entity_type IN ('unique', 'keystone', 'active_skill', 'support_gem', 'ascendancy_node', 'notable')
              AND LENGTH(name) >= 4
            ORDER BY LENGTH(name) DESC
            """
        ).fetchall()
        seen_names: set[str] = set()
        matchers: list[tuple[re.Pattern[str], str, str]] = []
        for r in rows:
            name = str(r["name"]).strip()
            low = name.lower()
            if low in self.STOP_NAMES or low in seen_names:
                continue
            seen_names.add(low)
            pat = re.compile(rf"(?<![A-Za-z0-9]){re.escape(name)}(?![A-Za-z0-9])", re.IGNORECASE)
            matchers.append((pat, str(r["id"]), name))
        return matchers

    def ingest(
        self,
        source: str,
        version: str,
        *,
        title: str | None = None,
        raw_text_override: str | None = None,
    ) -> PatchNoteIngestResult:
        raw_text, src_url = (raw_text_override, source) if raw_text_override is not None else self.fetch_text(source)
        doc_title = title or f"PoE2 Patch {version}"
        bullets = self.split_sections_and_bullets(raw_text)

        self.db.ensure_schema()
        now = datetime.now(timezone.utc).isoformat()
        stale_ids: list[int] = []

        with self.db as con:
            matchers = self._load_entity_name_index(con)
            mention_rows: list[tuple[str, str, str | None, str | None, str]] = []
            affected_entity_ids: set[str] = set()

            for section, bullet in bullets:
                matched_any = False
                for pat, eid, ename in matchers:
                    if pat.search(bullet):
                        mention_rows.append((section, bullet, eid, ename, "PENDING_IN_POB2"))
                        affected_entity_ids.add(eid)
                        matched_any = True
                if not matched_any and any(
                    kw in section.lower() for kw in ("skill", "unique", "passive", "ascend", "defence", "balance")
                ):
                    mention_rows.append((section, bullet, None, None, "UNLINKED"))

            cur = con.execute(
                """
                INSERT INTO patch_notes (version, source_url, title, fetched_at, raw_text, matched_count)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (version, src_url, doc_title, now, raw_text, len(affected_entity_ids)),
            )
            patch_id = int(cur.lastrowid)
            con.executemany(
                """
                INSERT INTO patch_note_mentions (patch_note_id, section, bullet_text, entity_id, entity_name, status)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                [(patch_id, sec, b, eid, ename, st) for sec, b, eid, ename, st in mention_rows],
            )
            if affected_entity_ids:
                for lr in con.execute("SELECT id, entity_ids_json FROM research_ledger WHERE is_stale = 0").fetchall():
                    try:
                        refs = set(json.loads(lr["entity_ids_json"] or "[]"))
                    except Exception:
                        refs = set()
                    if refs & affected_entity_ids:
                        stale_ids.append(int(lr["id"]))
                if stale_ids:
                    con.executemany(
                        "UPDATE research_ledger SET is_stale = 1 WHERE id = ?",
                        [(lid,) for lid in stale_ids],
                    )

        return PatchNoteIngestResult(
            patch_note_id=patch_id,
            version=version,
            title=doc_title,
            bullets_parsed=len(bullets),
            entity_mentions=sum(1 for m in mention_rows if m[2] is not None),
            unique_entities_affected=len(affected_entity_ids),
            stale_ledger_ids=stale_ids,
        )

    def get_alerts(self, version: str | None = None, limit: int = 30) -> list[dict[str, Any]]:
        self.db.ensure_schema()
        with self.db as con:
            sql = """
                SELECT pn.version, m.section, m.entity_id, m.entity_name, m.status, m.bullet_text
                FROM patch_note_mentions m
                JOIN patch_notes pn ON pn.id = m.patch_note_id
                WHERE m.entity_id IS NOT NULL
            """
            params: list[Any] = []
            if version:
                sql += " AND pn.version = ?"
                params.append(version)
            sql += " ORDER BY m.id DESC LIMIT ?"
            params.append(limit)
            return [dict(r) for r in con.execute(sql, params).fetchall()]


def ingest_patch_notes(
    source: str,
    version: str,
    db_path: Path,
    title: str | None = None,
    raw_text_override: str | None = None,
) -> PatchNoteIngestResult:
    """Backward-compatible facade for PatchNotesIngestor.ingest."""
    return PatchNotesIngestor(db_path=db_path).ingest(
        source=source, version=version, title=title, raw_text_override=raw_text_override
    )


def get_patch_note_alerts(db_path: Path, version: str | None = None, limit: int = 30) -> list[dict[str, Any]]:
    """Backward-compatible facade for PatchNotesIngestor.get_alerts."""
    return PatchNotesIngestor(db_path=db_path).get_alerts(version=version, limit=limit)
