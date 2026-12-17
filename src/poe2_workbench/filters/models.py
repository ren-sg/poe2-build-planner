"""Declarative PoE2 filter overlay Pydantic models, constants, and report dataclasses."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, Field

from poe2_workbench.filters.neversink import normalize_strictness

VALID_EFFECT_COLORS = {
    "Red", "Green", "Blue", "Brown", "White", "Yellow", "Cyan", "Grey", "Orange", "Pink", "Purple",
}
VALID_MINIMAP_SHAPES = {
    "Circle", "Diamond", "Hexagon", "Square", "Star", "Triangle",
    "Cross", "Moon", "Raindrop", "Kite", "Pentagon", "UpsideDownHouse",
}
VALID_RARITIES = {"Normal", "Magic", "Rare", "Unique"}

SINGULAR_TO_FILTER_CLASS: dict[str, str] = {
    "amulet": "Amulets",
    "belt": "Belts",
    "body armour": "Body Armours",
    "boots": "Boots",
    "bow": "Bows",
    "buckler": "Bucklers",
    "charm": "Charms",
    "crossbow": "Crossbows",
    "dagger": "Daggers",
    "fishing rod": "Fishing Rods",
    "focus": "Foci",
    "gloves": "Gloves",
    "helmet": "Helmets",
    "jewel": "Jewels",
    "life flask": "Life Flasks",
    "mana flask": "Mana Flasks",
    "one hand mace": "One Hand Maces",
    "one hand sword": "One Hand Swords",
    "quarterstaff": "Quarterstaves",
    "quiver": "Quivers",
    "ring": "Rings",
    "sceptre": "Sceptres",
    "shield": "Tower Shields",
    "spear": "Spears",
    "staff": "Staves",
    "talisman": "Talismans",
    "trap": "Traps",
    "two hand mace": "Two Hand Maces",
    "two hand sword": "Two Hand Swords",
    "wand": "Wands",
    "waystone": "Waystones",
    "rune": "Augment",
    "soul core": "Augment",
}

STAGE_DEFAULT_STRICTNESS: dict[str, str] = {
    "campaign": "0-SOFT",
    "budget": "1-REGULAR",
    "early_maps": "2-SEMI-STRICT",
    "comfort": "2-SEMI-STRICT",
    "mid_maps": "2-SEMI-STRICT",
    "endgame": "3-STRICT",
    "uber_endgame": "4-VERY-STRICT",
}

STAGE_LABELS_RU: dict[str, str] = {
    "campaign": "Кампания / Акты 1–4",
    "budget": "Бюджет / Старт билда",
    "early_maps": "Ранние карты",
    "comfort": "Выход на комфорт (средние карты)",
    "mid_maps": "Средние карты",
    "endgame": "Эндгейм (T15+)",
    "uber_endgame": "Сочный эндгейм / Убер-фарм",
}

GameStage = Literal[
    "campaign", "budget", "early_maps", "comfort", "mid_maps", "endgame", "uber_endgame"
]


class StyleSpec(BaseModel):
    """Visual + audio styling directives for a PoE2 filter rule."""

    font_size: int | None = Field(default=None, ge=18, le=45)
    text_color: str | None = Field(default=None, description="R G B [A], e.g. '255 255 255 255'")
    border_color: str | None = Field(default=None)
    background_color: str | None = Field(default=None)
    play_alert_sound: str | None = Field(default=None, description="e.g. '1 300' or '6 300'")
    play_effect: str | None = Field(default=None, description="e.g. 'Cyan' or 'Yellow Temp'")
    minimap_icon: str | None = Field(default=None, description="e.g. '0 Cyan Star'")


STYLE_PRESETS: dict[str, StyleSpec] = {
    "chase_unique": StyleSpec(
        font_size=45,
        text_color="175 96 37 255",
        border_color="255 170 0 255",
        background_color="255 255 255 255",
        play_alert_sound="6 300",
        play_effect="Orange",
        minimap_icon="0 Orange Star",
    ),
    "endgame_base": StyleSpec(
        font_size=42,
        text_color="0 255 255 255",
        border_color="0 255 255 255",
        background_color="15 40 55 255",
        play_alert_sound="2 280",
        play_effect="Cyan",
        minimap_icon="1 Cyan Diamond",
    ),
    "budget_upgrade": StyleSpec(
        font_size=38,
        text_color="255 235 120 255",
        border_color="255 215 0 255",
        background_color="35 30 15 245",
        play_alert_sound="4 220",
        play_effect="Yellow Temp",
        minimap_icon="2 Yellow Circle",
    ),
    "gem_priority": StyleSpec(
        font_size=42,
        text_color="30 220 180 255",
        border_color="30 220 180 255",
        background_color="10 35 35 255",
        play_alert_sound="3 260",
        play_effect="Green",
        minimap_icon="1 Green Triangle",
    ),
    "socketable": StyleSpec(
        font_size=40,
        text_color="220 160 255 255",
        border_color="200 100 255 255",
        background_color="35 15 50 250",
        play_alert_sound="5 240",
        play_effect="Purple Temp",
        minimap_icon="2 Purple Hexagon",
    ),
    "subtle_hide": StyleSpec(font_size=18),
}


class BaseHighlightSpec(BaseModel):
    label: str = Field(..., description="Human-readable rule comment")
    base_types: list[str] = Field(default_factory=list)
    classes: list[str] = Field(default_factory=list)
    exact_base_match: bool = Field(default=True, description="Use BaseType == vs substring match")
    rarity: str | None = Field(default=None)
    min_item_level: int | None = Field(default=None, ge=1, le=100)
    max_item_level: int | None = Field(default=None, ge=1, le=100)
    min_area_level: int | None = Field(default=None, ge=1, le=100)
    max_area_level: int | None = Field(default=None, ge=1, le=100)
    min_quality: int | None = Field(default=None, ge=0, le=30)
    min_sockets: int | None = Field(default=None, ge=1, le=6)
    min_unidentified_tier: int | None = Field(default=None, ge=1, le=5)
    style_preset: str = Field(default="endgame_base")
    style: StyleSpec | None = Field(default=None)
    continue_flag: bool = Field(default=False)


class UniqueHighlightSpec(BaseModel):
    label: str = Field(default="Build Target Uniques")
    unique_names: list[str] = Field(default_factory=list)
    base_types: list[str] = Field(default_factory=list)
    style_preset: str = Field(default="chase_unique")
    style: StyleSpec | None = Field(default=None)


class CustomRuleSpec(BaseModel):
    action: Literal["Show", "Hide", "Minimal"] = "Show"
    comment: str = ""
    base_types: list[str] = Field(default_factory=list)
    classes: list[str] = Field(default_factory=list)
    conditions: list[str] = Field(default_factory=list)
    style_preset: str | None = None
    style: StyleSpec | None = None
    continue_flag: bool = False


class FilterOverlaySpec(BaseModel):
    """Declarative `filter_overlay.yaml` specification layered on top of NeverSink."""

    name: str = Field(..., description="Build or filter overlay identifier")
    stage: GameStage = "endgame"
    strictness: str | None = Field(default=None)
    style: str = Field(default="DEFAULT")
    notes: str = Field(default="")
    allow_hide_rules: bool = Field(default=False)
    highlight_uniques: list[UniqueHighlightSpec] = Field(default_factory=list)
    highlight_bases: list[BaseHighlightSpec] = Field(default_factory=list)
    highlight_socketables: list[str] = Field(default_factory=list)
    min_uncut_gem_level: int | None = Field(default=None, ge=1, le=20)
    hide_off_archetype_classes: list[str] = Field(default_factory=list)
    custom_rules: list[CustomRuleSpec] = Field(default_factory=list)

    def resolved_strictness(self) -> str:
        raw = self.strictness or STAGE_DEFAULT_STRICTNESS.get(self.stage, "2-SEMI-STRICT")
        return normalize_strictness(raw)


@dataclass
class ValidationReport:
    valid: bool
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    resolved_uniques: dict[str, str] = field(default_factory=dict)
    validated_base_types: int = 0
    validated_classes: int = 0
    base_filter_path: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "valid": self.valid,
            "errors": self.errors,
            "warnings": self.warnings,
            "resolved_uniques": self.resolved_uniques,
            "validated_base_types": self.validated_base_types,
            "validated_classes": self.validated_classes,
            "base_filter_path": self.base_filter_path,
        }


@dataclass
class CompileResult:
    name: str
    stage: str
    strictness: str
    style: str
    neversink_version: str
    neversink_commit: str
    rules_generated: int
    written_files: list[str]
    validation: ValidationReport
    change_report: dict[str, Any] = field(default_factory=dict)
    report_markdown: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "stage": self.stage,
            "strictness": self.strictness,
            "style": self.style,
            "neversink_version": self.neversink_version,
            "neversink_commit": self.neversink_commit,
            "rules_generated": self.rules_generated,
            "written_files": self.written_files,
            "validation": self.validation.to_dict(),
            "change_report": self.change_report,
            "report_markdown": self.report_markdown,
        }
