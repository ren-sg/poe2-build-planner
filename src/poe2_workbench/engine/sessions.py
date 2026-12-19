"""Stateful PoB2 build session manager with delta-only diffs & Windows PoB2 XML/share-code export."""

from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from poe2_workbench.config import Settings, get_settings
from poe2_workbench.engine.comfort import evaluate_build_comfort_and_invariants
from poe2_workbench.engine.gear_realism import audit_build_gear_realism
from poe2_workbench.engine.importers import (
    decode_pob2_share_code as decode_pob2_share_code,
)
from poe2_workbench.engine.importers import (
    encode_pob2_share_code as encode_pob2_share_code,
)
from poe2_workbench.engine.importers import (
    load_pob2_xml_from_input,
)
from poe2_workbench.engine.worker_pool import PoB2WorkerPool


@dataclass
class BuildSession:
    session_id: str
    name: str
    xml: str
    scorecard: dict[str, Any]
    notes: list[str] = field(default_factory=list)


def sanitize_build_slug(name: str) -> str:
    """Turn a build name into a safe filesystem slug."""
    cleaned = re.sub(r"[^\w\-]+", "_", name.strip(), flags=re.ASCII).strip("_")
    return cleaned or "WorkbenchBuild"


def make_timestamped_build_dir(
    build_name: str,
    *,
    base_dir: Path = Path("builds"),
    timestamp: datetime | None = None,
) -> Path:
    """Create a dated build directory `builds/YYYY-MM-DD/<slug>/` (disambiguates with `_HH-MM-SS` if needed)."""
    ts = timestamp or datetime.now()
    slug = sanitize_build_slug(build_name)
    date_dir = base_dir / ts.strftime("%Y-%m-%d")
    candidate = date_dir / slug
    if candidate.exists():
        candidate = date_dir / f"{slug}_{ts.strftime('%H-%M-%S')}"
    candidate.mkdir(parents=True, exist_ok=True)
    return candidate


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
        xml_text, _source = load_pob2_xml_from_input(xml_or_code)
        res = self.pool.call("load_xml", {"xml": xml_text, "name": name})
        sid = session_id or f"b_{uuid.uuid4().hex[:8]}"
        sess = BuildSession(
            session_id=sid,
            name=name,
            xml=xml_text,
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

    def get_config(
        self,
        session_id: str,
        *,
        only_shown: bool = True,
        only_non_default: bool = False,
        sections: list[str] | None = None,
    ) -> dict[str, Any]:
        """Inspect PoB2 Configuration Tab options (General, When in Combat, Effective DPS, Skill Options, Enemy Stats)."""
        sess = self.get(session_id)
        return self.pool.call(
            "get_config",
            {
                "base_xml": sess.xml,
                "only_shown": only_shown,
                "only_non_default": only_non_default,
                "sections": sections or [],
            },
        )

    def validate_skills(self, session_id: str) -> dict[str, Any]:
        """Validate every enabled skill group's support tags & weapon compatibility via native PoB2 calcLib."""
        sess = self.get(session_id)
        return self.pool.call("validate_skills", {"base_xml": sess.xml})

    def extract_patterns(
        self,
        session_id: str,
        *,
        include_allocated_ids: bool = False,
    ) -> dict[str, Any]:
        """Extract a compact (<600 token) structural summary of skills, kits, items, runes, anoint, jewels, and tree."""
        sess = self.get(session_id)
        raw = self.pool.call("extract_build_patterns", {"base_xml": sess.xml})
        if not include_allocated_ids and isinstance(raw, dict):
            raw.pop("allocated_node_ids", None)
        return raw

    def audit_gear(self, session_id: str, stage: str = "comfort") -> dict[str, Any]:
        """Audit equipped rare gear, jewels, runes, anoints, flasks, and charms for stage-appropriate realism."""
        sess = self.get(session_id)
        patterns = self.pool.call("extract_build_patterns", {"base_xml": sess.xml})
        return audit_build_gear_realism(
            patterns,
            stage=stage,
            db_path=self.settings.sqlite_path,
        )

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
                "full_dps": sess.scorecard["offence"].get("full_dps", 0),
                "aoe_radius": sess.scorecard["offence"].get("aoe_radius", 0),
                "total_ehp": sess.scorecard["defence"]["total_ehp"],
                "phys_max_hit": sess.scorecard["defence"]["phys_max_hit"],
                "life": sess.scorecard["defence"]["life"],
                "life_regen": sess.scorecard["defence"].get("life_regen", 0),
                "energy_shield": sess.scorecard["defence"]["energy_shield"],
                "mana_net_sustain": sess.scorecard["resources"].get("mana_net_sustain", 0),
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

    def compare(
        self,
        session_ids: list[str],
        *,
        triad_weights: dict[str, float] | None = None,
        comfort_weights: dict[str, float] | None = None,
        target_full_dps: float | None = None,
        include_audits: bool = False,
        stage: str = "comfort",
    ) -> dict[str, Any]:
        rows: list[dict[str, Any]] = []
        for sid in session_ids:
            sess = self.get(sid)
            sc = sess.scorecard
            comfort = evaluate_build_comfort_and_invariants(
                sc,
                db_path=self.settings.sqlite_path,
                triad_weights=triad_weights,
                comfort_weights=comfort_weights,
                target_full_dps=target_full_dps,
            )
            ch = sc["character"]
            cfg_meta = sc.get("config") or {}
            row: dict[str, Any] = {
                "session_id": sid,
                "name": sess.name,
                "level": ch.get("level"),
                "class": ch["class_name"],
                "ascendancy": ch["ascendancy_name"],
                "passive_points": f"{ch.get('allocated_nodes', 0)}/{ch.get('max_passive_points', 123)}",
                "active_buttons": ch.get("active_buttons", ch.get("skill_groups", 0)),
                "passive_spirit_groups": ch.get("passive_spirit_groups", 0),
                "main_skill": ch["main_skill"],
                "config_summary": {
                    "enemy_is_boss": cfg_meta.get("enemy_is_boss"),
                    "enemy_level": cfg_meta.get("enemy_level"),
                    "quest_rewards": f"{cfg_meta.get('quest_rewards_configured', 0)}/{cfg_meta.get('quest_rewards_total', 17)}",
                    "active_combat_options": cfg_meta.get("active_options") or {},
                },
                "full_dps": sc["offence"]["full_dps"],
                "combined_dps": sc["offence"]["combined_dps"],
                "aoe_radius": sc["offence"].get("aoe_radius", 0.0),
                "total_ehp": sc["defence"]["total_ehp"],
                "phys_max_hit": sc["defence"]["phys_max_hit"],
                "ele_max_hit": min(
                    sc["defence"]["fire_max_hit"],
                    sc["defence"]["cold_max_hit"],
                    sc["defence"]["lightning_max_hit"],
                ),
                "chaos_max_hit": sc["defence"]["chaos_max_hit"],
                "life_regen": sc["defence"].get("life_regen", 0.0),
                "mana_cost_per_sec": sc["resources"].get("mana_cost_per_sec", 0.0),
                "mana_net_sustain": sc["resources"].get("mana_net_sustain", 0.0),
                "ele_min_res": min(
                    sc["defence"]["fire_res"],
                    sc["defence"]["cold_res"],
                    sc["defence"]["lightning_res"],
                ),
                "chaos_res": sc["defence"]["chaos_res"],
                "spirit_unreserved": sc["resources"]["spirit_unreserved"],
                "overall_triad_score": comfort["overall_triad_score"],
                "triad_breakdown": comfort["triad_breakdown"],
                "triad_weights_used": comfort["triad_weights_used"],
                "comfort_score": comfort["comfort_score"],
                "defense_layers": comfort["active_defense_layers"],
                "defense_architecture": comfort["defense_architecture"],
                "invariants": comfort["invariants"],
                "axes": comfort["axes"],
            }
            if include_audits:
                sk_val = self.validate_skills(sid)
                gr_val = self.audit_gear(sid, stage=stage)
                row["audits"] = {
                    "skills_valid": sk_val.get("valid", False),
                    "skill_issues_count": sk_val.get("issue_count", 0),
                    "gear_realism_score": gr_val.get("realism_score"),
                    "gear_status": gr_val.get("overall_status"),
                    "gear_violations": gr_val.get("violation_count", 0),
                }
            rows.append(row)
        rows.sort(key=lambda r: r["overall_triad_score"], reverse=True)
        boss_modes = {
            r["config_summary"]["enemy_is_boss"]
            for r in rows
            if r.get("config_summary", {}).get("enemy_is_boss") is not None
        }
        out: dict[str, Any] = {"comparison": rows}
        if len(boss_modes) > 1:
            out["config_parity_warning"] = (
                f"Compared builds use different Enemy Boss presets ({sorted(boss_modes)}). "
                "Align `enemyIsBoss` via `set_config(preset='pinnacle_boss')` for an apples-to-apples DPS comparison."
            )
        return out

    def export(
        self,
        session_id: str,
        *,
        to_windows_pob2: bool = False,
        local_path: Path | None = None,
        filename: str | None = None,
        include_share_code: bool = True,
        builds_root: Path = Path("builds"),
        write_scorecard_json: bool = True,
        save_local_xml: bool = False,
        notes: str | None = None,
    ) -> dict[str, Any]:
        if notes is not None:
            self.patch(session_id, [{"op": "set_notes", "text": notes, "append": False}], return_mode="delta")
        sess = self.get(session_id)
        stem = sanitize_build_slug((filename or sess.name).removesuffix(".xml"))
        safe_name = f"{stem}.xml"
        share_code = encode_pob2_share_code(sess.xml)

        out_files: list[str] = []
        if local_path is not None:
            target_local = local_path
            target_local.parent.mkdir(parents=True, exist_ok=True)
            build_dir = target_local.parent
            target_local.write_text(sess.xml, encoding="utf-8")
            out_files.append(str(target_local))
        else:
            build_dir = make_timestamped_build_dir(stem, base_dir=builds_root)
            share_path = build_dir / f"{stem}_share_code.txt"
            share_path.write_text(share_code + "\n", encoding="utf-8")
            out_files.append(str(share_path))
            if save_local_xml:
                target_local = build_dir / safe_name
                target_local.write_text(sess.xml, encoding="utf-8")
                out_files.append(str(target_local))

        if write_scorecard_json:
            sc_path = build_dir / f"{stem}_scorecard.json"
            sc_path.write_text(
                json.dumps(sess.scorecard, indent=2, ensure_ascii=False),
                encoding="utf-8",
            )
            out_files.append(str(sc_path))

        if to_windows_pob2 and self.settings.pob2_win_builds_dir.is_dir():
            win_target = self.settings.pob2_win_builds_dir / safe_name
            win_target.write_text(sess.xml, encoding="utf-8")
            out_files.append(str(win_target))

        result: dict[str, Any] = {
            "session_id": session_id,
            "name": sess.name,
            "build_dir": str(build_dir),
            "written_files": out_files,
            "xml_bytes": len(sess.xml.encode("utf-8")),
        }
        if include_share_code:
            result["share_code"] = share_code
        return result
