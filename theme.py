"""Qt palette and type, generated from ojee-ui5.css (ojee-ui v5, "cyan zone").

The desktop apps and ojee.console are one product, so they must not drift.
The palette is not typed in: it is parsed out of the vendored ojee-ui5.css at
import, light and dark, so a token change in the design system reaches this
app the next time ojee-ui5.css is synced. (ojee-ui3.css stays vendored next
to it: v5 is a layer over v3, and the terminal tokens still come from v3.)

v5 in one breath: a black page, charcoal cards (24px corners, no borders),
tiles one step lighter inside them, raised/hover one more step, input wells
one step darker. Depth comes only from those surface steps: no hairline
frames, no glows, no gradients, no coloured shadows. Manrope for everything
you read or press (figures 700, units dim and smaller); Geist Mono only for
code and logs. Sentence case. Everything pressable is a pill or a circle;
primary / selected is the white pill with black ink, and a strip of options
is one dark track with the white pill inside it. Cyan (the "zone") only marks
state: live, current, focus, progress. Lime is the data line. Errors are
rose; warn amber; ok green. Text wraps; layout never cuts or elides it.
Light and dark are both first-class; dark is the hero.

Mode: OJEE_THEME=light|dark wins, then GNOME's color-scheme
(prefer-dark -> dark, default/prefer-light -> light), then dark.

Keys: PAGE (--oj-page), PANEL (--oj-card), RAISED (--oj-tile), HOVER
(--oj-raised), WELL (--oj-well), FG / FG_2 / FG_3 (--oj-ink / -ink-2 / -dim),
INV / INV_FG (--oj-pri / --oj-on-pri), ACC / ACC_INK (--oj-zone / -zone-ink),
LIME, OK, WARN, ERR (--oj-rose). LINE / LINE_2 are the faint --oj-edge /
--oj-edge-2 separators flattened over the card colour (Qt stylesheets are
simplest in hex). The v2 names the app was first written against (BG, CARD,
TEXT, BORDER, BTN_ACT, ...) are mapped on top so an un-migrated stylesheet
string still renders in the current look.

The fallback exists so a missing or malformed stylesheet degrades to the
correct-looking app rather than crashing; `python3 theme.py` checks it
against the CSS.
"""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
CSS = HERE / "ojee-ui5.css"
CSS_V3 = HERE / "ojee-ui3.css"
FONT_DIR = HERE / "fonts"

SANS = "Manrope"
MONO = "Geist Mono"

# radii, px. R1..R5 follow v5's re-valued --r-1..--r-5; the named ones are
# what the app reaches for. Pills and circles use height / 2 at the call site.
R1, R2, R3, R4, R5 = 8, 14, 24, 18, 24
R_CARD = 24      # .panel
R_TILE = 16      # tiles / cells inside a card
R_POP = 16       # menus, popovers
R_ROW = 10       # rows inside a popover

# name -> v5 token. LINE / LINE_2 are rgba() in the CSS and are flattened
# over --oj-card.
TOKENS = {
    "PAGE": "--oj-page", "PANEL": "--oj-card", "RAISED": "--oj-tile",
    "HOVER": "--oj-raised", "WELL": "--oj-well",
    "LINE": "--oj-edge", "LINE_2": "--oj-edge-2",
    "FG": "--oj-ink", "FG_2": "--oj-ink-2", "FG_3": "--oj-dim",
    "INV": "--oj-pri", "INV_FG": "--oj-on-pri", "INV_HOVER": "--oj-pri-hover",
    "ACC": "--oj-zone", "ACC_INK": "--oj-zone-ink", "LIME": "--oj-lime",
    "OK": "--oj-ok", "WARN": "--oj-warn", "ERR": "--oj-rose",
}
# still from ojee-ui3.css (v5 does not re-value them)
TOKENS_V3 = {
    "TERM": "--term", "TERM_FG": "--term-fg", "TERM_2": "--term-2",
    "TERM_LINE": "--term-line",
}

