"""YAML-driven BenchmarkRig catalog (`config/rigs/*.yaml`) for lightweight SynergyLab probes.

Keeping rigs in per-archetype YAML files (`config/rigs/melee.yaml`, `range.yaml`, `caster.yaml`,
`summon.yaml`) plus shared armour presets (`config/rigs/_common.yaml`) prevents Python source bloat
and lets agents add new reusable rigs safely via `synergy_lab(action="save_rig", ...)` without
ever editing Python or Lua code.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

DEFAULT_RIGS_DIR = Path("config/rigs")

_FALLBACK_GEAR_PRESETS: dict[str, dict[str, Any]] = {
    "evasion": {
        "body_base": "Wyrmscale Coat",
        "body_mods": ["110% increased Evasion Rating", "+120 to maximum Life", "+35 to Dexterity", "+34% to Fire Resistance"],
        "helm_base": "Viper Cap",
        "helm_mods": ["110% increased Evasion Rating", "+95 to maximum Life", "+32% to Lightning Resistance"],
        "gloves_base": "Swift Bracers",
        "boots_base": "Sleek Boots",
    },
    "ev_es": {
        "body_base": "Assassin Garb",
        "body_mods": ["105% increased Evasion and Energy Shield", "+110 to maximum Life", "+60 to maximum Energy Shield", "+34% to Cold Resistance"],
        "helm_base": "Ancestral Tiara",
        "helm_mods": ["100% increased Energy Shield", "+85 to maximum Life", "+55 to maximum Energy Shield", "+32% to Lightning Resistance"],
        "gloves_base": "War Wraps",
        "boots_base": "Daggerfoot Shoes",
    },
    "armour": {
        "body_base": "Warlord Cuirass",
        "body_mods": ["110% increased Armour", "+130 to maximum Life", "+45 to Strength", "+34% to Cold Resistance"],
        "helm_base": "Wrapped Greathelm",
        "helm_mods": ["100% increased Armour", "+105 to maximum Life", "+35 to Strength", "+32% to Lightning Resistance"],
        "gloves_base": "Vaal Mitts",
        "boots_base": "Veteran Sabatons",
    },
    "es": {
        "body_base": "Zenith Vestments",
        "body_mods": ["105% increased Energy Shield", "+100 to maximum Life", "+70 to maximum Energy Shield", "+34% to Cold Resistance"],
        "helm_base": "Ancestral Tiara",
        "helm_mods": ["100% increased Energy Shield", "+85 to maximum Life", "+55 to maximum Energy Shield", "+32% to Lightning Resistance"],
        "gloves_base": "Vaal Gloves",
        "boots_base": "Wrapped Sandals",
    },
}


def _standard_defensive_ops(
    preset: dict[str, Any],
    *,
    attr_mods: list[str],
    extra_body_mods: list[str] | None = None,
    extra_helm_mods: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Build realistic ~5-8 Div baseline armour & jewellery with capped elemental resists."""
    body_mods = [*list(preset["body_mods"]), *(extra_body_mods or [])][:6]
    helm_mods = [*list(preset["helm_mods"]), *(extra_helm_mods or [])][:6]
    return [
        {
            "op": "equip_item", "slot": "Body Armour", "base_name": preset["body_base"],
            "item_name": "Rig Body Armour", "quality": 20, "sockets": 2, "mods": body_mods,
        },
        {
            "op": "equip_item", "slot": "Helmet", "base_name": preset["helm_base"],
            "item_name": "Rig Helmet", "quality": 20, "sockets": 1, "mods": helm_mods,
        },
        {
            "op": "equip_item", "slot": "Gloves", "base_name": preset["gloves_base"],
            "item_name": "Rig Gloves", "quality": 20, "sockets": 1,
            "mods": ["+85 to maximum Life", "12% increased Attack Speed", "+35% to Fire Resistance", "+35% to Cold Resistance"],
        },
        {
            "op": "equip_item", "slot": "Boots", "base_name": preset["boots_base"],
            "item_name": "Rig Boots", "quality": 20, "sockets": 1,
            "mods": ["25% increased Movement Speed", "+85 to maximum Life", "+38% to Lightning Resistance", "+32% to Fire Resistance"],
        },
        {
            "op": "equip_item", "slot": "Amulet", "base_name": "Solar Amulet",
            "item_name": "Rig Amulet",
            "mods": ["+85 to maximum Life", "+14% to all Elemental Resistances", *attr_mods[:2]],
        },
        {
            "op": "equip_item", "slot": "Ring 1", "base_name": "Prismatic Ring",
            "item_name": "Rig Ring 1",
            "mods": ["+80 to maximum Life", "+34% to Fire Resistance", "+34% to Cold Resistance", "+20 to all Attributes"],
        },
        {
            "op": "equip_item", "slot": "Ring 2", "base_name": "Amethyst Ring",
            "item_name": "Rig Ring 2",
            "mods": ["+80 to maximum Life", "+35% to Lightning Resistance", "+22% to Chaos Resistance", "+20 to all Attributes"],
        },
        {
            "op": "equip_item", "slot": "Belt", "base_name": "Fine Belt",
            "item_name": "Rig Belt",
            "mods": ["+95 to maximum Life", "+35% to Fire Resistance", "+35% to Cold Resistance", "+35% to Lightning Resistance"],
        },
    ]


