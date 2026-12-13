"""Declarative PoE2 filter overlay schema (`filter_overlay.yaml`), SQLite validator & non-destructive compiler."""

from __future__ import annotations

import re
import shutil
import sqlite3
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field

from poe2_workbench.filters.neversink import (
    extract_neversink_vocabulary,
    list_neversink_catalog,
    normalize_strictness,
    resolve_neversink_filter_path,
)

# Official PoE2 filter beam/minimap colors and icon shapes
VALID_EFFECT_COLORS = {
    "Red",
    "Green",
    "Blue",
    "Brown",
    "White",
    "Yellow",
    "Cyan",
    "Grey",
    "Orange",
    "Pink",
    "Purple",
}
VALID_MINIMAP_SHAPES = {
    "Circle",
    "Diamond",
    "Hexagon",
    "Square",
    "Star",
    "Triangle",
    "Cross",
    "Moon",
    "Raindrop",
    "Kite",
    "Pentagon",
    "UpsideDownHouse",
}
VALID_RARITIES = {"Normal", "Magic", "Rare", "Unique"}

# PoB2 singular slot -> canonical PoE2 loot filter Class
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
    "campaign",
    "budget",
    "early_maps",
    "comfort",
    "mid_maps",
    "endgame",
    "uber_endgame",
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
    "subtle_hide": StyleSpec(
        font_size=18,
    ),
}


class BaseHighlightSpec(BaseModel):
    """High-level build base-type / class highlight block."""

    label: str = Field(..., description="Human-readable rule comment")
    base_types: list[str] = Field(default_factory=list)
    classes: list[str] = Field(default_factory=list)
    exact_base_match: bool = Field(default=True, description="Use BaseType == vs substring match")
    rarity: str | None = Field(default=None, description="e.g. 'Rare', '>= Magic', 'Normal'")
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
    """Highlight target uniques by exact unique name (auto-resolved to BaseType via SQLite) or base_types."""

    label: str = Field(default="Build Target Uniques")
    unique_names: list[str] = Field(default_factory=list)
    base_types: list[str] = Field(default_factory=list)
    style_preset: str = Field(default="chase_unique")
    style: StyleSpec | None = Field(default=None)


class CustomRuleSpec(BaseModel):
    """Raw structured PoE2 filter rule for fine-grained tuning."""

    action: Literal["Show", "Hide", "Minimal"] = "Show"
    comment: str = ""
    base_types: list[str] = Field(default_factory=list)
    classes: list[str] = Field(default_factory=list)
    conditions: list[str] = Field(
        default_factory=list,
        description="Additional PoE2 filter condition lines, e.g. 'ItemLevel >= 81', 'Rarity Unique'",
    )
    style_preset: str | None = None
    style: StyleSpec | None = None
    continue_flag: bool = False


class FilterOverlaySpec(BaseModel):
    """Declarative `filter_overlay.yaml` specification layered on top of NeverSink.

    By default, overlays are strictly additive (`Show` highlights only) on top of
    NeverSink's chosen strictness preset so valuable currency, uniques, and high-value
    bases for OTHER classes and the broader PoE2 economy are NEVER accidentally hidden.
    """

    name: str = Field(..., description="Build or filter overlay identifier")
    stage: GameStage = "endgame"
    strictness: str | None = Field(
        default=None,
        description="NeverSink strictness (0-SOFT .. 6-UBER-PLUS-STRICT). Defaults by stage if omitted.",
    )
    style: str = Field(default="DEFAULT", description="NeverSink style (DEFAULT, DARKMODE, VAAL, ...)")
    notes: str = Field(default="")
    allow_hide_rules: bool = Field(
        default=False,
        description=(
            "Safety guard: keep False to rely purely on NeverSink strictness for hiding trash "
            "and preserve all valuable economy/off-class drops. If True, explicit Hide rules are "
            "injected ONLY below NeverSink's Economy/Tiering layers ([[1200]] Hide Layer 1)."
        ),
    )
    highlight_uniques: list[UniqueHighlightSpec] = Field(default_factory=list)
    highlight_bases: list[BaseHighlightSpec] = Field(default_factory=list)
    highlight_socketables: list[str] = Field(
        default_factory=list,
        description="Target Rune / Soul Core BaseTypes to highlight",
    )
    min_uncut_gem_level: int | None = Field(
        default=None,
        ge=1,
        le=20,
        description="If set, highlights Uncut Skill/Spirit/Support Gems >= this ItemLevel",
    )
    hide_off_archetype_classes: list[str] = Field(
        default_factory=list,
        description=(
            "Optional Normal/Magic off-archetype classes to hide BELOW NeverSink economy layers "
            "(requires allow_hide_rules=True)."
        ),
    )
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


