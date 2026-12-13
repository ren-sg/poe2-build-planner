"""Stateful PoB2 build session manager with delta-only diffs & Windows PoB2 XML/share-code export."""

from __future__ import annotations

import base64
import uuid
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from poe2_workbench.config import Settings, get_settings
from poe2_workbench.engine.comfort import evaluate_build_comfort_and_invariants
from poe2_workbench.engine.worker_pool import PoB2WorkerPool


@dataclass
class BuildSession:
    session_id: str
    name: str
    xml: str
    scorecard: dict[str, Any]
    notes: list[str] = field(default_factory=list)


def encode_pob2_share_code(xml_text: str) -> str:
    """Encode PoB2 XML into standard zlib + urlsafe-base64 share code."""
    compressed = zlib.compress(xml_text.encode("utf-8"), level=9)
    return base64.urlsafe_b64encode(compressed).decode("ascii")


def decode_pob2_share_code(code: str) -> str:
    """Decode standard PoB2 share code back to XML text."""
    cleaned = code.strip().replace("-", "+").replace("_", "/")
    pad = (-len(cleaned)) % 4
    raw = base64.b64decode(cleaned + ("=" * pad))
    return zlib.decompress(raw).decode("utf-8")


def _flatten_metrics(scorecard: dict[str, Any]) -> dict[str, float]:
    out: dict[str, float] = {}
    for section in ("offence", "defence", "resources"):
        sec = scorecard.get(section) or {}
        for k, v in sec.items():
            if isinstance(v, (int, float)):
                out[f"{section}.{k}"] = float(v)
    out["unparsed_mod_count"] = float(scorecard.get("unparsed_mod_count", 0))
    return out


def compute_scorecard_delta(
    prev: dict[str, Any],
    curr: dict[str, Any],
    min_rel_change: float = 0.001,
) -> dict[str, dict[str, float]]:
    """Return ONLY metrics that meaningfully changed between two scorecards (token-saving)."""
    old_flat = _flatten_metrics(prev)
    new_flat = _flatten_metrics(curr)
    deltas: dict[str, dict[str, float]] = {}
    for key in sorted(set(old_flat) | set(new_flat)):
        ov = old_flat.get(key, 0.0)
        nv = new_flat.get(key, 0.0)
        diff = nv - ov
        if abs(diff) < 1e-6:
            continue
        rel = abs(diff) / abs(ov) if abs(ov) > 1e-9 else 1.0
        if rel < min_rel_change and abs(diff) < 0.01:
            continue
        pct = ((diff / ov) * 100.0) if abs(ov) > 1e-9 else (100.0 if diff > 0 else -100.0)
        deltas[key] = {
            "old": round(ov, 3),
            "new": round(nv, 3),
            "delta": round(diff, 3),
            "pct": round(pct, 2),
        }
    return deltas


