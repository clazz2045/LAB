"""lab_core.themes - Katalog motywów i generator tokenów stylów CSS (Design System)
Standard inżynieryjny: 100% Python Standard Library. Zero zewnętrznych zależności pip.
Wzorzec: Design Tokens dla Obsidian (Framework PZW / LAB 3.0).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, List, Optional

if TYPE_CHECKING:
    from .config import ConfigManager


THEME_PRESETS: Dict[str, Dict[str, str]] = {
    # --- MOTYWY CIEMNE (DARK THEMES) ---
    "rosepine": {
        "name": "Rosé Pine",
        "mode": "dark",
        "canvas": "#191724",
        "surface1": "#1f1d2e",
        "surface2": "#26233a",
        "surface3": "#403d52",
        "border": "#26233a",
        "text_primary": "#e0def4",
        "text_secondary": "#908caa",
        "accent": "#eb6f92",
    },
    "evergreen": {
        "name": "Evergreen Forest",
        "mode": "dark",
        "canvas": "#141c16",
        "surface1": "#1a241d",
        "surface2": "#223126",
        "surface3": "#2d4233",
        "border": "#283b2e",
        "text_primary": "#e1ebe3",
        "text_secondary": "#8da392",
        "accent": "#52b788",
    },
    "tokyonight": {
        "name": "Tokyo Night",
        "mode": "dark",
        "canvas": "#1a1b26",
        "surface1": "#1f2335",
        "surface2": "#24283b",
        "surface3": "#292e42",
        "border": "#292e42",
        "text_primary": "#c0caf5",
        "text_secondary": "#7982a9",
        "accent": "#7aa2f7",
    },
    "kanagawa": {
        "name": "Kanagawa Wave",
        "mode": "dark",
        "canvas": "#1f1f28",
        "surface1": "#16161d",
        "surface2": "#2a2a37",
        "surface3": "#363646",
        "border": "#2d4f67",
        "text_primary": "#dcd7ba",
        "text_secondary": "#727169",
        "accent": "#7e9cd8",
    },
    "onedark": {
        "name": "One Dark",
        "mode": "dark",
        "canvas": "#282c34",
        "surface1": "#21252b",
        "surface2": "#2c313a",
        "surface3": "#3e4451",
        "border": "#3e4451",
        "text_primary": "#abb2bf",
        "text_secondary": "#5c6370",
        "accent": "#61afef",
    },
    "gruvbox": {
        "name": "Gruvbox Dark",
        "mode": "dark",
        "canvas": "#282828",
        "surface1": "#1d2021",
        "surface2": "#3c3836",
        "surface3": "#504945",
        "border": "#3c3836",
        "text_primary": "#ebdbb2",
        "text_secondary": "#a89984",
        "accent": "#fabd2f",
    },
    "dracula": {
        "name": "Dracula",
        "mode": "dark",
        "canvas": "#282a36",
        "surface1": "#21222c",
        "surface2": "#44475a",
        "surface3": "#6272a4",
        "border": "#44475a",
        "text_primary": "#f8f8f2",
        "text_secondary": "#6272a4",
        "accent": "#bd93f9",
    },
    "nordic": {
        "name": "Nordic Dark",
        "mode": "dark",
        "canvas": "#2e3440",
        "surface1": "#272c36",
        "surface2": "#3b4252",
        "surface3": "#434c5e",
        "border": "#434c5e",
        "text_primary": "#eceff4",
        "text_secondary": "#d8dee9",
        "accent": "#88c0d0",
    },
    "everforest": {
        "name": "Everforest Dark",
        "mode": "dark",
        "canvas": "#2d353b",
        "surface1": "#232a2e",
        "surface2": "#343f44",
        "surface3": "#475258",
        "border": "#3d484d",
        "text_primary": "#d3c6aa",
        "text_secondary": "#859289",
        "accent": "#a7c080",
    },
    "catppuccin": {
        "name": "Catppuccin Mocha",
        "mode": "dark",
        "canvas": "#1e1e2e",
        "surface1": "#181825",
        "surface2": "#313244",
        "surface3": "#45475a",
        "border": "#313244",
        "text_primary": "#cdd6f4",
        "text_secondary": "#a6adc8",
        "accent": "#cba6f7",
    },
    "ayu": {
        "name": "Ayu Dark",
        "mode": "dark",
        "canvas": "#0b0e14",
        "surface1": "#131721",
        "surface2": "#1f2430",
        "surface3": "#272d38",
        "border": "#191e2a",
        "text_primary": "#b3b1ad",
        "text_secondary": "#626a73",
        "accent": "#e6b450",
    },
    "synthwave": {
        "name": "Synthwave '84",
        "mode": "dark",
        "canvas": "#262335",
        "surface1": "#1a1824",
        "surface2": "#34294f",
        "surface3": "#463465",
        "border": "#463465",
        "text_primary": "#f92aad",
        "text_secondary": "#848bbd",
        "accent": "#36f9f6",
    },
    "horizon": {
        "name": "Horizon Dark",
        "mode": "dark",
        "canvas": "#1c1e26",
        "surface1": "#232530",
        "surface2": "#2e303e",
        "surface3": "#3d4052",
        "border": "#2e303e",
        "text_primary": "#d5d8da",
        "text_secondary": "#6c6f93",
        "accent": "#e95678",
    },
    # --- MOTYWY JASNE (LIGHT THEMES) ---
    "dawn": {
        "name": "Rosé Pine Dawn",
        "mode": "light",
        "canvas": "#faf4ed",
        "surface1": "#fffaf3",
        "surface2": "#f2e9de",
        "surface3": "#e4dbcd",
        "border": "#dfdad3",
        "text_primary": "#575279",
        "text_secondary": "#797593",
        "accent": "#b45309",
    },
    "nordic-snow": {
        "name": "Nordic Snow",
        "mode": "light",
        "canvas": "#f8fafc",
        "surface1": "#ffffff",
        "surface2": "#f1f5f9",
        "surface3": "#e2e8f0",
        "border": "#cbd5e1",
        "text_primary": "#0f172a",
        "text_secondary": "#64748b",
        "accent": "#0284c7",
    },
    "solarized-light": {
        "name": "Solarized Light",
        "mode": "light",
        "canvas": "#fdf6e3",
        "surface1": "#eee8d5",
        "surface2": "#e0d7c3",
        "surface3": "#d3c7b2",
        "border": "#d3c7b2",
        "text_primary": "#073642",
        "text_secondary": "#586e75",
        "accent": "#268bd2",
    },
    "github-light": {
        "name": "GitHub Light",
        "mode": "light",
        "canvas": "#ffffff",
        "surface1": "#f6f8fa",
        "surface2": "#eaeef2",
        "surface3": "#d0d7de",
        "border": "#d0d7de",
        "text_primary": "#1f2328",
        "text_secondary": "#656d76",
        "accent": "#0969da",
    },
    "everforest-light": {
        "name": "Everforest Light",
        "mode": "light",
        "canvas": "#fdf6e3",
        "surface1": "#f4edd8",
        "surface2": "#eadfc5",
        "surface3": "#dfd3b4",
        "border": "#dfd3b4",
        "text_primary": "#3c4841",
        "text_secondary": "#708075",
        "accent": "#487e5b",
    },
    "gruvbox-light": {
        "name": "Gruvbox Light",
        "mode": "light",
        "canvas": "#fbf1c7",
        "surface1": "#f2e5bc",
        "surface2": "#ebdbb2",
        "surface3": "#d5c4a1",
        "border": "#d5c4a1",
        "text_primary": "#3c3836",
        "text_secondary": "#7c6f64",
        "accent": "#b57614",
    },
    "paper": {
        "name": "Paper Minimal",
        "mode": "light",
        "canvas": "#fafafa",
        "surface1": "#ffffff",
        "surface2": "#f4f4f5",
        "surface3": "#e4e4e7",
        "border": "#e4e4e7",
        "text_primary": "#18181b",
        "text_secondary": "#71717a",
        "accent": "#2563eb",
    },
    # --- MOTYWY EDITORIAL & EXPRESSIVE (LIGHT / DARK PAIRS) ---
    "terracotta-light": {
        "name": "Warm Terracotta Editorial Light",
        "mode": "light",
        "canvas": "#fbf7f2",
        "surface1": "#f4ece1",
        "surface2": "#eadbc8",
        "surface3": "#dec7ad",
        "border": "#d6bda0",
        "text_primary": "#2c1e16",
        "text_secondary": "#6b5344",
        "accent": "#b84323",
        "accent_secondary": "#2f6f62",
        "status_success": "#236b4b",
        "status_warning": "#a8520b",
        "status_error": "#b3261e",
        "status_info": "#255c8a",
    },
    "terracotta-dark": {
        "name": "Warm Terracotta Editorial Dark",
        "mode": "dark",
        "canvas": "#1a1412",
        "surface1": "#241b18",
        "surface2": "#30231f",
        "surface3": "#402f29",
        "border": "#48352e",
        "text_primary": "#f3e8df",
        "text_secondary": "#bca89a",
        "accent": "#e06d4c",
        "accent_secondary": "#5fb39e",
        "status_success": "#52c48a",
        "status_warning": "#f2a649",
        "status_error": "#f26b6b",
        "status_info": "#6daae0",
    },
    "swiss-light": {
        "name": "Swiss High-Contrast Light",
        "mode": "light",
        "canvas": "#ffffff",
        "surface1": "#f3f4f6",
        "surface2": "#e5e7eb",
        "surface3": "#d1d5db",
        "border": "#9ca3af",
        "text_primary": "#0a0a0a",
        "text_secondary": "#4b5563",
        "accent": "#d91e18",
        "accent_secondary": "#0047ab",
        "status_success": "#147a3e",
        "status_warning": "#a85500",
        "status_error": "#c8102e",
        "status_info": "#0047ab",
    },
    "swiss-dark": {
        "name": "Swiss High-Contrast Dark",
        "mode": "dark",
        "canvas": "#0b0c0e",
        "surface1": "#15171c",
        "surface2": "#20232b",
        "surface3": "#2d323d",
        "border": "#383e4c",
        "text_primary": "#f8fafc",
        "text_secondary": "#9ca3af",
        "accent": "#ff453a",
        "accent_secondary": "#4f8ff7",
        "status_success": "#34d399",
        "status_warning": "#fbbf24",
        "status_error": "#ff5c5c",
        "status_info": "#60a5fa",
    },
    "oceanic-light": {
        "name": "Deep Oceanic & Sage Light",
        "mode": "light",
        "canvas": "#f2f7f7",
        "surface1": "#e4eff0",
        "surface2": "#d3e4e6",
        "surface3": "#bed6d9",
        "border": "#a8c5c9",
        "text_primary": "#0f2933",
        "text_secondary": "#3f5e68",
        "accent": "#0d6e7a",
        "accent_secondary": "#4b7f52",
        "status_success": "#1b7a4a",
        "status_warning": "#9e5a08",
        "status_error": "#b82535",
        "status_info": "#0d6e7a",
    },
    "oceanic-dark": {
        "name": "Deep Oceanic & Sage Dark",
        "mode": "dark",
        "canvas": "#0b1921",
        "surface1": "#102430",
        "surface2": "#173242",
        "surface3": "#214256",
        "border": "#264c63",
        "text_primary": "#e2f1f5",
        "text_secondary": "#8cb0bd",
        "accent": "#38bdf8",
        "accent_secondary": "#74c69d",
        "status_success": "#4ade80",
        "status_warning": "#fbbf24",
        "status_error": "#fb7185",
        "status_info": "#38bdf8",
    },
    "bauhaus-light": {
        "name": "Vivid Bauhaus Pop Light",
        "mode": "light",
        "canvas": "#f7f5f1",
        "surface1": "#fdfcfb",
        "surface2": "#ece9e1",
        "surface3": "#dfdace",
        "border": "#666f81",
        "text_primary": "#0b111f",
        "text_secondary": "#444d61",
        "accent": "#1939be",
        "accent_secondary": "#ba0135",
        "status_success": "#0b6834",
        "status_warning": "#88630a",
        "status_error": "#b60835",
        "status_info": "#1939be",
    },
    "bauhaus-dark": {
        "name": "Vivid Bauhaus Pop Dark",
        "mode": "dark",
        "canvas": "#060b16",
        "surface1": "#0f1624",
        "surface2": "#192133",
        "surface3": "#273044",
        "border": "#69758d",
        "text_primary": "#f7f5ef",
        "text_secondary": "#acb4c5",
        "accent": "#f5c11f",
        "accent_secondary": "#fe5e6e",
        "status_success": "#56cd7e",
        "status_warning": "#f5c11f",
        "status_error": "#fe6673",
        "status_info": "#6fa4fc",
    },
}

_DEFAULT_STATUS_TOKENS: Dict[str, Dict[str, str]] = {
    "light": {
        "status_success": "#15803d",
        "status_warning": "#b45309",
        "status_error": "#b91c1c",
        "status_info": "#1d4ed8",
    },
    "dark": {
        "status_success": "#4ade80",
        "status_warning": "#fbbf24",
        "status_error": "#f87171",
        "status_info": "#60a5fa",
    },
}


def _parse_hex_rgb(hex_color: str) -> tuple[int, int, int]:
    """Parsuje kolor HEX (#RGB lub #RRGGBB) do krotki (R, G, B)."""
    if not isinstance(hex_color, str):
        raise ValueError(f"Niepoprawny typ koloru HEX: {type(hex_color).__name__}")
    raw = hex_color.strip()
    if raw.startswith("#"):
        raw = raw[1:]
    if len(raw) == 3 and re.fullmatch(r"[0-9a-fA-F]{3}", raw):
        raw = "".join(ch * 2 for ch in raw)
    elif not (len(raw) == 6 and re.fullmatch(r"[0-9a-fA-F]{6}", raw)):
        raise ValueError(f"Niepoprawny format koloru HEX: '{hex_color}'")
    return int(raw[0:2], 16), int(raw[2:4], 16), int(raw[4:6], 16)


def _relative_luminance(rgb: tuple[int, int, int]) -> float:
    """Oblicza względną luminancję WCAG 2.2 dla składowych sRGB (0-255)."""
    channels = []
    for val in rgb:
        c = val / 255.0
        channels.append(c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4)
    return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]


