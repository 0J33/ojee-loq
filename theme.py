"""Qt palette and type, generated from ojee-ui3.css (ojee-ui v3).

The desktop apps and ojee.console are one product, so they must not drift.
The palette is not typed in: it is parsed out of the vendored ojee-ui3.css at
import, light and dark, so a token change in the design system reaches this
app the next time ojee-ui3.css is synced.

v3 in one line: neutral greys, hairlines, 6-8px radius, Geist for words and
Geist Mono (tabular) for numbers; one electric-cyan accent used only for the
wordmark dot, focus and the active state; colour otherwise only for status
(ok / warn / err). Light and dark are both first-class; dark is the hero.

Mode: OJEE_THEME=light|dark wins, then GNOME's color-scheme
(prefer-dark -> dark, default/prefer-light -> light), then dark.

Keys: the v3 names (PAGE, PANEL, RAISED, HOVER, LINE, LINE_2, FG, FG_2,
FG_3, INV, INV_FG, ACC, OK, WARN, ERR, ...) plus the v2 names the apps were
written against (BG, CARD, TEXT, TEXT_DIM, TEXT_MUTED, BORDER, BTN_ACT, ...),
mapped onto v3 so an un-migrated stylesheet string still renders in the new
look. NOTE the v2 ACCENT was white and meant "primary"; in v3 the primary
button is INV/INV_FG and ACCENT is cyan, used sparingly.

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
CSS = HERE / "ojee-ui3.css"
FONT_DIR = HERE / "fonts"

SANS = "Geist"
MONO = "Geist Mono"

# radius / spacing, px (v3: 4px grid, --r-1..--r-5)
R1, R2, R3, R4, R5 = 4, 6, 8, 10, 14

TOKENS = {
    "PAGE": "--page", "PANEL": "--panel", "RAISED": "--raised",
    "HOVER": "--hover", "LINE": "--line", "LINE_2": "--line-2",
    "FG": "--fg", "FG_2": "--fg-2", "FG_3": "--fg-3",
    "INV": "--inv", "INV_FG": "--inv-fg",
    "OK": "--ok", "WARN": "--warn", "ERR": "--err",
    "ACC": "--acc-cyan",
    "TERM": "--term", "TERM_FG": "--term-fg", "TERM_2": "--term-2",
    "TERM_LINE": "--term-line",
}

FALLBACK = {
    "light": dict(
        PAGE="#fafafa", PANEL="#ffffff", RAISED="#f4f4f5", HOVER="#f0f0f1",
        LINE="#e9e9eb", LINE_2="#dcdcdf", FG="#0b0b0c", FG_2="#56565c",
        FG_3="#6b6b72", INV="#0b0b0c", INV_FG="#fafafa", OK="#15803d",
        WARN="#b45309", ERR="#d92d20", ACC="#0e7490", TERM="#0c0c0d",
        TERM_FG="#d8d8dc", TERM_2="#8c8c94", TERM_LINE="#1d1d20"),
    "dark": dict(
        PAGE="#0a0a0a", PANEL="#111112", RAISED="#18181a", HOVER="#1c1c1e",
        LINE="#232325", LINE_2="#2f2f32", FG="#ededef", FG_2="#a3a3aa",
        FG_3="#8a8a92", INV="#ededef", INV_FG="#0a0a0a", OK="#3fcf7f",
        WARN="#f2b13c", ERR="#ff6262", ACC="#2fd8ee", TERM="#080808",
        TERM_FG="#d8d8dc", TERM_2="#8c8c94", TERM_LINE="#1d1d20"),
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
    try:
        tokens = _parse(CSS.read_text())[which]
    except OSError:
        tokens = {}
    t = dict(FALLBACK[which])
    for name, tok in TOKENS.items():
        v = _hex(tokens.get(tok))
        if v:
            t[name] = v
    dark = which == "dark"
    t["MODE"] = which
    t["DARK"] = dark

    # status washes (tag / banner backgrounds) and lines
    for s in ("OK", "WARN", "ERR"):
        t[s + "_WASH"] = mix(t["PANEL"], t[s], 0.12 if dark else 0.08)
        t[s + "_LINE"] = mix(t["PANEL"], t[s], 0.35)
    t["ACC_WASH"] = mix(t["PANEL"], t["ACC"], 0.14 if dark else 0.10)
    t["FOCUS"] = t["ACC"]
    t["SCRIM"] = "rgba(0, 0, 0, 128)" if dark else "rgba(10, 10, 12, 82)"
    # neutral data ramp (charts, heatmaps): line-2 .. fg
    for i, k in enumerate((0.0, 0.18, 0.42, 1.0)):
        t[f"RAMP_{i}"] = mix(t["RAISED"], t["FG"], k)
    for i in range(1, 9):
        t[f"CHART_{i}"] = mix(t["FG"], t["LINE_2"], (i - 1) / 8)

    # ---- v2 names, mapped onto v3 -------------------------------------
    t.update(
        BG=t["PAGE"], CARD=t["PANEL"], TEXT=t["FG"], TEXT_DIM=t["FG_2"],
        TEXT_MUTED=t["FG_3"], ACCENT=t["ACC"],
        BTN_ACT=t["INV"], BTN_ACT_T=t["INV_FG"],
        CORE_LO=t["RAMP_0"], CORE_MED=t["RAMP_1"], CORE_HI=t["RAMP_2"],
        CORE_MAX=t["RAMP_3"], CELL_0_INK=t["FG_3"], CELL_INK=t["FG"],
        CELL_HOT_INK=t["INV_FG"],
        BORDER=t["LINE_2"], LINE_HOVER=t["FG_3"],
        GR_GRID=t["LINE"], GR_TEXT=t["FG_3"],
        RULE=t["LINE"], BTN_DEF=t["PANEL"], BTN_HOVER=t["HOVER"],
        PRESSED=t["RAISED"],
        PANEL_A=rgba(t["PANEL"], 1), TINT2_A=rgba(t["RAISED"], 1),
        TINT3_A=rgba(t["LINE_2"], 1), ACCENT03_A=rgba(t["HOVER"], 1),
        ACCENT08_A=rgba(t["RAISED"], 1), ERR_LINE_A=rgba(t["ERR"], .55),
        ERR_WASH_A=rgba(t["ERR"], .10),
    )
    return t


# ------------------------------------------------------------------ Qt glue

_fonts_loaded = False


def register_fonts() -> None:
    """Load the vendored Geist / Geist Mono statics. Call once after the
    QApplication exists. Safe to call again."""
    global _fonts_loaded
    if _fonts_loaded:
        return
    from PyQt5.QtGui import QFontDatabase
    for f in sorted(FONT_DIR.glob("*.ttf")):
        QFontDatabase.addApplicationFont(str(f))
    _fonts_loaded = True


def qfont(size_px: float = 13, weight: int = 400, mono: bool = False,
          tracking: float = 0.0):
    """QFont in pixels. weight is CSS-style (400/500/600/700). Mono gets
    tabular figures for free (Geist Mono digits are fixed-width)."""
    from PyQt5.QtGui import QFont
    f = QFont(MONO if mono else SANS)
    f.setPixelSize(max(1, round(size_px)))
    f.setWeight({400: QFont.Normal, 500: QFont.Medium, 600: QFont.DemiBold,
                 700: QFont.Bold}.get(weight, QFont.Normal))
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
        p.setColor(group, QPalette.Base, c(t["PANEL"]))
        p.setColor(group, QPalette.AlternateBase, c(t["RAISED"]))
        p.setColor(group, QPalette.ToolTipBase, c(t["INV"]))
        p.setColor(group, QPalette.ToolTipText, c(t["INV_FG"]))
        p.setColor(group, QPalette.Text, c(t["FG"]))
        p.setColor(group, QPalette.PlaceholderText, c(t["FG_3"]))
        p.setColor(group, QPalette.Button, c(t["PANEL"]))
        p.setColor(group, QPalette.ButtonText, c(t["FG"]))
        p.setColor(group, QPalette.BrightText, c(t["ERR"]))
        p.setColor(group, QPalette.Highlight, c(mix(t["PANEL"], t["ACC"], .30)))
        p.setColor(group, QPalette.HighlightedText, c(t["FG"]))
        p.setColor(group, QPalette.Link, c(t["FG"]))
        p.setColor(group, QPalette.Light, c(t["LINE_2"]))
        p.setColor(group, QPalette.Midlight, c(t["LINE"]))
        p.setColor(group, QPalette.Mid, c(t["LINE_2"]))
        p.setColor(group, QPalette.Dark, c(t["LINE_2"]))
        p.setColor(group, QPalette.Shadow, c("#000000"))
    for role, key in ((QPalette.WindowText, "FG_3"), (QPalette.Text, "FG_3"),
                      (QPalette.ButtonText, "FG_3")):
        p.setColor(QPalette.Disabled, role, c(t[key]))
    for role, key in ((QPalette.Window, "PAGE"), (QPalette.Base, "PANEL"),
                      (QPalette.Button, "PANEL")):
        p.setColor(QPalette.Disabled, role, c(t[key]))
    return p


def menu_qss(t: dict) -> str:
    """QMenu (tray menus, context menus) in v3: panel, hairline, 8px radius,
    6px items, hover = --hover."""
    return f"""
