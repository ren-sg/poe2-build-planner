"""Registry of verified PoE2 BuildBlueprint archetypes & optional poe.ninja calibration helper."""

from __future__ import annotations

from poe2_workbench.engine.sessions import BuildSessionManager
from poe2_workbench.synthesis.blueprints import (
    build_deadeye_lightning_arrow,
    build_invoker_ice_strike,
    build_warbringer_sunder_slam,
)
from poe2_workbench.synthesis.models import BenchmarkReference, BuildBlueprint


class ArchetypeCatalog:
    """Provides curated, current-patch PoE2 BuildBlueprints for State Machine synthesis & benchmarking."""

    @staticmethod
    def list_archetypes() -> list[str]:
        return ["warbringer_sunder_slam", "invoker_ice_strike", "deadeye_lightning_arrow"]

    @classmethod
    def get(cls, name: str) -> BuildBlueprint:
        key = name.strip().lower()
        if key in {"warbringer_sunder_slam", "warbringer", "sunder", "warrior"}:
            return build_warbringer_sunder_slam()
        if key in {"invoker_ice_strike", "invoker", "monk", "ice_strike"}:
            return build_invoker_ice_strike()
        if key in {"deadeye_lightning_arrow", "deadeye", "ranger", "lightning_arrow"}:
            return build_deadeye_lightning_arrow()
        raise KeyError(f"Unknown archetype {name!r}. Available: {', '.join(cls.list_archetypes())}")

    @staticmethod
    def calibrate_from_poeninja(
        manager: BuildSessionManager,
        url_or_code: str,
        *,
        label: str = "poe.ninja reference",
    ) -> BenchmarkReference:
        """Load a poe.ninja PoB URL / share code into an isolated session and distill compact calibration metrics."""
        sess = manager.load(xml_or_code=url_or_code, name=label)
        try:
            sc = sess.scorecard
            patterns = manager.extract_patterns(sess.session_id)
            off = sc.get("offence") or {}
            dfn = sc.get("defence") or {}
            uniques = [str(u.get("name")) for u in (patterns.get("uniques") or [])]
            return BenchmarkReference(
                label=label,
                source_url=url_or_code if url_or_code.startswith("http") else "",
                full_dps=max(float(off.get("full_dps", 0.0)), float(off.get("combined_dps", 0.0))),
                total_ehp=float(dfn.get("total_ehp", 0.0)),
                phys_max_hit=float(dfn.get("phys_max_hit", 0.0)),
                uniques=uniques,
                notes=f"Class={sc['character'].get('class_name')}/{sc['character'].get('ascendancy_name')}, Main={sc['character'].get('main_skill')}",
            )
        finally:
            manager.close_session(sess.session_id)
