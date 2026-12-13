"""Live 5-Case Pilot Calibration Suite + 30-Candidate Parallel Sweep Benchmark for Phase 3."""

from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path

from rich.console import Console
from rich.table import Table

from poe2_workbench.config import get_settings
from poe2_workbench.engine.sessions import BuildSessionManager, compute_scorecard_delta
from poe2_workbench.engine.worker_pool import PoB2WorkerPool

console = Console()


def _sample_support_names(db_path: Path, n: int = 30) -> list[str]:
    con = sqlite3.connect(str(db_path))
    rows = con.execute(
        """
        SELECT DISTINCT name
        FROM entities
        WHERE entity_type = 'support_gem'
          AND (
              search_text LIKE '%more%Damage%'
              OR search_text LIKE '%Attack Speed%'
              OR search_text LIKE '%Cold%'
              OR search_text LIKE '%Elemental%'
              OR search_text LIKE '%Critical%'
          )
          AND name NOT LIKE '%Support'
        ORDER BY name
        LIMIT ?
        """,
        (n,),
    ).fetchall()
    con.close()
    return [str(r[0]) for r in rows]


def main() -> None:
    cfg = get_settings()
    t0 = time.perf_counter()
    pool = PoB2WorkerPool(pool_size=2, settings=cfg)
    mgr = BuildSessionManager(pool=pool, settings=cfg)

    try:
        # Warm up both workers in parallel via ping
        ping = pool.call("ping")
        console.print(f"[green]Worker ready:[/green] {ping}")

        # --- Pilot 1: PoE2 Damage Conversion vs Gain-as-Extra (Ice Strike, 80% Phys->Cold) ---
        p1 = pool.call(
            "probe_mechanic",
            {
                "setup_ops": [
                    {"op": "set_character", "level": 80, "class_name": "Monk"},
                    {
                        "op": "equip_item",
                        "base_name": "Gothic Quarterstaff",
                        "slot": "Weapon 1",
                        "mods": ["120% increased Physical Damage"],
                    },
                    {"op": "set_main_skill", "active_skill": "Ice Strike"},
                ],
                "cases": [
                    {
                        "label": "+50% Phys (unconverted only)",
                        "ops": [{"op": "set_config", "custom_mods": "50% increased Physical Damage"}],
                    },
                    {
                        "label": "+50% Cold (final type)",
                        "ops": [{"op": "set_config", "custom_mods": "50% increased Cold Damage"}],
                    },
                    {
                        "label": "Gain 20% Damage as Extra Cold",
                        "ops": [
                            {"op": "set_config", "custom_mods": "Gain 20% of Damage as Extra Cold Damage"}
                        ],
                    },
                ],
            },
        )
        b1 = p1["baseline"]["scorecard"]["offence"]["combined_dps"]
        console.print(
            f"\n[bold]Pilot 1 — PoE2 Conversion & Gain-as-Extra (Ice Strike baseline={b1:.2f} DPS):[/bold]"
        )
        for c in p1["cases"]:
            dps = c["scorecard"]["offence"]["combined_dps"]
            pct = ((dps - b1) / b1 * 100.0) if b1 else 0.0
            console.print(f"  - {c['label']}: {dps:.2f} DPS ({pct:+.1f}%)")

        # --- Pilot 2: Quarterstaff + Freeze + Power Charges + Resonance ---
        p2 = pool.call(
            "probe_mechanic",
            {
                "setup_ops": [
                    {"op": "set_character", "level": 80, "class_name": "Monk"},
                    {
                        "op": "equip_item",
                        "base_name": "Gothic Quarterstaff",
                        "slot": "Weapon 1",
                        "mods": ["120% increased Physical Damage"],
                    },
                    {"op": "set_main_skill", "active_skill": "Ice Strike"},
                    {"op": "allocate_nodes", "nodes": ["Resonance"]},
                ],
                "cases": [
                    {
                        "label": "Enemy Frozen + Power Charges",
                        "ops": [
                            {
                                "op": "set_config",
                                "values": {"conditionEnemyFrozen": True, "usePowerCharges": True},
                            }
                        ],
                    },
                    {
                        "label": "+ Beacon of Azis (crit ignore ele res)",
                        "ops": [{"op": "equip_item", "unique_name": "Beacon of Azis"}],
                    },
                ],
            },
        )
        b2 = p2["baseline"]["scorecard"]
        console.print(
            f"\n[bold]Pilot 2 — Quarterstaff + Resonance (baseline={b2['offence']['combined_dps']:.2f} DPS, "
            f"spirit={b2['resources']['spirit']}):[/bold]"
        )
        for c in p2["cases"]:
            d = compute_scorecard_delta(b2, c["scorecard"])
            console.print(
                f"  - {c['label']}: {c['scorecard']['offence']['combined_dps']:.2f} DPS "
                f"(changed={len(d)} metrics, spirit={c['scorecard']['resources']['spirit']})"
            )

        # --- Pilot 3: Defensive Layers & EHP / Max Hits (Armour vs Evasion+ES+Block) ---
        p3 = pool.call(
            "probe_mechanic",
            {
                "setup_ops": [
                    {"op": "set_character", "level": 80, "class_name": "Monk"},
                    {
                        "op": "set_config",
                        "custom_mods": "+125% to all Elemental Resistances\n+50% to Chaos Resistance\n+1200 to maximum Life",
                    },
                ],
                "cases": [
                    {
                        "label": "Layer A: +8000 Evasion + 2000 ES",
                        "ops": [
                            {
                                "op": "set_config",
                                "append_custom_mods": "+8000 to Evasion Rating\n+2000 to maximum Energy Shield",
                            }
                        ],
                    },
                    {
                        "label": "Layer B: +10000 Armour + The Anvil (Block)",
                        "ops": [
                            {"op": "set_config", "append_custom_mods": "+10000 to Armour"},
                            {"op": "equip_item", "unique_name": "The Anvil"},
                        ],
                    },
                ],
            },
        )
        b3 = p3["baseline"]["scorecard"]["defence"]
        console.print(
            f"\n[bold]Pilot 3 — Defensive Layers (baseline Life={b3['life']:.0f}, EHP={b3['total_ehp']:.0f}, PhysMaxHit={b3['phys_max_hit']:.0f}):[/bold]"
        )
        for c in p3["cases"]:
            df = c["scorecard"]["defence"]
            console.print(
                f"  - {c['label']}: EHP={df['total_ehp']:.0f}, PhysMax={df['phys_max_hit']:.0f}, "
                f"FireMax={df['fire_max_hit']:.0f}, Evade={df['evade_chance']:.0f}%, Block={df['block_chance']:.0f}%"
            )

        # --- Pilot 4: Spirit Reservation & Meta/Buff Gems ---
        p4 = pool.call(
            "probe_mechanic",
            {
                "setup_ops": [
                    {"op": "set_character", "level": 80, "class_name": "Monk"},
                    {"op": "set_main_skill", "active_skill": "Ice Strike"},
                ],
                "cases": [
                    {
                        "label": "+ Herald of Ice + Wind Dancer + Ghost Dance",
                        "ops": [
                            {"op": "add_skill_group", "active_skill": "Herald of Ice"},
                            {"op": "add_skill_group", "active_skill": "Wind Dancer"},
                            {"op": "add_skill_group", "active_skill": "Ghost Dance"},
                        ],
                    },
                ],
            },
        )
        b4 = p4["baseline"]["scorecard"]["resources"]
        c4 = p4["cases"][0]["scorecard"]["resources"]
        console.print(
            f"\n[bold]Pilot 4 — Spirit Budget:[/bold] baseline spirit_unres={b4['spirit_unreserved']:.0f}/{b4['spirit']:.0f} "
            f"-> with 3 spirit buffs: {c4['spirit_unreserved']:.0f}/{c4['spirit']:.0f}"
        )

        # --- Pilot 5: Red-Mod Boundary Probe (`Matsya` unparsed mod detection + ESTIMATED custom mod) ---
        p5 = pool.call(
            "probe_mechanic",
            {
                "setup_ops": [
                    {"op": "set_character", "level": 80, "class_name": "Monk"},
                    {"op": "equip_item", "unique_name": "Matsya", "slot": "Weapon 1"},
                    {"op": "set_main_skill", "active_skill": "Ice Strike"},
                ],
                "cases": [
                    {
                        "label": "ESTIMATED red-mod approx (+20% more dmg)",
                        "ops": [{"op": "set_config", "custom_mods": "20% more Damage"}],
                    },
                ],
            },
        )
        b5 = p5["baseline"]["scorecard"]
        console.print(
            f"\n[bold]Pilot 5 — Red-Mod Boundary (Matsya):[/bold] "
            f"unparsed_mod_count={b5['unparsed_mod_count']} | sample={b5['unparsed_mods_sample'][:2]}"
        )

        # --- Parallel Sweep Benchmark: 30 Support Gems across 2 warm LuaJIT workers ---
        sess = mgr.create(
            name="Pilot_Monk_IceStrike",
            level=80,
            class_name="Monk",
            ops=[
                {
                    "op": "equip_item",
                    "base_name": "Gothic Quarterstaff",
                    "slot": "Weapon 1",
                    "mods": ["120% increased Physical Damage", "20% increased Attack Speed"],
                },
                {"op": "set_main_skill", "active_skill": "Ice Strike"},
                {
                    "op": "set_config",
                    "custom_mods": "+125% to all Elemental Resistances\n+50% to Chaos Resistance\n+1500 to maximum Life\n+6000 to Evasion Rating\n+1500 to maximum Energy Shield",
                },
            ],
        )
        supports = _sample_support_names(cfg.sqlite_path, n=30)
        sweep = mgr.sweep(
            sess.session_id, category="support", candidates=supports, metric="offence.combined_dps", top_k=8
        )
        t = Table(
            title=f"Parallel Sweep ({sweep['evaluated']} supports in {sweep['elapsed_seconds']}s across {sweep['workers_used']} workers)"
        )
        t.add_column("Support", style="bold")
        t.add_column("DPS", justify="right")
        t.add_column("Delta %", justify="right")
        for r in sweep["top_k"]:
            t.add_row(r["candidate"], f"{r['combined_dps']:.1f}", f"{r['pct']:+.1f}%")
        console.print(t)

        # --- Compare Builds (Comfort Score + Defense Layers) & XML Export + Reload Roundtrip ---
        cmp = mgr.compare([sess.session_id])["comparison"][0]
        console.print(
            f"\n[bold]Comfort & Defense Evaluation:[/bold] Comfort={cmp['comfort_score']}/100 | "
            f"Layers={cmp['defense_layers']} | Invariants={cmp['invariants']}"
        )

        exp = mgr.export(sess.session_id, to_windows_pob2=False, filename="pilot_monk_icestrike.xml")
        reloaded = mgr.load(xml_or_code=exp["share_code"], name="Reloaded_Pilot")
        assert (
            abs(reloaded.scorecard["offence"]["combined_dps"] - sess.scorecard["offence"]["combined_dps"])
            < 0.01
        )
        console.print(
            f"[green]XML Export & Share-Code Reload Roundtrip OK:[/green] "
            f"{exp['written_files']} ({exp['xml_bytes']} bytes, 0.00% DPS drift)"
        )

        # Persist concise summary report
        out_path = Path("data/pilot_probes_report.json")
        out_path.write_text(
            json.dumps(
                {
                    "total_seconds": round(time.perf_counter() - t0, 2),
                    "sweep_30_supports_seconds": sweep["elapsed_seconds"],
                    "workers_used": sweep["workers_used"],
                    "red_mods_on_matsya": b5["unparsed_mod_count"],
                    "comfort_score_pilot": cmp["comfort_score"],
                },
                indent=2,
            ),
            encoding="utf-8",
        )
    finally:
        pool.close()


if __name__ == "__main__":
    main()