def _load_sqlite_filter_catalog(sqlite_path: Path) -> tuple[set[str], dict[str, str], set[str]]:
    """Return (valid_base_names, unique_lower_to_base, sqlite_slots) from SQLite."""
    base_names: set[str] = set()
    unique_to_base: dict[str, str] = {}
    slots: set[str] = set()
    if not sqlite_path.is_file():
        return base_names, unique_to_base, slots

    con = sqlite3.connect(str(sqlite_path))
    try:
        for (name, slot) in con.execute(
            "SELECT name, slot FROM entities WHERE entity_type IN ('base_item', 'rune_or_soulcore', 'liquid_emotion')"
        ):
            if name:
                base_names.add(str(name))
            if slot:
                slots.add(str(slot))
        for (uname, bname) in con.execute(
            "SELECT name, base_name FROM entities WHERE entity_type = 'unique' AND base_name IS NOT NULL AND base_name != ''"
        ):
            if uname and bname:
                unique_to_base[str(uname).lower()] = str(bname)
    finally:
        con.close()
    return base_names, unique_to_base, slots


def _validate_rgba(value: str, label: str, errors: list[str]) -> None:
    parts = value.split()
    if len(parts) not in (3, 4):
        errors.append(f"Invalid {label} '{value}': expected 3 or 4 integers (R G B [A])")
        return
    for p in parts:
        try:
            iv = int(p)
        except ValueError:
            errors.append(f"Invalid {label} '{value}': non-integer component '{p}'")
            return
        if not (0 <= iv <= 255):
            errors.append(f"Invalid {label} '{value}': component {iv} out of range 0..255")


def _validate_style(style: StyleSpec, ctx: str, errors: list[str]) -> None:
    if style.text_color:
        _validate_rgba(style.text_color, f"{ctx}.text_color", errors)
    if style.border_color:
        _validate_rgba(style.border_color, f"{ctx}.border_color", errors)
    if style.background_color:
        _validate_rgba(style.background_color, f"{ctx}.background_color", errors)
    if style.play_effect:
        toks = style.play_effect.split()
        if not toks or toks[0] not in VALID_EFFECT_COLORS:
            errors.append(
                f"Invalid {ctx}.play_effect '{style.play_effect}': color must be one of {sorted(VALID_EFFECT_COLORS)}"
            )
        if len(toks) > 2 or (len(toks) == 2 and toks[1] != "Temp"):
            errors.append(f"Invalid {ctx}.play_effect '{style.play_effect}': optional 2nd token must be 'Temp'")
    if style.minimap_icon:
        toks = style.minimap_icon.split()
        if len(toks) != 3 or toks[0] not in {"0", "1", "2"} or toks[1] not in VALID_EFFECT_COLORS or toks[2] not in VALID_MINIMAP_SHAPES:
            errors.append(
                f"Invalid {ctx}.minimap_icon '{style.minimap_icon}': expected '<0|1|2> <Color> <Shape>'"
            )


def _normalize_class_or_warn(
    cls: str,
    valid_classes: set[str],
    errors: list[str],
    warnings: list[str],
    ctx: str,
) -> str:
    if cls in valid_classes:
        return cls
    low = cls.lower()
    if low in SINGULAR_TO_FILTER_CLASS and SINGULAR_TO_FILTER_CLASS[low] in valid_classes:
        mapped = SINGULAR_TO_FILTER_CLASS[low]
        warnings.append(f"{ctx}: auto-normalized singular Class '{cls}' -> '{mapped}'")
        return mapped
    for vc in valid_classes:
        if vc.lower() == low:
            warnings.append(f"{ctx}: case-normalized Class '{cls}' -> '{vc}'")
            return vc
    errors.append(
        f"{ctx}: unknown PoE2 filter Class '{cls}'. Example valid classes: "
        f"{', '.join(sorted(valid_classes)[:12])}..."
    )
    return cls


