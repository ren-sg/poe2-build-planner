"""Backward-compatible facade re-exporting modular OOP filter overlay classes & helpers."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from poe2_workbench.filters.compiler import OverlayCompiler
from poe2_workbench.filters.drafter import BuildOverlayDrafter
from poe2_workbench.filters.models import (
    SINGULAR_TO_FILTER_CLASS,
    STAGE_DEFAULT_STRICTNESS,
    STAGE_LABELS_RU,
    STYLE_PRESETS,
    VALID_EFFECT_COLORS,
    VALID_MINIMAP_SHAPES,
    VALID_RARITIES,
    BaseHighlightSpec,
    CompileResult,
    CustomRuleSpec,
    FilterOverlaySpec,
    GameStage,
    StyleSpec,
    UniqueHighlightSpec,
    ValidationReport,
)
from poe2_workbench.filters.validator import OverlayValidator


def validate_overlay(
    spec: FilterOverlaySpec,
    *,
    sqlite_path: Path,
    neversink_repo_dir: Path,
) -> ValidationReport:
    return OverlayValidator(sqlite_path=sqlite_path, neversink_repo_dir=neversink_repo_dir).validate(spec)


def inject_overlay_into_neversink(
    base_filter_text: str,
    overlay_text: str,
    *,
    low_priority_hide_text: str = "",
) -> str:
    return OverlayCompiler.inject_into_neversink(
        base_filter_text, overlay_text, low_priority_hide_text=low_priority_hide_text
    )


def format_change_report_markdown(**kwargs: Any) -> str:
    return OverlayCompiler.format_change_report_markdown(**kwargs)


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
    return OverlayCompiler(sqlite_path=sqlite_path, neversink_repo_dir=neversink_repo_dir).compile(
        spec,
        output_dir=output_dir,
        export_to_poe2=export_to_poe2,
        poe2_win_filter_dir=poe2_win_filter_dir,
        save_yaml_copy=save_yaml_copy,
    )


def load_overlay_yaml(path: Path) -> FilterOverlaySpec:
    return OverlayCompiler.load_yaml(path)


def save_overlay_yaml(spec: FilterOverlaySpec, path: Path) -> None:
    OverlayCompiler.save_yaml(spec, path)


def draft_overlay_from_build_xml(
    xml_text: str,
    *,
    build_name: str,
    stage: GameStage = "endgame",
    strictness: str | None = None,
    style: str = "DEFAULT",
    sqlite_path: Path | None = None,
) -> FilterOverlaySpec:
    return BuildOverlayDrafter(sqlite_path=sqlite_path).draft(
        xml_text, build_name=build_name, stage=stage, strictness=strictness, style=style
    )


__all__ = [
    "BaseHighlightSpec",
    "BuildOverlayDrafter",
    "CompileResult",
    "CustomRuleSpec",
    "FilterOverlaySpec",
    "GameStage",
    "OverlayCompiler",
    "OverlayValidator",
    "SINGULAR_TO_FILTER_CLASS",
    "STAGE_DEFAULT_STRICTNESS",
    "STAGE_LABELS_RU",
    "STYLE_PRESETS",
    "StyleSpec",
    "UniqueHighlightSpec",
    "VALID_EFFECT_COLORS",
    "VALID_MINIMAP_SHAPES",
    "VALID_RARITIES",
    "ValidationReport",
    "compile_filter_overlay",
    "draft_overlay_from_build_xml",
    "format_change_report_markdown",
    "inject_overlay_into_neversink",
    "load_overlay_yaml",
    "save_overlay_yaml",
    "validate_overlay",
]
