"""Qt palette, generated from ojee-ui2.css.

The desktop app and the console are the same product, so they must not
drift. The palette is not typed in: it is parsed out of the vendored
ojee-ui2.css (ojee-ui v2, the monochrome "instrument panel" system the console
moved to) at import, so a token change in the design system reaches this app
the next time ojee-ui2.css is synced.

v2 in one line: a black field, white figures, grey legends, and colour only
for state (ok / warn / err). The accent is white. Nothing glows, nothing has a
radius, and there is one face, Geist Mono.

The fallback exists so a missing or malformed stylesheet degrades to the
correct-looking app rather than crashing on launch. It is the same values;
`python3 theme.py` checks it against the CSS.
"""

from __future__ import annotations

import re
from pathlib import Path

CSS = Path(__file__).with_name("ojee-ui2.css")

# App name -> ojee-ui token. The old names are kept so the stylesheet strings
# through the UI keep working; only where the colours COME FROM changes.
TOKEN_MAP = {
    "BG":           "--bg",
    "CARD":         "--bg-2",        # v2 "lift": modals, menus, tooltips
    "TEXT":         "--ink",
    "TEXT_DIM":     "--ink-2",
    "TEXT_MUTED":   "--dim",
    "ACCENT":       "--accent",
    "BTN_ACT":      "--accent",
    "BTN_ACT_T":    "--on-accent",
    "CORE_LO":      "--cell-0",
    "CORE_MED":     "--cell-1",
    "CORE_HI":      "--cell-2",
    "CORE_MAX":     "--cell-3",
    "CELL_0_INK":   "--cell-0-ink",
    "CELL_INK":     "--cell-ink",
    "CELL_HOT_INK": "--cell-hot-ink",
    "OK":           "--ok",
    "WARN":         "--warn",
    "ERR":          "--err",
    "LINE":         "--line-2",      # decorative hairline: panel edges
    "BORDER":       "--line-strong", # every control boundary
    "LINE_HOVER":   "--line-hover",
    "GR_GRID":      "--line-strong",
    "GR_TEXT":      "--dim",
    **{f"CHART_{i}": f"--chart-{i}" for i in range(1, 9)},
}

FALLBACK = dict(
    BG="#000000", CARD="#0a0a0a",
    TEXT="#ffffff", TEXT_DIM="#b3b3b3", TEXT_MUTED="#8a8a8a",
    ACCENT="#ffffff", BTN_ACT="#ffffff", BTN_ACT_T="#000000",
    CORE_LO="#141414", CORE_MED="#2e2e2e", CORE_HI="#5c5c5c",
    CORE_MAX="#ffffff",
    CELL_0_INK="#8a8a8a", CELL_INK="#ffffff", CELL_HOT_INK="#000000",
    OK="#5fc26e", WARN="#d1a03a", ERR="#e05555",
    LINE="#1c1c1c", BORDER="#6a6a6a", LINE_HOVER="#9a9a9a",
    GR_GRID="#6a6a6a", GR_TEXT="#8a8a8a",
    CHART_1="#ffffff", CHART_2="#d4d4d4", CHART_3="#b0b0b0",
    CHART_4="#909090", CHART_5="#757575", CHART_6="#5e5e5e",
    CHART_7="#4a4a4a", CHART_8="#3a3a3a",
)

# Tokens that stay TRANSLUCENT. Qt stylesheets take rgba(), and these are
# washes meant to sit over whatever is under them.
ALPHA_MAP = {
    "PANEL_A":    "--panel",
    "TINT2_A":    "--tint-2",
    "TINT3_A":    "--tint-3",
    "ACCENT03_A": "--accent-03",
    "ACCENT08_A": "--accent-08",
    "ERR_LINE_A": "--err-line",
    "ERR_WASH_A": "--err-wash",
}

ALPHA_FALLBACK = dict(
    PANEL_A="rgba(255, 255, 255, 8)",
    TINT2_A="rgba(255, 255, 255, 13)",
    TINT3_A="rgba(255, 255, 255, 31)",
    ACCENT03_A="rgba(255, 255, 255, 8)",
    ACCENT08_A="rgba(255, 255, 255, 20)",
    ERR_LINE_A="rgba(224, 85, 85, 140)",
    ERR_WASH_A="rgba(224, 85, 85, 26)",
)


def _parse_tokens(text: str) -> dict[str, str]:
    """Pull `--name: value;` out of the first :root block."""
    block = re.search(r":root\s*\{(.*?)\n\}", text, re.S)
    if not block:
        return {}
    return {m.group(1): m.group(2).strip()
            for m in re.finditer(r"(--[\w-]+)\s*:\s*([^;]+);", block.group(1))}