def validate_overlay(
    spec: FilterOverlaySpec,
    *,
    sqlite_path: Path,
    neversink_repo_dir: Path,
) -> ValidationReport:
    """Validate an overlay spec against live SQLite entities + upstream NeverSink vocabulary."""
    errors: list[str] = []
    warnings: list[str] = []
    resolved_uniques: dict[str, str] = {}
    base_count = 0
    class_count = 0

    try:
        strict = spec.resolved_strictness()
        base_filter_path = resolve_neversink_filter_path(neversink_repo_dir, strict, spec.style)
    except (ValueError, FileNotFoundError) as exc:
        return ValidationReport(valid=False, errors=[str(exc)])

    sql_bases, unique_to_base, _ = _load_sqlite_filter_catalog(sqlite_path)
    ns_classes, ns_bases = extract_neversink_vocabulary(base_filter_path)
    all_valid_bases = sql_bases | ns_bases
    all_valid_bases_lower = {b.lower(): b for b in all_valid_bases}

    def check_base(bt: str, ctx: str) -> None:
        nonlocal base_count
        base_count += 1
        if bt in all_valid_bases:
            return
        if bt.lower() in all_valid_bases_lower:
            warnings.append(f"{ctx}: BaseType casing '{bt}' -> '{all_valid_bases_lower[bt.lower()]}'")
            return
        # Allow partial match if exact_base_match=False only as warning, else error
        if any(bt.lower() in cand for cand in all_valid_bases_lower):
            warnings.append(
                f"{ctx}: BaseType '{bt}' is a substring of known PoE2 bases (not an exact BaseType name)."
            )
            return
        errors.append(f"{ctx}: unknown BaseType '{bt}' (not found in SQLite PoB2 bases or NeverSink).")

    def check_style_ref(preset: str | None, style: StyleSpec | None, ctx: str) -> None:
        if preset and preset not in STYLE_PRESETS:
            errors.append(
                f"{ctx}: unknown style_preset '{preset}'. Valid presets: {', '.join(sorted(STYLE_PRESETS))}"
            )
        if style is not None:
            _validate_style(style, ctx, errors)

    for idx, hu in enumerate(spec.highlight_uniques):
        ctx = f"highlight_uniques[{idx}]"
        check_style_ref(hu.style_preset, hu.style, ctx)
        for uname in hu.unique_names:
            bname = unique_to_base.get(uname.lower())
            if not bname:
                errors.append(f"{ctx}: unique '{uname}' not found in SQLite `unique` table.")
            else:
                resolved_uniques[uname] = bname
                check_base(bname, f"{ctx}({uname})")
        for bt in hu.base_types:
            check_base(bt, ctx)

    for idx, hb in enumerate(spec.highlight_bases):
        ctx = f"highlight_bases[{idx}]({hb.label})"
        check_style_ref(hb.style_preset, hb.style, ctx)
        if not hb.base_types and not hb.classes:
            errors.append(f"{ctx}: must specify at least one of `base_types` or `classes`.")
        for bt in hb.base_types:
            check_base(bt, ctx)
        for c in hb.classes:
            class_count += 1
            _normalize_class_or_warn(c, ns_classes, errors, warnings, ctx)

    for bt in spec.highlight_socketables:
        check_base(bt, "highlight_socketables")

    if spec.hide_off_archetype_classes and not spec.allow_hide_rules:
        errors.append(
            "Economy safety guard: `hide_off_archetype_classes` requires `allow_hide_rules=True`. "
            "Prefer selecting a stricter NeverSink preset (e.g. 3-STRICT / 4-VERY-STRICT) so "
            "valuable off-class & economy items are preserved."
        )
    for c in spec.hide_off_archetype_classes:
        class_count += 1
        _normalize_class_or_warn(c, ns_classes, errors, warnings, "hide_off_archetype_classes")

    for idx, cr in enumerate(spec.custom_rules):
        ctx = f"custom_rules[{idx}]"
        if cr.action == "Hide" and not spec.allow_hide_rules:
            errors.append(
                f"{ctx}: Hide rule blocked by economy safety guard (`allow_hide_rules=False`). "
                "Use NeverSink strictness presets to hide trash, or set `allow_hide_rules=True` "
                "(Hide rules are always injected below NeverSink's Economy/Tiering layers)."
            )
        check_style_ref(cr.style_preset, cr.style, ctx)
        for bt in cr.base_types:
            check_base(bt, ctx)
        for c in cr.classes:
            class_count += 1
            _normalize_class_or_warn(c, ns_classes, errors, warnings, ctx)

    return ValidationReport(
        valid=len(errors) == 0,
        errors=errors,
        warnings=warnings,
        resolved_uniques=resolved_uniques,
        validated_base_types=base_count,
        validated_classes=class_count,
        base_filter_path=str(base_filter_path),
    )