def wcag_contrast_ratio(fg_hex: str, bg_hex: str) -> float:
    """Oblicza współczynnik kontrastu WCAG 2.2 (1.0–21.0) między dwoma kolorami HEX."""
    l1 = _relative_luminance(_parse_hex_rgb(fg_hex))
    l2 = _relative_luminance(_parse_hex_rgb(bg_hex))
    lighter, darker = (l1, l2) if l1 >= l2 else (l2, l1)
    return (lighter + 0.05) / (darker + 0.05)


def _resolve_theme_tokens(theme: Dict[str, str]) -> Dict[str, str]:
    """Uzupełnia opcjonalne tokeny motywu (accent_secondary, status_*) bezpiecznymi domyślnymi."""
    mode = "light" if theme.get("mode") == "light" else "dark"
    defaults = _DEFAULT_STATUS_TOKENS[mode]
    resolved = dict(theme)
    resolved["accent_secondary"] = theme.get("accent_secondary") or theme["accent"]
    for key, default_val in defaults.items():
        resolved[key] = theme.get(key) or default_val
    return resolved


def get_theme_preset(preset_key: Optional[str] = None) -> Dict[str, str]:
    """Zwraca słownik definicji motywu (domyślnie 'rosepine')."""
    key = (preset_key or "").strip().lower()
    return THEME_PRESETS.get(key, THEME_PRESETS["rosepine"])


def list_theme_presets() -> List[str]:
    """Zwraca posortowaną listę identyfikatorów dostępnych motywów."""
    return sorted(THEME_PRESETS.keys())


