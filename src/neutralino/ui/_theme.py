"""Theme: color scheme (light/dark/system) and design tokens."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any, Literal, cast

from ..errors import ValidationError

__all__ = ["ColorScheme", "normalize_theme", "theme"]

ColorScheme = Literal["system", "light", "dark"]

_COLOR_RE = re.compile(
    r"^(#[0-9a-fA-F]{3,8}|[a-z]{3,20}|rgba?\([0-9., %]{5,40}\)|hsla?\([0-9., %deg]{5,40}\))$"
)
_TOKEN_RE = re.compile(r"^[a-z][a-zA-Z0-9]{0,31}$")
_SIZES = ("xs", "sm", "md", "lg", "xl")
_PY_KEYS = {
    "color_scheme": "colorScheme",
    "primary_color": "primaryColor",
    "font_family": "fontFamily",
    "font_family_monospace": "fontFamilyMonospace",
    "font_sizes": "fontSizes",
    "reduced_motion": "reducedMotion",
}


def _css_len(v: Any, where: str) -> str | int | float:
    if isinstance(v, bool):
        raise ValidationError(f"{where}: invalid length")
    if isinstance(v, (int, float)):
        return v
    if isinstance(v, str) and (v in _SIZES or re.fullmatch(r"[0-9.]{1,8}(px|rem|em|%)", v)):
        return v
    raise ValidationError(f"{where}: expected xs..xl, a number or a CSS length")


def theme(
    *,
    color_scheme: ColorScheme = "system",
    primary_color: str = "blue",
    radius: str | int | float = "sm",
    font_family: str | None = None,
    font_family_monospace: str | None = None,
    colors: Mapping[str, Sequence[str]] | None = None,
    spacing: Mapping[str, str | int | float] | None = None,
    font_sizes: Mapping[str, str | int | float] | None = None,
    reduced_motion: bool | None = None,
) -> dict[str, Any]:
    """Build a validated theme mapping for ``Application(theme=...)``.

    ``colors`` adds custom palettes (10 shades each, lightest first) that
    ``primary_color`` or component ``color=`` may name.
    """
    t: dict[str, Any] = {
        "colorScheme": color_scheme,
        "primaryColor": primary_color,
        "radius": radius,
    }
    if font_family is not None:
        t["fontFamily"] = font_family
    if font_family_monospace is not None:
        t["fontFamilyMonospace"] = font_family_monospace
    if colors is not None:
        t["colors"] = {k: list(v) for k, v in colors.items()}
    if spacing is not None:
        t["spacing"] = dict(spacing)
    if font_sizes is not None:
        t["fontSizes"] = dict(font_sizes)
    if reduced_motion is not None:
        t["reducedMotion"] = reduced_motion
    return normalize_theme(t)


def normalize_theme(raw: object, *, partial: bool = False) -> dict[str, Any]:
    """Validate a theme mapping (wire or Python key names) and return wire keys.

    ``partial=True`` returns only the keys that were given (no defaults), for
    nested scopes that inherit the rest from the page theme.
    """
    if raw is None:
        raw = "system"
    if isinstance(raw, str):
        raw = {"colorScheme": raw}
    if not isinstance(raw, Mapping):
        raise ValidationError("a theme is a mapping of theme keys or a color scheme name")
    t: dict[str, Any] = dict(cast("Mapping[str, Any]", raw))
    # Python keyword names (as in theme(...)/set_theme(...)) map to the wire names.
    for py, wire in _PY_KEYS.items():
        if py in t:
            t[wire] = t.pop(py)
    unknown = set(t) - {
        "colorScheme",
        "primaryColor",
        "radius",
        "fontFamily",
        "fontFamilyMonospace",
        "colors",
        "spacing",
        "fontSizes",
        "reducedMotion",
    }
    if unknown:
        raise ValidationError(f"unknown theme keys {sorted(unknown)}")
    cs = t.get("colorScheme", "system")
    if cs not in ("system", "light", "dark"):
        raise ValidationError("colorScheme must be 'system', 'light' or 'dark'")
    out: dict[str, Any] = {"colorScheme": cs}
    colors = t.get("colors")
    if colors is not None:
        if not isinstance(colors, Mapping):
            raise ValidationError("colors must map palette names to 10 shades")
        pal: dict[str, list[str]] = {}
        for name, shades in cast("Mapping[Any, Any]", colors).items():
            if not isinstance(name, str) or not _TOKEN_RE.fullmatch(name):
                raise ValidationError(f"invalid palette name {name!r}")
            lst = list(cast("Sequence[Any]", shades)) if not isinstance(shades, str) else []
            if len(lst) != 10 or not all(
                isinstance(s, str) and _COLOR_RE.fullmatch(s) for s in lst
            ):
                raise ValidationError(f"palette {name!r} needs exactly 10 CSS colors")
            pal[name] = lst
        out["colors"] = pal
    pc = t.get("primaryColor", "blue")
    if not isinstance(pc, str) or not _TOKEN_RE.fullmatch(pc):
        raise ValidationError("primaryColor must be a palette name")
    out["primaryColor"] = pc
    out["radius"] = _css_len(t.get("radius", "sm"), "radius")
    for key in ("fontFamily", "fontFamilyMonospace"):
        if key in t:
            v = t[key]
            if not isinstance(v, str) or len(v) > 200 or any(c in v for c in ";{}<>\\"):
                raise ValidationError(f"{key} must be a plain CSS font-family list")
            out[key] = v
    for key in ("spacing", "fontSizes"):
        if key in t:
            m = t[key]
            if not isinstance(m, Mapping):
                raise ValidationError(f"{key} must map xs..xl to lengths")
            vals: dict[str, Any] = {}
            for k, v in cast("Mapping[Any, Any]", m).items():
                if k not in _SIZES:
                    raise ValidationError(f"{key}: keys are xs, sm, md, lg, xl")
                vals[k] = _css_len(v, f"{key}.{k}")
            out[key] = vals
    if "reducedMotion" in t:
        if not isinstance(t["reducedMotion"], bool):
            raise ValidationError("reducedMotion must be a bool")
        out["reducedMotion"] = t["reducedMotion"]
    if partial:
        return {k: v for k, v in out.items() if k in t}
    return out