@dataclass(frozen=True)
class BenchmarkRig:
    """Standardized lightweight character setup for fast A/B synergy testing."""

    name: str
    archetype: str  # melee | range | caster | summon
    description: str
    class_name: str
    ascendancy_name: str
    level: int
    main_skill: str
    weapon_types: list[str] = field(default_factory=list)
    damage_types: list[str] = field(default_factory=list)
    setup_ops: list[dict[str, Any]] = field(default_factory=list)
    source_file: str = ""

    def to_summary(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "archetype": self.archetype,
            "description": self.description,
            "class_name": self.class_name,
            "ascendancy_name": self.ascendancy_name,
            "level": self.level,
            "main_skill": self.main_skill,
            "weapon_types": list(self.weapon_types),
            "damage_types": list(self.damage_types),
            "source_file": self.source_file,
        }


class BenchmarkRigCatalog:
    """Auto-discovers and saves per-archetype BenchmarkRig definitions in `config/rigs/*.yaml`."""

    def __init__(self, rigs_dir: Path | None = None) -> None:
        self.rigs_dir = self._resolve_rigs_dir(rigs_dir)
        self._presets: dict[str, dict[str, Any]] = {}
        self._rigs: dict[str, BenchmarkRig] = {}
        self.reload()

    @staticmethod
    def _resolve_rigs_dir(rigs_dir: Path | None) -> Path:
        target = rigs_dir or DEFAULT_RIGS_DIR
        if target.is_dir():
            return target
        if not target.is_absolute():
            repo_candidate = Path(__file__).resolve().parents[3] / target
            if repo_candidate.is_dir():
                return repo_candidate
        return target

    def reload(self) -> None:
        """Reload shared presets and all `config/rigs/*.yaml` rig definitions from disk."""
        self._presets = dict(_FALLBACK_GEAR_PRESETS)
        common_path = self.rigs_dir / "_common.yaml"
        if common_path.is_file():
            raw_common = yaml.safe_load(common_path.read_text(encoding="utf-8")) or {}
            if isinstance(raw_common.get("gear_presets"), dict):
                self._presets.update(raw_common["gear_presets"])

        loaded: dict[str, BenchmarkRig] = {}
        if self.rigs_dir.is_dir():
            for ypath in sorted(self.rigs_dir.glob("*.yaml")):
                if ypath.name.startswith("_"):
                    continue
                raw = yaml.safe_load(ypath.read_text(encoding="utf-8")) or {}
                file_arch = str(raw.get("archetype") or ypath.stem).strip().lower()
                for entry in raw.get("rigs") or []:
                    if not isinstance(entry, dict) or not entry.get("name"):
                        continue
                    rig = self._compile_rig(entry, default_archetype=file_arch, source_file=str(ypath.name))
                    loaded[rig.name] = rig
        self._rigs = loaded

    def _compile_rig(self, entry: dict[str, Any], *, default_archetype: str, source_file: str = "") -> BenchmarkRig:
        name = str(entry["name"]).strip().lower()
        archetype = str(entry.get("archetype") or default_archetype).strip().lower()
        cls_name = str(entry["class_name"])
        asc_name = str(entry["ascendancy_name"])
        level = int(entry.get("level", 88))
        main_skill = str(entry["main_skill"])
        supports = [str(s) for s in (entry.get("supports") or [])]

        ops: list[dict[str, Any]] = [
            {"op": "set_character", "class_name": cls_name, "ascendancy_name": asc_name, "level": level},
            {"op": "set_quest_rewards", "preset": "endgame_balanced"},
            {"op": "set_config", "preset": "pinnacle_boss", "overrides": {"enemyDistance": 10}},
        ]
        for w in entry.get("weapons") or []:
            w_op: dict[str, Any] = {
                "op": "equip_item",
                "slot": str(w.get("slot", "Weapon 1")),
                "base_name": str(w["base_name"]),
                "item_name": str(w.get("item_name") or f"Rig {w['base_name']}"),
                "mods": [str(m) for m in (w.get("mods") or [])],
            }
            if w.get("quality") is not None:
                w_op["quality"] = int(w["quality"])
            if w.get("sockets") is not None:
                w_op["sockets"] = int(w["sockets"])
            if w.get("runes"):
                w_op["runes"] = [str(r) for r in w["runes"]]
            ops.append(w_op)

        preset_key = str(entry.get("gear_preset") or "evasion").strip().lower()
        preset = self._presets.get(preset_key) or self._presets["evasion"]
        attr_mods = [str(m) for m in (entry.get("attr_mods") or ["+30 to Dexterity", "+30 to Strength"])]
        ops.extend(
            _standard_defensive_ops(
                preset,
                attr_mods=attr_mods,
                extra_body_mods=[str(m) for m in (entry.get("extra_body_mods") or [])],
                extra_helm_mods=[str(m) for m in (entry.get("extra_helm_mods") or [])],
            )
        )
        ops.append(
            {
                "op": "set_main_skill",
                "active_skill": {"name": main_skill, "level": 20, "quality": 20},
                "supports": supports,
                "include_in_full_dps": True,
            }
        )
        for extra in entry.get("extra_setup_ops") or []:
            if isinstance(extra, dict):
                ops.append(dict(extra))

        return BenchmarkRig(
            name=name,
            archetype=archetype,
            description=str(entry.get("description") or f"{cls_name} {asc_name} ({main_skill})"),
            class_name=cls_name,
            ascendancy_name=asc_name,
            level=level,
            main_skill=main_skill,
            weapon_types=[str(x) for x in (entry.get("weapon_types") or [])],
            damage_types=[str(x) for x in (entry.get("damage_types") or [])],
            setup_ops=ops,
            source_file=source_file,
        )

    def compile_spec(self, spec: dict[str, Any]) -> BenchmarkRig:
        """Compile a raw rig spec dict into a BenchmarkRig without writing to disk."""
        arch = str(spec.get("archetype") or "melee").strip().lower()
        return self._compile_rig(spec, default_archetype=arch, source_file=f"{arch}.yaml")

    def save_rig_spec(self, spec: dict[str, Any]) -> dict[str, Any]:
        """Upsert a new or updated rig into `config/rigs/<archetype>.yaml` without touching Python code."""
        for req in ("name", "archetype", "class_name", "ascendancy_name", "main_skill", "weapons"):
            if not spec.get(req):
                raise ValueError(f"Rig spec missing required field: {req!r}")
        name = str(spec["name"]).strip().lower()
        arch = str(spec["archetype"]).strip().lower()
        clean_spec: dict[str, Any] = {
            "name": name,
            "description": str(spec.get("description") or f"{spec['class_name']} {spec['ascendancy_name']} ({spec['main_skill']})"),
            "class_name": str(spec["class_name"]),
            "ascendancy_name": str(spec["ascendancy_name"]),
            "level": int(spec.get("level", 88)),
            "main_skill": str(spec["main_skill"]),
            "supports": [str(s) for s in (spec.get("supports") or [])],
            "weapon_types": [str(x) for x in (spec.get("weapon_types") or [])],
            "damage_types": [str(x) for x in (spec.get("damage_types") or [])],
            "gear_preset": str(spec.get("gear_preset") or "evasion"),
            "attr_mods": [str(m) for m in (spec.get("attr_mods") or ["+30 to Dexterity", "+30 to Strength"])],
            "weapons": list(spec["weapons"]),
        }
        if spec.get("extra_body_mods"):
            clean_spec["extra_body_mods"] = [str(m) for m in spec["extra_body_mods"]]
        if spec.get("extra_helm_mods"):
            clean_spec["extra_helm_mods"] = [str(m) for m in spec["extra_helm_mods"]]

        self.rigs_dir.mkdir(parents=True, exist_ok=True)
        target_file = self.rigs_dir / f"{arch}.yaml"
        if target_file.is_file():
            doc = yaml.safe_load(target_file.read_text(encoding="utf-8")) or {}
        else:
            doc = {"archetype": arch, "rigs": []}
        doc["archetype"] = arch
        rigs_list = [r for r in (doc.get("rigs") or []) if isinstance(r, dict)]
        updated = False
        for i, existing in enumerate(rigs_list):
            if str(existing.get("name", "")).strip().lower() == name:
                rigs_list[i] = clean_spec
                updated = True
                break
        if not updated:
            rigs_list.append(clean_spec)
        doc["rigs"] = rigs_list

        header = f"# {arch.capitalize()} BenchmarkRigs for SynergyLab (auto-discovered by BenchmarkRigCatalog).\n\n"
        target_file.write_text(
            header + yaml.safe_dump(doc, sort_keys=False, allow_unicode=True, width=120),
            encoding="utf-8",
        )
        self.reload()
        return {
            "saved": True,
            "action": "updated" if updated else "created",
            "rig": self.get(name).to_summary(),
            "file": str(target_file),
        }

    def get(self, name: str) -> BenchmarkRig:
        key = name.strip().lower()
        if key not in self._rigs:
            self.reload()
        if key not in self._rigs:
            raise KeyError(f"Unknown rig {name!r}. Available: {', '.join(sorted(self._rigs))}")
        return self._rigs[key]

    def list_rigs(self, archetype: str | None = None) -> list[BenchmarkRig]:
        rigs = list(self._rigs.values())
        if archetype:
            arch = archetype.strip().lower()
            rigs = [r for r in rigs if r.archetype == arch]
        return rigs

    def archetype_rigs_map(self) -> dict[str, list[str]]:
        out: dict[str, list[str]] = {}
        for r in self._rigs.values():
            out.setdefault(r.archetype, []).append(r.name)
        return out