def _render_theme_block(mode_name: str, theme: Dict[str, str]) -> List[str]:
    """Generuje kompletny blok stylów dla danego trybu ('theme-light', 'theme-dark' lub 'all')."""
    tokens = _resolve_theme_tokens(theme)
    if mode_name == "all":
        pfx_vars = "body, body.theme-light, body.theme-dark, .theme-light, .theme-dark"
        pfx_leaf = ".workspace-leaf-content, .view-content, .markdown-source-view, .markdown-rendered, .cm-scroller"
        pfx_nav = '.workspace-leaf-content[data-type="file-explorer"], .nav-files-container, .workspace-ribbon, .workspace-split.mod-left-split, .workspace-split.mod-right-split'
        pfx_head = ".inline-title, .markdown-rendered h1, .cm-header-1, .markdown-rendered h2, .cm-header-2, .markdown-rendered h3, .cm-header-3"
        pfx_act = ".nav-file-title.is-active .nav-file-title-content"
    else:
        cls = mode_name
        pfx_vars = f"body.{cls}, .{cls}"
        pfx_leaf = f"body.{cls} .workspace-leaf-content, .{cls} .workspace-leaf-content, body.{cls} .view-content, .{cls} .view-content, body.{cls} .markdown-source-view, .{cls} .markdown-source-view, body.{cls} .markdown-rendered, .{cls} .markdown-rendered, body.{cls} .cm-scroller, .{cls} .cm-scroller"
        pfx_nav = f'body.{cls} .workspace-leaf-content[data-type="file-explorer"], .{cls} .workspace-leaf-content[data-type="file-explorer"], body.{cls} .nav-files-container, .{cls} .nav-files-container, body.{cls} .workspace-ribbon, .{cls} .workspace-ribbon, body.{cls} .workspace-split.mod-left-split, .{cls} .workspace-split.mod-left-split, body.{cls} .workspace-split.mod-right-split, .{cls} .workspace-split.mod-right-split'
        pfx_head = f"body.{cls} .inline-title, .{cls} .inline-title, body.{cls} .markdown-rendered h1, .{cls} .markdown-rendered h1, body.{cls} .cm-header-1, .{cls} .cm-header-1, body.{cls} .markdown-rendered h2, .{cls} .markdown-rendered h2, body.{cls} .cm-header-2, .{cls} .cm-header-2, body.{cls} .markdown-rendered h3, .{cls} .markdown-rendered h3, body.{cls} .cm-header-3, .{cls} .cm-header-3"
        pfx_act = f"body.{cls} .nav-file-title.is-active .nav-file-title-content, .{cls} .nav-file-title.is-active .nav-file-title-content"

    return [
        f"{pfx_vars} {{",
        f"  --background-primary: {tokens['canvas']} !important;",
        f"  --background-primary-alt: {tokens['surface1']} !important;",
        f"  --background-secondary: {tokens['surface1']} !important;",
        f"  --background-secondary-alt: {tokens['surface2']} !important;",
        f"  --background-modifier-border: {tokens['border']} !important;",
        f"  --background-modifier-form-field: {tokens['surface2']} !important;",
        "",
        "  /* Tokeny bazowe Obsidian v1.0+ */",
        f"  --color-base-00: {tokens['canvas']} !important;",
        f"  --color-base-10: {tokens['surface1']} !important;",
        f"  --color-base-20: {tokens['surface1']} !important;",
        f"  --color-base-25: {tokens['surface2']} !important;",
        f"  --color-base-30: {tokens['surface2']} !important;",
        f"  --color-base-35: {tokens['surface3']} !important;",
        f"  --color-base-40: {tokens['border']} !important;",
        f"  --color-base-50: {tokens['border']} !important;",
        "",
        f"  --text-normal: {tokens['text_primary']} !important;",
        f"  --text-muted: {tokens['text_secondary']} !important;",
        f"  --text-faint: {tokens['text_secondary']} !important;",
        f"  --text-accent: {tokens['accent']} !important;",
        f"  --text-accent-hover: {tokens['accent_secondary']} !important;",
        "",
        "  /* Rozszerzone tokeny akcentu i statusu LAB */",
        f"  --lab-accent-secondary: {tokens['accent_secondary']} !important;",
        f"  --lab-status-success: {tokens['status_success']} !important;",
        f"  --lab-status-warning: {tokens['status_warning']} !important;",
        f"  --lab-status-error: {tokens['status_error']} !important;",
        f"  --lab-status-info: {tokens['status_info']} !important;",
        "",
        f"  --h1-color: {tokens['text_primary']} !important;",
        f"  --h2-color: {tokens['text_primary']} !important;",
        f"  --h3-color: {tokens['text_primary']} !important;",
        f"  --h4-color: {tokens['text_primary']} !important;",
        f"  --h5-color: {tokens['text_primary']} !important;",
        f"  --h6-color: {tokens['text_primary']} !important;",
        f"  --inline-title-color: {tokens['text_primary']} !important;",
        "",
        f"  --interactive-accent: {tokens['accent']} !important;",
        f"  --interactive-accent-hover: {tokens['accent_secondary']} !important;",
        f"  --nav-item-color-active: {tokens['accent']} !important;",
        f"  --tab-text-color-active: {tokens['accent']} !important;",
        "}",
        "",
        f"{pfx_leaf} {{",
        f"  background-color: {tokens['canvas']} !important;",
        "}",
        "",
        f"{pfx_nav} {{",
        f"  background-color: {tokens['surface1']} !important;",
        "}",
        "",
        f"{pfx_head} {{",
        f"  color: {tokens['text_primary']} !important;",
        "}",
        "",
        f"{pfx_act} {{",
        f"  color: {tokens['accent']} !important;",
        "  font-weight: 600;",
        "}",
        "",
    ]


