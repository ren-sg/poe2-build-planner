"""SynergyLab — lightweight PoE2 mechanic synergy prober, anti-trash gate, and Qdrant seeder."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime, timezone
from typing import Any

from poe2_workbench.config import Settings, get_settings
from poe2_workbench.db.schema import WorkbenchDatabase
from poe2_workbench.economy.store import EconomyRepository
from poe2_workbench.economy.weights import EconomyWeightsManager
from poe2_workbench.engine.sessions import BuildSessionManager
from poe2_workbench.search.collections import GearComboRecord, QdrantKnowledgeStore, RepairPatternRecord
from poe2_workbench.synergies.rigs import BenchmarkRig, BenchmarkRigCatalog
from poe2_workbench.synergies.store import SynergyKnowledgeStore, SynergyRecord


def _pct_delta(base_val: float, new_val: float) -> float:
    if base_val <= 1e-6:
        return 100.0 if new_val > 1e-6 else 0.0
    return round(((new_val - base_val) / base_val) * 100.0, 2)


def _deterministic_synergy_id(archetype: str, role: str, title: str, entities: list[str]) -> str:
    key = f"{archetype.lower()}|{role.lower()}|{title.strip().lower()}|{'|'.join(sorted(e.lower() for e in entities))}"
    slug = "".join(ch if ch.isalnum() else "_" for ch in title.strip().lower())[:28].strip("_")
    h = hashlib.sha1(key.encode("utf-8")).hexdigest()[:8]
    return f"syn:{archetype.lower()}:{slug or 'combo'}:{h}"


class SynergyLab:
    """Tests candidate synergies on lightweight Benchmark Rigs, prices them locally, and populates Qdrant."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        manager: BuildSessionManager | None = None,
        synergy_store: SynergyKnowledgeStore | None = None,
        knowledge_store: QdrantKnowledgeStore | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self._manager = manager
        self._synergy_store = synergy_store
        self._knowledge_store = knowledge_store
        self.catalog = BenchmarkRigCatalog()

    def _get_synergy_store(self) -> SynergyKnowledgeStore:
        if self._synergy_store is None:
            self._synergy_store = SynergyKnowledgeStore(self.settings)
        return self._synergy_store

    def _get_knowledge_store(self) -> QdrantKnowledgeStore:
        if self._knowledge_store is None:
            self._knowledge_store = QdrantKnowledgeStore(self.settings)
        return self._knowledge_store

    def _pob2_commit(self) -> str:
        if not self.settings.sqlite_path.is_file():
            return "unknown"
        con = sqlite3.connect(str(self.settings.sqlite_path))
        try:
            row = con.execute("SELECT value FROM meta WHERE key = 'pob2_commit'").fetchone()
            return str(row[0]) if row else "unknown"
        finally:
            con.close()

    def _active_league(self) -> str:
        proj = self.settings.project_settings()
        lg = str((proj.get("league") or {}).get("active") or self.settings.economy_league or "auto")
        if lg != "auto" or not self.settings.sqlite_path.is_file():
            return lg
        con = sqlite3.connect(str(self.settings.sqlite_path))
        try:
            row = con.execute("SELECT league FROM unique_prices_current ORDER BY updated_at DESC LIMIT 1").fetchone()
            return str(row[0]) if row else "Standard"
        except Exception:
            return "Standard"
        finally:
            con.close()

    def _resolve_rig(
        self,
        rig_name: str,
        *,
        custom_setup_ops: list[dict[str, Any]] | None = None,
        extra_setup_ops: list[dict[str, Any]] | None = None,
    ) -> tuple[BenchmarkRig, list[dict[str, Any]]]:
        if rig_name == "custom":
            if not custom_setup_ops:
                raise ValueError("Provide `custom_setup_ops` when `rig_name='custom'`.")
            rig = BenchmarkRig(
                name="custom",
                archetype="universal",
                description="Custom ad-hoc rig",
                class_name="Custom",
                ascendancy_name="Custom",
                level=88,
                main_skill="Custom",
                setup_ops=list(custom_setup_ops),
            )
            return rig, list(custom_setup_ops)
        rig = self.catalog.get(rig_name)
        ops = list(rig.setup_ops)
        if extra_setup_ops:
            ops.extend(extra_setup_ops)
        return rig, ops

    @staticmethod
    def _extract_uniques_from_ops(ops: list[dict[str, Any]]) -> list[str]:
        found: list[str] = []
        for op in ops:
            if isinstance(op, dict) and op.get("unique_name"):
                name = str(op["unique_name"]).strip()
                if name and name not in found:
                    found.append(name)
        return found

    def _audit_entities_and_prices(
        self,
        entity_names: list[str],
        unique_names: list[str],
        *,
        extra_cost_divines: float = 0.0,
    ) -> dict[str, Any]:
        """Inspect SQLite for legacy/unobtainable uniques, ModParser red mods, and live unique prices."""
        red_mods: list[str] = []
        legacy_blocked: list[str] = []
        if self.settings.sqlite_path.is_file():
            con = sqlite3.connect(str(self.settings.sqlite_path))
            con.row_factory = sqlite3.Row
            try:
                all_names = list(dict.fromkeys([*entity_names, *unique_names]))
                for nm in all_names:
                    row = con.execute(
                        "SELECT id, name, entity_type, is_obtainable, support_status FROM entities WHERE LOWER(name) = LOWER(?) LIMIT 1",
                        (nm,),
                    ).fetchone()
                    if not row:
                        continue
                    if row["entity_type"] == "unique" and int(row["is_obtainable"] or 0) == 0:
                        legacy_blocked.append(str(row["name"]))
                    if str(row["support_status"] or "") in {"PARTIAL", "UNSUPPORTED_EXPLICIT", "UNSUPPORTED_UNPARSED", "UNSUPPORTED"}:
                        mrows = con.execute(
                            "SELECT text, support_status FROM entity_mods WHERE entity_id = ? AND support_status != 'SUPPORTED' LIMIT 3",
                            (row["id"],),
                        ).fetchall()
                        for mr in mrows:
                            red_mods.append(f"{row['name']}: {mr['text']} [{mr['support_status']}]")
            finally:
                con.close()

        wm = EconomyWeightsManager(self.settings.sqlite_path, self.settings.economy_weights_path)
        repo = EconomyRepository(self.settings.sqlite_path, settings=self.settings, weights=wm)
        league = self._active_league()
        total_div = max(0.0, float(extra_cost_divines))
        price_breakdown: list[dict[str, Any]] = []
        for u in unique_names:
            p = repo.get_unique_price(u, league=league)
            if p is not None:
                div = float(p.effective_divines)
                src = str(p.source)
            else:
                bl = wm.classify_unique_baseline(u)
                div = float(bl.get("baseline_divines", 0.0) or 0.0)
                src = "baseline"
            total_div += div
            price_breakdown.append(
                {
                    "name": u,
                    "divines": round(div, 4),
                    "source": src,
                }
            )
        price_weight = wm.divines_to_price_weight(total_div)
        tier = self._classify_price_tier(total_div)
        return {
            "red_mods": red_mods,
            "legacy_blocked": legacy_blocked,
            "cost_divines": round(total_div, 4),
            "price_weight": round(price_weight, 4),
            "price_tier": tier,
            "price_breakdown": price_breakdown,
            "league": league,
        }

    def _classify_price_tier(self, cost_divines: float) -> str:
        caps = (self.settings.synergy_policy().get("seeding") or {}).get("price_tier_caps_divines") or {}
        b_cap = float(caps.get("budget", 5.0))
        c_cap = float(caps.get("comfort", 15.0))
        e_cap = float(caps.get("endgame", 50.0))
        if cost_divines <= b_cap:
            return "budget"
        if cost_divines <= c_cap:
            return "comfort"
        if cost_divines <= e_cap:
            return "endgame"
        return "chase"

    def _live_unique_bundle_price(self, unique_names: list[str]) -> float | None:
        if not unique_names or not self.settings.sqlite_path.is_file():
            return None
        wm = EconomyWeightsManager(self.settings.sqlite_path, self.settings.economy_weights_path)
        repo = EconomyRepository(self.settings.sqlite_path, settings=self.settings, weights=wm)
        league = self._active_league()
        total = 0.0
        for u in unique_names:
            p = repo.get_unique_price(u, league=league)
            if p is not None:
                total += float(p.effective_divines)
            else:
                total += float(wm.classify_unique_baseline(u).get("baseline_divines", 0.0) or 0.0)
        return total

    def _evaluate_gate(
        self,
        *,
        delta_dps_pct: float,
        delta_ehp_pct: float,
        delta_phys_max_hit_pct: float,
        synergy_bonus_pct: float,
        red_mods: list[str],
        legacy_blocked: list[str],
    ) -> dict[str, Any]:
        seed_cfg = self.settings.synergy_policy().get("seeding") or {}
        min_dps = float(seed_cfg.get("min_dps_gain_pct", 10.0))
        min_ehp = float(seed_cfg.get("min_ehp_gain_pct", 12.0))
        min_syn = float(seed_cfg.get("min_synergy_bonus_pct", 5.0))

        if legacy_blocked:
            return {"passes_gate": False, "suggested_verdict": "REJECTED", "reason": f"Legacy unobtainable unique(s): {', '.join(legacy_blocked)}"}

        strong_dps = delta_dps_pct >= min_dps
        strong_def = delta_ehp_pct >= min_ehp or delta_phys_max_hit_pct >= min_ehp
        strong_syn = synergy_bonus_pct >= min_syn and (delta_dps_pct > 0 or delta_ehp_pct > 0)

        if strong_dps or strong_def or strong_syn:
            verdict = "ESTIMATED" if red_mods else "VERIFIED"
            reasons = []
            if strong_dps:
                reasons.append(f"DPS {delta_dps_pct:+.1f}% >= {min_dps:.0f}%")
            if strong_def:
                reasons.append(f"Def EHP {delta_ehp_pct:+.1f}% / PhysHit {delta_phys_max_hit_pct:+.1f}%")
            if strong_syn:
                reasons.append(f"SynergyBonus {synergy_bonus_pct:+.1f}% >= {min_syn:.0f}%")
            return {"passes_gate": True, "suggested_verdict": verdict, "reason": "; ".join(reasons)}

        if red_mods:
            return {
                "passes_gate": True,
                "suggested_verdict": "ESTIMATED",
                "reason": "PoB2 delta below threshold, but contains red/unsupported mod(s) — verify/estimate manually before discarding.",
            }
        return {
            "passes_gate": False,
            "suggested_verdict": "SKIP_LOW_IMPACT",
            "reason": f"Below anti-trash thresholds (DPS {delta_dps_pct:+.1f}%, EHP {delta_ehp_pct:+.1f}%, SynBonus {synergy_bonus_pct:+.1f}%). Commit only if it is an important REJECTED trap.",
        }

    def list_rigs(self, archetype: str | None = None) -> dict[str, Any]:
        self.catalog.reload()
        pol = self.settings.synergy_policy()
        rigs = [r.to_summary() for r in self.catalog.list_rigs(archetype=archetype)]
        return {
            "rigs_dir": str(self.catalog.rigs_dir),
            "rigs": rigs,
            "archetype_rigs": self.catalog.archetype_rigs_map(),
            "seeding_limits": pol.get("seeding", {}),
            "recall_mode": pol.get("recall_mode", "hints_only"),
        }

    def save_rig(self, rig_spec: dict[str, Any], *, validate_in_pob2: bool = True) -> dict[str, Any]:
        """Validate a new BenchmarkRig live in PoB2 (optional) and save it into `config/rigs/<archetype>.yaml`."""
        compiled = self.catalog.compile_spec(rig_spec)
        validation_summary: dict[str, Any] = {"validated": False}
        if validate_in_pob2:
            if self._manager is None:
                raise RuntimeError("SynergyLab requires a BuildSessionManager to validate a rig in PoB2.")
            sess = self._manager.create(
                name=f"rig_check_{compiled.name}",
                level=compiled.level,
                class_name=compiled.class_name,
                ascendancy_name=compiled.ascendancy_name,
                ops=compiled.setup_ops,
            )
            try:
                vs = self._manager.validate_skills(sess.session_id)
                sc = sess.scorecard
                full_dps = float(sc["offence"]["full_dps"] or sc["offence"]["combined_dps"] or 0.0)
                validation_summary = {
                    "validated": True,
                    "valid_skills": bool(vs.get("valid")),
                    "skill_issues": vs.get("issues", []),
                    "main_skill": sc["character"]["main_skill"],
                    "baseline_full_dps": round(full_dps, 1),
                    "baseline_ehp": round(float(sc["defence"]["total_ehp"] or 0.0), 1),
                }
                if not vs.get("valid") or full_dps <= 0.0:
                    return {
                        "saved": False,
                        "error": "Rig failed live PoB2 validation (invalid skills or 0 DPS); fix weapon/skill/supports before saving.",
                        "validation": validation_summary,
                    }
            finally:
                self._manager.close_session(sess.session_id)

        out = self.catalog.save_rig_spec(rig_spec)
        out["validation"] = validation_summary
        return out

    def probe_combo(
        self,
        *,
        rig_name: str,
        title: str,
        components: list[dict[str, Any]],
        role: str = "offense_core",
        archetype: str | None = None,
        entities: list[str] | None = None,
        unique_names: list[str] | None = None,
        extra_cost_divines: float = 0.0,
        decompose_components: bool = True,
        custom_setup_ops: list[dict[str, Any]] | None = None,
        extra_setup_ops: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Run isolated A, B, A+B synergy probe on a Benchmark Rig and evaluate price + anti-trash gate."""
        if self._manager is None:
            raise RuntimeError("SynergyLab requires a BuildSessionManager for live PoB2 probes.")
        if not components:
            return {"error": "Provide at least 1 component in `components` (each with `label` and `ops`)."}

        rig, setup_ops = self._resolve_rig(rig_name, custom_setup_ops=custom_setup_ops, extra_setup_ops=extra_setup_ops)
        combined_ops: list[dict[str, Any]] = []
        cases: list[dict[str, Any]] = []
        for idx, comp in enumerate(components):
            c_ops = list(comp.get("ops") or [])
            combined_ops.extend(c_ops)
            if decompose_components and len(components) >= 2:
                cases.append({"label": f"comp:{idx}:{comp.get('label', idx)}", "ops": c_ops})
        cases.append({"label": "COMBINED", "ops": combined_ops})

        all_uniques = list(dict.fromkeys([*(unique_names or []), *self._extract_uniques_from_ops(combined_ops)]))
        all_entities = list(dict.fromkeys([*(entities or []), *all_uniques]))
        audit = self._audit_entities_and_prices(all_entities, all_uniques, extra_cost_divines=extra_cost_divines)

        raw = self._manager.pool.call("probe_mechanic", {"setup_ops": setup_ops, "cases": cases, "inspect_stats": []})
        base_sc = raw["baseline"]["scorecard"]
        base_dps = float(base_sc["offence"]["full_dps"] or base_sc["offence"]["combined_dps"] or 0.0)
        base_ehp = float(base_sc["defence"]["total_ehp"] or 0.0)
        base_phys = float(base_sc["defence"]["phys_max_hit"] or 0.0)

        comp_results: list[dict[str, Any]] = []
        sum_comp_dps_pct = 0.0
        sum_comp_ehp_pct = 0.0
        combined_sc: dict[str, Any] = base_sc

        for c in raw.get("cases") or []:
            sc = c["scorecard"]
            dps = float(sc["offence"]["full_dps"] or sc["offence"]["combined_dps"] or 0.0)
            ehp = float(sc["defence"]["total_ehp"] or 0.0)
            phys = float(sc["defence"]["phys_max_hit"] or 0.0)
            d_dps = _pct_delta(base_dps, dps)
            d_ehp = _pct_delta(base_ehp, ehp)
            d_phys = _pct_delta(base_phys, phys)
            if c["label"] == "COMBINED":
                combined_sc = sc
            else:
                sum_comp_dps_pct += d_dps
                sum_comp_ehp_pct += d_ehp
                comp_results.append(
                    {
                        "label": c["label"].split(":", 2)[-1],
                        "delta_dps_pct": d_dps,
                        "delta_ehp_pct": d_ehp,
                        "delta_phys_max_hit_pct": d_phys,
                    }
                )

        comb_dps = float(combined_sc["offence"]["full_dps"] or combined_sc["offence"]["combined_dps"] or 0.0)
        comb_ehp = float(combined_sc["defence"]["total_ehp"] or 0.0)
        comb_phys = float(combined_sc["defence"]["phys_max_hit"] or 0.0)
        delta_dps_pct = _pct_delta(base_dps, comb_dps)
        delta_ehp_pct = _pct_delta(base_ehp, comb_ehp)
        delta_phys_pct = _pct_delta(base_phys, comb_phys)

        if len(components) >= 2 and decompose_components:
            primary_comb = delta_ehp_pct if role == "defense_layer" else delta_dps_pct
            primary_sum = sum_comp_ehp_pct if role == "defense_layer" else sum_comp_dps_pct
            synergy_bonus_pct = round(primary_comb - primary_sum, 2)
        else:
            synergy_bonus_pct = 0.0

        impact_pts = max(0.0, delta_dps_pct) + 0.7 * max(0.0, delta_ehp_pct) + 0.5 * max(0.0, delta_phys_pct)
        value_per_div = round(impact_pts / max(0.25, float(audit["cost_divines"])), 2)
        gate = self._evaluate_gate(
            delta_dps_pct=delta_dps_pct,
            delta_ehp_pct=delta_ehp_pct,
            delta_phys_max_hit_pct=delta_phys_pct,
            synergy_bonus_pct=synergy_bonus_pct,
            red_mods=audit["red_mods"],
            legacy_blocked=audit["legacy_blocked"],
        )

        eff_arch = (archetype or rig.archetype or "universal").lower()
        return {
            "synergy_id": _deterministic_synergy_id(eff_arch, role, title, all_entities),
            "title": title,
            "role": role,
            "archetype": eff_arch,
            "rig_name": rig.name,
            "weapon_types": list(rig.weapon_types),
            "damage_types": list(rig.damage_types),
            "entities": all_entities,
            "unique_names": all_uniques,
            "ops_bundle": combined_ops,
            "baseline": {"full_dps": round(base_dps, 1), "total_ehp": round(base_ehp, 1), "phys_max_hit": round(base_phys, 1)},
            "combined": {
                "full_dps": round(comb_dps, 1),
                "total_ehp": round(comb_ehp, 1),
                "phys_max_hit": round(comb_phys, 1),
                "spirit_unreserved": combined_sc["resources"]["spirit_unreserved"],
                "unparsed_mod_count": combined_sc["unparsed_mod_count"],
            },
            "delta_dps_pct": delta_dps_pct,
            "delta_ehp_pct": delta_ehp_pct,
            "delta_phys_max_hit_pct": delta_phys_pct,
            "synergy_bonus_pct": synergy_bonus_pct,
            "components_breakdown": comp_results,
            "cost_divines": audit["cost_divines"],
            "price_weight": audit["price_weight"],
            "price_tier": audit["price_tier"],
            "price_breakdown": audit["price_breakdown"],
            "value_per_divine": value_per_div,
            "league": audit["league"],
            "pob2_commit": self._pob2_commit(),
            "red_mods": audit["red_mods"],
            "legacy_blocked": audit["legacy_blocked"],
            "gate": gate,
        }

    def sweep_pairs(
        self,
        *,
        rig_name: str,
        candidates: list[dict[str, Any]],
        archetype: str | None = None,
        custom_setup_ops: list[dict[str, Any]] | None = None,
        extra_setup_ops: list[dict[str, Any]] | None = None,
        max_candidates: int | None = None,
    ) -> dict[str, Any]:
        """Batch-probe multiple synergy candidates on one rig, respecting settings.yaml seeding limits."""
        if self._manager is None:
            raise RuntimeError("SynergyLab requires a BuildSessionManager for live PoB2 sweeps.")
        seed_cfg = self.settings.synergy_policy().get("seeding") or {}
        cap = int(max_candidates or seed_cfg.get("max_candidates_per_run", 24))
        max_save = int(seed_cfg.get("max_save_per_run", 10))
        trimmed = candidates[:cap]
        if not trimmed:
            return {"error": "Provide at least 1 candidate in `candidates`."}

        rig, setup_ops = self._resolve_rig(rig_name, custom_setup_ops=custom_setup_ops, extra_setup_ops=extra_setup_ops)
        cases = [{"label": f"cand:{i}", "ops": list(c.get("ops") or [])} for i, c in enumerate(trimmed)]
        raw = self._manager.pool.call("probe_mechanic", {"setup_ops": setup_ops, "cases": cases, "inspect_stats": []})

        base_sc = raw["baseline"]["scorecard"]
        base_dps = float(base_sc["offence"]["full_dps"] or base_sc["offence"]["combined_dps"] or 0.0)
        base_ehp = float(base_sc["defence"]["total_ehp"] or 0.0)
        base_phys = float(base_sc["defence"]["phys_max_hit"] or 0.0)
        eff_arch = (archetype or rig.archetype or "universal").lower()
        commit = self._pob2_commit()

        results: list[dict[str, Any]] = []
        for idx, (cand, c_out) in enumerate(zip(trimmed, raw.get("cases") or [], strict=False)):
            sc = c_out["scorecard"]
            dps = float(sc["offence"]["full_dps"] or sc["offence"]["combined_dps"] or 0.0)
            ehp = float(sc["defence"]["total_ehp"] or 0.0)
            phys = float(sc["defence"]["phys_max_hit"] or 0.0)
            d_dps = _pct_delta(base_dps, dps)
            d_ehp = _pct_delta(base_ehp, ehp)
            d_phys = _pct_delta(base_phys, phys)

            c_ops = list(cand.get("ops") or [])
            c_uniques = list(dict.fromkeys([*(cand.get("unique_names") or []), *self._extract_uniques_from_ops(c_ops)]))
            c_entities = list(dict.fromkeys([*(cand.get("entities") or []), *c_uniques]))
            audit = self._audit_entities_and_prices(c_entities, c_uniques, extra_cost_divines=float(cand.get("extra_cost_divines", 0.0) or 0.0))
            gate = self._evaluate_gate(
                delta_dps_pct=d_dps,
                delta_ehp_pct=d_ehp,
                delta_phys_max_hit_pct=d_phys,
                synergy_bonus_pct=0.0,
                red_mods=audit["red_mods"],
                legacy_blocked=audit["legacy_blocked"],
            )
            impact_pts = max(0.0, d_dps) + 0.7 * max(0.0, d_ehp) + 0.5 * max(0.0, d_phys)
            vpd = round(impact_pts / max(0.25, float(audit["cost_divines"])), 2)
            role = str(cand.get("role") or "offense_core")
            title = str(cand.get("title") or cand.get("label") or f"Candidate {idx}")
            results.append(
                {
                    "synergy_id": _deterministic_synergy_id(eff_arch, role, title, c_entities),
                    "title": title,
                    "role": role,
                    "archetype": eff_arch,
                    "rig_name": rig.name,
                    "entities": c_entities,
                    "unique_names": c_uniques,
                    "ops_bundle": c_ops,
                    "delta_dps_pct": d_dps,
                    "delta_ehp_pct": d_ehp,
                    "delta_phys_max_hit_pct": d_phys,
                    "cost_divines": audit["cost_divines"],
                    "price_weight": audit["price_weight"],
                    "price_tier": audit["price_tier"],
                    "value_per_divine": vpd,
                    "red_mods": audit["red_mods"],
                    "legacy_blocked": audit["legacy_blocked"],
                    "gate": gate,
                    "league": audit["league"],
                    "pob2_commit": commit,
                    "rank_score": round(impact_pts + min(25.0, vpd * 0.25), 2),
                }
            )

        results.sort(key=lambda r: (bool(r["gate"]["passes_gate"]), float(r["rank_score"])), reverse=True)
        recommended = [r["synergy_id"] for r in results if r["gate"]["passes_gate"]][:max_save]
        return {
            "rig": rig.to_summary(),
            "baseline": {"full_dps": round(base_dps, 1), "total_ehp": round(base_ehp, 1), "phys_max_hit": round(base_phys, 1)},
            "evaluated_count": len(results),
            "max_save_per_run": max_save,
            "recommended_for_commit": recommended,
            "results": results,
        }

    def commit(
        self,
        entries: list[dict[str, Any]],
        *,
        sync_to_ledger: bool = True,
    ) -> dict[str, Any]:
        """Commit vetted synergies to `poe2_synergies`, SQLite `research_ledger`, and optionally `poe2_gear_combos`/`poe2_repair_patterns`."""
        seed_cfg = self.settings.synergy_policy().get("seeding") or {}
        store_rejected = bool(seed_cfg.get("store_rejected_traps", True))
        max_save = int(seed_cfg.get("max_save_per_run", 10))
        commit_hash = self._pob2_commit()
        league = self._active_league()
        wm = EconomyWeightsManager(self.settings.sqlite_path, self.settings.economy_weights_path)

        saved: list[dict[str, Any]] = []
        skipped: list[dict[str, Any]] = []
        s_store = self._get_synergy_store()
        k_store = self._get_knowledge_store()

        for raw in entries[: max_save * 2]:
            verdict = str(raw.get("verdict") or "VERIFIED").upper()
            if verdict == "REJECTED" and not store_rejected:
                skipped.append({"title": raw.get("title"), "reason": "store_rejected_traps=false"})
                continue
            title = str(raw.get("title") or "").strip()
            if not title:
                skipped.append({"title": "", "reason": "missing title"})
                continue
            role = str(raw.get("role") or "offense_core")
            arch = str(raw.get("archetype") or "melee").lower()
            entities = [str(x) for x in (raw.get("entities") or [])]
            uniques = [str(x) for x in (raw.get("unique_names") or [])]
            syn_id = str(raw.get("synergy_id") or _deterministic_synergy_id(arch, role, title, entities))
            cost_div = float(raw.get("cost_divines", 0.0) or 0.0)
            pw = float(raw.get("price_weight", wm.divines_to_price_weight(cost_div)))
            tier = str(raw.get("price_tier") or self._classify_price_tier(cost_div))
            d_dps = float(raw.get("delta_dps_pct", 0.0) or 0.0)
            d_ehp = float(raw.get("delta_ehp_pct", 0.0) or 0.0)
            d_phys = float(raw.get("delta_phys_max_hit_pct", 0.0) or 0.0)
            vpd = float(raw.get("value_per_divine", round((max(0.0, d_dps) + 0.7 * max(0.0, d_ehp)) / max(0.25, cost_div), 2)))

            rec = SynergyRecord(
                synergy_id=syn_id,
                title=title,
                role=role,
                archetype=arch,
                rig_name=str(raw.get("rig_name") or ""),
                weapon_types=[str(x) for x in (raw.get("weapon_types") or [])],
                damage_types=[str(x) for x in (raw.get("damage_types") or [])],
                entities=entities,
                unique_names=uniques,
                ops_bundle=list(raw.get("ops_bundle") or []),
                delta_dps_pct=d_dps,
                delta_ehp_pct=d_ehp,
                delta_phys_max_hit_pct=d_phys,
                synergy_bonus_pct=float(raw.get("synergy_bonus_pct", 0.0) or 0.0),
                cost_divines=cost_div,
                price_weight=pw,
                price_tier=tier,
                value_per_divine=vpd,
                verdict=verdict,
                status=str(raw.get("status") or "ACTIVE"),
                red_mods=[str(x) for x in (raw.get("red_mods") or [])],
                supersedes=str(raw.get("supersedes") or ""),
                pob2_commit=str(raw.get("pob2_commit") or commit_hash),
                league=str(raw.get("league") or league),
                summary=str(raw.get("summary") or ""),
                tags=[str(x) for x in (raw.get("tags") or [])],
            )
            s_store.upsert_synergy(rec)
            if rec.supersedes:
                s_store.revalidate(rec.supersedes, superseded_by=syn_id, note=f"Superseded by {syn_id}")

            routed = ["poe2_synergies"]
            # Optional routing to poe2_gear_combos (for single-slot unique/rare high-ROI combos)
            if raw.get("also_save_gear_combo") and raw.get("slot") and verdict != "REJECTED":
                gc = GearComboRecord(
                    combo_id=f"synergy_gear:{syn_id}",
                    item_kind="unique_synergy" if uniques else "rare_combo",
                    slot=str(raw["slot"]),
                    base_category=str(raw.get("base_category") or ""),
                    stage_preset=tier if tier in {"budget", "comfort", "endgame"} else "endgame",
                    archetype=arch,
                    league=rec.league,
                    affix_tags=rec.tags[:6],
                    mod_lines=rec.entities[:6],
                    unique_name=uniques[0] if uniques else "",
                    estimated_divines=cost_div,
                    price_weight=pw,
                    price_source="poe2scout" if uniques else "synergy_lab",
                    delta_dps_pct=d_dps,
                    delta_ehp_pct=d_ehp,
                    value_per_divine=vpd,
                    pob2_commit=rec.pob2_commit,
                    notes=rec.summary[:300],
                )
                k_store.upsert_gear_combo(gc)
                routed.append("poe2_gear_combos")

            # Optional routing to poe2_repair_patterns (for verified deficit-solving packages)
            if raw.get("repair_deficit_kind") and verdict != "REJECTED":
                rp = RepairPatternRecord(
                    pattern_id=f"synergy_repair:{syn_id}",
                    deficit_kind=str(raw["repair_deficit_kind"]),
                    target_stage=str(raw.get("repair_target_stage") or "UNIQUE_GEAR"),
                    archetype=arch,
                    symptom=str(raw.get("repair_symptom") or f"{role} deficit on {arch} build"),
                    action_summary=f"{title}: {rec.summary}"[:260],
                    source="synergy_lab",
                    pob2_commit=rec.pob2_commit,
                    delta_dps_pct=d_dps,
                    delta_ehp_pct=d_ehp,
                    tags=rec.tags[:8],
                    ops_hint=rec.ops_bundle[:10],
                )
                k_store.upsert_repair_pattern(rp)
                routed.append("poe2_repair_patterns")

            if sync_to_ledger and self.settings.sqlite_path.parent.is_dir():
                self._upsert_ledger_note(rec)
                routed.append("research_ledger")

            saved.append({"synergy_id": syn_id, "title": title, "verdict": verdict, "price_tier": tier, "routed": routed})

        return {"saved_count": len(saved), "saved": saved, "skipped": skipped}

    def _upsert_ledger_note(self, rec: SynergyRecord) -> None:
        db = WorkbenchDatabase(self.settings.sqlite_path)
        db.ensure_schema()
        now = datetime.now(timezone.utc).isoformat()
        topic = f"[SynergyLab] {rec.title}"
        compact = (
            f"{rec.archetype}/{rec.rig_name} | DPS {rec.delta_dps_pct:+.1f}%, EHP {rec.delta_ehp_pct:+.1f}%, "
            f"SynBonus {rec.synergy_bonus_pct:+.1f}%, Cost {rec.cost_divines:.2f} Div ({rec.price_tier}). {rec.summary}"
        )[:900]
        details = {"synergy_id": rec.synergy_id, "role": rec.role, "cost_divines": rec.cost_divines, "red_mods": rec.red_mods}
        with db as con:
            existing = con.execute("SELECT id FROM research_ledger WHERE topic = ? LIMIT 1", (topic,)).fetchone()
            if existing:
                con.execute(
                    """
                    UPDATE research_ledger
                    SET tags_json=?, entity_ids_json=?, verdict=?, summary=?, details_json=?, pob2_commit=?, is_stale=0, updated_at=?
                    WHERE id=?
                    """,
                    (
                        json.dumps(rec.tags, ensure_ascii=False),
                        json.dumps(rec.entities, ensure_ascii=False),
                        rec.verdict,
                        compact,
                        json.dumps(details, ensure_ascii=False),
                        rec.pob2_commit,
                        now,
                        existing["id"],
                    ),
                )
            else:
                con.execute(
                    """
                    INSERT INTO research_ledger
                        (topic, category, tags_json, entity_ids_json, verdict, summary, details_json, pob2_commit, created_at, updated_at)
                    VALUES (?, 'synergy_lab', ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        topic,
                        json.dumps(rec.tags, ensure_ascii=False),
                        json.dumps(rec.entities, ensure_ascii=False),
                        rec.verdict,
                        compact,
                        json.dumps(details, ensure_ascii=False),
                        rec.pob2_commit,
                        now,
                        now,
                    ),
                )

    def query(
        self,
        query: str,
        *,
        archetype: str | None = None,
        rig_name: str | None = None,
        role: str | None = None,
        max_divines: float | None = None,
        include_rejected: bool = True,
        limit: int = 8,
    ) -> dict[str, Any]:
        """Recall tested synergies as non-binding hypotheses respecting settings.yaml `recall_mode`."""
        pol = self.settings.synergy_policy()
        if not pol.get("enabled", True) or pol.get("recall_mode") == "off":
            return {
                "recall_mode": "off",
                "synergies": [],
                "rejected_traps": [],
                "note": "Synergy recall is disabled in settings.yaml (`synergies.recall_mode: off`).",
            }
        hits = self._get_synergy_store().query_synergies(
            query=query,
            archetype=archetype,
            rig_name=rig_name,
            role=role,
            max_divines=max_divines,
            include_rejected=include_rejected,
            current_commit=self._pob2_commit(),
            active_league=self._active_league(),
            live_price_resolver=self._live_unique_bundle_price,
            policy=pol,
            limit=limit,
        )
        active = [h for h in hits if h.get("verdict") != "REJECTED"]
        traps = [h for h in hits if h.get("verdict") == "REJECTED"]
        return {
            "recall_mode": pol.get("recall_mode", "hints_only"),
            "require_live_recheck": bool(pol.get("require_live_recheck", True)),
            "fresh_exploration_quota": pol.get("fresh_exploration_quota", {}),
            "policy_note": (
                "HINTS ONLY — never copy blindly. Re-test any chosen synergy in your live PoB2 build session, "
                "benchmark against fresh candidates outside Qdrant, and call `synergy_lab(action='revalidate', ...)` "
                "to confirm, degrade, or supersede outdated entries."
            ),
            "synergies": active,
            "rejected_traps": traps,
        }

    def revalidate(
        self,
        *,
        synergy_id: str,
        observed_delta_dps_pct: float | None = None,
        observed_delta_ehp_pct: float | None = None,
        observed_cost_divines: float | None = None,
        tested_archetype: str | None = None,
        broken: bool = False,
        superseded_by: str | None = None,
        note: str = "",
    ) -> dict[str, Any]:
        pol = self.settings.synergy_policy()
        if not pol.get("auto_update_on_recheck", True):
            return {"updated": False, "reason": "auto_update_on_recheck is false in settings.yaml"}
        return self._get_synergy_store().revalidate(
            synergy_id=synergy_id,
            observed_delta_dps_pct=observed_delta_dps_pct,
            observed_delta_ehp_pct=observed_delta_ehp_pct,
            observed_cost_divines=observed_cost_divines,
            tested_archetype=tested_archetype,
            current_commit=self._pob2_commit(),
            broken=broken,
            superseded_by=superseded_by,
            note=note,
        )

    def stats(self) -> dict[str, Any]:
        s = self._get_synergy_store().stats(current_commit=self._pob2_commit())
        s["policy"] = self.settings.synergy_policy()
        s["active_league"] = self._active_league()
        return s
