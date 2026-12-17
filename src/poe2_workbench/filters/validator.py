"""SQLite + NeverSink vocabulary validator for declarative PoE2 filter overlays."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from poe2_workbench.filters.models import (
    SINGULAR_TO_FILTER_CLASS,
    STYLE_PRESETS,
    VALID_EFFECT_COLORS,
    VALID_MINIMAP_SHAPES,
    FilterOverlaySpec,
    StyleSpec,
    ValidationReport,
)
from poe2_workbench.filters.neversink import (
    extract_neversink_vocabulary,
    resolve_neversink_filter_path,
)


class OverlayValidator:
    """Validates FilterOverlaySpec against SQLite entities, NeverSink vocabulary, and economy safety guards."""

    def __init__(self, *, sqlite_path: Path, neversink_repo_dir: Path) -> None:
        self.sqlite_path = sqlite_path
        self.neversink_repo_dir = neversink_repo_dir

    @staticmethod
    def load_sqlite_catalog(sqlite_path: Path) -> tuple[set[str], dict[str, str], set[str]]:
        base_names: set[str] = set()
        unique_to_base: dict[str, str] = {}
        slots: set[str] = set()
        if not sqlite_path.is_file():
            return base_names, unique_to_base, slots

        con = sqlite3.connect(str(sqlite_path))
        try:
            for name, slot in con.execute(
                "SELECT name, slot FROM entities WHERE entity_type IN ('base_item', 'rune_or_soulcore', 'liquid_emotion')"
            ):
                if name:
                    base_names.add(str(name))
                if slot:
                    slots.add(str(slot))
            for uname, bname in con.execute(
                "SELECT name, base_name FROM entities WHERE entity_type = 'unique' AND base_name IS NOT NULL AND base_name != ''"
            ):
                if uname and bname:
                    unique_to_base[str(uname).lower()] = str(bname)
        finally:
            con.close()
        return base_names, unique_to_base, slots

    @staticmethod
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

    @classmethod
    def _validate_style(cls, style: StyleSpec, ctx: str, errors: list[str]) -> None:
        if style.text_color:
            cls._validate_rgba(style.text_color, f"{ctx}.text_color", errors)
        if style.border_color:
            cls._validate_rgba(style.border_color, f"{ctx}.border_color", errors)
        if style.background_color:
            cls._validate_rgba(style.background_color, f"{ctx}.background_color", errors)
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
            if (
                len(toks) != 3
                or toks[0] not in {"0", "1", "2"}
                or toks[1] not in VALID_EFFECT_COLORS
                or toks[2] not in VALID_MINIMAP_SHAPES
            ):
                errors.append(
                    f"Invalid {ctx}.minimap_icon '{style.minimap_icon}': expected '<0|1|2> <Color> <Shape>'"
                )

    @staticmethod
    def _normalize_class_or_warn(
        cls_name: str,
        valid_classes: set[str],
        errors: list[str],
        warnings: list[str],
        ctx: str,
    ) -> str:
        if cls_name in valid_classes:
            return cls_name
        low = cls_name.lower()
        if low in SINGULAR_TO_FILTER_CLASS and SINGULAR_TO_FILTER_CLASS[low] in valid_classes:
            mapped = SINGULAR_TO_FILTER_CLASS[low]
            warnings.append(f"{ctx}: auto-normalized singular Class '{cls_name}' -> '{mapped}'")
            return mapped
        for vc in valid_classes:
            if vc.lower() == low:
                warnings.append(f"{ctx}: case-normalized Class '{cls_name}' -> '{vc}'")
                return vc
        errors.append(
            f"{ctx}: unknown PoE2 filter Class '{cls_name}'. Example valid classes: "
            f"{', '.join(sorted(valid_classes)[:12])}..."
        )
        return cls_name

    def validate(self, spec: FilterOverlaySpec) -> ValidationReport:
        errors: list[str] = []
        warnings: list[str] = []
        resolved_uniques: dict[str, str] = {}
        base_count = 0
        class_count = 0

        try:
            strict = spec.resolved_strictness()
            base_filter_path = resolve_neversink_filter_path(self.neversink_repo_dir, strict, spec.style)
        except (ValueError, FileNotFoundError) as exc:
            return ValidationReport(valid=False, errors=[str(exc)])

        sql_bases, unique_to_base, _ = self.load_sqlite_catalog(self.sqlite_path)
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
                self._validate_style(style, ctx, errors)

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
                self._normalize_class_or_warn(c, ns_classes, errors, warnings, ctx)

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
            self._normalize_class_or_warn(c, ns_classes, errors, warnings, "hide_off_archetype_classes")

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
                self._normalize_class_or_warn(c, ns_classes, errors, warnings, ctx)

        return ValidationReport(
            valid=len(errors) == 0,
            errors=errors,
            warnings=warnings,
            resolved_uniques=resolved_uniques,
            validated_base_types=base_count,
            validated_classes=class_count,
            base_filter_path=str(base_filter_path),
        )