def generate_design_tokens_css(config: ConfigManager) -> str:
    """Generuje deterministyczny arkusz stylów CSS z tokenami motywu i pokoi."""
    pres = config.presentation
    preset_key = getattr(pres, "theme_preset", "tokyonight").strip().lower()
    light_key = getattr(pres, "theme_preset_light", "dawn").strip().lower()
    dark_key = getattr(pres, "theme_preset_dark", "tokyonight").strip().lower()
    theme_mode = getattr(pres, "theme_mode", "system").strip().lower()

    theme_light = get_theme_preset(light_key)
    theme_dark = get_theme_preset(dark_key)
    active_theme = get_theme_preset(preset_key)
    active_tokens = _resolve_theme_tokens(active_theme)
    print_tokens = _resolve_theme_tokens(theme_light)

    font_sans = pres.font_sans
    font_mono = pres.font_mono

    lines: List[str] = [
        "/* ==========================================================================",
        f"   {config.system.instance_name} (Framework PZW) — Dynamiczne Tokeny Design Systemu",
        f"   Tryb: {theme_mode.upper()} | Jasny: {theme_light['name']} ({light_key}) | Ciemny: {theme_dark['name']} ({dark_key})",
        "   Wygenerowano deterministycznie z: lab.config.toml",
        "   ========================================================================== */",
        "",
        ":root {",
        "  /* Typografia interfejsu */",
        f"  --lab-font-sans: {font_sans};",
        f"  --lab-font-mono: {font_mono};",
        "  --font-interface-theme: var(--lab-font-sans);",
        "  --font-text-theme: var(--lab-font-sans);",
        "  --font-monospace-theme: var(--lab-font-mono);",
        "",
        f"  /* Paleta powierzchniowa motywu aktywnego ({active_theme['name']}) */",
        f"  --lab-canvas: {active_tokens['canvas']};",
        f"  --lab-surface-1: {active_tokens['surface1']};",
        f"  --lab-surface-2: {active_tokens['surface2']};",
        f"  --lab-surface-3: {active_tokens['surface3']};",
        f"  --lab-border: {active_tokens['border']};",
        f"  --lab-text-primary: {active_tokens['text_primary']};",
        f"  --lab-text-secondary: {active_tokens['text_secondary']};",
        f"  --lab-accent: {active_tokens['accent']};",
        f"  --lab-accent-secondary: {active_tokens['accent_secondary']};",
        f"  --lab-status-success: {active_tokens['status_success']};",
        f"  --lab-status-warning: {active_tokens['status_warning']};",
        f"  --lab-status-error: {active_tokens['status_error']};",
        f"  --lab-status-info: {active_tokens['status_info']};",
        "",
        "  /* Kolory Pokoi LAB 3.0 (Prawo Rdzenia) */",
    ]

    for room in sorted(config.rooms.values(), key=lambda r: r.code):
        lines.append(f"  --lab-room-{room.code}-color: {room.color};")

    lines.extend([
        "}",
        "",
    ])

    if theme_mode == "light":
        lines.extend(_render_theme_block("all", theme_light))
    elif theme_mode == "dark":
        lines.extend(_render_theme_block("all", theme_dark))
    else:
        # Tryb systemowy ("system"): rozdzielne bloki dla trybu jasnego i ciemnego
        lines.append("/* 1. Motyw Jasny (Aktywowany automatycznie przez macOS / Obsidian theme-light) */")
        lines.extend(_render_theme_block("theme-light", theme_light))
        lines.append("/* 2. Motyw Ciemny (Aktywowany automatycznie przez macOS / Obsidian theme-dark) */")
        lines.extend(_render_theme_block("theme-dark", theme_dark))

    lines.extend([
        "/* 3. Kolory Pokoi LAB (Prawo Rdzenia - dynamiczne z konfiguracji) */",
    ])

    for room in sorted(config.rooms.values(), key=lambda r: r.code):
        lines.extend([
            f'.nav-folder-title[data-path^="{room.path}"] .nav-folder-title-content,',
            f'.nav-folder-title:not([data-path*="/"])[data-path^="{room.path}"] .nav-folder-title-content,',
            f'.nav-folder-title:not([data-path*="/"])[data-path^="{room.code} "] .nav-folder-title-content,',
            f'.nav-folder-title[data-path="{room.path}"] .nav-folder-title-content {{',
            f'  color: {room.color} !important;',
            '  font-weight: 600;',
            '}',
            f'.nav-folder-title:not([data-path*="/"])[data-path^="{room.path}"] .nav-folder-collapse-indicator,',
            f'.nav-folder-title:not([data-path*="/"])[data-path^="{room.code} "] .nav-folder-collapse-indicator,',
            f'.nav-folder-title[data-path="{room.path}"] .nav-folder-collapse-indicator {{',
            f'  color: {room.color} !important;',
            '}',
            '',
        ])

    lines.extend([
        "/* 4. Higiena Panelu Bocznego Obsidiana: Ukrycie plików i folderów technicznych (biała lista root) */",
        '.nav-folder:has(> .nav-folder-title[data-path="__pycache__"]),',
        '.nav-folder:has(> .nav-folder-title[data-path^="__pycache__"]),',
        '.nav-folder-title[data-path="__pycache__"],',
        '.nav-folder-title[data-path^="__pycache__"],',
        '.nav-folder-title[data-path="__pycache__"] + .nav-folder-children,',
        '.nav-folder-title[data-path^="__pycache__"] + .nav-folder-children,',
        '.nav-folder:has(> .nav-folder-title[data-path=".pytest_cache"]),',
        '.nav-folder-title[data-path=".pytest_cache"],',
        '.nav-folder-title[data-path=".pytest_cache"] + .nav-folder-children,',
        '.nav-files-container > div > .nav-file:has(> .nav-file-title:not([data-path="AGENTS.md"])),',
        '.nav-file:has(> .nav-file-title:not([data-path*="/"]):not([data-path="AGENTS.md"])),',
        '.nav-file-title:not([data-path*="/"]):not([data-path="AGENTS.md"]) {',
        "  display: none !important;",
        "}",
        "",
        "/* ==========================================================================",
        "   5. REGUŁY DRUKU I EKSPORTU DO PDF (@media print)",
        "   Gwarantuje perfekcyjną czystość i elegancję na papierze i w plikach PDF:",
        "   - Czyste tło, głęboka czerń tekstu (#0f172a / #1e293b)",
        "   - Tytuł H1 i H2 bez sztucznych belek i podkreśleń (styl czytnika Obsidiana)",
        "   - Karta cytatu/źródła pod tytułem z lewą belką akcentu i subtelnym tłem",
        "   - Delikatny separator hr (#e2e8f0)",
        "   - Równe wcięcia i pionowe odstępy dla list numerowanych (ol) i punktowanych (ul)",
        "   - Tabele w układzie zebra i czytelne callouty",
        "   - Ochrona przed łamaniem stron wewnątrz sekcji, tabel i diagramów",
        "   ========================================================================== */",
        "@media print {",
        "  :root,",
        "  body,",
        "  body.theme-dark,",
        "  body.theme-light,",
        "  body.theme-dark .workspace-leaf-content,",
        "  body.theme-dark .view-content,",
        "  body.theme-dark .markdown-source-view,",
        "  body.theme-dark .markdown-rendered,",
        "  body.theme-dark .cm-scroller,",
        "  body.theme-light .workspace-leaf-content,",
        "  body.theme-light .view-content,",
        "  body.theme-light .markdown-source-view,",
        "  body.theme-light .markdown-rendered,",
        "  body.theme-light .cm-scroller,",
        "  .theme-dark .workspace-leaf-content,",
        "  .theme-dark .view-content,",
        "  .theme-dark .markdown-rendered,",
        "  .theme-light .workspace-leaf-content,",
        "  .theme-light .view-content,",
        "  .theme-light .markdown-rendered,",
        "  .markdown-rendered,",
        "  .print {",
        "    --background-primary: #ffffff !important;",
        "    --background-primary-alt: #f8fafc !important;",
        "    --background-secondary: #f1f5f9 !important;",
        "    --text-normal: #0f172a !important;",
        "    --text-muted: #64748b !important;",
        f"    --text-accent: {active_tokens['accent']} !important;",
        f"    --lab-status-success: {print_tokens['status_success']} !important;",
        f"    --lab-status-warning: {print_tokens['status_warning']} !important;",
        f"    --lab-status-error: {print_tokens['status_error']} !important;",
        f"    --lab-status-info: {print_tokens['status_info']} !important;",
        "    --lab-print-callout-bg: #f8fafc;",
        "    --lab-print-callout-border: #cbd5e1;",
        "    background: #ffffff !important;",
        "    background-color: #ffffff !important;",
        "    color: #0f172a !important;",
        f"    font-family: {font_sans} !important;",
        "    font-size: 11pt !important;",
        "    line-height: 1.6 !important;",
        "  }",
        "",
        "  /* Wyłączenie ozdobników ekranowych */",
        "  .metadata-container,",
        "  .metadata-properties-heading,",
        "  .mod-header,",
        "  .workspace-ribbon,",
        "  .status-bar,",
        "  .side-dock-ribbon,",
        "  .view-header {",
        "    display: none !important;",
        "  }",
        "",
        "  /* Akapity i typografia podstawowa */",
        "  body.theme-dark p, body.theme-light p, .theme-dark p, .theme-light p, p {",
        "    color: #1e293b !important;",
        "    margin-top: 0.4em !important;",
        "    margin-bottom: 0.8em !important;",
        "    line-height: 1.6 !important;",
        "  }",
        "",
        "  /* Nagłówki dla druku - szlachetna typografia bez kresek pod spodem */",
        "  body.theme-dark .inline-title, body.theme-light .inline-title,",
        "  body.theme-dark .markdown-rendered h1, body.theme-light .markdown-rendered h1,",
        "  body.theme-dark .cm-header-1, body.theme-light .cm-header-1,",
        "  body.theme-dark h1, body.theme-light h1,",
        "  .inline-title, .markdown-rendered h1, .cm-header-1, h1 {",
        "    color: #0f172a !important;",
        "    font-size: 20pt !important;",
        "    font-weight: 800 !important;",
        "    border-bottom: none !important;",
        "    padding-bottom: 0 !important;",
        "    margin-top: 0.8em !important;",
        "    margin-bottom: 0.6em !important;",
        "    page-break-after: avoid !important;",
        "    break-after: avoid !important;",
        "  }",
        "",
        "  body.theme-dark .markdown-rendered h2, body.theme-light .markdown-rendered h2,",
        "  body.theme-dark .cm-header-2, body.theme-light .cm-header-2,",
        "  body.theme-dark h2, body.theme-light h2,",
        "  .markdown-rendered h2, .cm-header-2, h2 {",
        "    color: #0f172a !important;",
        "    font-size: 14.5pt !important;",
        "    font-weight: 700 !important;",
        "    border-bottom: none !important;",
        "    padding-bottom: 0 !important;",
        "    margin-top: 1.8em !important;",
        "    margin-bottom: 0.5em !important;",
        "    page-break-after: avoid !important;",
        "    break-after: avoid !important;",
        "  }",
        "",
        "  body.theme-dark .markdown-rendered h3, body.theme-light .markdown-rendered h3,",
        "  body.theme-dark .cm-header-3, body.theme-light .cm-header-3,",
        "  body.theme-dark h3, body.theme-light h3,",
        "  .markdown-rendered h3, .cm-header-3, h3 {",
        "    color: #1e293b !important;",
        "    font-size: 12pt !important;",
        "    font-weight: 700 !important;",
        "    margin-top: 1.4em !important;",
        "    margin-bottom: 0.4em !important;",
        "    page-break-after: avoid !important;",
        "    break-after: avoid !important;",
        "  }",
        "",
        "  body.theme-dark .markdown-rendered h4, body.theme-light .markdown-rendered h4,",
        "  body.theme-dark .cm-header-4, body.theme-light .cm-header-4,",
        "  body.theme-dark h4, body.theme-light h4,",
        "  .markdown-rendered h4, .cm-header-4, h4 {",
        "    color: #334155 !important;",
        "    font-size: 11pt !important;",
        "    font-weight: 600 !important;",
        "    page-break-after: avoid !important;",
        "    break-after: avoid !important;",
        "  }",
        "",
        "  /* Karta źródła / cytatu pod nagłówkiem (zgodna z widokiem Obsidiana) */",
        "  blockquote {",
        "    background-color: #f8fafc !important;",
        "    border: none !important;",
        f"    border-left: 4px solid {active_theme['accent']} !important;",
        "    border-radius: 4px !important;",
        "    padding: 10px 16px !important;",
        "    margin: 1.2em 0 !important;",
        "    color: #334155 !important;",
        "    font-style: normal !important;",
        "    page-break-inside: avoid !important;",
        "    break-inside: avoid !important;",
        "  }",
        "",
        "  blockquote p {",
        "    margin: 0.3em 0 !important;",
        "    color: #334155 !important;",
        "  }",
        "",
        "  /* Subtelny separator hr */",
        "  hr {",
        "    border: none !important;",
        "    border-top: 1px solid #e2e8f0 !important;",
        "    margin: 24px 0 !important;",
        "    height: 0 !important;",
        "  }",
        "",
        "  /* Listy numerowane i punktowane - równe wcięcia i pionowe odstępy */",
        "  ol, ul {",
        "    margin-top: 0.6em !important;",
        "    margin-bottom: 0.8em !important;",
        "    padding-left: 1.8em !important;",
        "  }",
        "",
        "  li {",
        "    margin-bottom: 0.6em !important;",
        "    line-height: 1.55 !important;",
        "    color: #1e293b !important;",
        "  }",
        "",
        "  li > p {",
        "    margin: 0 !important;",
        "  }",
        "",
        "  /* Callouty w druku */",
        "  .callout {",
        "    background-color: var(--lab-print-callout-bg) !important;",
        "    border: 1px solid var(--lab-print-callout-border) !important;",
        "    border-left: 4px solid var(--text-accent) !important;",
        "    border-radius: 6px !important;",
        "    padding: 10px 14px !important;",
        "    margin: 1.2em 0 !important;",
        "    page-break-inside: avoid !important;",
        "    break-inside: avoid !important;",
        "  }",
        "",
        '  .callout[data-callout="important"], .callout[data-callout="caution"] {',
        "    background-color: color-mix(in srgb, var(--lab-status-warning) 8%, #ffffff) !important;",
        "    border-left-color: var(--lab-status-warning) !important;",
        "  }",
        "",
        '  .callout[data-callout="warning"] {',
        "    background-color: color-mix(in srgb, var(--lab-status-error) 8%, #ffffff) !important;",
        "    border-left-color: var(--lab-status-error) !important;",
        "  }",
        "",
        '  .callout[data-callout="success"], .callout[data-callout="check"] {',
        "    background-color: color-mix(in srgb, var(--lab-status-success) 8%, #ffffff) !important;",
        "    border-left-color: var(--lab-status-success) !important;",
        "  }",
        "",
        '  .callout[data-callout="info"], .callout[data-callout="note"] {',
        "    background-color: color-mix(in srgb, var(--lab-status-info) 8%, #ffffff) !important;",
        "    border-left-color: var(--lab-status-info) !important;",
        "  }",
        "",
        "  .callout-title {",
        "    color: #0f172a !important;",
        "    font-weight: 700 !important;",
        "    font-size: 11pt !important;",
        "  }",
        "",
        "  .callout-content {",
        "    color: #1e293b !important;",
        "    font-size: 10.5pt !important;",
        "    line-height: 1.5 !important;",
        "  }",
        "",
        "  /* Tabele w druku - układ zebra i szary nagłówek */",
        "  table {",
        "    border-collapse: collapse !important;",
        "    width: 100% !important;",
        "    margin: 1.4em 0 !important;",
        "    page-break-inside: avoid !important;",
        "    break-inside: avoid !important;",
        "  }",
        "",
        "  th {",
        "    background-color: #f8fafc !important;",
        "    color: #0f172a !important;",
        "    font-weight: 700 !important;",
        "    border: 1px solid #cbd5e1 !important;",
        "    padding: 8px 12px !important;",
        "    text-align: left !important;",
        "  }",
        "",
        "  td {",
        "    border: 1px solid #e2e8f0 !important;",
        "    padding: 8px 12px !important;",
        "    color: #1e293b !important;",
        "    vertical-align: top !important;",
        "  }",
        "",
        "  tr:nth-child(even) td {",
        "    background-color: #f8fafc !important;",
        "  }",
        "",
        "  /* Kod i diagramy */",
        "  code {",
        f"    font-family: {font_mono} !important;",
        "    font-size: 9.5pt !important;",
        "    background-color: #f1f5f9 !important;",
        "    color: #0f172a !important;",
        "    padding: 2px 5px !important;",
        "    border-radius: 4px !important;",
        "    border: 1px solid #e2e8f0 !important;",
        "  }",
        "",
        "  pre, .code-block {",
        "    background-color: #0f172a !important;",
        "    color: #f8fafc !important;",
        "    padding: 10px 14px !important;",
        "    border-radius: 6px !important;",
        "    page-break-inside: avoid !important;",
        "    break-inside: avoid !important;",
        "  }",
        "",
        "  pre code, .code-block code {",
        "    background: transparent !important;",
        "    color: inherit !important;",
        "    border: none !important;",
        "    padding: 0 !important;",
        "  }",
        "",
        "  img, svg, .mermaid {",
        "    max-width: 100% !important;",
        "    height: auto !important;",
        "    page-break-inside: avoid !important;",
        "    break-inside: avoid !important;",
        "    filter: none !important;",
        "  }",
        "}",
        "",
    ])

    return "\n".join(lines)