def _merge_style(preset: str | None, override: StyleSpec | None) -> StyleSpec:
    base = STYLE_PRESETS.get(preset or "", StyleSpec()).model_dump(exclude_none=True)
    if override is not None:
        base.update(override.model_dump(exclude_none=True))
    return StyleSpec(**base)


def _render_style_lines(style: StyleSpec) -> list[str]:
    lines: list[str] = []
    if style.font_size is not None:
        lines.append(f"\tSetFontSize {style.font_size}")
    if style.text_color:
        lines.append(f"\tSetTextColor {style.text_color}")
    if style.border_color:
        lines.append(f"\tSetBorderColor {style.border_color}")
    if style.background_color:
        lines.append(f"\tSetBackgroundColor {style.background_color}")
    if style.play_alert_sound:
        lines.append(f"\tPlayAlertSound {style.play_alert_sound}")
    if style.play_effect:
        lines.append(f"\tPlayEffect {style.play_effect}")
    if style.minimap_icon:
        lines.append(f"\tMinimapIcon {style.minimap_icon}")
    return lines


def _quote_list(items: list[str]) -> str:
    return " ".join(f'"{x}"' for x in items)


def _render_overlay_blocks(
    spec: FilterOverlaySpec,
    *,
    resolved_uniques: dict[str, str],
    valid_classes: set[str],
    neversink_version: str,
    neversink_commit: str,
) -> tuple[str, str, int, list[dict[str, Any]], list[dict[str, Any]]]:
    """Render additive Show overlay (`c0.start`) and optional low-priority Hide overlay (`[[1200]]`),
    plus structured lists of added and hidden rules for the diff report.
    """
    show_blocks: list[str] = [
        "#===============================================================================================================",
        "# === POE2-WORKBENCH OVERLAY START (ADDITIVE HIGHLIGHTS — ECONOMY-SAFE) ===",
        f"# Build/Overlay: {spec.name} | Stage: {spec.stage.upper()} | Base: NeverSink {spec.resolved_strictness()} ({spec.style})",
        f"# NeverSink Upstream: v{neversink_version} (commit {neversink_commit})",
    ]
    if spec.notes:
        show_blocks.append(f"# Notes: {spec.notes}")
    show_blocks.append(
        "#==============================================================================================================="
    )
    hide_blocks: list[str] = []
    added_report: list[dict[str, Any]] = []
    hidden_report: list[dict[str, Any]] = []
    rule_count = 0

    def norm_cls_list(raw_list: list[str]) -> list[str]:
        out: list[str] = []
        for c in raw_list:
            if c in valid_classes:
                out.append(c)
            elif c.lower() in SINGULAR_TO_FILTER_CLASS:
                out.append(SINGULAR_TO_FILTER_CLASS[c.lower()])
            else:
                out.append(c)
        return out

    # 1. Target Uniques (strictly Show highlight)
    for hu in spec.highlight_uniques:
        bases = list(
            dict.fromkeys(
                [resolved_uniques[u] for u in hu.unique_names if u in resolved_uniques] + list(hu.base_types)
            )
        )
        if not bases:
            continue
        names_comment = f" ({', '.join(hu.unique_names)})" if hu.unique_names else ""
        lines = [f"Show # [Workbench:Unique] {hu.label}{names_comment}"]
        lines.append("\tRarity Unique")
        lines.append(f"\tBaseType == {_quote_list(bases)}")
        lines.extend(_render_style_lines(_merge_style(hu.style_preset, hu.style)))
        show_blocks.append("\n".join(lines))
        added_report.append(
            {
                "kind": "unique_highlight",
                "label": hu.label,
                "uniques": list(hu.unique_names),
                "base_types": bases,
                "conditions": ["Rarity Unique"],
                "style_preset": hu.style_preset,
                "layer": "c0.start (Override Area 1 — Show only)",
            }
        )
        rule_count += 1

    # 2. Build Crafting / Upgrade Bases (strictly Show highlight)
    for hb in spec.highlight_bases:
        lines = [f"Show # [Workbench:{spec.stage}] {hb.label}"]
        conds: list[str] = []
        if hb.rarity:
            lines.append(f"\tRarity {hb.rarity}")
            conds.append(f"Rarity {hb.rarity}")
        if hb.min_item_level is not None:
            lines.append(f"\tItemLevel >= {hb.min_item_level}")
            conds.append(f"ItemLevel >= {hb.min_item_level}")
        if hb.max_item_level is not None:
            lines.append(f"\tItemLevel <= {hb.max_item_level}")
            conds.append(f"ItemLevel <= {hb.max_item_level}")
        if hb.min_area_level is not None:
            lines.append(f"\tAreaLevel >= {hb.min_area_level}")
            conds.append(f"AreaLevel >= {hb.min_area_level}")
        if hb.max_area_level is not None:
            lines.append(f"\tAreaLevel <= {hb.max_area_level}")
            conds.append(f"AreaLevel <= {hb.max_area_level}")
        if hb.min_quality is not None:
            lines.append(f"\tQuality >= {hb.min_quality}")
            conds.append(f"Quality >= {hb.min_quality}")
        if hb.min_sockets is not None:
            lines.append(f"\tSockets >= {hb.min_sockets}")
            conds.append(f"Sockets >= {hb.min_sockets}")
        if hb.min_unidentified_tier is not None:
            lines.append(f"\tUnidentifiedItemTier >= {hb.min_unidentified_tier}")
            conds.append(f"UnidentifiedItemTier >= {hb.min_unidentified_tier}")
        norm_cls = norm_cls_list(hb.classes)
        if norm_cls:
            lines.append(f"\tClass == {_quote_list(norm_cls)}")
        if hb.base_types:
            op = "==" if hb.exact_base_match else ""
            sep = f" {op} " if op else " "
            lines.append(f"\tBaseType{sep}{_quote_list(hb.base_types)}")
        lines.extend(_render_style_lines(_merge_style(hb.style_preset, hb.style)))
        if hb.continue_flag:
            lines.append("\tContinue")
        show_blocks.append("\n".join(lines))
        added_report.append(
            {
                "kind": "base_highlight",
                "label": hb.label,
                "classes": norm_cls,
                "base_types": list(hb.base_types),
                "conditions": conds,
                "style_preset": hb.style_preset,
                "layer": "c0.start (Override Area 1 — Show only)",
            }
        )
        rule_count += 1

    # 3. Priority Socketables (Runes & Soul Cores)
    if spec.highlight_socketables:
        lines = ["Show # [Workbench:Socketables] Target Runes & Soul Cores"]
        lines.append(f"\tBaseType == {_quote_list(spec.highlight_socketables)}")
        lines.extend(_render_style_lines(STYLE_PRESETS["socketable"]))
        show_blocks.append("\n".join(lines))
        added_report.append(
            {
                "kind": "socketable_highlight",
                "label": "Target Runes & Soul Cores",
                "base_types": list(spec.highlight_socketables),
                "conditions": [],
                "style_preset": "socketable",
                "layer": "c0.start (Override Area 1 — Show only)",
            }
        )
        rule_count += 1

    # 4. Priority Uncut Gems
    if spec.min_uncut_gem_level is not None:
        lines = [f"Show # [Workbench:Gems] Uncut Skill/Spirit/Support Gems >= lv{spec.min_uncut_gem_level}"]
        lines.append('\tBaseType "Uncut Skill Gem" "Uncut Spirit Gem" "Uncut Support Gem"')
        lines.append(f"\tItemLevel >= {spec.min_uncut_gem_level}")
        lines.extend(_render_style_lines(STYLE_PRESETS["gem_priority"]))
        show_blocks.append("\n".join(lines))
        added_report.append(
            {
                "kind": "gem_highlight",
                "label": f"Uncut Skill/Spirit/Support Gems >= lv{spec.min_uncut_gem_level}",
                "base_types": ["Uncut Skill Gem", "Uncut Spirit Gem", "Uncut Support Gem"],
                "conditions": [f"ItemLevel >= {spec.min_uncut_gem_level}"],
                "style_preset": "gem_priority",
                "layer": "c0.start (Override Area 1 — Show only)",
            }
        )
        rule_count += 1

    # 5. Custom Rules (Show/Minimal go to c0.start; Hide ONLY goes below NeverSink Economy layers!)
    for cr in spec.custom_rules:
        header = f"{cr.action} # [Workbench:Custom] {cr.comment}" if cr.comment else cr.action
        lines = [header]
        norm_cls = norm_cls_list(cr.classes)
        if norm_cls:
            lines.append(f"\tClass == {_quote_list(norm_cls)}")
        if cr.base_types:
            lines.append(f"\tBaseType == {_quote_list(cr.base_types)}")
        for cond in cr.conditions:
            lines.append(f"\t{cond.strip()}")
        if cr.style_preset or cr.style:
            lines.extend(_render_style_lines(_merge_style(cr.style_preset, cr.style)))
        if cr.continue_flag:
            lines.append("\tContinue")

        if cr.action == "Hide":
            hide_blocks.append("\n".join(lines))
            hidden_report.append(
                {
                    "kind": "custom_hide",
                    "label": cr.comment or "Custom Hide Rule",
                    "classes": norm_cls,
                    "base_types": list(cr.base_types),
                    "conditions": list(cr.conditions),
                    "layer": "[[1200]] Hide Layer 1 (BELOW NeverSink Economy/Exotic/Exceptional rules)",
                }
            )
        else:
            show_blocks.append("\n".join(lines))
            added_report.append(
                {
                    "kind": f"custom_{cr.action.lower()}",
                    "label": cr.comment or f"Custom {cr.action} Rule",
                    "classes": norm_cls,
                    "base_types": list(cr.base_types),
                    "conditions": list(cr.conditions),
                    "style_preset": cr.style_preset,
                    "layer": "c0.start (Override Area 1)",
                }
            )
        rule_count += 1

    # 6. Optional off-archetype low-priority hide (ONLY when allow_hide_rules=True, injected below Economy!)
    if spec.hide_off_archetype_classes and spec.allow_hide_rules:
        norm_hide_cls = norm_cls_list(spec.hide_off_archetype_classes)
        lines = [
            "Hide # [Workbench:LowPriorityHide] Hide non-exceptional off-archetype Normal/Magic gear (BELOW Economy)",
            "\tAreaLevel >= 65",
            "\tRarity <= Magic",
            "\tQuality == 0",
            "\tSockets == 0",
            f"\tClass == {_quote_list(norm_hide_cls)}",
        ]
        lines.extend(_render_style_lines(STYLE_PRESETS["subtle_hide"]))
        hide_blocks.append("\n".join(lines))
        hidden_report.append(
            {
                "kind": "off_archetype_hide",
                "label": "Non-exceptional Normal/Magic off-archetype gear (AreaLevel >= 65)",
                "classes": norm_hide_cls,
                "conditions": ["AreaLevel >= 65", "Rarity <= Magic", "Quality == 0", "Sockets == 0"],
                "layer": "[[1200]] Hide Layer 1 (BELOW NeverSink Economy/Exotic/Exceptional rules)",
            }
        )
        rule_count += 1

    show_blocks.append("# === POE2-WORKBENCH OVERLAY END ===")
    show_blocks.append("")
    show_text = "\n\n".join(show_blocks)

    hide_text = ""
    if hide_blocks:
        wrapped_hide = [
            "# === POE2-WORKBENCH LOW-PRIORITY HIDE RULES (BELOW NEVERSINK ECONOMY LAYERS) ===",
            *hide_blocks,
            "# === POE2-WORKBENCH LOW-PRIORITY HIDE END ===",
            "",
        ]
        hide_text = "\n\n".join(wrapped_hide)

    return show_text, hide_text, rule_count, added_report, hidden_report