class BuildSessionManager:
    """Manages named PoB2 build sessions backed by a parallel PoB2WorkerPool."""

    def __init__(
        self,
        pool: PoB2WorkerPool | None = None,
        settings: Settings | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.pool = pool or PoB2WorkerPool(settings=self.settings)
        self.sessions: dict[str, BuildSession] = {}

    def create(
        self,
        *,
        name: str = "NewBuild",
        level: int = 80,
        class_name: str | None = None,
        ascendancy_name: str | None = None,
        ops: list[dict[str, Any]] | None = None,
        session_id: str | None = None,
    ) -> BuildSession:
        res = self.pool.call(
            "new_build",
            {
                "level": level,
                "class_name": class_name,
                "ascendancy_name": ascendancy_name,
                "ops": ops or [],
                "return_xml": True,
            },
        )
        sid = session_id or f"b_{uuid.uuid4().hex[:8]}"
        sess = BuildSession(
            session_id=sid,
            name=name,
            xml=str(res["xml"]),
            scorecard=res["scorecard"],
        )
        self.sessions[sid] = sess
        return sess

    def load(
        self,
        *,
        xml_or_code: str,
        name: str = "LoadedBuild",
        session_id: str | None = None,
    ) -> BuildSession:
        raw = xml_or_code.strip()
        if not raw.startswith("<"):
            raw = decode_pob2_share_code(raw)
        res = self.pool.call("load_xml", {"xml": raw, "name": name})
        sid = session_id or f"b_{uuid.uuid4().hex[:8]}"
        sess = BuildSession(
            session_id=sid,
            name=name,
            xml=raw,
            scorecard=res["scorecard"],
        )
        self.sessions[sid] = sess
        return sess

    def clone(self, source_session_id: str, new_name: str | None = None) -> BuildSession:
        src = self.get(source_session_id)
        sid = f"b_{uuid.uuid4().hex[:8]}"
        cloned = BuildSession(
            session_id=sid,
            name=new_name or f"{src.name}_copy",
            xml=src.xml,
            scorecard=dict(src.scorecard),
            notes=list(src.notes),
        )
        self.sessions[sid] = cloned
        return cloned

    def get(self, session_id: str) -> BuildSession:
        if session_id not in self.sessions:
            raise KeyError(f"Unknown session_id: {session_id!r}")
        return self.sessions[session_id]

    def close_session(self, session_id: str) -> bool:
        return self.sessions.pop(session_id, None) is not None

    def patch(
        self,
        session_id: str,
        ops: list[dict[str, Any]],
        return_mode: str = "delta",
    ) -> dict[str, Any]:
        sess = self.get(session_id)
        prev_sc = sess.scorecard
        res = self.pool.call(
            "patch_build",
            {"base_xml": sess.xml, "ops": ops, "return_xml": True},
        )
        sess.xml = str(res["xml"])
        sess.scorecard = res["scorecard"]
        delta = compute_scorecard_delta(prev_sc, sess.scorecard)

        out: dict[str, Any] = {
            "session_id": session_id,
            "name": sess.name,
            "changed_metrics_count": len(delta),
            "delta": delta,
        }
        if return_mode == "full":
            out["scorecard"] = sess.scorecard
        else:
            out["summary"] = {
                "combined_dps": sess.scorecard["offence"]["combined_dps"],
                "total_ehp": sess.scorecard["defence"]["total_ehp"],
                "phys_max_hit": sess.scorecard["defence"]["phys_max_hit"],
                "life": sess.scorecard["defence"]["life"],
                "energy_shield": sess.scorecard["defence"]["energy_shield"],
                "spirit_unreserved": sess.scorecard["resources"]["spirit_unreserved"],
                "unparsed_mods": sess.scorecard["unparsed_mod_count"],
            }
        return out

    def sweep(
        self,
        session_id: str,
        category: str,
        candidates: list[Any],
        metric: str = "offence.combined_dps",
        top_k: int = 10,
    ) -> dict[str, Any]:
        sess = self.get(session_id)
        raw = self.pool.parallel_sweep(sess.xml, category, candidates)
        base_flat = _flatten_metrics(raw.get("baseline") or sess.scorecard)
        base_val = base_flat.get(metric, 0.0)

        ranked: list[dict[str, Any]] = []
        errors: list[dict[str, Any]] = []
        for item in raw.get("results") or []:
            if not item.get("ok"):
                errors.append({"candidate": item.get("candidate"), "error": item.get("error")})
                continue
            sc = item["scorecard"]
            flat = _flatten_metrics(sc)
            val = flat.get(metric, 0.0)
            delta = val - base_val
            pct = ((delta / base_val) * 100.0) if abs(base_val) > 1e-9 else 0.0
            ranked.append(
                {
                    "candidate": item["candidate"],
                    "metric_value": round(val, 2),
                    "delta": round(delta, 2),
                    "pct": round(pct, 2),
                    "combined_dps": round(flat.get("offence.combined_dps", 0.0), 1),
                    "total_ehp": round(flat.get("defence.total_ehp", 0.0), 1),
                    "spirit_unreserved": round(flat.get("resources.spirit_unreserved", 0.0), 1),
                    "red_mods": int(sc.get("unparsed_mod_count", 0)),
                }
            )

        ranked.sort(key=lambda r: r["delta"], reverse=True)
        return {
            "session_id": session_id,
            "category": category,
            "metric": metric,
            "baseline_value": round(base_val, 2),
            "evaluated": len(candidates),
            "workers_used": raw.get("workers_used", 1),
            "elapsed_seconds": raw.get("elapsed_seconds", 0.0),
            "top_k": ranked[:top_k],
            "errors": errors[:5],
        }

    def compare(self, session_ids: list[str]) -> dict[str, Any]:
        rows: list[dict[str, Any]] = []
        for sid in session_ids:
            sess = self.get(sid)
            sc = sess.scorecard
            comfort = evaluate_build_comfort_and_invariants(sc, db_path=self.settings.sqlite_path)
            rows.append(
                {
                    "session_id": sid,
                    "name": sess.name,
                    "class": sc["character"]["class_name"],
                    "ascendancy": sc["character"]["ascendancy_name"],
                    "main_skill": sc["character"]["main_skill"],
                    "combined_dps": sc["offence"]["combined_dps"],
                    "total_ehp": sc["defence"]["total_ehp"],
                    "phys_max_hit": sc["defence"]["phys_max_hit"],
                    "ele_min_res": min(
                        sc["defence"]["fire_res"],
                        sc["defence"]["cold_res"],
                        sc["defence"]["lightning_res"],
                    ),
                    "chaos_res": sc["defence"]["chaos_res"],
                    "spirit_unreserved": sc["resources"]["spirit_unreserved"],
                    "comfort_score": comfort["comfort_score"],
                    "defense_layers": comfort["active_defense_layers"],
                    "invariants": comfort["invariants"],
                    "axes": comfort["axes"],
                }
            )
        return {"comparison": rows}

    def export(
        self,
        session_id: str,
        *,
        to_windows_pob2: bool = False,
        local_path: Path | None = None,
        filename: str | None = None,
        include_share_code: bool = True,
    ) -> dict[str, Any]:
        sess = self.get(session_id)
        safe_name = (filename or sess.name).replace("/", "_").replace(" ", "_")
        if not safe_name.endswith(".xml"):
            safe_name += ".xml"

        out_files: list[str] = []
        target_local = local_path or (Path("builds") / safe_name)
        target_local.parent.mkdir(parents=True, exist_ok=True)
        target_local.write_text(sess.xml, encoding="utf-8")
        out_files.append(str(target_local))

        if to_windows_pob2 and self.settings.pob2_win_builds_dir.is_dir():
            win_target = self.settings.pob2_win_builds_dir / safe_name
            win_target.write_text(sess.xml, encoding="utf-8")
            out_files.append(str(win_target))

        result: dict[str, Any] = {
            "session_id": session_id,
            "name": sess.name,
            "written_files": out_files,
            "xml_bytes": len(sess.xml.encode("utf-8")),
        }
        if include_share_code:
            result["share_code"] = encode_pob2_share_code(sess.xml)
        return result