# --- CLI Przełącznika Motywów (lab_core.themes) ---
def _resolve_themes_instance_name(
    vault_root: Optional[Path] = None,
    instance_name: Optional[str] = None,
) -> str:
    if instance_name and instance_name.strip():
        return instance_name.strip()
    try:
        from lab_core.config import ConfigManager
        from lab_core.env import find_vault_root

        v_root = Path(vault_root).resolve() if vault_root is not None else find_vault_root(Path(__file__).resolve())
        cfg_file = v_root / "lab.config.toml"
        if cfg_file.is_file():
            cfg = ConfigManager.load(config_path=cfg_file, vault_root=v_root)
            name = str(cfg.system.instance_name or "").strip()
            if name:
                return name
    except Exception:
        pass
    return "LAB"


def list_themes(
    vault_root: Optional[Path] = None,
    instance_name: Optional[str] = None,
) -> None:
    inst = _resolve_themes_instance_name(vault_root=vault_root, instance_name=instance_name)
    print("=" * 65)
    print(f"🎨 DOSTĘPNE MOTYWY DESIGN SYSTEMU {inst} (Framework PZW):")
    print("=" * 65)
    print("🌙 MOTYWY CIEMNE (DARK):")
    for key, data in THEME_PRESETS.items():
        if data.get("mode", "dark") == "dark" and key != "evergreen":
            print(f"  • {key:18} -> {data['name']:22} (Akcent: {data['accent']})")
    print("\n☀️ MOTYWY JASNE (LIGHT):")
    for key, data in THEME_PRESETS.items():
        if data.get("mode") == "light":
            print(f"  • {key:18} -> {data['name']:22} (Akcent: {data['accent']})")
    print("=" * 65)


VALID_THEME_MODES = {"system", "auto", "light", "dark"}


