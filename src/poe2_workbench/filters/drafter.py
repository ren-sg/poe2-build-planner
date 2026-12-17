"""Auto-draft an economy-safe FilterOverlaySpec from a PoB2 XML or Share Code."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path

from poe2_workbench.filters.models import (
    STAGE_LABELS_RU,
    BaseHighlightSpec,
    FilterOverlaySpec,
    GameStage,
    UniqueHighlightSpec,
)
from poe2_workbench.filters.validator import OverlayValidator


class BuildOverlayDrafter:
    """Inspects equipped items in PoB2 XML and generates an additive filter overlay spec."""

    WEAPON_KEYWORDS = (
        "quarterstaff", "bow", "wand", "staff", "crossbow", "spear", "mace", "sword", "sceptre",
    )
    ILVL_FLOOR_BY_STAGE = {
        "campaign": 1,
        "budget": 65,
        "early_maps": 70,
        "comfort": 75,
        "mid_maps": 77,
        "endgame": 81,
        "uber_endgame": 82,
    }
    UNCUT_LVL_BY_STAGE = {
        "campaign": 5,
        "budget": 13,
        "early_maps": 15,
        "comfort": 16,
        "mid_maps": 17,
        "endgame": 19,
        "uber_endgame": 20,
    }

    def __init__(self, sqlite_path: Path | None = None) -> None:
        self.sqlite_path = sqlite_path

    def draft(
        self,
        xml_text: str,
        *,
        build_name: str,
        stage: GameStage = "endgame",
        strictness: str | None = None,
        style: str = "DEFAULT",
    ) -> FilterOverlaySpec:
        stripped = xml_text.strip()
        if not stripped.startswith("<"):
            from poe2_workbench.engine.importers import load_pob2_xml_from_input

            stripped, _ = load_pob2_xml_from_input(stripped)

        root = ET.fromstring(stripped)
        items_by_id: dict[str, str] = {}
        for item_el in root.findall("./Items/Item"):
            iid = item_el.attrib.get("id")
            if iid and item_el.text:
                items_by_id[iid] = item_el.text.strip()

        equipped_ids: set[str] = set()
        for slot_el in (*root.findall("./Items/Slot"), *root.findall("./Items/ItemSet/Slot")):
            iid = slot_el.attrib.get("itemId")
            if iid and iid != "0":
                equipped_ids.add(iid)

        sql_bases, unique_to_base, _ = (
            OverlayValidator.load_sqlite_catalog(self.sqlite_path) if self.sqlite_path else (set(), {}, set())
        )

        unique_names: list[str] = []
        rare_bases: list[str] = []
        weapon_bases: list[str] = []

        for iid in sorted(equipped_ids):
            raw = items_by_id.get(iid)
            if not raw:
                continue
            lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
            if len(lines) < 3:
                continue
            rarity_line, item_title, base_line = lines[0].lower(), lines[1], lines[2]
            if "unique" in rarity_line:
                if item_title.lower() in unique_to_base:
                    unique_names.append(item_title)
                elif base_line in sql_bases:
                    rare_bases.append(base_line)
            elif not sql_bases or base_line in sql_bases:
                if any(k in base_line.lower() for k in self.WEAPON_KEYWORDS):
                    weapon_bases.append(base_line)
                else:
                    rare_bases.append(base_line)

        unique_names = list(dict.fromkeys(unique_names))
        weapon_bases = list(dict.fromkeys(weapon_bases))
        rare_bases = list(dict.fromkeys(rare_bases))

        ilvl_floor = self.ILVL_FLOOR_BY_STAGE.get(stage, 81)
        preset = "budget_upgrade" if stage in ("campaign", "budget", "early_maps") else "endgame_base"
        uncut_lvl = self.UNCUT_LVL_BY_STAGE.get(stage, 19)

        highlight_bases: list[BaseHighlightSpec] = []
        if weapon_bases:
            highlight_bases.append(
                BaseHighlightSpec(
                    label=f"{build_name} Primary Weapon Bases",
                    base_types=weapon_bases,
                    rarity=">= Magic" if stage == "budget" else "Normal",
                    min_item_level=ilvl_floor,
                    style_preset="endgame_base",
                )
            )
            if stage != "budget":
                highlight_bases.append(
                    BaseHighlightSpec(
                        label=f"{build_name} Rare Weapon Drops",
                        base_types=weapon_bases,
                        rarity="Rare",
                        min_item_level=max(75, ilvl_floor - 2),
                        style_preset="budget_upgrade",
                    )
                )
        if rare_bases:
            highlight_bases.append(
                BaseHighlightSpec(
                    label=f"{build_name} Armour & Jewellery Bases",
                    base_types=rare_bases,
                    rarity=">= Magic" if stage == "budget" else "Rare",
                    min_item_level=ilvl_floor,
                    style_preset=preset,
                )
            )

        highlight_uniques: list[UniqueHighlightSpec] = []
        if unique_names:
            highlight_uniques.append(
                UniqueHighlightSpec(
                    label=f"{build_name} Target Uniques",
                    unique_names=unique_names,
                    style_preset="chase_unique",
                )
            )

        return FilterOverlaySpec(
            name=build_name,
            stage=stage,
            strictness=strictness,
            style=style,
            notes=(
                f"Additive economy-safe overlay auto-drafted from PoB2 build '{build_name}' "
                f"({STAGE_LABELS_RU.get(stage, stage)}). NeverSink preset handles all economy & off-class filtering."
            ),
            allow_hide_rules=False,
            highlight_uniques=highlight_uniques,
            highlight_bases=highlight_bases,
            min_uncut_gem_level=uncut_lvl,
        )