FALLBACK = {
    "light": dict(
        PAGE="#f2f2f2", PANEL="#ffffff", RAISED="#ededee", HOVER="#e2e2e4",
        WELL="#f7f7f8", LINE="#f0f0f0", LINE_2="#e6e6e6", FG="#0b0b0c",
        FG_2="#4a4a50", FG_3="#66666d", INV="#0b0b0c", INV_FG="#ffffff",
        INV_HOVER="#2a2a2e", ACC="#0891b2", ACC_INK="#0e7490",
        LIME="#5f8f00", OK="#3f8a12", WARN="#b45309", ERR="#d61f69",
        TERM="#0c0c0d", TERM_FG="#d8d8dc", TERM_2="#8c8c94",
        TERM_LINE="#1d1d20"),
    "dark": dict(
        PAGE="#000000", PANEL="#161616", RAISED="#1e1e1e", HOVER="#262626",
        WELL="#0c0c0c", LINE="#242424", LINE_2="#2d2d2d", FG="#ffffff",
        FG_2="#b4b4b4", FG_3="#8c8c8c", INV="#ffffff", INV_FG="#000000",
        INV_HOVER="#e8e8e8", ACC="#22d3ee", ACC_INK="#67e8f9",
        LIME="#d4ff3f", OK="#b8f04a", WARN="#ffc24b", ERR="#ff5ca8",
        TERM="#080808", TERM_FG="#d8d8dc", TERM_2="#8c8c94",
        TERM_LINE="#1d1d20"),
}


# ------------------------------------------------------------------ parsing

def _block(text: str, selector: str) -> dict[str, str]:
    m = re.search(re.escape(selector) + r"\s*\{(.*?)\n\}", text, re.S)
    if not m:
        return {}
    return {k: v.strip() for k, v in
            re.findall(r"(--[\w-]+)\s*:\s*([^;]+);", m.group(1))}


def _parse(text: str) -> dict[str, dict[str, str]]:
    light = _block(text, ":root")
    dark = dict(light)
    dark.update(_block(text, ':root[data-theme="dark"]'))
    return {"light": light, "dark": dark}


def _hex(v: str | None) -> str | None:
    if v and re.fullmatch(r"#[0-9a-fA-F]{6}", v.strip()):
        return v.strip().lower()
    return None


def _rgb(h: str) -> tuple[int, int, int]:
    return tuple(int(h[i:i + 2], 16) for i in (1, 3, 5))


def mix(a: str, b: str, t: float) -> str:
    """a*(1-t) + b*t, flat hex (color-mix in srgb)."""
    ra, rb = _rgb(a), _rgb(b)
    return "#%02x%02x%02x" % tuple(round(x * (1 - t) + y * t) for x, y in zip(ra, rb))


def rgba(h: str, alpha: float) -> str:
    """Qt stylesheet rgba() (alpha 0..255)."""
    r, g, b = _rgb(h)
    return f"rgba({r}, {g}, {b}, {round(alpha * 255)})"


def _color(v: str | None, over: str) -> str | None:
    """A CSS colour as flat hex: #rrggbb as is, rgba() flattened over `over`."""
    h = _hex(v)
    if h or not v:
        return h
    m = re.fullmatch(r"rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*(?:,\s*([\d.]+)\s*)?\)",
                     v.strip())
    if not m:
        return None
    top = "#%02x%02x%02x" % tuple(int(m.group(i)) for i in (1, 2, 3))
    return mix(over, top, float(m.group(4) or 1))


def _resolve(which: str) -> dict[str, str | None]:
    """{key: hex or None} straight from the CSS files, no fallback."""
    try:
        v5 = _parse(CSS.read_text())[which]
    except OSError:
        v5 = {}
    try:
        v3 = _parse(CSS_V3.read_text())[which]
    except OSError:
        v3 = {}
    card = _hex(v5.get("--oj-card")) or FALLBACK[which]["PANEL"]
    out = {name: _color(v5.get(tok), card) for name, tok in TOKENS.items()}
    out.update({name: _hex(v3.get(tok)) for name, tok in TOKENS_V3.items()})
    return out


def mode() -> str:
    env = os.environ.get("OJEE_THEME", "").strip().lower()
    if env in ("light", "dark"):
        return env
    try:
        out = subprocess.run(
            ["gsettings", "get", "org.gnome.desktop.interface", "color-scheme"],
            capture_output=True, text=True, timeout=1.5).stdout
        if "dark" in out:
            return "dark"
        if "light" in out or "default" in out:
            return "light"
    except Exception:
        pass
    return "dark"