def inject_overlay_into_neversink(
    base_filter_text: str,
    overlay_text: str,
    *,
    low_priority_hide_text: str = "",
) -> str:
    """Non-destructively inject Show highlights at NeverSink's c0.start anchor, and any
    explicitly opted-in Hide rules strictly BELOW NeverSink's Economy/Tiering layers ([[1200]]).
    """
    result = base_filter_text
    top_anchors = [
        '# !! Waypoint c0.start : "Start - Override ALL rules" : "Gold"',
        "# [[0100]] Gold",
    ]
    injected_top = False
    for anchor in top_anchors:
        idx = result.find(anchor)
        if idx != -1:
            result = result[:idx] + overlay_text + "\n" + result[idx:]
            injected_top = True
            break
    if not injected_top:
        result = overlay_text + "\n" + result

    if low_priority_hide_text:
        hide_anchors = [
            "# [[1200]] Hide Layer 1 - Normal and Magic Endgame Gear",
            "# [[1700]] Hide Layer 2 - Rare Gear",
        ]
        injected_hide = False
        for h_anchor in hide_anchors:
            h_idx = result.find(h_anchor)
            if h_idx != -1:
                # Insert right AFTER the section header line
                nl = result.find("\n", h_idx)
                pos = (nl + 1) if nl != -1 else len(result)
                result = result[:pos] + "\n" + low_priority_hide_text + "\n" + result[pos:]
                injected_hide = True
                break
        if not injected_hide:
            result = result + "\n\n" + low_priority_hide_text

    return result