def _resolve(tokens: dict[str, str], raw: str) -> str:
    """Follow `var(--x)` indirection (--cell-3 is var(--accent))."""
    for _ in range(4):
        ref = re.match(r"var\((--[\w-]+)\)", raw.strip())
        if not ref:
            break
        raw = tokens.get(ref.group(1), raw)
    return raw


def _rgb(value: str) -> tuple[int, int, int] | None:
    value = value.strip()
    if value.startswith("#") and len(value) == 7:
        return tuple(int(value[i:i + 2], 16) for i in (1, 3, 5))
    m = re.match(r"rgba?\(([^)]+)\)", value)
    if m:
        parts = [p.strip() for p in re.split(r"[,\s/]+", m.group(1)) if p.strip()]
        if len(parts) >= 3:
            return tuple(int(float(p)) for p in parts[:3])
    return None


def _alpha(value: str) -> float:
    m = re.match(r"rgba\(([^)]+)\)", value.strip())
    if not m:
        return 1.0
    parts = [p.strip() for p in re.split(r"[,\s/]+", m.group(1)) if p.strip()]
    return float(parts[3]) if len(parts) > 3 else 1.0


def _over(fg: tuple[int, int, int], alpha: float,
          bg: tuple[int, int, int]) -> str:
    """Composite a translucent token onto a background, for the few places
    that need a flat colour (QPainter fills, a pen)."""
    r, g, b = (round(f * alpha + k * (1 - alpha)) for f, k in zip(fg, bg))
    return f"#{r:02x}{g:02x}{b:02x}"


def _qt_rgba(value: str) -> str | None:
    """CSS rgba() with 0..1 alpha -> Qt rgba() with 0..255 alpha.

    `transparent` is a real value in v2 (every glow token is transparent so
    v1 rules render nothing), so it must parse rather than fall back.
    """
    if value.strip() == "transparent":
        return "rgba(0, 0, 0, 0)"
    rgb = _rgb(value)
    if not rgb:
        return None
    a = round(_alpha(value) * 255)
    return f"rgba({rgb[0]}, {rgb[1]}, {rgb[2]}, {a})"


def load_theme() -> dict[str, str]:
    try:
        tokens = _parse_tokens(CSS.read_text())
    except OSError:
        tokens = {}

    out = dict(FALLBACK)
    for name, token in TOKEN_MAP.items():
        rgb = _rgb(_resolve(tokens, tokens.get(token, "")))
        if rgb:
            out[name] = f"#{rgb[0]:02x}{rgb[1]:02x}{rgb[2]:02x}"

    out.update(ALPHA_FALLBACK)
    for name, token in ALPHA_MAP.items():
        q = _qt_rgba(_resolve(tokens, tokens.get(token, "")))
        if q:
            out[name] = q

    bg = _rgb(out["BG"]) or (0, 0, 0)

    def flat(token, default):
        raw = tokens.get(token, default)
        return _over(_rgb(raw) or (255, 255, 255), _alpha(raw), bg)

    # Flat equivalents of the washes, for QPainter and the hairline rules.
    out["PANEL"] = flat("--panel", "rgba(255,255,255,0.03)")
    out["RULE"] = flat("--line", "rgba(255,255,255,0.12)")   # section rules
    out["BTN_DEF"] = out["PANEL"]
    out["BTN_HOVER"] = flat("--accent-03", "rgba(255,255,255,0.03)")
    out["PRESSED"] = flat("--accent-08", "rgba(255,255,255,0.08)")
    return out


if __name__ == "__main__":
    # Self-check: the fallback must equal what the stylesheet says, or a
    # missing CSS file would quietly give a different-looking app.
    tokens = _parse_tokens(CSS.read_text())
    bad = []
    for name, token in TOKEN_MAP.items():
        rgb = _rgb(_resolve(tokens, tokens.get(token, "")))
        want = f"#{rgb[0]:02x}{rgb[1]:02x}{rgb[2]:02x}" if rgb else None
        if want != FALLBACK[name]:
            bad.append(f"{name} ({token}): css {want} != fallback {FALLBACK[name]}")
    for name, token in ALPHA_MAP.items():
        want = _qt_rgba(_resolve(tokens, tokens.get(token, "")))
        if want != ALPHA_FALLBACK[name]:
            bad.append(f"{name} ({token}): css {want} != fallback {ALPHA_FALLBACK[name]}")
    print("\n".join(bad) if bad else f"ok: {len(TOKEN_MAP) + len(ALPHA_MAP)} tokens match {CSS.name}")
    raise SystemExit(1 if bad else 0)