def set_theme(
    theme_key: Optional[str] = None,
    vault_root: Optional[Path] = None,
    mode: Optional[str] = None,
) -> int:
    normalized_mode: Optional[str] = None
    if mode is not None:
        raw_mode = mode.strip().lower()
        if raw_mode not in VALID_THEME_MODES:
            print(
                f"❌ Nieznany tryb motywu: '{mode}'. Dozwolone: system, auto, light, dark.",
                file=sys.stderr,
            )
            return 1
        normalized_mode = "system" if raw_mode == "auto" else raw_mode

    normalized_key = theme_key.strip().lower() if theme_key else None
    if not normalized_key and normalized_mode is None:
        print("❌ Wymagany identyfikator motywu lub tryb (--mode).", file=sys.stderr)
        list_themes()
        return 1

    theme_info: Optional[Dict[str, str]] = None
    if normalized_key is not None:
        if normalized_key not in THEME_PRESETS:
            print(f"❌ Nieznany motyw: '{normalized_key}'.", file=sys.stderr)
            list_themes()
            return 1
        theme_info = THEME_PRESETS[normalized_key]

    from lab_core.env import find_vault_root
    v_root = Path(vault_root).resolve() if vault_root else find_vault_root(Path(__file__).resolve().parent)
    config_file = v_root / "lab.config.toml"
    if not config_file.is_file():
        print(f"❌ Nie znaleziono pliku konfiguracji: {config_file}", file=sys.stderr)
        return 2

    import tomllib

    content = config_file.read_text(encoding="utf-8")
    try:
        parsed_cfg = tomllib.loads(content)
    except Exception:
        parsed_cfg = {}
    pres = parsed_cfg.get("presentation", {}) if isinstance(parsed_cfg, dict) else {}
    current_mode = str(pres.get("theme_mode", "")).strip().lower() if isinstance(pres, dict) else ""

    if theme_info is not None and normalized_key is not None:
        if re.search(r'theme_preset\s*=\s*"[^"]*"', content):
            content = re.sub(
                r'theme_preset\s*=\s*"[^"]*"',
                f'theme_preset = "{normalized_key}"',
                content,
            )
        preset_mode = "light" if theme_info.get("mode") == "light" else "dark"
        slot_name = "theme_preset_light" if preset_mode == "light" else "theme_preset_dark"
        if re.search(rf'{slot_name}\s*=\s*"[^"]*"', content):
            content = re.sub(rf'{slot_name}\s*=\s*"[^"]*"', f'{slot_name} = "{normalized_key}"', content)
        else:
            content = content.replace(
                f'theme_preset = "{normalized_key}"',
                f'theme_preset = "{normalized_key}"\n{slot_name} = "{normalized_key}"',
            )
        if normalized_mode is not None:
            target_mode = normalized_mode
        elif current_mode == "system":
            target_mode = "system"
        else:
            target_mode = preset_mode
    else:
        assert normalized_mode is not None
        target_mode = normalized_mode

    if re.search(r'theme_mode\s*=\s*"[^"]*"', content):
        content = re.sub(r'theme_mode\s*=\s*"[^"]*"', f'theme_mode = "{target_mode}"', content)
    elif normalized_key is not None:
        content = content.replace(
            f'theme_preset = "{normalized_key}"',
            f'theme_preset = "{normalized_key}"\ntheme_mode = "{target_mode}"',
        )
    elif "[presentation]" in content:
        content = content.replace(
            "[presentation]",
            f'[presentation]\ntheme_mode = "{target_mode}"',
            1,
        )
    else:
        content = content.rstrip() + f'\n\n[presentation]\ntheme_mode = "{target_mode}"\n'

    config_file.write_text(content, encoding="utf-8")

    from lab_core.config import ConfigManager
    config = ConfigManager.load(config_path=config_file, vault_root=v_root)
    css_content = generate_design_tokens_css(config)

    snippets_dir = v_root / ".obsidian" / "snippets"
    snippets_dir.mkdir(parents=True, exist_ok=True)
    css_file = snippets_dir / "lab-design-tokens.css"
    css_file.write_text(css_content, encoding="utf-8")

    appearance_file = v_root / ".obsidian" / "appearance.json"
    if appearance_file.is_file():
        try:
            app_data = json.loads(appearance_file.read_text(encoding="utf-8"))
        except Exception:
            app_data = {}
        if isinstance(app_data, dict):
            if target_mode == "system":
                app_data["theme"] = "system"
            elif target_mode == "light":
                app_data["theme"] = "moonstone"
            else:
                app_data["theme"] = "obsidian"

            if theme_info is not None:
                app_data["accentColor"] = theme_info["accent"]

            snippets = app_data.get("enabledCssSnippets")
            if not isinstance(snippets, list):
                snippets = []
            if "lab-design-tokens" not in snippets:
                snippets.append("lab-design-tokens")
            app_data["enabledCssSnippets"] = snippets
            appearance_file.write_text(
                json.dumps(app_data, indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )

    if target_mode == "system" and theme_info is None:
        print(
            f"✅ Aktywowano tryb motywu 🔄 'system' "
            f"(jasny: {config.presentation.theme_preset_light}, ciemny: {config.presentation.theme_preset_dark})."
        )
    elif target_mode == "system" and theme_info is not None:
        mode_icon = "☀️" if theme_info.get("mode") == "light" else "🌙"
        print(f"✅ Ustawiono motyw {mode_icon} '{theme_info['name']}' ({normalized_key}) w trybie 'system'.")
    elif theme_info is not None:
        mode_icon = "☀️" if theme_info.get("mode") == "light" else "🌙"
        print(f"✅ Aktywowano motyw {mode_icon} '{theme_info['name']}' ({normalized_key}).")
    else:
        mode_icon = "☀️" if target_mode == "light" else "🌙"
        print(f"✅ Aktywowano tryb motywu {mode_icon} '{target_mode}'.")
    print(f"   • Zapisano konfigurację: {config_file.relative_to(v_root)}")
    print(f"   • Zaktualizowano tokeny CSS: {css_file.relative_to(v_root)}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Dynamiczny Przełącznik Motywów UI dla LAB (Design Tokens CSS)."
    )
    parser.add_argument("theme", nargs="?", help="Identyfikator motywu (np. dawn, tokyonight)")
    parser.add_argument(
        "--mode",
        choices=["system", "auto", "light", "dark"],
        help="Tryb motywu: system/auto (zgodny z macOS), light lub dark",
    )
    parser.add_argument("--list", action="store_true", help="Wyświetla listę wszystkich dostępnych motywów")
    parser.add_argument("--vault-root", type=Path, help="Opcjonalna ścieżka do skarbca LAB")
    args = parser.parse_args()

    if args.list or (not args.theme and not args.mode):
        list_themes(vault_root=args.vault_root)
        return 0

    return set_theme(args.theme, vault_root=args.vault_root, mode=args.mode)


def build_visual_configurator(
    vault_root: Path,
    output_path: Optional[Path] = None,
) -> Path:
    """Generuje interaktywny Konfigurator Wizualny HTML dla danej instancji LAB."""
    from lab_core.config import ConfigManager

    v_root = Path(vault_root).resolve()
    config = ConfigManager.load(config_path=v_root / "lab.config.toml", vault_root=v_root)
    instance_name = config.system.instance_name or "LAB"
    safe_instance = re.sub(r"[^A-Za-z0-9._-]+", "_", instance_name).strip("_") or "LAB"

    db_room = config.get_room_by_role("sqlite-relational")
    ai_room = config.get_room_by_role("governance-and-engine")
    cli_script_path = f"{ai_room.path}/Skrypty/lab_core/themes.py"

    rooms_payload = [
        {
            "id": room.id,
            "code": room.code,
            "name": room.name,
            "path": room.path,
            "color": room.color,
            "role": room.role,
            "policy": room.policy,
        }
        for room in sorted(config.rooms.values(), key=lambda r: r.code)
    ]
    theme_cmd_names = {
        key: f"Shell commands: {instance_name}: Motyw {data['name']} ({'Jasny' if data.get('mode') == 'light' else 'Ciemny'})"
        for key, data in THEME_PRESETS.items()
    }
    active_theme = config.presentation.theme_preset
    if active_theme not in THEME_PRESETS:
        active_theme = next(iter(THEME_PRESETS))

    active_light_key = getattr(config.presentation, "theme_preset_light", "dawn").strip().lower()
    if active_light_key not in THEME_PRESETS or THEME_PRESETS[active_light_key].get("mode") != "light":
        active_light_key = next((k for k, v in THEME_PRESETS.items() if v.get("mode") == "light"), active_theme)

    active_dark_key = getattr(config.presentation, "theme_preset_dark", "tokyonight").strip().lower()
    if active_dark_key not in THEME_PRESETS or THEME_PRESETS[active_dark_key].get("mode") != "dark":
        active_dark_key = next((k for k, v in THEME_PRESETS.items() if v.get("mode") == "dark"), active_theme)

    raw_mode = getattr(config.presentation, "theme_mode", "system").strip().lower()
    if raw_mode == "auto":
        raw_mode = "system"
    theme_mode = raw_mode if raw_mode in ("system", "light", "dark") else "system"

    template = """<!DOCTYPE html>
<html lang="pl">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>__INSTANCE_NAME_HTML__ — Konfigurator Wizualny Stylów i Motywów</title>
  <style>
    :root {
      --canvas: #191724; --surface-1: #1f1d2e; --surface-2: #26233a; --surface-3: #403d52;
      --border: #26233a; --text-primary: #e0def4; --text-secondary: #908caa; --text-muted: #6e6a86;
      --accent: #eb6f92; --accent-hover: #f6c177;
      --font-display: -apple-system, BlinkMacSystemFont, 'SF Pro Display', sans-serif;
      --font-body: -apple-system, BlinkMacSystemFont, 'SF Pro Text', sans-serif;
      --font-mono: ui-monospace, 'SF Mono', Menlo, monospace;
    }
    * { box-sizing: border-box; margin: 0; padding: 0; }
    body { background: var(--canvas); color: var(--text-primary); font-family: var(--font-body); line-height: 1.5; padding: 32px 24px; min-height: 100vh; transition: background-color 0.2s ease, color 0.2s ease; }
    .container { max-width: 1320px; margin: 0 auto; }
    header { display: flex; justify-content: space-between; align-items: center; padding-bottom: 24px; border-bottom: 1px solid var(--border); margin-bottom: 32px; flex-wrap: wrap; gap: 16px; }
    .brand-title { font-family: var(--font-display); font-size: 26px; font-weight: 800; letter-spacing: -0.02em; display: flex; align-items: center; gap: 12px; }
    .brand-badge { font-size: 11px; font-weight: 700; letter-spacing: 0.08em; padding: 3px 10px; border-radius: 999px; background: var(--accent); color: #fff; text-transform: uppercase; }
    .brand-sub { font-size: 13.5px; color: var(--text-secondary); margin-top: 4px; }
    .header-actions { display: flex; gap: 12px; align-items: center; flex-wrap: wrap; }
    .btn { font-family: var(--font-body); font-size: 13px; font-weight: 600; padding: 9px 18px; border-radius: 8px; border: 1px solid var(--border); cursor: pointer; display: inline-flex; align-items: center; gap: 8px; transition: all 0.15s ease; background: var(--surface-1); color: var(--text-primary); }
    .btn:hover { background: var(--surface-2); border-color: var(--text-muted); }
    .btn-primary { background: var(--accent); border-color: var(--accent); color: #fff; }
    .btn-primary:hover { background: var(--accent-hover); border-color: var(--accent-hover); color: #111; }
    .layout { display: grid; grid-template-columns: 420px 1fr; gap: 32px; }
    @media (max-width: 1100px) { .layout { grid-template-columns: 1fr; } }
    .preview-card { background: var(--surface-1); border: 1px solid var(--border); border-radius: 12px; padding: 24px; position: sticky; top: 24px; display: flex; flex-direction: column; gap: 18px; }
    .preview-header { display: flex; justify-content: space-between; align-items: center; }
    .preview-title { font-size: 12px; font-weight: 700; text-transform: uppercase; letter-spacing: 0.08em; color: var(--text-secondary); }
    .pill { font-size: 11.5px; font-weight: 600; padding: 3px 10px; border-radius: 6px; background: var(--surface-2); color: var(--accent); }
    .rooms-list { display: flex; flex-direction: column; gap: 8px; }
    .room-item { display: flex; justify-content: space-between; align-items: center; padding: 8px 12px; border-radius: 8px; background: var(--canvas); border: 1px solid var(--border); border-left-width: 4px; }
    .room-meta { display: flex; align-items: center; gap: 10px; }
    .room-code { font-family: var(--font-mono); font-size: 11px; color: var(--text-muted); }
    .room-name { font-size: 13px; font-weight: 600; }
    .room-badge { font-family: var(--font-mono); font-size: 11px; padding: 2px 7px; border-radius: 4px; }
    .note-mockup { background: var(--canvas); border: 1px solid var(--border); border-radius: 10px; overflow: hidden; }
    .note-mockup-header { background: var(--surface-2); padding: 8px 12px; display: flex; align-items: center; gap: 10px; border-bottom: 1px solid var(--border); }
    .note-mockup-title { font-family: var(--font-mono); font-size: 11.5px; color: var(--text-secondary); }
    .note-mockup-content { padding: 14px; font-size: 12.5px; display: flex; flex-direction: column; gap: 10px; }
    .mockup-h1 { font-size: 16px; font-weight: 700; color: var(--text-primary); }
    .mockup-link { color: var(--accent); text-decoration: none; font-weight: 600; }
    .mockup-code { background: var(--surface-2); padding: 8px 10px; border-radius: 6px; font-family: var(--font-mono); font-size: 11.5px; }
    .filter-bar { display: flex; justify-content: space-between; align-items: center; margin-bottom: 16px; flex-wrap: wrap; gap: 12px; }
    .mode-bar { display: flex; justify-content: space-between; align-items: center; margin-bottom: 16px; padding: 12px 16px; background: var(--surface-1); border: 1px solid var(--border); border-radius: 10px; flex-wrap: wrap; gap: 12px; }
    .pair-indicator { font-size: 13px; color: var(--text-secondary); display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
    .pair-indicator strong { color: var(--text-primary); }
    .tabs { display: flex; gap: 8px; }
    .tab-btn, .mode-btn { background: var(--surface-1); color: var(--text-secondary); border: 1px solid var(--border); padding: 7px 14px; border-radius: 8px; cursor: pointer; font-size: 13px; font-weight: 600; }
    .tab-btn.active, .mode-btn.active { background: var(--accent); color: #fff; border-color: var(--accent); }
    .themes-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(240px, 1fr)); gap: 16px; }
    .theme-card { background: var(--surface-1); border: 2px solid var(--border); border-radius: 12px; padding: 16px; cursor: pointer; transition: transform 0.12s ease, border-color 0.12s ease; }
    .theme-card:hover { transform: translateY(-2px); border-color: var(--text-muted); }
    .theme-card.active { border-color: var(--accent); }
    .card-head { display: flex; justify-content: space-between; align-items: baseline; margin-bottom: 12px; }
    .theme-title { font-weight: 700; font-size: 15px; }
    .theme-id { font-family: var(--font-mono); font-size: 11px; color: var(--text-muted); }
    .palette-swatches { display: grid; grid-template-columns: repeat(6, 1fr); gap: 6px; margin-bottom: 12px; }
    .swatch { height: 24px; border-radius: 5px; border: 1px solid rgba(255,255,255,0.1); }
    .card-footer { display: flex; justify-content: space-between; align-items: center; font-size: 12px; color: var(--text-secondary); }
    #toast { position: fixed; bottom: 24px; right: 24px; background: var(--surface-2); color: var(--text-primary); border: 1px solid var(--accent); padding: 12px 18px; border-radius: 8px; font-size: 13px; font-weight: 600; opacity: 0; pointer-events: none; transition: opacity 0.2s ease; }
    #toast.show { opacity: 1; }
  </style>
</head>
<body>
  <div class="container">
    <header>
      <div>
        <div class="brand-title">__INSTANCE_NAME_HTML__ <span class="brand-badge">Wizualny Konfigurator</span></div>
        <div class="brand-sub">Wybierz paletę kolorystyczną i zastosuj ją bezpośrednio w Obsidianie lub przez CLI.</div>
      </div>
      <div class="header-actions">
        <button class="btn btn-primary" onclick="applyToObsidian()">⚡ Aktywuj w Obsidianie (<span id="btnApplyTheme"></span>)</button>
        <button class="btn" onclick="saveDirectlyToFile()">💾 Zapisz CSS</button>
        <button class="btn" onclick="copyCssToClipboard()">📋 Kopiuj CSS</button>
        <button class="btn" onclick="copyCliCommand()">⌘ Kopiuj CLI (<span id="btnCliTheme"></span>)</button>
      </div>
    </header>
    <div class="layout">
      <aside>
        <div class="preview-card">
          <div class="preview-header">
            <div class="preview-title">Podgląd Instancji __INSTANCE_NAME_HTML__</div>
            <span class="pill" id="activeThemePill"></span>
          </div>
          <div class="rooms-list" id="roomsContainer"></div>
          <div class="note-mockup">
            <div class="note-mockup-header"><span class="note-mockup-title">Notatka Dzienna.md</span></div>
            <div class="note-mockup-content">
              <h1 class="mockup-h1">Warsztat Pracy</h1>
              <p>Podgląd aktywnych odsyłaczy <a href="#" class="mockup-link">[[Warsztat]]</a> oraz spójności kontrastu.</p>
              <div class="mockup-code"><code>theme: <span id="mockupCodeTheme"></span></code></div>
            </div>
          </div>
        </div>
      </aside>
      <main>
        <div class="mode-bar">
          <div class="tabs">
            <button class="mode-btn" data-mode="system" onclick="setThemeMode('system')">🔄 System (Auto)</button>
            <button class="mode-btn" data-mode="light" onclick="setThemeMode('light')">☀️ Jasny</button>
            <button class="mode-btn" data-mode="dark" onclick="setThemeMode('dark')">🌙 Ciemny</button>
          </div>
          <div class="pair-indicator">
            <span>☀️ Jasny: <strong id="pairLightLabel"></strong></span>
            <span>|</span>
            <span>🌙 Ciemny: <strong id="pairDarkLabel"></strong></span>
          </div>
        </div>
        <div class="filter-bar">
          <div class="tabs">
            <button class="tab-btn active" onclick="filterThemes('all', this)">Wszystkie (<span id="countAll">0</span>)</button>
            <button class="tab-btn" onclick="filterThemes('dark', this)">🌙 Ciemne (<span id="countDark">0</span>)</button>
            <button class="tab-btn" onclick="filterThemes('light', this)">☀️ Jasne (<span id="countLight">0</span>)</button>
          </div>
          <div>Podgląd motywu: <strong id="activeThemeNameLabel"></strong></div>
        </div>
        <div class="themes-grid" id="themesGrid"></div>
      </main>
    </div>
  </div>
  <div id="toast">Powiadomienie</div>
  <script>
    const ROOMS = __ROOMS_JSON__;
    const THEMES = __THEMES_JSON__;
    const THEME_COMMAND_NAMES = __THEME_CMD_JSON__;
    const VAULT_NAME = __VAULT_NAME_JSON__;
    const CLI_SCRIPT_PATH = __CLI_SCRIPT_JSON__;
    let currentThemeKey = __ACTIVE_THEME_JSON__;
    let themeMode = __THEME_MODE_JSON__;
    let activeLightKey = __ACTIVE_LIGHT_JSON__;
    let activeDarkKey = __ACTIVE_DARK_JSON__;
    let currentFilter = 'all';

    function renderRooms() {
      const container = document.getElementById('roomsContainer');
      container.innerHTML = '';
      ROOMS.forEach(room => {
        const el = document.createElement('div');
        el.className = 'room-item';
        el.style.borderLeftColor = room.color;
        el.innerHTML = `<div class="room-meta"><span class="room-code">${room.code}</span><span class="room-name" style="color:${room.color}">${room.name}</span></div><span class="room-badge" style="background:${room.color}22;color:${room.color}">${room.color}</span>`;
        container.appendChild(el);
      });
    }

    function updateModeUI() {
      document.querySelectorAll('.mode-btn').forEach(b => {
        b.classList.toggle('active', b.dataset.mode === themeMode);
      });
      const lightTheme = THEMES[activeLightKey];
      const darkTheme = THEMES[activeDarkKey];
      document.getElementById('pairLightLabel').textContent = lightTheme ? `${lightTheme.name} (${activeLightKey})` : activeLightKey;
      document.getElementById('pairDarkLabel').textContent = darkTheme ? `${darkTheme.name} (${activeDarkKey})` : activeDarkKey;
      document.getElementById('btnCliTheme').textContent = `${currentThemeKey} --mode ${themeMode}`;
    }

    function setThemeMode(mode) {
      if (!['system', 'light', 'dark'].includes(mode)) return;
      themeMode = mode;
      if (mode === 'light' && THEMES[activeLightKey]) {
        selectTheme(activeLightKey);
        return;
      }
      if (mode === 'dark' && THEMES[activeDarkKey]) {
        selectTheme(activeDarkKey);
        return;
      }
      updateModeUI();
      renderThemeCards(currentFilter);
      showToast('Tryb motywu: System (Auto)');
    }

    function renderThemeCards(filter = 'all') {
      const grid = document.getElementById('themesGrid');
      grid.innerHTML = '';
      let darkCount = 0, lightCount = 0;
      Object.entries(THEMES).forEach(([key, t]) => {
        const mode = t.mode || 'dark';
        if (mode === 'dark') darkCount++; else lightCount++;
        if (filter !== 'all' && mode !== filter) return;
        const isPairMember = themeMode === 'system' && (key === activeLightKey || key === activeDarkKey);
        const isActive = key === currentThemeKey || isPairMember;
        const card = document.createElement('div');
        card.className = 'theme-card' + (isActive ? ' active' : '');
        card.onclick = () => selectTheme(key);
        card.innerHTML = `<div class="card-head"><div class="theme-title">${t.name}</div><div class="theme-id">${key}</div></div><div class="palette-swatches"><div class="swatch" style="background:${t.canvas}"></div><div class="swatch" style="background:${t.surface1}"></div><div class="swatch" style="background:${t.surface2}"></div><div class="swatch" style="background:${t.text_primary}"></div><div class="swatch" style="background:${t.accent}"></div><div class="swatch" style="background:${t.accent_secondary || t.accent}"></div></div><div class="card-footer"><span>${mode === 'dark' ? '🌙 Ciemny' : '☀️ Jasny'}</span><span style="font-family:var(--font-mono);font-weight:600;color:${t.accent}">${t.accent}</span></div>`;
        grid.appendChild(card);
      });
      document.getElementById('countAll').textContent = Object.keys(THEMES).length;
      document.getElementById('countDark').textContent = darkCount;
      document.getElementById('countLight').textContent = lightCount;
    }

    function selectTheme(key) {
      if (!THEMES[key]) return;
      currentThemeKey = key;
      const t = THEMES[key];
      if ((t.mode || 'dark') === 'light') {
        activeLightKey = key;
      } else {
        activeDarkKey = key;
      }
      document.documentElement.style.setProperty('--canvas', t.canvas);
      document.documentElement.style.setProperty('--surface-1', t.surface1);
      document.documentElement.style.setProperty('--surface-2', t.surface2);
      document.documentElement.style.setProperty('--surface-3', t.surface3);
      document.documentElement.style.setProperty('--border', t.border);
      document.documentElement.style.setProperty('--text-primary', t.text_primary);
      document.documentElement.style.setProperty('--text-secondary', t.text_secondary);
      document.documentElement.style.setProperty('--accent', t.accent);
      document.documentElement.style.setProperty('--accent-hover', t.accent_secondary || t.accent);
      document.getElementById('activeThemePill').textContent = `${t.name} (${t.mode === 'light' ? 'Light' : 'Dark'})`;
      document.getElementById('activeThemeNameLabel').textContent = t.name;
      document.getElementById('btnApplyTheme').textContent = key;
      document.getElementById('mockupCodeTheme').textContent = key;
      updateModeUI();
      renderThemeCards(currentFilter);
      showToast(`Wybrano styl: ${t.name}`);
    }

    function filterThemes(filter, btn) {
      currentFilter = filter;
      document.querySelectorAll('.tab-btn').forEach(b => b.classList.remove('active'));
      btn.classList.add('active');
      renderThemeCards(filter);
    }

    function resolveThemeTokens(t) {
      const mode = t.mode === 'light' ? 'light' : 'dark';
      return {
        mode,
        accentSec: t.accent_secondary || t.accent,
        sSuccess: t.status_success || (mode === 'light' ? '#15803d' : '#4ade80'),
        sWarning: t.status_warning || (mode === 'light' ? '#b45309' : '#fbbf24'),
        sError: t.status_error || (mode === 'light' ? '#b91c1c' : '#f87171'),
        sInfo: t.status_info || (mode === 'light' ? '#1d4ed8' : '#60a5fa'),
      };
    }

    function renderThemeCssBlock(selector, t) {
      const tk = resolveThemeTokens(t);
      return `${selector} {\\n  --background-primary: ${t.canvas} !important;\\n  --background-secondary: ${t.surface1} !important;\\n  --text-normal: ${t.text_primary} !important;\\n  --text-muted: ${t.text_secondary} !important;\\n  --interactive-accent: ${t.accent} !important;\\n  --interactive-accent-hover: ${tk.accentSec} !important;\\n  --lab-accent-secondary: ${tk.accentSec} !important;\\n  --lab-status-success: ${tk.sSuccess} !important;\\n  --lab-status-warning: ${tk.sWarning} !important;\\n  --lab-status-error: ${tk.sError} !important;\\n  --lab-status-info: ${tk.sInfo} !important;\\n}\\n`;
    }

    function generateCssTokens() {
      const t = THEMES[currentThemeKey];
      const tk = resolveThemeTokens(t);
      let css = `/* ${VAULT_NAME} — Dynamiczne Tokeny Design Systemu (${t.name} / ${themeMode.toUpperCase()}) */\\n:root {\\n  --lab-canvas: ${t.canvas};\\n  --lab-surface-1: ${t.surface1};\\n  --lab-surface-2: ${t.surface2};\\n  --lab-surface-3: ${t.surface3};\\n  --lab-border: ${t.border};\\n  --lab-text-primary: ${t.text_primary};\\n  --lab-text-secondary: ${t.text_secondary};\\n  --lab-accent: ${t.accent};\\n  --lab-accent-secondary: ${tk.accentSec};\\n  --lab-status-success: ${tk.sSuccess};\\n  --lab-status-warning: ${tk.sWarning};\\n  --lab-status-error: ${tk.sError};\\n  --lab-status-info: ${tk.sInfo};\\n}\\n`;
      if (themeMode === 'system') {
        const lightT = THEMES[activeLightKey] || t;
        const darkT = THEMES[activeDarkKey] || t;
        css += renderThemeCssBlock('body.theme-light, .theme-light', lightT);
        css += renderThemeCssBlock('body.theme-dark, .theme-dark', darkT);
      } else {
        const targetT = themeMode === 'light' ? (THEMES[activeLightKey] || t) : (THEMES[activeDarkKey] || t);
        css += renderThemeCssBlock('body, body.theme-light, body.theme-dark', targetT);
      }
      ROOMS.forEach(r => {
        css += `.nav-folder-title[data-path="${r.path}"] .nav-folder-title-content, .nav-folder-title:not([data-path*="/"])[data-path^="${r.code} "] .nav-folder-title-content { color: ${r.color} !important; font-weight: 600; }\\n`;
      });
      return css;
    }

    function applyToObsidian() {
      const cmdId = `obsidian-shellcommands:shell-command-lab-theme-${currentThemeKey}`;
      const cmdName = THEME_COMMAND_NAMES[currentThemeKey] || '';
      const uri = `obsidian://advanced-uri?vault=${encodeURIComponent(VAULT_NAME)}&commandid=${encodeURIComponent(cmdId)}&commandname=${encodeURIComponent(cmdName)}`;
      const link = document.createElement('a');
      link.href = uri;
      document.body.appendChild(link);
      link.click();
      document.body.removeChild(link);
      showToast(`🚀 Przełączam w Obsidianie (${VAULT_NAME}) na: ${THEMES[currentThemeKey].name}...`);
    }

    async function saveDirectlyToFile() {
      const css = generateCssTokens();
      if ('showSaveFilePicker' in window) {
        try {
          const handle = await window.showSaveFilePicker({ suggestedName: 'lab-design-tokens.css', types: [{ description: 'CSS', accept: { 'text/css': ['.css'] } }] });
          const writable = await handle.createWritable();
          await writable.write(css);
          await writable.close();
          showToast('✓ Zapisano lab-design-tokens.css!');
        } catch (err) {
          if (err.name !== 'AbortError') copyCssToClipboard();
        }
      } else {
        copyCssToClipboard();
      }
    }

    function copyCssToClipboard() {
      navigator.clipboard.writeText(generateCssTokens()).then(() => showToast('✓ Kod CSS skopiowany do schowka!'));
    }

    function copyCliCommand() {
      const cmd = `python3 "${CLI_SCRIPT_PATH}" ${currentThemeKey} --mode ${themeMode}`;
      navigator.clipboard.writeText(cmd).then(() => showToast(`✓ Skopiowano do schowka: ${cmd}`));
    }

    function showToast(msg) {
      const t = document.getElementById('toast');
      t.textContent = msg;
      t.classList.add('show');
      setTimeout(() => t.classList.remove('show'), 2600);
    }

    renderRooms();
    renderThemeCards();
    selectTheme(currentThemeKey);
  </script>
</body>
</html>
"""
    import html as _html

    html_content = (
        template
        .replace("__INSTANCE_NAME_HTML__", _html.escape(instance_name))
        .replace("__ROOMS_JSON__", json.dumps(rooms_payload, indent=2, ensure_ascii=False))
        .replace("__THEMES_JSON__", json.dumps(THEME_PRESETS, indent=2, ensure_ascii=False))
        .replace("__THEME_CMD_JSON__", json.dumps(theme_cmd_names, ensure_ascii=False))
        .replace("__VAULT_NAME_JSON__", json.dumps(instance_name, ensure_ascii=False))
        .replace("__CLI_SCRIPT_JSON__", json.dumps(cli_script_path, ensure_ascii=False))
        .replace("__ACTIVE_THEME_JSON__", json.dumps(active_theme, ensure_ascii=False))
        .replace("__THEME_MODE_JSON__", json.dumps(theme_mode, ensure_ascii=False))
        .replace("__ACTIVE_LIGHT_JSON__", json.dumps(active_light_key, ensure_ascii=False))
        .replace("__ACTIVE_DARK_JSON__", json.dumps(active_dark_key, ensure_ascii=False))
    )

    target_path = (
        Path(output_path)
        if output_path is not None
        else v_root / db_room.path / "Dashboards" / f"Konfigurator_Wizualny_{safe_instance}.html"
    )
    target_path.parent.mkdir(parents=True, exist_ok=True)
    target_path.write_text(html_content, encoding="utf-8")
    return target_path


if __name__ == "__main__":
    sys.dont_write_bytecode = True
    _scripts_dir = Path(__file__).resolve().parent.parent
    if str(_scripts_dir) not in sys.path:
        sys.path.insert(0, str(_scripts_dir))
    sys.exit(main())