def format_change_report_markdown(
    *,
    name: str,
    stage: str,
    strictness: str,
    style: str,
    neversink_version: str,
    neversink_commit: str,
    added: list[dict[str, Any]],
    hidden: list[dict[str, Any]],
    economy_safety: str,
) -> str:
    """Build a concise Markdown report detailing what was added and what was hidden vs base NeverSink."""
    stage_ru = STAGE_LABELS_RU.get(stage, stage)
    lines = [
        f"### Отчёт по фильтру `{name}` ({stage_ru})",
        f"- **Основа (NeverSink):** `{strictness}` / стиль `{style}` (`v{neversink_version}` @ `{neversink_commit}`)",
        f"- **Защита экономики и других классов:** `{economy_safety}`",
        "",
        f"#### ✅ Что добавлено поверх NeverSink ({len(added)} правил):",
    ]
    if not added:
        lines.append("- *(Ничего не добавлено — чистый пресет NeverSink)*")
    else:
        for item in added:
            targets: list[str] = []
            if item.get("uniques"):
                targets.append("Уники: " + ", ".join(item["uniques"]))
            if item.get("base_types"):
                bt_preview = ", ".join(item["base_types"][:6])
                if len(item["base_types"]) > 6:
                    bt_preview += f" (+{len(item['base_types']) - 6})"
                targets.append(f"Базы: {bt_preview}")
            if item.get("classes"):
                targets.append("Классы: " + ", ".join(item["classes"]))
            conds = f" [{', '.join(item['conditions'])}]" if item.get("conditions") else ""
            lines.append(f"- **{item['label']}**{conds} — {'; '.join(targets)}")

    lines.append("")
    lines.append(f"#### 🧹 Что убрано / скрыто дополнительно ({len(hidden)} правил):")
    if not hidden:
        lines.append(
            f"- **Ничего дополнительно не скрыто и не удалено.** Вся фильтрация мусора идёт строго по экономическому пресету NeverSink `{strictness}` — ценные предметы для других классов, валюта, уники и топовые крафтовые базы полностью сохранены."
        )
    else:
        for item in hidden:
            targets_str = ", ".join(item.get("classes") or item.get("base_types") or [])
            lines.append(
                f"- **{item['label']}** ({targets_str}) — вставлено в слой `{item['layer']}` (ниже экономики NeverSink)."
            )
    return "\n".join(lines)