def load_theme(which: str | None = None) -> dict:
    which = which or mode()
    t = dict(FALLBACK[which])
    for name, v in _resolve(which).items():
        if v:
            t[name] = v
    dark = which == "dark"
    t["MODE"] = which
    t["DARK"] = dark

    # status washes (tag / banner backgrounds), mixed over the tile like
    # v5's color-mix(in srgb, var(--c) 14%, var(--oj-tile))
    for s in ("OK", "WARN", "ERR"):
        t[s + "_WASH"] = mix(t["RAISED"], t[s], 0.14)
        t[s + "_LINE"] = mix(t["PANEL"], t[s], 0.35)
    t["ACC_WASH"] = mix(t["RAISED"], t["ACC"], 0.14)
    t["FOCUS"] = t["ACC"]
    t["SCROLL"] = "#2c2c2c" if dark else "#c8c8cc"
    t["SCRIM"] = "rgba(0, 0, 0, 153)"
    # neutral data ramp (heatmaps): tile .. ink
    for i, k in enumerate((0.0, 0.18, 0.42, 1.0)):
        t[f"RAMP_{i}"] = mix(t["RAISED"], t["FG"], k)
    # charts: the first series is the lime data line, the rest a grey ramp
    t["CHART_1"] = t["LIME"]
    for i in range(2, 9):
        t[f"CHART_{i}"] = mix(t["FG_2"], t["HOVER"], (i - 2) / 7)

    # ---- v2 names, mapped onto v5 -------------------------------------
    t.update(
        BG=t["PAGE"], CARD=t["PANEL"], TEXT=t["FG"], TEXT_DIM=t["FG_2"],
        TEXT_MUTED=t["FG_3"], ACCENT=t["ACC"],
        BTN_ACT=t["INV"], BTN_ACT_T=t["INV_FG"],
        CORE_LO=t["RAMP_0"], CORE_MED=t["RAMP_1"], CORE_HI=t["RAMP_2"],
        CORE_MAX=t["RAMP_3"], CELL_0_INK=t["FG_3"], CELL_INK=t["FG"],
        CELL_HOT_INK=t["INV_FG"],
        BORDER=t["LINE_2"], LINE_HOVER=t["FG_3"],
        GR_GRID=t["LINE"], GR_TEXT=t["FG_3"],
        RULE=t["LINE"], BTN_DEF=t["RAISED"], BTN_HOVER=t["HOVER"],
        PRESSED=t["HOVER"],
        PANEL_A=rgba(t["PANEL"], 1), TINT2_A=rgba(t["RAISED"], 1),
        TINT3_A=rgba(t["LINE_2"], 1), ACCENT03_A=rgba(t["HOVER"], 1),
        ACCENT08_A=rgba(t["RAISED"], 1), ERR_LINE_A=rgba(t["ERR"], .55),
        ERR_WASH_A=rgba(t["ERR"], .10),
    )
    return t


# ------------------------------------------------------------------ Qt glue

_fonts_loaded = False


def register_fonts() -> None:
    """Load the vendored Manrope / Geist Mono statics. Call once after the
    QApplication exists. Safe to call again."""
    global _fonts_loaded
    if _fonts_loaded:
        return
    from PyQt5.QtGui import QFontDatabase
    for f in sorted(FONT_DIR.glob("*.ttf")):
        QFontDatabase.addApplicationFont(str(f))
    _fonts_loaded = True


def qfont(size_px: float = 13, weight: int = 500, mono: bool = False,
          tracking: float = 0.0):
    """QFont in pixels. weight is CSS-style (400..800). Sans is Manrope;
    mono (Geist Mono) is for code and log text only."""
    from PyQt5.QtGui import QFont
    f = QFont(MONO if mono else SANS)
    f.setPixelSize(max(1, round(size_px)))
    f.setWeight({300: QFont.Light, 400: QFont.Normal, 500: QFont.Medium,
                 600: QFont.DemiBold, 700: QFont.Bold,
                 800: QFont.ExtraBold}.get(weight, QFont.Normal))
    f.setStyleStrategy(QFont.PreferAntialias)
    f.setHintingPreference(QFont.PreferNoHinting)
    if tracking:
        f.setLetterSpacing(QFont.PercentageSpacing, 100 + tracking * 100)
    return f