QMenu {{ background: {t['PANEL']}; color: {t['FG']};
  border: 1px solid {t['LINE_2']}; border-radius: {R3}px; padding: 4px; }}
QMenu::item {{ padding: 6px 12px; border-radius: {R2}px; background: transparent; }}
QMenu::item:selected {{ background: {t['HOVER']}; color: {t['FG']}; }}
QMenu::item:disabled {{ color: {t['FG_3']}; }}
QMenu::separator {{ height: 1px; background: {t['LINE']}; margin: 4px 6px; }}
QMenu::indicator {{ width: 14px; height: 14px; margin-left: 4px; }}
"""


if __name__ == "__main__":
    # Self-check: the fallback must equal what the stylesheet says.
    parsed = _parse(CSS.read_text())
    bad = []
    for which in ("light", "dark"):
        for name, tok in TOKENS.items():
            want = _hex(parsed[which].get(tok))
            if want != FALLBACK[which][name]:
                bad.append(f"{which} {name} ({tok}): css {want} != fallback {FALLBACK[which][name]}")
    fonts = sorted(p.name for p in FONT_DIR.glob("*.ttf"))
    if len(fonts) < 2:
        bad.append(f"fonts/: expected Geist + Geist Mono statics, found {fonts}")
    print("\n".join(bad) if bad else
          f"ok: {2 * len(TOKENS)} tokens match {CSS.name} (light + dark), {len(fonts)} fonts; mode now: {mode()}")
    raise SystemExit(1 if bad else 0)