def compile_filter_overlay(
    spec: FilterOverlaySpec,
    *,
    sqlite_path: Path,
    neversink_repo_dir: Path,
    output_dir: Path = Path("filters/out"),
    export_to_poe2: bool = False,
    poe2_win_filter_dir: Path | None = None,
    save_yaml_copy: bool = True,
) -> CompileResult:
    """Validate and compile a declarative overlay on top of read-only upstream NeverSink."""
    validation = validate_overlay(
        spec,
        sqlite_path=sqlite_path,
        neversink_repo_dir=neversink_repo_dir,
    )
    if not validation.valid:
        raise ValueError(
            "Filter overlay validation failed:\n- " + "\n- ".join(validation.errors)
        )

    strict = spec.resolved_strictness()
    base_filter_path = Path(validation.base_filter_path)
    base_text = base_filter_path.read_text(encoding="utf-8", errors="replace")
    ns_classes, _ = extract_neversink_vocabulary(base_filter_path)
    catalog = list_neversink_catalog(neversink_repo_dir)

    show_text, hide_text, rule_count, added_report, hidden_report = _render_overlay_blocks(
        spec,
        resolved_uniques=validation.resolved_uniques,
        valid_classes=ns_classes,
        neversink_version=str(catalog["header_version"]),
        neversink_commit=str(catalog["commit"]),
    )
    compiled_text = inject_overlay_into_neversink(
        base_text,
        show_text,
        low_priority_hide_text=hide_text,
    )

    economy_safety = (
        "SAFE_ADDITIVE_ONLY (c0.start Show-only; NeverSink economy & off-class drops untouched)"
        if not hidden_report
        else "LOW_PRIORITY_HIDE_BELOW_ECONOMY (Hide rules placed below NeverSink Economy/Tiering at [[1200]])"
    )
    change_report = {
        "base_preset": f"NeverSink {strict} ({spec.style.upper()}) v{catalog['header_version']}",
        "stage": spec.stage,
        "stage_label": STAGE_LABELS_RU.get(spec.stage, spec.stage),
        "economy_safety": economy_safety,
        "added_count": len(added_report),
        "hidden_count": len(hidden_report),
        "added": added_report,
        "removed_or_hidden": hidden_report,
    }
    report_md = format_change_report_markdown(
        name=spec.name,
        stage=spec.stage,
        strictness=strict,
        style=spec.style.upper(),
        neversink_version=str(catalog["header_version"]),
        neversink_commit=str(catalog["commit"]),
        added=added_report,
        hidden=hidden_report,
        economy_safety=economy_safety,
    )

    safe_name = re.sub(r"[^\w\-]+", "_", spec.name.strip(), flags=re.ASCII).strip("_") or "WorkbenchFilter"
    filter_filename = f"{safe_name}_{spec.stage}.filter"

    output_dir.mkdir(parents=True, exist_ok=True)
    out_filter_path = output_dir / filter_filename
    out_filter_path.write_text(compiled_text, encoding="utf-8")
    written_files = [str(out_filter_path)]

    if save_yaml_copy:
        yaml_path = output_dir / f"{safe_name}_{spec.stage}_overlay.yaml"
        save_overlay_yaml(spec, yaml_path)
        written_files.append(str(yaml_path))

    if export_to_poe2 and poe2_win_filter_dir is not None:
        if poe2_win_filter_dir.is_dir():
            win_target = poe2_win_filter_dir / filter_filename
            shutil.copy2(out_filter_path, win_target)
            written_files.append(str(win_target))
        else:
            validation.warnings.append(
                f"Windows PoE2 filter folder not found ({poe2_win_filter_dir}); skipped Windows copy."
            )

    return CompileResult(
        name=spec.name,
        stage=spec.stage,
        strictness=strict,
        style=spec.style.upper(),
        neversink_version=str(catalog["header_version"]),
        neversink_commit=str(catalog["commit"]),
        rules_generated=rule_count,
        written_files=written_files,
        validation=validation,
        change_report=change_report,
        report_markdown=report_md,
    )


