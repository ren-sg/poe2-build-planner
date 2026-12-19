"""Standardized lightweight PoB2 Benchmark Rigs ("манекены") for fast synergy probing.

Each rig is a realistic lvl 88 character with capped resistances, balanced attributes, 17 quest rewards,
and `pinnacle_boss` (lvl 82, -60% res) config so isolated synergy probes run in < 1s without a full build.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


def _standard_defensive_jewellery_and_armour(
    *,
    body_base: str,
    body_mods: list[str],
    helm_base: str,
    helm_mods: list[str],
    gloves_base: str,
    boots_base: str,
    attr_mods: list[str],
) -> list[dict[str, Any]]:
    """Realistic ~5-8 Div comfort baseline armour & jewellery with capped elemental resists."""
    return [
        {
            "op": "equip_item", "slot": "Body Armour", "base_name": body_base,
            "item_name": "Rig Body Armour", "quality": 20, "sockets": 2,
            "mods": body_mods,
        },
        {
            "op": "equip_item", "slot": "Helmet", "base_name": helm_base,
            "item_name": "Rig Helmet", "quality": 20, "sockets": 1,
            "mods": helm_mods,
        },
        {
            "op": "equip_item", "slot": "Gloves", "base_name": gloves_base,
            "item_name": "Rig Gloves", "quality": 20, "sockets": 1,
            "mods": ["+85 to maximum Life", "12% increased Attack Speed", "+35% to Fire Resistance", "+35% to Cold Resistance"],
        },
        {
            "op": "equip_item", "slot": "Boots", "base_name": boots_base,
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
        }


class BenchmarkRigCatalog:
    """Catalog of lightweight PoE2 1.0 test rigs grouped by broad archetypes (melee/range/caster/summon)."""

    def __init__(self) -> None:
        self._rigs: dict[str, BenchmarkRig] = {r.name: r for r in self._build_default_rigs()}

    @staticmethod
    def _base_ops(class_name: str, ascendancy_name: str, level: int = 88) -> list[dict[str, Any]]:
        return [
            {"op": "set_character", "class_name": class_name, "ascendancy_name": ascendancy_name, "level": level},
            {"op": "set_quest_rewards", "preset": "endgame_balanced"},
            {"op": "set_config", "preset": "pinnacle_boss", "overrides": {"enemyDistance": 10}},
        ]

    def _build_default_rigs(self) -> list[BenchmarkRig]:
        rigs: list[BenchmarkRig] = []

        # 1. MELEE — Quarterstaff (Monk EV/ES)
        rigs.append(
            BenchmarkRig(
                name="melee_quarterstaff",
                archetype="melee",
                description="Monk Quarterstaff EV/ES fast elemental/crit melee rig (Ice Strike)",
                class_name="Monk",
                ascendancy_name="Invoker",
                level=88,
                main_skill="Ice Strike",
                weapon_types=["Quarterstaff"],
                damage_types=["Physical", "Cold", "Elemental"],
                setup_ops=[
                    *self._base_ops("Monk", "Invoker"),
                    {
                        "op": "equip_item", "slot": "Weapon 1", "base_name": "Sinister Quarterstaff",
                        "item_name": "Rig Quarterstaff", "quality": 20, "sockets": 2,
                        "runes": ["Greater Iron Rune", "Greater Iron Rune"],
                        "mods": [
                            "135% increased Physical Damage",
                            "Adds 28 to 54 Physical Damage",
                            "15% increased Attack Speed",
                            "+2.4% to Critical Hit Chance",
                        ],
                    },
                    *_standard_defensive_jewellery_and_armour(
                        body_base="Assassin Garb",
                        body_mods=["105% increased Evasion and Energy Shield", "+110 to maximum Life", "+60 to maximum Energy Shield", "+34% to Cold Resistance"],
                        helm_base="Ancestral Tiara",
                        helm_mods=["100% increased Energy Shield", "+85 to maximum Life", "+55 to maximum Energy Shield", "+32% to Lightning Resistance"],
                        gloves_base="War Wraps",
                        boots_base="Daggerfoot Shoes",
                        attr_mods=["+25 to Dexterity", "+25 to Intelligence"],
                    ),
                    {
                        "op": "set_main_skill", "skill": "Ice Strike", "level": 20, "quality": 20,
                        "supports": ["Martial Tempo", "Primal Armament", "Close Combat", "Elemental Focus"],
                        "include_in_full_dps": True,
                    },
                ],
            )
        )

        # 2. MELEE — 2H Mace (Warrior Armour/Life Slam)
        rigs.append(
            BenchmarkRig(
                name="melee_2h_mace",
                archetype="melee",
                description="Warrior 2H Mace Armour/Life physical slam/bleed rig (Sunder)",
                class_name="Warrior",
                ascendancy_name="Warbringer",
                level=88,
                main_skill="Sunder",
                weapon_types=["Two Hand Mace"],
                damage_types=["Physical", "Bleed"],
                setup_ops=[
                    *self._base_ops("Warrior", "Warbringer"),
                    {
                        "op": "equip_item", "slot": "Weapon 1", "base_name": "Zealot Greathammer",
                        "item_name": "Rig 2H Mace", "quality": 20, "sockets": 2,
                        "runes": ["Greater Iron Rune", "Greater Iron Rune"],
                        "mods": [
                            "135% increased Physical Damage",
                            "Adds 36 to 72 Physical Damage",
                            "14% increased Attack Speed",
                            "+3 to Level of all Melee Skills",
                        ],
                    },
                    *_standard_defensive_jewellery_and_armour(
                        body_base="Warlord Cuirass",
                        body_mods=["110% increased Armour", "+130 to maximum Life", "+45 to Strength", "+34% to Cold Resistance"],
                        helm_base="Wrapped Greathelm",
                        helm_mods=["100% increased Armour", "+105 to maximum Life", "+35 to Strength", "+32% to Lightning Resistance"],
                        gloves_base="Vaal Mitts",
                        boots_base="Veteran Sabatons",
                        attr_mods=["+40 to Strength", "+25 to Dexterity"],
                    ),
                    {
                        "op": "set_main_skill", "skill": "Sunder", "level": 20, "quality": 20,
                        "supports": ["Brutality", "Heavy Swing", "Fist of War", "Martial Tempo"],
                        "include_in_full_dps": True,
                    },
                ],
            )
        )

        # 3. MELEE — 1H Mace + Shield (Warrior Armour/Block)
        rigs.append(
            BenchmarkRig(
                name="melee_1h_shield",
                archetype="melee",
                description="Warrior 1H Mace + Tower Shield Armour/Block rig (Rolling Slam)",
                class_name="Warrior",
                ascendancy_name="Titan",
                level=88,
                main_skill="Rolling Slam",
                weapon_types=["One Hand Mace", "Shield"],
                damage_types=["Physical"],
                setup_ops=[
                    *self._base_ops("Warrior", "Titan"),
                    {
                        "op": "equip_item", "slot": "Weapon 1", "base_name": "Warpick",
                        "item_name": "Rig 1H Mace", "quality": 20, "sockets": 1,
                        "runes": ["Greater Iron Rune"],
                        "mods": [
                            "130% increased Physical Damage",
                            "Adds 22 to 44 Physical Damage",
                            "15% increased Attack Speed",
                        ],
                    },
                    {
                        "op": "equip_item", "slot": "Weapon 2", "base_name": "Vaal Tower Shield",
                        "item_name": "Rig Tower Shield", "quality": 20, "sockets": 1,
                        "mods": ["105% increased Armour", "+110 to maximum Life", "22% increased Block chance", "+30% to Fire Resistance"],
                    },
                    *_standard_defensive_jewellery_and_armour(
                        body_base="Warlord Cuirass",
                        body_mods=["110% increased Armour", "+130 to maximum Life", "+40 to Strength", "+34% to Cold Resistance"],
                        helm_base="Wrapped Greathelm",
                        helm_mods=["100% increased Armour", "+105 to maximum Life", "+30 to Strength", "+32% to Lightning Resistance"],
                        gloves_base="Vaal Mitts",
                        boots_base="Veteran Sabatons",
                        attr_mods=["+35 to Strength", "+25 to Dexterity"],
                    ),
                    {
                        "op": "set_main_skill", "skill": "Rolling Slam", "level": 20, "quality": 20,
                        "supports": ["Brutality", "Heavy Swing", "Martial Tempo", "Close Combat"],
                        "include_in_full_dps": True,
                    },
                ],
            )
        )

        # 4. MELEE — Spear + Buckler (Huntress EV/Deflection)
        rigs.append(
            BenchmarkRig(
                name="melee_spear",
                archetype="melee",
                description="Huntress Spear + Buckler EV/Crit/Elemental melee-hybrid rig (Lightning Spear)",
                class_name="Huntress",
                ascendancy_name="Amazon",
                level=88,
                main_skill="Lightning Spear",
                weapon_types=["Spear", "Shield"],
                damage_types=["Physical", "Lightning", "Elemental"],
                setup_ops=[
                    *self._base_ops("Huntress", "Amazon"),
                    {
                        "op": "equip_item", "slot": "Weapon 1", "base_name": "War Spear",
                        "item_name": "Rig Spear", "quality": 20, "sockets": 1,
                        "runes": ["Greater Iron Rune"],
                        "mods": [
                            "130% increased Physical Damage",
                            "Adds 20 to 46 Physical Damage",
                            "15% increased Attack Speed",
                            "+2.2% to Critical Hit Chance",
                        ],
                    },
                    {
                        "op": "equip_item", "slot": "Weapon 2", "base_name": "Spikeward Buckler",
                        "item_name": "Rig Buckler", "quality": 20, "sockets": 1,
                        "mods": ["100% increased Evasion Rating", "+95 to maximum Life", "+30% to Cold Resistance"],
                    },
                    *_standard_defensive_jewellery_and_armour(
                        body_base="Wyrmscale Coat",
                        body_mods=["110% increased Evasion Rating", "+120 to maximum Life", "+35 to Dexterity", "+34% to Fire Resistance"],
                        helm_base="Viper Cap",
                        helm_mods=["100% increased Evasion Rating", "+95 to maximum Life", "+32% to Lightning Resistance"],
                        gloves_base="Swift Bracers",
                        boots_base="Sleek Boots",
                        attr_mods=["+35 to Dexterity", "+25 to Strength"],
                    ),
                    {
                        "op": "set_main_skill", "active_skill": {"name": "Lightning Spear", "level": 20, "quality": 20},
                        "supports": ["Martial Tempo", "Primal Armament", "Elemental Focus", "Lightning Infusion"],
                        "include_in_full_dps": True,
                    },
                ],
            )
        )

        # 4b. MELEE — Dual One-Hand Swords (Huntress Amazon)
        rigs.append(
            BenchmarkRig(
                name="melee_dual_sword",
                archetype="melee",
                description="Huntress Amazon Dual-Wield 1H Swords EV/Accuracy/Crit melee rig (Charged Slash)",
                class_name="Huntress",
                ascendancy_name="Amazon",
                level=88,
                main_skill="Charged Slash",
                weapon_types=["One Hand Sword"],
                damage_types=["Physical", "Lightning", "Elemental"],
                setup_ops=[
                    *self._base_ops("Huntress", "Amazon"),
                    {
                        "op": "equip_item", "slot": "Weapon 1", "base_name": "Messer",
                        "item_name": "Rig Dual Sword MH", "quality": 20, "sockets": 1,
                        "runes": ["Greater Iron Rune"],
                        "mods": [
                            "135% increased Physical Damage",
                            "Adds 22 to 46 Physical Damage",
                            "15% increased Attack Speed",
                            "+320 to Accuracy Rating",
                        ],
                    },
                    {
                        "op": "equip_item", "slot": "Weapon 2", "base_name": "Messer",
                        "item_name": "Rig Dual Sword OH", "quality": 20, "sockets": 1,
                        "runes": ["Greater Iron Rune"],
                        "mods": [
                            "135% increased Physical Damage",
                            "Adds 22 to 46 Physical Damage",
                            "15% increased Attack Speed",
                            "+320 to Accuracy Rating",
                        ],
                    },
                    *_standard_defensive_jewellery_and_armour(
                        body_base="Wyrmscale Coat",
                        body_mods=["110% increased Evasion Rating", "+120 to maximum Life", "+35 to Dexterity", "+34% to Fire Resistance"],
                        helm_base="Viper Cap",
                        helm_mods=["110% increased Evasion Rating", "+95 to maximum Life", "+32% to Lightning Resistance"],
                        gloves_base="Swift Bracers",
                        boots_base="Sleek Boots",
                        attr_mods=["+40 to Dexterity", "+30 to Strength"],
                    ),
                    {
                        "op": "set_main_skill", "active_skill": {"name": "Charged Slash", "level": 20, "quality": 20},
                        "supports": ["Martial Tempo", "Close Combat", "Primal Armament", "Elemental Focus"],
                        "include_in_full_dps": True,
                    },
                ],
            )
        )

        # 4c. MELEE — Dual Daggers (Huntress Amazon 15% Base Crit)
        rigs.append(
            BenchmarkRig(
                name="melee_dual_dagger",
                archetype="melee",
                description="Huntress Amazon Dual-Wield Daggers 15% Base Crit EV/Chaos/Phys rig (Shadow Assault)",
                class_name="Huntress",
                ascendancy_name="Amazon",
                level=88,
                main_skill="Shadow Assault",
                weapon_types=["Dagger"],
                damage_types=["Physical", "Chaos", "Poison"],
                setup_ops=[
                    *self._base_ops("Huntress", "Amazon"),
                    {
                        "op": "equip_item", "slot": "Weapon 1", "base_name": "Honed Dagger",
                        "item_name": "Rig Dual Dagger MH", "quality": 20, "sockets": 1,
                        "runes": ["Greater Iron Rune"],
                        "mods": [
                            "135% increased Physical Damage",
                            "Adds 18 to 38 Physical Damage",
                            "15% increased Attack Speed",
                            "+320 to Accuracy Rating",
                        ],
                    },
                    {
                        "op": "equip_item", "slot": "Weapon 2", "base_name": "Honed Dagger",
                        "item_name": "Rig Dual Dagger OH", "quality": 20, "sockets": 1,
                        "runes": ["Greater Iron Rune"],
                        "mods": [
                            "135% increased Physical Damage",
                            "Adds 18 to 38 Physical Damage",
                            "15% increased Attack Speed",
                            "+320 to Accuracy Rating",
                        ],
                    },
                    *_standard_defensive_jewellery_and_armour(
                        body_base="Wyrmscale Coat",
                        body_mods=["110% increased Evasion Rating", "+120 to maximum Life", "+35 to Dexterity", "+34% to Fire Resistance"],
                        helm_base="Viper Cap",
                        helm_mods=["110% increased Evasion Rating", "+95 to maximum Life", "+32% to Lightning Resistance"],
                        gloves_base="Swift Bracers",
                        boots_base="Sleek Boots",
                        attr_mods=["+40 to Dexterity", "+30 to Intelligence"],
                    ),
                    {
                        "op": "set_main_skill", "active_skill": {"name": "Shadow Assault", "level": 20, "quality": 20},
                        "supports": ["Martial Tempo", "Close Combat", "Heavy Swing", "Supercritical"],
                        "include_in_full_dps": True,
                    },
                ],
            )
        )

        # 5. RANGE — Bow (Ranger Deadeye)
        rigs.append(
            BenchmarkRig(
                name="range_bow",
                archetype="range",
                description="Ranger Bow + Quiver EV/Projectile rig (Lightning Arrow)",
                class_name="Ranger",
                ascendancy_name="Deadeye",
                level=88,
                main_skill="Lightning Arrow",
                weapon_types=["Bow", "Quiver"],
                damage_types=["Physical", "Lightning", "Elemental"],
                setup_ops=[
                    *self._base_ops("Ranger", "Deadeye"),
                    {
                        "op": "equip_item", "slot": "Weapon 1", "base_name": "Zealot Bow",
                        "item_name": "Rig Bow", "quality": 20, "sockets": 2,
                        "runes": ["Greater Iron Rune", "Greater Iron Rune"],
                        "mods": [
                            "135% increased Physical Damage",
                            "Adds 22 to 48 Physical Damage",
                            "14% increased Attack Speed",
                            "+2.2% to Critical Hit Chance",
                        ],
                    },
                    {
                        "op": "equip_item", "slot": "Weapon 2", "base_name": "Volant Quiver",
                        "item_name": "Rig Quiver",
                        "mods": ["+85 to maximum Life", "Adds 12 to 26 Lightning Damage to Attacks", "12% increased Attack Speed", "+25% to Critical Damage Bonus"],
                    },
                    *_standard_defensive_jewellery_and_armour(
                        body_base="Wyrmscale Coat",
                        body_mods=["110% increased Evasion Rating", "+120 to maximum Life", "+35 to Dexterity", "+34% to Cold Resistance"],
                        helm_base="Viper Cap",
                        helm_mods=["100% increased Evasion Rating", "+95 to maximum Life", "+32% to Lightning Resistance"],
                        gloves_base="Swift Bracers",
                        boots_base="Sleek Boots",
                        attr_mods=["+40 to Dexterity", "+25 to Intelligence"],
                    ),
                    {
                        "op": "set_main_skill", "skill": "Lightning Arrow", "level": 20, "quality": 20,
                        "supports": ["Martial Tempo", "Primal Armament", "Elemental Focus", "Lightning Infusion"],
                        "include_in_full_dps": True,
                    },
                ],
            )
        )

        # 6. RANGE — Crossbow (Mercenary)
        rigs.append(
            BenchmarkRig(
                name="range_crossbow",
                archetype="range",
                description="Mercenary Crossbow Armour/EV projectile rig (Explosive Shot)",
                class_name="Mercenary",
                ascendancy_name="Witchhunter",
                level=88,
                main_skill="Explosive Shot",
                weapon_types=["Crossbow"],
                damage_types=["Physical", "Fire", "Elemental"],
                setup_ops=[
                    *self._base_ops("Mercenary", "Witchhunter"),
                    {
                        "op": "equip_item", "slot": "Weapon 1", "base_name": "Twin Crossbow",
                        "item_name": "Rig Crossbow", "quality": 20, "sockets": 2,
                        "runes": ["Greater Iron Rune", "Greater Iron Rune"],
                        "mods": ["135% increased Physical Damage", "Adds 26 to 54 Physical Damage", "14% increased Attack Speed"],
                    },
                    *_standard_defensive_jewellery_and_armour(
                        body_base="Warlord Cuirass",
                        body_mods=["105% increased Armour", "+120 to maximum Life", "+35 to Strength", "+34% to Cold Resistance"],
                        helm_base="Wrapped Greathelm",
                        helm_mods=["95% increased Armour", "+95 to maximum Life", "+32% to Lightning Resistance"],
                        gloves_base="Zealot Gauntlets",
                        boots_base="Veteran Sabatons",
                        attr_mods=["+35 to Strength", "+35 to Dexterity"],
                    ),
                    {
                        "op": "set_main_skill", "skill": "Explosive Shot", "level": 20, "quality": 20,
                        "supports": ["Martial Tempo", "Primal Armament", "Elemental Focus", "Fire Infusion"],
                        "include_in_full_dps": True,
                    },
                ],
            )
        )

        # 7. CASTER — Elemental Spell (Sorceress Stormweaver)
        rigs.append(
            BenchmarkRig(
                name="caster_elemental",
                archetype="caster",
                description="Sorceress Wand + Focus ES/Mana elemental spell rig (Spark)",
                class_name="Sorceress",
                ascendancy_name="Stormweaver",
                level=88,
                main_skill="Spark",
                weapon_types=["Wand", "Focus"],
                damage_types=["Lightning", "Elemental"],
                setup_ops=[
                    *self._base_ops("Sorceress", "Stormweaver"),
                    {
                        "op": "equip_item", "slot": "Weapon 1", "base_name": "Volatile Wand",
                        "item_name": "Rig Caster Wand", "quality": 20, "sockets": 1,
                        "mods": ["+3 to Level of all Spell Skills", "85% increased Spell Damage", "16% increased Cast Speed", "+95 to maximum Mana"],
                    },
                    {
                        "op": "equip_item", "slot": "Weapon 2", "base_name": "Wreath Focus",
                        "item_name": "Rig Focus", "quality": 20, "sockets": 1,
                        "mods": ["95% increased Energy Shield", "65% increased Spell Damage", "+75 to maximum Mana", "+30% to Cold Resistance"],
                    },
                    *_standard_defensive_jewellery_and_armour(
                        body_base="Zenith Vestments",
                        body_mods=["105% increased Energy Shield", "+100 to maximum Life", "+70 to maximum Energy Shield", "+34% to Cold Resistance"],
                        helm_base="Ancestral Tiara",
                        helm_mods=["100% increased Energy Shield", "+85 to maximum Life", "+55 to maximum Energy Shield", "+32% to Lightning Resistance"],
                        gloves_base="Vaal Gloves",
                        boots_base="Wrapped Sandals",
                        attr_mods=["+40 to Intelligence", "+20 to Dexterity"],
                    ),
                    {
                        "op": "set_main_skill", "skill": "Spark", "level": 20, "quality": 20,
                        "supports": ["Arcane Tempo", "Controlled Destruction", "Lightning Infusion", "Inspiration"],
                        "include_in_full_dps": True,
                    },
                ],
            )
        )

        # 8. CASTER — Chaos Spell (Witch)
        rigs.append(
            BenchmarkRig(
                name="caster_chaos",
                archetype="caster",
                description="Witch Wand + Focus ES chaos spell/DoT rig (Essence Drain)",
                class_name="Witch",
                ascendancy_name="Lich",
                level=88,
                main_skill="Essence Drain",
                weapon_types=["Wand", "Focus"],
                damage_types=["Chaos"],
                setup_ops=[
                    *self._base_ops("Witch", "Lich"),
                    {
                        "op": "equip_item", "slot": "Weapon 1", "base_name": "Withered Wand",
                        "item_name": "Rig Chaos Wand", "quality": 20, "sockets": 1,
                        "mods": ["+3 to Level of all Chaos Spell Skills", "85% increased Spell Damage", "15% increased Cast Speed", "+90 to maximum Mana"],
                    },
                    {
                        "op": "equip_item", "slot": "Weapon 2", "base_name": "Wreath Focus",
                        "item_name": "Rig Chaos Focus", "quality": 20, "sockets": 1,
                        "mods": ["95% increased Energy Shield", "65% increased Spell Damage", "+75 to maximum Mana", "+30% to Cold Resistance"],
                    },
                    *_standard_defensive_jewellery_and_armour(
                        body_base="Zenith Vestments",
                        body_mods=["105% increased Energy Shield", "+100 to maximum Life", "+70 to maximum Energy Shield", "+34% to Cold Resistance"],
                        helm_base="Ancestral Tiara",
                        helm_mods=["100% increased Energy Shield", "+85 to maximum Life", "+55 to maximum Energy Shield", "+32% to Lightning Resistance"],
                        gloves_base="Vaal Gloves",
                        boots_base="Wrapped Sandals",
                        attr_mods=["+40 to Intelligence", "+20 to Dexterity"],
                    ),
                    {
                        "op": "set_main_skill", "skill": "Essence Drain", "level": 20, "quality": 20,
                        "supports": ["Swift Affliction", "Arcane Tempo", "Chaotic Freeze", "Inspiration"],
                        "include_in_full_dps": True,
                    },
                ],
            )
        )

        # 9. SUMMON — Minion (Witch Infernalist)
        rigs.append(
            BenchmarkRig(
                name="summon_minion",
                archetype="summon",
                description="Witch Sceptre + Focus ES/Spirit minion rig (Skeletal Arsonist)",
                class_name="Witch",
                ascendancy_name="Infernalist",
                level=88,
                main_skill="Skeletal Arsonist",
                weapon_types=["Sceptre", "Focus"],
                damage_types=["Fire", "Minion"],
                setup_ops=[
                    *self._base_ops("Witch", "Infernalist"),
                    {
                        "op": "equip_item", "slot": "Weapon 1", "base_name": "Shrine Sceptre",
                        "item_name": "Rig Minion Sceptre", "quality": 20,
                        "mods": ["+3 to Level of all Minion Skills", "40% increased Spirit", "Allies in your Presence deal 45% increased Damage"],
                    },
                    {
                        "op": "equip_item", "slot": "Weapon 2", "base_name": "Wreath Focus",
                        "item_name": "Rig Minion Focus", "quality": 20, "sockets": 1,
                        "mods": ["95% increased Energy Shield", "+85 to maximum Life", "+30% to Cold Resistance"],
                    },
                    *_standard_defensive_jewellery_and_armour(
                        body_base="Zenith Vestments",
                        body_mods=["105% increased Energy Shield", "+100 to maximum Life", "+45 to Spirit", "+34% to Cold Resistance"],
                        helm_base="Ancestral Tiara",
                        helm_mods=["100% increased Energy Shield", "+85 to maximum Life", "+2 to Level of all Minion Skills", "+32% to Lightning Resistance"],
                        gloves_base="Vaal Gloves",
                        boots_base="Wrapped Sandals",
                        attr_mods=["+40 to Intelligence", "+25 to Strength"],
                    ),
                    {
                        "op": "set_main_skill", "skill": "Skeletal Arsonist", "level": 20, "quality": 20,
                        "supports": ["Martial Tempo", "Fire Infusion", "Scattershot", "Feeding Frenzy"],
                        "include_in_full_dps": True,
                    },
                ],
            )
        )

        # 10. SUMMON — Totem (Warrior Warbringer)
        rigs.append(
            BenchmarkRig(
                name="summon_totem",
                archetype="summon",
                description="Warrior 2H Mace Armour/Life melee totem rig (Ancestral Warrior Totem)",
                class_name="Warrior",
                ascendancy_name="Warbringer",
                level=88,
                main_skill="Ancestral Warrior Totem",
                weapon_types=["Two Hand Mace"],
                damage_types=["Physical", "Totem"],
                setup_ops=[
                    *self._base_ops("Warrior", "Warbringer"),
                    {
                        "op": "equip_item", "slot": "Weapon 1", "base_name": "Zealot Greathammer",
                        "item_name": "Rig Totem Mace", "quality": 20, "sockets": 2,
                        "runes": ["Greater Iron Rune", "Greater Iron Rune"],
                        "mods": ["130% increased Physical Damage", "Adds 34 to 68 Physical Damage", "+4 to Level of all Melee Skills"],
                    },
                    *_standard_defensive_jewellery_and_armour(
                        body_base="Warlord Cuirass",
                        body_mods=["110% increased Armour", "+130 to maximum Life", "+45 to Strength", "+34% to Cold Resistance"],
                        helm_base="Wrapped Greathelm",
                        helm_mods=["100% increased Armour", "+105 to maximum Life", "+32% to Lightning Resistance"],
                        gloves_base="Vaal Mitts",
                        boots_base="Veteran Sabatons",
                        attr_mods=["+45 to Strength", "+25 to Dexterity"],
                    ),
                    {
                        "op": "set_main_skill", "skill": "Ancestral Warrior Totem", "level": 20, "quality": 20,
                        "supports": ["Sunder", "Brutality", "Martial Tempo", "Heavy Swing"],
                        "include_in_full_dps": True,
                    },
                ],
            )
        )

        return rigs

    def get(self, name: str) -> BenchmarkRig:
        key = name.strip().lower()
        if key not in self._rigs:
            raise KeyError(f"Unknown rig {name!r}. Available: {', '.join(sorted(self._rigs))}")
        return self._rigs[key]

    def list_rigs(self, archetype: str | None = None) -> list[BenchmarkRig]:
        rigs = list(self._rigs.values())
        if archetype:
            arch = archetype.strip().lower()
            rigs = [r for r in rigs if r.archetype == arch]
        return rigs