def qpalette(t: dict | None = None):
    """A QPalette from the tokens, so native widgets (menus, dialogs,
    scrollbars, file pickers) follow the theme too."""
    from PyQt5.QtGui import QColor, QPalette
    t = t or load_theme()
    p = QPalette()
    c = QColor
    for group in (QPalette.Active, QPalette.Inactive):
        p.setColor(group, QPalette.Window, c(t["PAGE"]))
        p.setColor(group, QPalette.WindowText, c(t["FG"]))
        p.setColor(group, QPalette.Base, c(t["WELL"]))
        p.setColor(group, QPalette.AlternateBase, c(t["RAISED"]))
        p.setColor(group, QPalette.ToolTipBase, c(t["INV"]))
        p.setColor(group, QPalette.ToolTipText, c(t["INV_FG"]))
        p.setColor(group, QPalette.Text, c(t["FG"]))
        p.setColor(group, QPalette.PlaceholderText, c(t["FG_3"]))
        p.setColor(group, QPalette.Button, c(t["RAISED"]))
        p.setColor(group, QPalette.ButtonText, c(t["FG"]))
        p.setColor(group, QPalette.BrightText, c(t["ERR"]))
        p.setColor(group, QPalette.Highlight, c(t["ACC"]))
        p.setColor(group, QPalette.HighlightedText,
                   c("#001317" if t.get("DARK", True) else "#ffffff"))
        p.setColor(group, QPalette.Link, c(t["FG"]))
        p.setColor(group, QPalette.Light, c(t["HOVER"]))
        p.setColor(group, QPalette.Midlight, c(t["RAISED"]))
        p.setColor(group, QPalette.Mid, c(t["HOVER"]))
        p.setColor(group, QPalette.Dark, c(t["HOVER"]))
        p.setColor(group, QPalette.Shadow, c("#000000"))
    for role, key in ((QPalette.WindowText, "FG_3"), (QPalette.Text, "FG_3"),
                      (QPalette.ButtonText, "FG_3")):
        p.setColor(QPalette.Disabled, role, c(t[key]))
    for role, key in ((QPalette.Window, "PAGE"), (QPalette.Base, "WELL"),
                      (QPalette.Button, "RAISED")):
        p.setColor(QPalette.Disabled, role, c(t[key]))
    return p


def menu_qss(t: dict) -> str:
    """QMenu (tray menus, context menus) in v5: a tile-coloured card with
    16px corners and no edge; items are rounded rows, hover = --oj-raised.
    Rounded corners only show on a menu with WA_TranslucentBackground."""
    return f"""
QMenu {{ background: {t['RAISED']}; color: {t['FG']};
  border: none; border-radius: {R_POP}px; padding: 6px; }}
QMenu::item {{ padding: 8px 14px; border-radius: {R_ROW}px; background: transparent; }}
QMenu::item:selected {{ background: {t['HOVER']}; color: {t['FG']}; }}
QMenu::item:disabled {{ color: {t['FG_3']}; }}
QMenu::separator {{ height: 1px; background: {t['HOVER']}; margin: 5px 10px; }}
QMenu::indicator {{ width: 14px; height: 14px; margin-left: 4px; }}
"""


if __name__ == "__main__":
    # Self-check: the fallback must equal what the stylesheets say.
    bad = []
    for which in ("light", "dark"):
        for name, want in _resolve(which).items():
            if want != FALLBACK[which][name]:
                bad.append(f"{which} {name}: css {want} != fallback {FALLBACK[which][name]}")
    fonts = sorted(p.name for p in FONT_DIR.glob("*.ttf"))
    for need in ("Manrope-Regular.ttf", "Manrope-Medium.ttf", "Manrope-SemiBold.ttf",
                 "Manrope-Bold.ttf", "Manrope-ExtraBold.ttf", "GeistMono-Regular.ttf"):
        if need not in fonts:
            bad.append(f"fonts/: missing {need}")
    n = len(TOKENS) + len(TOKENS_V3)
    print("\n".join(bad) if bad else
          f"ok: {2 * n} tokens match {CSS.name} + {CSS_V3.name} (light + dark), "
          f"{len(fonts)} fonts; mode now: {mode()}")
    raise SystemExit(1 if bad else 0)