def load_overlay_yaml(path: Path) -> FilterOverlaySpec:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"Expected YAML mapping in {path}")
    return FilterOverlaySpec.model_validate(raw)


def save_overlay_yaml(spec: FilterOverlaySpec, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = spec.model_dump(exclude_none=True, exclude_defaults=False)
    path.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")


def draft_overlay_from_build_xml(
    xml_text: str,
    *,
    build_name: str,
    stage: GameStage = "endgame",
    strictness: str | None = None,
    style: str = "DEFAULT",
    sqlite_path: Path | None = None,
) -> FilterOverlaySpec:
    """Auto-draft an economy-safe, additive-only `FilterOverlaySpec` from a PoB2 XML or Share Code."""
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
    for slot_el in root.findall("./Items/Slot"):
        iid = slot_el.attrib.get("itemId")
        if iid and iid != "0":
            equipped_ids.add(iid)
    for slot_el in root.findall("./Items/ItemSet/Slot"):
        iid = slot_el.attrib.get("itemId")
        if iid and iid != "0":
            equipped_ids.add(iid)

    sql_bases, unique_to_base, _ = (
        _load_sqlite_filter_catalog(sqlite_path) if sqlite_path else (set(), {}, set())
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
        rarity_line = lines[0].lower()
        item_title = lines[1]
        base_line = lines[2]
        if "unique" in rarity_line:
            if item_title.lower() in unique_to_base:
                unique_names.append(item_title)
            elif base_line in sql_bases:
                rare_bases.append(base_line)
        else:
            if not sql_bases or base_line in sql_bases:
                if any(k in base_line.lower() for k in ("quarterstaff", "bow", "wand", "staff", "crossbow", "spear", "mace", "sword", "sceptre")):
                    weapon_bases.append(base_line)
                else:
                    rare_bases.append(base_line)

    unique_names = list(dict.fromkeys(unique_names))
    weapon_bases = list(dict.fromkeys(weapon_bases))
    rare_bases = list(dict.fromkeys(rare_bases))

    ilvl_floor = {
        "campaign": 1,
        "budget": 65,
        "early_maps": 70,
        "comfort": 75,
        "mid_maps": 77,
        "endgame": 81,
        "uber_endgame": 82,
    }.get(stage, 81)
    preset = "budget_upgrade" if stage in ("campaign", "budget", "early_maps") else "endgame_base"
    uncut_lvl = {
        "campaign": 5,
        "budget": 13,
        "early_maps": 15,
        "comfort": 16,
        "mid_maps": 17,
        "endgame": 19,
        "uber_endgame": 20,
    }.get(stage, 19)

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
