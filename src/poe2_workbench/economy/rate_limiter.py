"""Soft-lock-safe API rate-limit governor with GGG X-Rate-Limit header parsing & SQLite persistence."""

from __future__ import annotations

import json
import sqlite3
import time
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from poe2_workbench.db.schema import WorkbenchDatabase


@dataclass
class RateDecision:
    allowed: bool
    reason: str
    wait_seconds: float = 0.0
    remaining_quota: int = 0


class RateLimitGovernor:
    """Prevents IP/account soft-locks against GGG Trade2, poe.ninja, and poe2scout APIs.

    Features:
    - Parses dynamic `X-Rate-Limit-Ip` / `X-Rate-Limit-Ip-State` and
      `X-Rate-Limit-Account` / `X-Rate-Limit-Account-State` headers (`limit:interval:timeout`).
    - Persists cooldowns (`blocked_until`) and auth expiry (`401/403`) in SQLite `api_rate_limit_state`.
    - Enforces a safety margin (blocks proactively when < 30% quota remains in any window).
    - Enforces a hard per-run live query cap (`max_live_queries`) for surgical Trade2 calls.
    """

    def __init__(
        self,
        db_path: Path,
        *,
        safety_margin_ratio: float = 0.30,
        min_spacing_seconds: dict[str, float] | None = None,
    ) -> None:
        self.db_path = db_path
        self.safety_margin_ratio = safety_margin_ratio
        self.min_spacing = min_spacing_seconds or {
            "poeninja": 0.65,
            "poe2scout": 0.85,
            "trade2": 2.60,
        }
        self._last_call_ts: dict[str, float] = {}
        self._run_counts: dict[str, int] = {}

    @staticmethod
    def parse_ggg_rules(limit_header: str, state_header: str) -> list[dict[str, int]]:
        """Parse GGG colon-separated `limit:window:timeout` and `used:window:active_timeout` pairs."""
        parsed: list[dict[str, int]] = []
        if not limit_header or not state_header:
            return parsed
        limits = [p.strip() for p in limit_header.split(",") if p.strip()]
        states = [p.strip() for p in state_header.split(",") if p.strip()]
        for lim_s, st_s in zip(limits, states, strict=False):
            try:
                max_req, window_s, penalty_s = (int(x) for x in lim_s.split(":")[:3])
                used_req, _st_win, active_timeout = (int(x) for x in st_s.split(":")[:3])
                parsed.append(
                    {
                        "limit": max_req,
                        "window": window_s,
                        "penalty": penalty_s,
                        "used": used_req,
                        "remaining": max(0, max_req - used_req),
                        "active_timeout": active_timeout,
                    }
                )
            except ValueError:
                continue
        return parsed

    def _read_state(self, provider: str) -> dict[str, Any] | None:
        if not self.db_path.is_file():
            return None
        try:
            con = sqlite3.connect(str(self.db_path))
            con.row_factory = sqlite3.Row
            row = con.execute(
                "SELECT * FROM api_rate_limit_state WHERE provider = ?",
                (provider,),
            ).fetchone()
            con.close()
            return dict(row) if row else None
        except sqlite3.Error:
            return None

    def _write_state(
        self,
        provider: str,
        *,
        blocked_until: str,
        remaining_quota: int,
        window_seconds: int,
        last_status: int,
        auth_status: str,
        headers_summary: dict[str, Any],
    ) -> None:
        db = WorkbenchDatabase(self.db_path)
        db.ensure_schema()
        now = datetime.now(timezone.utc).isoformat()
        with db as con:
            con.execute(
                """
                INSERT OR REPLACE INTO api_rate_limit_state
                    (provider, blocked_until, remaining_quota, window_seconds,
                     last_status, auth_status, last_headers_json, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    provider,
                    blocked_until,
                    remaining_quota,
                    window_seconds,
                    last_status,
                    auth_status,
                    json.dumps(headers_summary, ensure_ascii=False),
                    now,
                ),
            )

    def can_request(self, provider: str, *, max_run_queries: int | None = None) -> RateDecision:
        """Check persistent cooldowns, auth state, safety quota, and per-run query budget before calling API."""
        if max_run_queries is not None and self._run_counts.get(provider, 0) >= max_run_queries:
            return RateDecision(
                allowed=False,
                reason=f"per_run_cap_reached ({self._run_counts.get(provider, 0)}/{max_run_queries})",
            )

        st = self._read_state(provider)
        now = datetime.now(timezone.utc)
        if st:
            if st.get("auth_status") == "expired" and provider == "trade2":
                # Still respect expiry until cooldown clears or user refreshes POESESSID
                blocked_str = str(st.get("blocked_until") or "")
                if blocked_str:
                    try:
                        b_dt = datetime.fromisoformat(blocked_str)
                        if b_dt > now:
                            return RateDecision(
                                allowed=False,
                                reason="trade2_auth_expired_refresh_POESESSID",
                                wait_seconds=(b_dt - now).total_seconds(),
                            )
                    except ValueError:
                        pass

            blocked_str = str(st.get("blocked_until") or "")
            if blocked_str:
                try:
                    b_dt = datetime.fromisoformat(blocked_str)
                    if b_dt > now:
                        return RateDecision(
                            allowed=False,
                            reason=f"cooldown_active_until_{blocked_str}",
                            wait_seconds=round((b_dt - now).total_seconds(), 1),
                            remaining_quota=int(st.get("remaining_quota") or 0),
                        )
                except ValueError:
                    pass

        return RateDecision(allowed=True, reason="ok", remaining_quota=int((st or {}).get("remaining_quota") or 100))

    def throttle_spacing(self, provider: str) -> None:
        """Polite per-provider spacing without blocking on long cooldowns."""
        spacing = self.min_spacing.get(provider, 0.75)
        last = self._last_call_ts.get(provider, 0.0)
        elapsed = time.monotonic() - last
        if last > 0 and elapsed < spacing:
            time.sleep(spacing - elapsed)
        self._last_call_ts[provider] = time.monotonic()

    def record_response(
        self,
        provider: str,
        status_code: int,
        headers: Mapping[str, str],
    ) -> RateDecision:
        """Parse response headers, persist rate-limit state, and trip circuit-breaker on 429 or low quota."""
        self._run_counts[provider] = self._run_counts.get(provider, 0) + 1
        lower_h = {k.lower(): v for k, v in headers.items()}
        now = datetime.now(timezone.utc)

        rules: list[dict[str, int]] = []
        for prefix in ("x-rate-limit-account", "x-rate-limit-ip"):
            lim = lower_h.get(prefix, "")
            st = lower_h.get(f"{prefix}-state", "")
            if lim and st:
                rules.extend(self.parse_ggg_rules(lim, st))

        min_remaining = min((r["remaining"] for r in rules), default=100)
        shortest_window = min((r["window"] for r in rules), default=60)
        active_timeout = max((r["active_timeout"] for r in rules), default=0)

        retry_after = 0
        if "retry-after" in lower_h:
            try:
                retry_after = int(float(lower_h["retry-after"]))
            except ValueError:
                retry_after = 120

        blocked_seconds = 0
        auth_status = "ok"
        reason = "ok"

        if status_code in {401, 403}:
            auth_status = "expired"
            blocked_seconds = 600
            reason = "auth_expired_or_cloudflare_challenge"
        elif status_code == 429 or active_timeout > 0:
            blocked_seconds = max(active_timeout, retry_after, 120)
            reason = f"rate_limited_429_cooldown_{blocked_seconds}s"
        elif rules:
            # Proactive soft-lock guard: if ANY rule drops below safety margin (e.g. <30% left),
            # pause until that window expires so we NEVER trigger a 429 IP blackout!
            for r in rules:
                threshold = max(1, int(r["limit"] * self.safety_margin_ratio))
                if r["remaining"] <= threshold:
                    blocked_seconds = max(blocked_seconds, min(r["window"], 90))
                    reason = f"proactive_safety_margin ({r['remaining']}/{r['limit']} left)"

        blocked_until = (now + timedelta(seconds=blocked_seconds)).isoformat() if blocked_seconds > 0 else ""
        self._write_state(
            provider,
            blocked_until=blocked_until,
            remaining_quota=min_remaining,
            window_seconds=shortest_window,
            last_status=status_code,
            auth_status=auth_status,
            headers_summary={"rules": rules[:4], "retry_after": retry_after},
        )
        return RateDecision(
            allowed=(blocked_seconds == 0),
            reason=reason,
            wait_seconds=float(blocked_seconds),
            remaining_quota=min_remaining,
        )

    def get_status(self, provider: str | None = None) -> dict[str, Any]:
        """Inspect persisted rate-limit states for diagnostics."""
        if not self.db_path.is_file():
            return {}
        try:
            con = sqlite3.connect(str(self.db_path))
            con.row_factory = sqlite3.Row
            if provider:
                rows = con.execute("SELECT * FROM api_rate_limit_state WHERE provider = ?", (provider,)).fetchall()
            else:
                rows = con.execute("SELECT * FROM api_rate_limit_state ORDER BY provider").fetchall()
            con.close()
            return {str(r["provider"]): dict(r) for r in rows}
        except sqlite3.Error:
            return {}
