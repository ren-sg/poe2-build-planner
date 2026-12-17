"""Non-destructive NeverSink filter overlay compiler and Markdown diff reporter."""

from __future__ import annotations

import re
import shutil
from pathlib import Path
from typing import Any

import yaml

from poe2_workbench.filters.models import (
    SINGULAR_TO_FILTER_CLASS,
    STAGE_LABELS_RU,
    STYLE_PRESETS,
    CompileResult,
    FilterOverlaySpec,
    StyleSpec,
)
from poe2_workbench.filters.neversink import extract_neversink_vocabulary, list_neversink_catalog
from poe2_workbench.filters.validator import OverlayValidator


class OverlayCompiler:
    """Compiles a validated FilterOverlaySpec onto read-only upstream NeverSink presets."""

    def __init__(self, *, sqlite_path: Path, neversink_repo_dir: Path) -> None:
        self.sqlite_path = sqlite_path
        self.neversink_repo_dir = neversink_repo_dir
        self.validator = OverlayValidator(sqlite_path=sqlite_path, neversink_repo_dir=neversink_repo_dir)

    @staticmethod
    def merge_style(preset: str | None, override: StyleSpec | None) -> StyleSpec:
        base = STYLE_PRESETS.get(preset or "", StyleSpec()).model_dump(exclude_none=True)
        if override is not None:
            base.update(override.model_dump(exclude_none=True))
        return StyleSpec(**base)

    @staticmethod
    def render_style_lines(style: StyleSpec) -> list[str]:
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

    @staticmethod
    def quote_list(items: list[str]) -> str:
        return " ".join(f'"{x}"' for x in items)

    @classmethod
    def render_overlay_blocks(
        cls,
        spec: FilterOverlaySpec,
        *,
        resolved_uniques: dict[str, str],
        valid_classes: set[str],
        neversink_version: str,
        neversink_commit: str,
    ) -> tuple[str, str, int, list[dict[str, Any]], list[dict[str, Any]]]:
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

        for hu in spec.highlight_uniques:
            bases = list(
                dict.fromkeys(
                    [resolved_uniques[u] for u in hu.unique_names if u in resolved_uniques] + list(hu.base_types)
                )
            )
            if not bases:
                continue
            names_comment = f" ({', '.join(hu.unique_names)})" if hu.unique_names else ""
            lines = [
                f"Show # [Workbench:Unique] {hu.label}{names_comment}",
                "\tRarity Unique",
                f"\tBaseType == {cls.quote_list(bases)}",
                *cls.render_style_lines(cls.merge_style(hu.style_preset, hu.style)),
            ]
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

        for hb in spec.highlight_bases:
            lines = [f"Show # [Workbench:{spec.stage}] {hb.label}"]
            conds: list[str] = []
            for attr, prefix in (
                ("rarity", "Rarity"),
                ("min_item_level", "ItemLevel >="),
                ("max_item_level", "ItemLevel <="),
                ("min_area_level", "AreaLevel >="),
                ("max_area_level", "AreaLevel <="),
                ("min_quality", "Quality >="),
                ("min_sockets", "Sockets >="),
                ("min_unidentified_tier", "UnidentifiedItemTier >="),
            ):
                val = getattr(hb, attr)
                if val is not None:
                    lines.append(f"\t{prefix} {val}")
                    conds.append(f"{prefix} {val}")
            norm_cls = norm_cls_list(hb.classes)
            if norm_cls:
                lines.append(f"\tClass == {cls.quote_list(norm_cls)}")
            if hb.base_types:
                sep = " == " if hb.exact_base_match else " "
                lines.append(f"\tBaseType{sep}{cls.quote_list(hb.base_types)}")
            lines.extend(cls.render_style_lines(cls.merge_style(hb.style_preset, hb.style)))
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

        if spec.highlight_socketables:
            lines = [
                "Show # [Workbench:Socketables] Target Runes & Soul Cores",
                f"\tBaseType == {cls.quote_list(spec.highlight_socketables)}",
                *cls.render_style_lines(STYLE_PRESETS["socketable"]),
            ]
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

        if spec.min_uncut_gem_level is not None:
            lines = [
                f"Show # [Workbench:Gems] Uncut Skill/Spirit/Support Gems >= lv{spec.min_uncut_gem_level}",
                '\tBaseType "Uncut Skill Gem" "Uncut Spirit Gem" "Uncut Support Gem"',
                f"\tItemLevel >= {spec.min_uncut_gem_level}",
                *cls.render_style_lines(STYLE_PRESETS["gem_priority"]),
            ]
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

        for cr in spec.custom_rules:
            header = f"{cr.action} # [Workbench:Custom] {cr.comment}" if cr.comment else cr.action
            lines = [header]
            norm_cls = norm_cls_list(cr.classes)
            if norm_cls:
                lines.append(f"\tClass == {cls.quote_list(norm_cls)}")
            if cr.base_types:
                lines.append(f"\tBaseType == {cls.quote_list(cr.base_types)}")
            for cond in cr.conditions:
                lines.append(f"\t{cond.strip()}")
            if cr.style_preset or cr.style:
                lines.extend(cls.render_style_lines(cls.merge_style(cr.style_preset, cr.style)))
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

        if spec.hide_off_archetype_classes and spec.allow_hide_rules:
            norm_hide_cls = norm_cls_list(spec.hide_off_archetype_classes)
            lines = [
                "Hide # [Workbench:LowPriorityHide] Hide non-exceptional off-archetype Normal/Magic gear (BELOW Economy)",
                "\tAreaLevel >= 65",
                "\tRarity <= Magic",
                "\tQuality == 0",
                "\tSockets == 0",
                f"\tClass == {cls.quote_list(norm_hide_cls)}",
                *cls.render_style_lines(STYLE_PRESETS["subtle_hide"]),
            ]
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

        show_blocks.extend(["# === POE2-WORKBENCH OVERLAY END ===", ""])
        show_text = "\n\n".join(show_blocks)
        hide_text = ""
        if hide_blocks:
            hide_text = "\n\n".join(
                [
                    "# === POE2-WORKBENCH LOW-PRIORITY HIDE RULES (BELOW NEVERSINK ECONOMY LAYERS) ===",
                    *hide_blocks,
                    "# === POE2-WORKBENCH LOW-PRIORITY HIDE END ===",
                    "",
                ]
            )
        return show_text, hide_text, rule_count, added_report, hidden_report

    @staticmethod
    def inject_into_neversink(
        base_filter_text: str,
        overlay_text: str,
        *,
        low_priority_hide_text: str = "",
    ) -> str:
        result = base_filter_text
        injected_top = False
        for anchor in (
            '# !! Waypoint c0.start : "Start - Override ALL rules" : "Gold"',
            "# [[0100]] Gold",
        ):
            idx = result.find(anchor)
            if idx != -1:
                result = result[:idx] + overlay_text + "\n" + result[idx:]
                injected_top = True
                break
        if not injected_top:
            result = overlay_text + "\n" + result

        if low_priority_hide_text:
            injected_hide = False
            for h_anchor in (
                "# [[1200]] Hide Layer 1 - Normal and Magic Endgame Gear",
                "# [[1700]] Hide Layer 2 - Rare Gear",
            ):
                h_idx = result.find(h_anchor)
                if h_idx != -1:
                    nl = result.find("\n", h_idx)
                    pos = (nl + 1) if nl != -1 else len(result)
                    result = result[:pos] + "\n" + low_priority_hide_text + "\n" + result[pos:]
                    injected_hide = True
                    break
            if not injected_hide:
                result = result + "\n\n" + low_priority_hide_text
        return result

    @staticmethod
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

        lines.extend(["", f"#### 🧹 Что убрано / скрыто дополнительно ({len(hidden)} правил):"])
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

    @staticmethod
    def load_yaml(path: Path) -> FilterOverlaySpec:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError(f"Expected YAML mapping in {path}")
        return FilterOverlaySpec.model_validate(raw)

    @staticmethod
    def save_yaml(spec: FilterOverlaySpec, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        data = spec.model_dump(exclude_none=True, exclude_defaults=False)
        path.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")

    def compile(
        self,
        spec: FilterOverlaySpec,
        *,
        output_dir: Path = Path("filters/out"),
        export_to_poe2: bool = False,
        poe2_win_filter_dir: Path | None = None,
        save_yaml_copy: bool = True,
    ) -> CompileResult:
        validation = self.validator.validate(spec)
        if not validation.valid:
            raise ValueError("Filter overlay validation failed:\n- " + "\n- ".join(validation.errors))

        strict = spec.resolved_strictness()
        base_filter_path = Path(validation.base_filter_path)
        base_text = base_filter_path.read_text(encoding="utf-8", errors="replace")
        ns_classes, _ = extract_neversink_vocabulary(base_filter_path)
        catalog = list_neversink_catalog(self.neversink_repo_dir)

        show_text, hide_text, rule_count, added_report, hidden_report = self.render_overlay_blocks(
            spec,
            resolved_uniques=validation.resolved_uniques,
            valid_classes=ns_classes,
            neversink_version=str(catalog["header_version"]),
            neversink_commit=str(catalog["commit"]),
        )
        compiled_text = self.inject_into_neversink(base_text, show_text, low_priority_hide_text=hide_text)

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
        report_md = self.format_change_report_markdown(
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
            self.save_yaml(spec, yaml_path)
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
