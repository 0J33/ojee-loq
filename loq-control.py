#!/usr/bin/env python3
"""LOQ Control — Desktop control center for Lenovo LOQ laptops on Linux."""

import sys
import os
import re
import json
import subprocess
import glob
import threading
import time
import pwd
from collections import deque
from PyQt5.QtWidgets import (
    QApplication, QWidget, QVBoxLayout, QHBoxLayout, QPushButton, QLabel,
    QFrame, QGridLayout, QSlider, QScrollArea, QMessageBox, QSizePolicy,
    QProgressBar, QSystemTrayIcon, QMenu, QShortcut)
from PyQt5.QtCore import Qt, QTimer, pyqtSignal, QRectF
from PyQt5.QtGui import QFont, QIcon, QPainter, QColor, QPen, QKeySequence, QPixmap


class NoScrollSlider(QSlider):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._snap_step = 0
        self._snap_fn = None
        self._snapping = False

    def wheelEvent(self, event):
        event.ignore()

    def mousePressEvent(self, event):
        """Click-to-jump: a left click anywhere on the track sets the
        slider's value to that position directly, instead of Qt's default
        page-step nudge. This makes "click the '100' tick" actually go
        to 100, which matches user expectation."""
        if event.button() == Qt.LeftButton:
            from PyQt5.QtWidgets import QStyleOptionSlider, QStyle
            opt = QStyleOptionSlider()
            self.initStyleOption(opt)
            handle = self.style().subControlRect(
                QStyle.CC_Slider, opt, QStyle.SC_SliderHandle, self)
            if not handle.contains(event.pos()):
                if self.orientation() == Qt.Horizontal:
                    pos = event.pos().x() - handle.width() // 2
                    span = self.width() - handle.width()
                else:
                    pos = event.pos().y() - handle.height() // 2
                    span = self.height() - handle.height()
                val = QStyle.sliderValueFromPosition(
                    self.minimum(), self.maximum(),
                    pos, span, opt.upsideDown)
                self.setValue(val)
                self.sliderReleased.emit()
                event.accept()
                return
        super().mousePressEvent(event)

    def setSnap(self, step):
        self._snap_step = step
        self._snap_fn = None

    def setSnapFn(self, fn):
        self._snap_fn = fn
        self._snap_step = 0

    def _snap_value(self, v):
        if self._snap_fn:
            return self._snap_fn(v)
        if self._snap_step > 1:
            lo, hi = self.minimum(), self.maximum()
            step = self._snap_step
            # Magnetic endpoints: any value within one full step of
            # either endpoint snaps to that endpoint. This makes the
            # max/min reachable without pixel-precise dragging — values
            # like 96-99 on a 5-100 slider all land on 100. Without
            # this, standard "nearest grid" rounding gives 95 for v=97
            # because 95 is closer (diff 2) than 100 (diff 3).
            if v > hi - step:
                return hi
            if v < lo + step:
                return lo
            grid = round(v / step) * step
            return max(lo, min(hi, grid))
        return None

    # Snap at setValue / setSliderPosition rather than via sliderChange.
    # Qt's setValue emits valueChanged with the ORIGINAL parameter after
    # sliderChange returns, so snapping inside sliderChange caused the
    # label listener to see the post-snap value first and then the raw
    # pre-snap value — which is why dragging showed non-multiple-of-5
    # numbers while the handle visually snapped. Intercepting here makes
    # the snap happen before Qt records the value, so every signal Qt
    # emits already carries the snapped number.

    def setValue(self, value):
        snapped = self._snap_value(value)
        if snapped is not None:
            value = snapped
        super().setValue(value)

    def setSliderPosition(self, value):
        snapped = self._snap_value(value)
        if snapped is not None:
            value = snapped
        super().setSliderPosition(value)


# ── Config ────────────────────────────────────────────────────────────

AUTOSTART_DIR = os.path.expanduser('~/.config/autostart')
AUTOSTART_FILE = os.path.join(AUTOSTART_DIR, 'loq-control.desktop')
SCRIPT_PATH = os.path.abspath(__file__)
ICON_PATH = os.path.join(os.path.dirname(SCRIPT_PATH), 'loq.png')
ICON_DIR = os.path.expanduser('~/.local/share/icons/hicolor')


def _build_icon():
    icon = QIcon()
    for size in (16, 24, 32, 48, 64, 128, 256):
        path = os.path.join(ICON_DIR, f'{size}x{size}', 'apps',
                            'loq-control.png')
        if os.path.isfile(path):
            icon.addPixmap(QPixmap(path))
    if icon.isNull():
        icon = _build_icon()
    return icon


# ── Theme ─────────────────────────────────────────────────────────────

# ojee-ui v5 ("cyan zone") tokens — the ojee.console design system: black
# page, charcoal cards with 24px corners and no borders, tiles a step lighter,
# Manrope for everything, pills for everything pressable, cyan only for state,
# lime for data. The palette is generated from the vendored ojee-ui5.css —
# see theme.py.
# Hardware access lives in hardware.py so the desktop app and the web
# agent read the SAME code. Two implementations of these sysfs paths
# would give two subtly different views of one machine.
from hardware import (  # noqa: F401
    CONFIG_DIR,
    CONFIG_FILE,
    DEFAULT_CONFIG,
    GPU_CLOCK_MAX,
    GPU_CLOCK_MIN,
    GPU_CLOCK_STEP,
    HISTORY_FILE,
    RAPL,
    _gpu_clock_snap,
    _unescape_mount_path,
    battery_history_summary,
    cpu_model_short,
    drive_temp,
    drive_usage,
    find_battery,
    find_cpu_zone,
    fix_rapl_perms,
    fmt_bytes,
    fmt_rate,
    get_gpu_power,
    get_rapl_info,
    gpu_model_short,
    list_active_nics,
    list_drives,
    load_config,
    log_battery_history,
    nvidia_query,
    read_cpu_max_energy_uj,
    read_cpu_package_energy_uj,
    read_cpu_stat,
    read_disk_stats,
    read_fan_rpm,
    read_gpu_power_draw,
    read_net_stats,
    read_per_core_stats,
    read_sys,
    run_cmd,
    run_output,
    save_config,
    set_gpu_tgp,
)
from theme import (  # noqa: E402
    load_theme, register_fonts, qfont, qpalette, menu_qss, mix,
    SANS, MONO, R1, R_CARD, R_TILE)

_cfg = load_config()
T = load_theme()
# v5: Manrope for everything, figures included; Geist Mono only for code.
# The old names survive so call sites keep working: FONT is the UI face,
# FONT_HUD the figure face.
FONT = SANS
FONT_DISPLAY = SANS
FONT_HUD = SANS


def mkfont(size, bold=False, ls=0.0, family=None, weight=None, mono=False):
    """Design-system font in PIXELS. `bold` is 600; `weight` is CSS-style
    (400..800). Manrope unless `mono` (code / log text only)."""
    w = weight if weight is not None else (600 if bold else 500)
    return qfont(size, w, mono=mono or family == MONO, tracking=ls)


def figure_font(size, weight=700):
    """v5 .mv: Manrope 700, tightened."""
    return qfont(size, weight, tracking=-0.03)


def label_css(color, extra=''):
    return f'color: {color}; border: none; background: transparent; {extra}'


IDEAPAD = '/sys/bus/platform/drivers/ideapad_acpi/VPC2004:00'
MEM_LEVELS = [0, 9001, 11001, 12001]
MEM_LABELS = ['Auto', '9 GHz', '11 GHz', '12 GHz']

# GPU clock lock: 0 = Auto, otherwise snap to 5 MHz steps starting at 180.
# Crossover point between Auto and locked is at 90 MHz on the slider.


# v5 .panel: the card face, 24px corners, no border. Depth is tonal only.
CARD_STYLE = f"""
    QFrame#card {{
        background-color: {T['PANEL']};
        border: none;
        border-radius: {R_CARD}px;
    }}
"""
# Range input: v5 sets accent-color to the zone, so the filled part of the
# track is cyan (it marks the current setting); the rest is a --oj-raised
# track (the sliders sit on tiles). A white round knob.
_KNOB = '#ffffff'
_KNOB_EDGE = '#ffffff' if T['DARK'] else T['LINE_2']
SLIDER_STYLE = f"""
    QSlider {{ background: transparent; border: none; min-height: 28px; }}
    QSlider::groove:horizontal {{
        background: {T['HOVER']}; height: 6px; border-radius: 3px;
    }}
    QSlider::sub-page:horizontal {{
        background: {T['ACC']}; height: 6px; border-radius: 3px;
    }}
    QSlider::add-page:horizontal {{
        background: {T['HOVER']}; height: 6px; border-radius: 3px;
    }}
    QSlider::handle:horizontal {{
        background: {_KNOB}; border: 1px solid {_KNOB_EDGE};
        width: 18px; height: 18px; margin: -7px 0; border-radius: 10px;
    }}
    QSlider::handle:horizontal:focus {{ border: 2px solid {T['ACC']}; }}
    QSlider::handle:horizontal:disabled {{
        background: {T['HOVER']}; border-color: {T['HOVER']}; }}
    QSlider::sub-page:horizontal:disabled {{ background: {T['FG_3']}; }}
"""
# The overclock sliders are taller so the ticks under them have room.
OC_SLIDER_STYLE = SLIDER_STYLE.replace('min-height: 28px;',
                                       'min-height: 30px; padding: 0;')
# v5 .bar: 8px pill; the fill is the zone (progress) unless it says a state.
# Bars sit on tiles, so the track is one step up (--oj-raised).
BAR_STYLE = f"""
    QProgressBar {{
        background: {T['HOVER']}; border: none; border-radius: 4px;
        max-height: 8px; min-height: 8px;
    }}
    QProgressBar::chunk {{ background: {T['ACC']}; border-radius: 4px; }}
"""


def bar_style(state=None):
    """A .bar whose fill says a state: None (zone), 'warn' or 'err'."""
    fill = {'warn': T['WARN'], 'err': T['ERR']}.get(state, T['ACC'])
    return (f'QProgressBar {{ background: {T["HOVER"]}; border: none; '
            f'border-radius: 4px; }} '
            f'QProgressBar::chunk {{ background: {fill}; border-radius: 4px; }}')


BTN_H = 40
TILE_GAP = 10


def btn_css(kind='default', h=BTN_H):
    """v5 .btn: a pill (radius = height / 2), no edge, Manrope 600.
    kind: 'default' (tile face) | 'pri' (white pill, black ink) | 'ghost'.
    The focus ring is a 2px zone edge, kept transparent otherwise so the
    pill does not change size when it takes focus."""
    if kind == 'pri':
        face, ink, hover = T['INV'], T['INV_FG'], T['INV_HOVER']
        hover_ink = T['INV_FG']
    elif kind == 'ghost':
        face, ink, hover, hover_ink = 'transparent', T['FG_2'], T['HOVER'], T['FG']
    else:
        face, ink, hover, hover_ink = T['RAISED'], T['FG'], T['HOVER'], T['FG']
    return f"""
        QPushButton {{
            background-color: {face}; color: {ink};
            border: 2px solid transparent; border-radius: {h // 2}px;
            padding: 0 16px; min-height: {h - 4}px; max-height: {h - 4}px;
        }}
        QPushButton:hover {{ background-color: {hover}; color: {hover_ink}; }}
        QPushButton:pressed {{ background-color: {hover}; }}
        QPushButton:focus {{ border-color: {T['ACC']}; }}
        QPushButton:disabled {{ color: {T['FG_3']}; }}
    """


# Dialogs, menus and tooltips: dialogs on the card face with pill buttons;
# menus per v5 (a tile-coloured card, rounded rows); tooltips inverted.
MSG_STYLE = f"""
    QMessageBox {{ background-color: {T['PANEL']}; }}
    QMessageBox QLabel {{ color: {T['FG']}; font-family: '{SANS}'; font-size: 14px; }}
    QMessageBox QPushButton {{
        background-color: {T['RAISED']}; color: {T['FG']};
        border: 2px solid transparent; border-radius: 18px;
        padding: 0 18px; font-family: '{SANS}'; font-size: 14px; font-weight: 600;
        min-width: 72px; min-height: 32px; max-height: 32px;
    }}
    QMessageBox QPushButton:hover {{ background-color: {T['HOVER']}; }}
    QMessageBox QPushButton:default {{
        background-color: {T['INV']}; color: {T['INV_FG']}; }}
    QMessageBox QPushButton:focus {{ border-color: {T['ACC']}; }}
    {menu_qss(T)}
    QMenu {{ font-family: '{SANS}'; font-size: 14px; font-weight: 500; }}
    QToolTip {{
        background-color: {T['INV']}; color: {T['INV_FG']};
        border: none; border-radius: {R1}px;
        font-family: '{SANS}'; font-size: 12px; font-weight: 600; padding: 5px 10px;
    }}
"""
SCROLL_STYLE = f"""
    QScrollArea {{ border: none; background: {T['PAGE']}; }}
    QScrollBar:vertical {{
        background: transparent; width: 12px; border: none; margin: 0;
    }}
    QScrollBar::handle:vertical {{
        background: {T['SCROLL']}; border-radius: 3px; min-height: 30px;
        margin: 3px;
    }}
    QScrollBar::handle:vertical:hover {{ background: {T['FG_3']}; }}
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
        height: 0; background: none;
    }}
    QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
        background: none;
    }}
"""


# ── Helpers ───────────────────────────────────────────────────────────


# ── Custom Widgets ────────────────────────────────────────────────────

class StackedPages(QWidget):
    """One page at a time, and exactly as tall as the CURRENT page.

    This used to be a QStackedWidget with the hidden pages set to an Ignored
    size policy. That fixed the size hints but not height-for-width: any
    word-wrapped label makes the layout height-for-width, the scroll area
    then sizes its widget by heightForWidth(), and QStackedLayout answers
    that with the maximum over EVERY page, hidden ones included (QWidgetItem
    asks the layout directly, so overriding the widget's heightForWidth does
    nothing). Every tab scrolled as far as the tallest one, Monitor: Power,
    Battery and System ended in 1400-2000px of empty page.

    A plain box layout holding all pages, with only the current one shown,
    has none of that: layouts skip hidden widgets in the size hint, the
    minimum size and height-for-width alike. The QStackedWidget calls the
    app uses (addWidget, setCurrentIndex, currentIndex, currentWidget,
    widget, count, currentChanged) are kept.
    """

    currentChanged = pyqtSignal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._pages = []
        self._index = -1
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

    def addWidget(self, widget):
        self._pages.append(widget)
        self.layout().addWidget(widget)
        widget.setVisible(len(self._pages) == 1)
        if len(self._pages) == 1:
            self._index = 0
        return len(self._pages) - 1

    def count(self):
        return len(self._pages)

    def widget(self, index):
        return self._pages[index] if 0 <= index < len(self._pages) else None

    def currentIndex(self):
        return self._index

    def currentWidget(self):
        return self.widget(self._index)

    def setCurrentIndex(self, index):
        if not (0 <= index < len(self._pages)) or index == self._index:
            return
        old = self.currentWidget()
        self._index = index
        # show the new page before hiding the old one so the container never
        # collapses to nothing for a frame (and the scroll position holds)
        self._pages[index].show()
        if old is not None:
            old.hide()
        self.currentChanged.emit(index)


def _chrome_label(text, color=None, size=12, mono=False):
    """Chrome type: small text (12px), sentence case, --oj-dim."""
    lab = QLabel(text)
    lab.setFont(mkfont(size, mono=mono))
    lab.setStyleSheet(label_css(color or T['FG_3']))
    return lab


class StateMark(QWidget):
    """Status dot: a 6-8px circle in ok / warn / err, --fg-3 when off.
    Always beside a word that says the same thing — colour never carries a
    state on its own."""

    def __init__(self, size=8, parent=None):
        super().__init__(parent)
        self._size = size
        self._color = T['FG_3']
        self.setFixedSize(size, size)

    def set_state(self, state):
        self._color = {'ok': T['OK'], 'warn': T['WARN'],
                       'err': T['ERR']}.get(state, T['FG_3'])
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(self._color))
        p.drawEllipse(self.rect())
        p.end()


class StateTag(QFrame):
    """v5 .tag: a 24px pill — dot + word. A tile-coloured pill while all is
    well; a 14% status wash over the tile with status ink when it is not.
    `on` sets the face the tag sits on (the tile face on a card, the card
    face on the page)."""

    H = 24

    def __init__(self, parent=None, on=None):
        super().__init__(parent)
        self.setObjectName('stateTag')
        self._face = on or T['RAISED']
        row = QHBoxLayout(self)
        row.setContentsMargins(10, 0, 11, 0); row.setSpacing(7)
        self.setFixedHeight(self.H)
        self._dot = StateMark(6)
        row.addWidget(self._dot, 0, Qt.AlignVCenter)
        self._text = QLabel('')
        self._text.setFont(mkfont(12, weight=500))
        row.addWidget(self._text)
        self.set_state('Nominal', 'ok')

    def set_state(self, text, state='ok'):
        self._text.setText(text)
        self._dot.set_state(state)
        if state in ('warn', 'err'):
            c = T['WARN'] if state == 'warn' else T['ERR']
            face, ink = mix(self._face, c, 0.14), c
        else:
            face, ink = self._face, T['FG_2']
        self.setStyleSheet(
            f'QFrame#stateTag {{ background: {face}; border: none; '
            f'border-radius: {self.H // 2}px; }}')
        self._text.setStyleSheet(label_css(ink))


class Wordmark(QLabel):
    """`loq.control` as v5's .ojb: Manrope 700, tight; the first word in
    ink, `.control` in --oj-dim. No accent: cyan only marks state."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFont(qfont(20, 700, tracking=-0.045))
        self.setTextFormat(Qt.RichText)
        self.setText(
            f'<span style="color:{T["FG"]}">loq</span>'
            f'<span style="color:{T["FG_3"]}">.control</span>')
        self.setStyleSheet('background: transparent;')


class Seg(QFrame):
    """v5 .seg — one dark pill track (the well inside a card, the card face
    on the page); the selected option is the white pill with black ink, and
    that pill SLIDES between options (200ms, strong ease-out) when the
    choice changes, so the eye follows the state rather than re-finding it.

    `cols` lays the options out in a grid (the four performance profiles are
    2x2). `driven=True` means a click does not move the face by itself: the
    caller sets the active option once the hardware has actually changed.
    """

    changed = pyqtSignal(int)

    PAD = 4

    def __init__(self, labels, cols=None, driven=False, height=34, parent=None,
                 track=None):
        super().__init__(parent)
        self.setObjectName('seg')
        self._h = height
        pad = self.PAD
        # v5 rings the track with --oj-edge-2; in dark the well already
        # stands off the card, in light it needs the ring to be seen.
        ring = 'none' if T['DARK'] else f'1px solid {T["LINE_2"]}'
        self.setStyleSheet(
            f'QFrame#seg {{ background: {track or T["WELL"]}; border: {ring}; '
            f'border-radius: {(height + 2 * pad) // 2}px; }}')
        self._driven = driven
        self._active = -1
        self._anim = None
        self._ind = QFrame(self)
        self._ind.setObjectName('segInd')
        self._ind.setStyleSheet(
            f'QFrame#segInd {{ background: {T["INV"]}; border: none; '
            f'border-radius: {height // 2}px; }}')
        self._ind.hide()
        grid = QGridLayout(self)
        grid.setContentsMargins(pad, pad, pad, pad)
        grid.setSpacing(2)
        cols = cols or len(labels)
        self.buttons = []
        for i, text in enumerate(labels):
            b = QPushButton(text)
            b.setFont(mkfont(13.5, weight=600))
            b.setCursor(Qt.PointingHandCursor)
            b.setFixedHeight(height)
            b.setFocusPolicy(Qt.TabFocus)
            b.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            b.clicked.connect(lambda _=False, n=i: self._clicked(n))
            grid.addWidget(b, i // cols, i % cols)
            self.buttons.append(b)
            grid.setColumnStretch(i % cols, 1)
        self._paint_buttons()

    def _clicked(self, i):
        if not self._driven:
            self.setActive(i)

    def _paint_buttons(self):
        for i, b in enumerate(self.buttons):
            on = i == self._active
            b.setStyleSheet(f"""
                QPushButton {{ background: transparent; border: 2px solid transparent;
                    border-radius: {self._h // 2}px; padding: 0 14px;
                    color: {T['INV_FG'] if on else T['FG_3']}; }}
                QPushButton:hover {{ color: {T['INV_FG'] if on else T['FG']}; }}
                QPushButton:focus {{ border-color: {T['ACC']}; }}
            """)

    def _target(self):
        if not (0 <= self._active < len(self.buttons)):
            return None
        return self.buttons[self._active].geometry()

    def setActive(self, index, animate=True):
        if index == self._active:
            return
        first = self._active < 0
        self._active = index
        self._paint_buttons()
        r = self._target()
        if r is None:
            self._ind.hide()
        else:
            self._ind.show()
            self._ind.lower()
            if first or not animate or not self.isVisible():
                if self._anim:
                    self._anim.stop()
                self._ind.setGeometry(r)
            else:
                from PyQt5.QtCore import QPropertyAnimation, QEasingCurve
                if self._anim is None:
                    self._anim = QPropertyAnimation(self._ind, b'geometry', self)
                    self._anim.setDuration(200)
                    # ~ cubic-bezier(.23,1,.32,1): a strong ease-out
                    self._anim.setEasingCurve(QEasingCurve.OutQuint)
                self._anim.stop()
                self._anim.setStartValue(self._ind.geometry())
                self._anim.setEndValue(r)
                self._anim.start()
        if not self._driven:
            self.changed.emit(index)

    def active(self):
        return self._active

    def resizeEvent(self, e):
        super().resizeEvent(e)
        r = self._target()
        if r is not None:
            if self._anim:
                self._anim.stop()
            self._ind.setGeometry(r)

    def showEvent(self, e):
        super().showEvent(e)
        r = self._target()
        if r is not None:
            self._ind.setGeometry(r)


class TopBar(QWidget):
    """The console's top bar as a widget: 68px on the page colour, no rule
    under it — wordmark, the pill view switcher, then state, profile and the
    clock on the right."""

    def __init__(self, nav, parent=None):
        super().__init__(parent)
        self.setFixedHeight(68)

        row = QHBoxLayout(self)
        row.setContentsMargins(28, 0, 28, 0)
        row.setSpacing(12)
        row.addWidget(Wordmark())
        row.addSpacing(16)
        row.addWidget(nav, 0, Qt.AlignVCenter)
        row.addStretch()

        # State: the one element that can carry a hue, and only when the
        # machine is actually in a state worth reporting.
        self._state = StateTag(on=T['PANEL'])
        row.addWidget(self._state, 0, Qt.AlignVCenter)
        row.addSpacing(4)
        self._profile = QLabel()
        self._profile.setFont(mkfont(13))
        self._profile.setTextFormat(Qt.RichText)
        self._profile.setStyleSheet('background: transparent;')
        row.addWidget(self._profile)
        self.set_profile('—')
        row.addSpacing(4)
        self._clock = _chrome_label('', T['FG_3'], size=13)
        # Manrope digits are proportional: reserve the widest time so the
        # clock does not nudge its neighbours every second.
        self._clock.setMinimumWidth(
            self._clock.fontMetrics().horizontalAdvance('00:00:00') + 6)
        self._clock.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        row.addWidget(self._clock)

        self._tick = QTimer(self)
        self._tick.timeout.connect(self._paint_clock)
        self._tick.start(1000)
        self._paint_clock()

    def _paint_clock(self):
        self._clock.setText(time.strftime('%H:%M:%S'))

    def resizeEvent(self, e):
        # Below ~960px the clock is the first thing to go: the window's own
        # title bar and the desktop already show the time.
        self._clock.setVisible(self.width() >= 960)
        self._profile.setVisible(self.width() >= 860)
        super().resizeEvent(e)

    def set_state(self, text, state='ok'):
        """state is 'ok', 'warn' or 'err'; the text always says it too."""
        key = (text, state)
        if getattr(self, '_last', None) == key:
            return
        self._last = key
        self._state.set_state(text, state)

    def set_profile(self, name):
        self._profile.setText(
            f'<span style="color:{T["FG_3"]}">Profile</span>&nbsp;&nbsp;'
            f'<span style="color:{T["FG_2"]}">{str(name or "—").capitalize()}</span>')

    def paintEvent(self, event):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(T['PAGE']))
        p.end()


class StatusBar(QWidget):
    """The bottom edge: 32px on the page colour, 12px --oj-dim, no rule."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(32)
        row = QHBoxLayout(self)
        row.setContentsMargins(28, 0, 28, 0)
        row.setSpacing(16)
        row.addWidget(_chrome_label('Made by ojee'))
        row.addWidget(_chrome_label(os.uname().nodename))
        row.addStretch()
        link = QLabel(
            f'<a href="https://ojee.net" style="color: {T["FG_2"]}; '
            f'text-decoration: none;">ojee.net</a>')
        link.setFont(mkfont(12))
        link.setOpenExternalLinks(True)
        link.setStyleSheet('background: transparent;')
        row.addWidget(link)

    def paintEvent(self, event):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(T['PAGE']))
        p.end()


class NavTabs(Seg):
    """The view switcher: a v5 pill track (the card face on the page) in
    the top bar, the current view the white pill. Same API as before
    (setActive / active / changed)."""

    def __init__(self, labels, parent=None):
        super().__init__(labels, parent=parent, height=36, track=T['PANEL'])
        for b in self.buttons:
            b.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        Seg.setActive(self, 0, animate=False)

    def setActive(self, index, animate=True):
        index = max(0, min(len(self.buttons) - 1, int(index)))
        Seg.setActive(self, index, animate)


class MetaLabel(QLabel):
    """web .cap — the small line under a figure. v5 is sentence case, so it
    is a plain label now; the class survives for the call sites."""


class FigureLabel(QLabel):
    """v5 .mv — a reading. Numbers in Manrope 700 in --oj-ink (or a status
    colour set via setColor), units and separators in --oj-dim at ~0.62em,
    so the number is what the eye lands on. Takes plain text like
    '1.2 / 8.0 GB'."""

    _TOKEN = re.compile(r'(\d[\d.,:]*)')

    def __init__(self, text='', size=22, parent=None):
        super().__init__(parent)
        self._size = size
        self._color = T['FG']
        self._raw = None
        self.setFont(figure_font(size))
        self.setTextFormat(Qt.RichText)
        self.setStyleSheet('background: transparent; border: none;')
        self.setText(text)

    def setColor(self, color):
        if color != self._color:
            self._color = color
            raw, self._raw = self._raw, None
            self.setText(raw or '')

    def setText(self, text):
        text = '' if text is None else str(text)
        if text == self._raw:
            return
        self._raw = text
        if not re.search(r'\d', text):
            super().setText(f'<span style="color:{self._color if text not in ("--", "—") else T["FG_3"]}">{text}</span>')
            return
        unit = max(10, round(self._size * 0.62))
        out = []
        for part in self._TOKEN.split(text):
            if not part:
                continue
            esc = part.replace('&', '&amp;').replace('<', '&lt;')
            if self._TOKEN.fullmatch(part):
                out.append(f'<span style="color:{self._color}">{esc}</span>')
            else:
                out.append(f'<span style="color:{T["FG_3"]}; font-size:{unit}px">'
                           f'{esc.replace(" ", "&nbsp;")}</span>')
        super().setText(''.join(out))

    def text(self):
        return self._raw or ''


class ToggleSwitch(QPushButton):
    """v5 .sw: a 46x28 pill. Off: --oj-raised; on: the zone (cyan marks the
    live state). A white 22px knob travels 18px in 180ms (strong ease-out)
    — the feedback that the click landed. The text (ON/OFF) is kept for
    accessibility but not painted: the row's title says what it is."""

    TRACK_W, TRACK_H, KNOB = 46, 28, 22

    def __init__(self, parent=None):
        super().__init__('OFF', parent)
        self.setFixedSize(52, 32)
        self.setCursor(Qt.PointingHandCursor)
        self._switch_state = None
        self._pos = 0.0
        self._anim = None
        self._hover = False

    def _get_pos(self):
        return self._pos

    def _set_pos(self, v):
        self._pos = v
        self.update()

    from PyQt5.QtCore import pyqtProperty as _pp
    knob = _pp(float, _get_pos, _set_pos)
    del _pp

    def update_state(self, on):
        """Called by _style_switch when the state really changes."""
        target = 1.0 if on else 0.0
        if not self.isVisible() or getattr(self, '_painted_once', False) is False:
            self._set_pos(target)
            return
        from PyQt5.QtCore import QPropertyAnimation, QEasingCurve
        if self._anim is None:
            self._anim = QPropertyAnimation(self, b'knob', self)
            self._anim.setDuration(180)
            self._anim.setEasingCurve(QEasingCurve.OutQuint)
        self._anim.stop()
        self._anim.setStartValue(self._pos)
        self._anim.setEndValue(target)
        self._anim.start()

    def enterEvent(self, e):
        self._hover = True; self.update(); super().enterEvent(e)

    def leaveEvent(self, e):
        self._hover = False; self.update(); super().leaveEvent(e)

    def paintEvent(self, event):
        self._painted_once = True
        t = self._pos
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        tx = w - self.TRACK_W
        ty = (h - self.TRACK_H) / 2
        off = QColor(T['HOVER'] if not self._hover else mix(T['HOVER'], T['FG'], .08))
        if not T['DARK']:
            off = QColor(mix(T['HOVER'], T['FG'], .10 if not self._hover else .16))
        on = QColor(T['ACC'])
        face = QColor(
            round(off.red() + (on.red() - off.red()) * t),
            round(off.green() + (on.green() - off.green()) * t),
            round(off.blue() + (on.blue() - off.blue()) * t),
            round(off.alpha() + (255 - off.alpha()) * t))
        p.setPen(Qt.NoPen)
        p.setBrush(face)
        p.drawRoundedRect(QRectF(tx, ty, self.TRACK_W, self.TRACK_H),
                          self.TRACK_H / 2, self.TRACK_H / 2)
        inset = (self.TRACK_H - self.KNOB) / 2
        kx = tx + inset + (self.TRACK_W - self.TRACK_H) * t
        p.setBrush(QColor(0, 0, 0, 60))
        p.drawEllipse(QRectF(kx, ty + inset + 1, self.KNOB, self.KNOB))
        p.setBrush(QColor('#ffffff'))
        p.drawEllipse(QRectF(kx, ty + inset, self.KNOB, self.KNOB))
        if self.hasFocus():
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(QColor(T['ACC']), 2))
            p.drawRoundedRect(QRectF(tx - 2, ty - 2, self.TRACK_W + 4, self.TRACK_H + 4),
                              self.TRACK_H / 2 + 2, self.TRACK_H / 2 + 2)
        p.end()


class Panel(QFrame):
    """v5 .panel with an optional .panel-head. v5 draws no rule under the
    head (.panel-head border-bottom: 0): the title's weight separates it.
    set_head is kept for the call sites."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._head = None

    def set_head(self, w):
        self._head = w


class GridBackdrop(QWidget):
    """The page ground: one flat --page field."""

    def paintEvent(self, event):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(T['PAGE']))
        p.end()


def _paint_tip(p, x, y, text, max_w):
    """The hover read-out: an inverted pill (--oj-pri / --oj-on-pri),
    Manrope 600 12px — the console's tooltip."""
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    p.setFont(qfont(12, 600))
    fm = p.fontMetrics()
    tw = fm.horizontalAdvance(text) + 20
    th = fm.height() + 8
    lx = x + 10
    if lx + tw > max_w - 2:
        lx = x - tw - 10
    lx = max(0, lx)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(T['INV']))
    p.drawRoundedRect(QRectF(lx, y, tw, th), th / 2, th / 2)
    p.setPen(QColor(T['INV_FG']))
    p.drawText(int(lx + 10), int(y + 4 + fm.ascent()), text)
    p.restore()


def _end_dot(p, x, y, color, ring=None):
    """v5 .sp .end — a 7px dot at the newest sample, ringed in the colour of
    the surface under it so it sits on top of the line."""
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(QPen(QColor(ring or T['PANEL']), 2.5))
    p.setBrush(QColor(color))
    p.drawEllipse(QRectF(x - 3.5, y - 3.5, 7, 7))
    p.restore()


class TempGraph(QWidget):
    def __init__(self, max_pts=60):
        super().__init__()
        self.max_pts = max_pts
        self.cpu = deque(maxlen=max_pts)
        self.gpu = deque(maxlen=max_pts)
        self.setFixedHeight(140)
        self.setMouseTracking(True)
        self._hover_x = None
        self.setStyleSheet('background: transparent; border: none;')

    def add(self, ct, gt):
        self.cpu.append(ct)
        self.gpu.append(gt)
        self.update()

    def mouseMoveEvent(self, ev):
        self._hover_x = ev.pos().x()
        self.update()

    def leaveEvent(self, ev):
        self._hover_x = None
        self.update()

    def paintEvent(self, event):
        from PyQt5.QtGui import QPainterPath
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        ml, mb = 34, 20
        gw, gh = w - ml - 8, h - mb - 8
        mx = 105
        gw -= 64                       # room for the end labels
        # dashed faint grid, figures in Manrope --oj-dim
        p.setFont(qfont(11.5, 500))
        for t in (25, 50, 75, 100):
            y = int(8 + gh * (1 - t / mx))
            pen = QPen(QColor(T['LINE_2']), 1, Qt.CustomDashLine)
            pen.setDashPattern([2, 3])
            p.setPen(pen)
            p.drawLine(ml, y, ml + gw, y)
            p.setPen(QColor(T['FG_3']))
            p.drawText(0, y + 4, f'{t}\u00b0')
        p.setPen(QPen(QColor(T['LINE_2']), 1))
        p.drawLine(ml, 8 + gh, ml + gw, 8 + gh)

        def points(data):
            return [(ml + i * gw / (self.max_pts - 1),
                     8 + gh * (1 - min(v, mx) / mx))
                    for i, v in enumerate(data)]

        cpu_pts = points(self.cpu) if len(self.cpu) >= 2 else []
        gpu_pts = points(self.gpu) if len(self.gpu) >= 2 else []

        # v5 charts: the data line is lime (CPU), the comparison grey (GPU),
        # each named by a label at its end.
        series = ((cpu_pts, self.cpu, 'CPU', QColor(T['LIME'])),
                  (gpu_pts, self.gpu, 'GPU', QColor(T['FG_2'])))

        def draw(pts, color):
            if not pts:
                return
            path = QPainterPath()
            path.moveTo(*pts[0])
            for x, y in pts[1:]:
                path.lineTo(x, y)
            pen = QPen(color, 2); pen.setJoinStyle(Qt.RoundJoin); pen.setCapStyle(Qt.RoundCap)
            p.setPen(pen); p.setBrush(Qt.NoBrush)
            p.drawPath(path)
            _end_dot(p, pts[-1][0], pts[-1][1], color)

        for pts, _data, _name, color in series:
            draw(pts, color)
        p.setFont(qfont(12, 700))
        fm0 = p.fontMetrics()
        ends = [(pts[-1][1], f'{name} {int(data[-1])}\u00b0', color)
                for pts, data, name, color in series if pts]
        # keep the two end labels from landing on each other
        if len(ends) == 2 and abs(ends[0][0] - ends[1][0]) < fm0.height():
            hi, lo = sorted(ends, key=lambda e: e[0])
            mid = (hi[0] + lo[0]) / 2
            ends = [(mid - fm0.height() / 2, hi[1], hi[2]),
                    (mid + fm0.height() / 2, lo[1], lo[2])]
        for y, text, color in ends:
            p.setPen(QPen(color, 1))
            p.drawText(int(ml + gw + 10), int(y + fm0.ascent() / 2 - 1), text)

        # hover crosshair
        if self._hover_x is None or self._hover_x < ml or self._hover_x > ml + gw:
            return
        if not cpu_pts and not gpu_pts:
            return
        ref = cpu_pts or gpu_pts
        best_i = min(range(len(ref)), key=lambda i: abs(ref[i][0] - self._hover_x))
        hx = ref[best_i][0]
        p.setPen(QPen(QColor(T['FG_3']), 1))
        p.drawLine(int(hx), 8, int(hx), 8 + gh)
        cv = self.cpu[best_i] if best_i < len(self.cpu) else None
        gv = self.gpu[best_i] if best_i < len(self.gpu) else None
        if cv is not None and cpu_pts:
            _end_dot(p, hx, cpu_pts[best_i][1], T['LIME'])
        if gv is not None and gpu_pts:
            _end_dot(p, hx, gpu_pts[best_i][1], T['FG_2'])
        parts = []
        if cv is not None: parts.append(f'CPU {int(cv)}\u00b0')
        if gv is not None: parts.append(f'GPU {int(gv)}\u00b0')
        if parts:
            _paint_tip(p, hx, 6, '  '.join(parts), w)

class SliderTicks(QWidget):
    """Tick marks + labels aligned with a QSlider's actual track geometry.

    Sits in the layout directly below a slider. Uses
    QStyle.subControlRect(SC_SliderHandle / SC_SliderGroove) to find the
    handle's left/right travel limits, so labels land exactly under the
    handle when the slider is at that value.
    """

    def __init__(self, slider, ticks):
        super().__init__()
        self.slider = slider
        self.ticks = ticks  # list of (value, label)
        self.setFixedHeight(22)
        # Match the slider's expanding horizontal policy so this widget
        # has the same width as the slider above it — otherwise the tick
        # positions (computed from the slider's geometry) won't match
        # this widget's geometry and clicks resolve to the wrong value.
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setCursor(Qt.PointingHandCursor)
        self.setStyleSheet('background: transparent; border: none;')

    def mousePressEvent(self, event):
        """Click a tick to snap the slider exactly to that tick's value."""
        if event.button() != Qt.LeftButton or not self.ticks:
            return super().mousePressEvent(event)
        x_min, x_max = self._track_extents()
        lo, hi = self.slider.minimum(), self.slider.maximum()
        rng = hi - lo if hi > lo else 1
        click_x = event.pos().x()
        best_v, best_dx = self.ticks[0][0], 10**9
        for v, _ in self.ticks:
            vv = max(lo, min(hi, v))
            frac = (vv - lo) / rng
            tx = x_min + int(frac * (x_max - x_min))
            dx = abs(tx - click_x)
            if dx < best_dx:
                best_v, best_dx = vv, dx
        # Only treat as a tick-click if the click was reasonably close
        # to one of the labels (don't hijack random clicks).
        if best_dx <= 24:
            self.slider.setValue(best_v)
            self.slider.sliderReleased.emit()
            event.accept()
        else:
            super().mousePressEvent(event)

    def _track_extents(self):
        """Return (x_at_min, x_at_max) in this widget's coordinates."""
        from PyQt5.QtWidgets import QStyleOptionSlider, QStyle
        opt = QStyleOptionSlider()
        self.slider.initStyleOption(opt)
        style = self.slider.style()
        # Range where the handle's center can sit:
        # slider.minimum() corresponds to handle centered at left end of
        # available track, slider.maximum() at right end.
        handle = style.subControlRect(
            QStyle.CC_Slider, opt, QStyle.SC_SliderHandle, self.slider)
        groove = style.subControlRect(
            QStyle.CC_Slider, opt, QStyle.SC_SliderGroove, self.slider)
        hw = handle.width()
        avail = max(1, groove.width() - hw)
        # the slider's x within its own widget; assume our widget has the
        # same width and starts at x=0 too (true inside a QVBoxLayout)
        x_min = groove.x() + hw // 2
        x_max = x_min + avail
        return x_min, x_max

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w = self.width()
        if w < 4 or not self.ticks:
            return
        x_min, x_max = self._track_extents()
        lo, hi = self.slider.minimum(), self.slider.maximum()
        rng = hi - lo if hi > lo else 1
        p.setFont(qfont(11.5, 500))
        fm = p.fontMetrics()
        for value, label in self.ticks:
            v = max(lo, min(hi, value))
            frac = (v - lo) / rng
            x = x_min + int(frac * (x_max - x_min))
            p.setPen(QPen(QColor(T['HOVER']), 1))
            p.drawLine(x, 0, x, 3)
            p.setPen(QColor(T['FG_3']))
            tw = fm.horizontalAdvance(label)
            lx = max(0, min(w - tw, x - tw // 2))
            p.drawText(lx, fm.ascent() + 6, label)

class Sparkline(QWidget):
    """Compact line graph for a single metric. Auto-scales to data peak.

    Features:
      - Horizontal grid lines (25/50/75% of fixed_max, or quartiles otherwise)
      - Faint vertical time gridlines
      - Hover crosshair + value tooltip when mouse is over the graph
    """

    def __init__(self, max_pts=60, color=None, height=46,
                 fixed_max=None, fmt=None, color2=None,
                 label1='', label2='', ground=None):
        super().__init__()
        self.max_pts = max_pts
        self.color = color or T['LIME']
        self.ground = ground or T['PANEL']   # the surface it is drawn on
        self.color2 = color2          # if set, a second series is drawn
        self.label1 = label1
        self.label2 = label2
        self.fixed_max = fixed_max
        # fmt(v) -> str. Defaults to integer percent-like formatting.
        self.fmt = fmt or (lambda v: f'{v:.1f}' if v < 10 else f'{int(v)}')
        self.data = deque(maxlen=max_pts)
        self.data2 = deque(maxlen=max_pts)
        self._hover_x = None
        self.setFixedHeight(height)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setMouseTracking(True)
        self.setStyleSheet('background: transparent; border: none;')

    def add(self, v):
        self.data.append(max(0.0, float(v)))
        self.update()

    def add_pair(self, v1, v2):
        self.data.append(max(0.0, float(v1)))
        self.data2.append(max(0.0, float(v2)))
        self.update()

    def reset(self):
        self.data.clear()
        self.data2.clear()
        self.update()

    def mouseMoveEvent(self, ev):
        self._hover_x = ev.pos().x()
        self.update()

    def leaveEvent(self, ev):
        self._hover_x = None
        self.update()

    def paintEvent(self, event):
        from PyQt5.QtGui import QPainterPath
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        if w <= 4 or h <= 4:
            return
        top, bot = 5, h - 5            # room for the end dot
        # one dashed faint midline, nothing else
        pen = QPen(QColor(mix(self.ground, T['FG'], .12)), 1, Qt.CustomDashLine)
        pen.setDashPattern([2, 3])
        p.setPen(pen)
        p.drawLine(0, h // 2, w, h // 2)

        n = len(self.data)
        if n < 2:
            return
        has2 = self.color2 is not None and len(self.data2) >= 2
        peak1 = max(self.data) if self.data else 0
        peak2 = max(self.data2) if (has2 and self.data2) else 0
        mx = self.fixed_max if self.fixed_max else max(peak1, peak2, 1.0)
        if mx <= 0:
            mx = 1.0

        def build_pts(series):
            return [(1 + (i * (w - 7) / (self.max_pts - 1)),
                     top + (bot - top) * (1 - min(v, mx) / mx))
                    for i, v in enumerate(series)]

        def draw_series(series, color, fill_alpha=0.12):
            if len(series) < 2:
                return None
            pts = build_pts(series)
            path = QPainterPath()
            path.moveTo(*pts[0])
            for x, y in pts[1:]:
                path.lineTo(x, y)
            if fill_alpha:
                area = QPainterPath(path)
                area.lineTo(pts[-1][0], h)
                area.lineTo(pts[0][0], h)
                area.closeSubpath()
                fill = QColor(color); fill.setAlphaF(fill_alpha)
                p.fillPath(area, fill)
            pen = QPen(QColor(color), 2)
            pen.setJoinStyle(Qt.RoundJoin); pen.setCapStyle(Qt.RoundCap)
            p.setPen(pen); p.setBrush(Qt.NoBrush)
            p.drawPath(path)
            _end_dot(p, pts[-1][0], pts[-1][1], color, self.ground)
            return pts

        # When two series share a chart, only the first carries a fill
        pts = draw_series(self.data, self.color)
        pts2 = draw_series(self.data2, self.color2, 0) if has2 else None

        # hover crosshair + value
        if self._hover_x is None or not (0 <= self._hover_x < w):
            return
        best_i = min(range(len(pts)), key=lambda i: abs(pts[i][0] - self._hover_x))
        hx, hy = pts[best_i]
        p.setPen(QPen(QColor(T['FG_3']), 1))
        p.drawLine(int(hx), 0, int(hx), h)
        _end_dot(p, hx, hy, self.color, self.ground)
        if pts2 and best_i < len(pts2):
            _end_dot(p, pts2[best_i][0], pts2[best_i][1], self.color2, self.ground)
        if has2:
            v1 = self.data[best_i]
            v2 = self.data2[best_i] if best_i < len(self.data2) else 0
            t1 = f'{self.label1}{self.fmt(v1)}' if self.label1 else self.fmt(v1)
            t2 = f'{self.label2}{self.fmt(v2)}' if self.label2 else self.fmt(v2)
            text = f'{t1} · {t2}'
        else:
            text = self.fmt(self.data[best_i])
        _paint_tip(p, hx, 0, text, w)

class CpuCoreGrid(QWidget):
    """Per-core utilization as the design system's .coregrid heatmap:
    square cells, fill graded by load (idle/med/hi/max), core index
    centred in each cell. Hover a cell for "CORE N · xx%"."""

    GAP = 3
    MIN_CELL = 20
    MAX_CELL = 34

    def __init__(self, count):
        super().__init__()
        self.count = count
        self.values = [0] * count
        self.setMouseTracking(True)
        self._hover_i = None
        self.setStyleSheet('background: transparent; border: none;')
        self.setMinimumHeight(self.MIN_CELL)

    def set_values(self, vals):
        self.values = vals[:self.count] + [0] * (self.count - len(vals))
        self.update()

    def _layout(self):
        w = max(1, self.width())
        n = max(1, self.count)
        gap = self.GAP
        cell = (w - gap * (n - 1)) // n
        if cell >= self.MIN_CELL:
            cols = n
            cell = min(self.MAX_CELL, cell)
        else:
            cell = self.MIN_CELL
            cols = max(1, (w + gap) // (cell + gap))
        rows = (n + cols - 1) // cols
        return cell, gap, cols, rows

    def _sync_height(self):
        cell, gap, cols, rows = self._layout()
        h = rows * cell + (rows - 1) * gap
        if self.height() != h:
            self.setFixedHeight(h)

    def resizeEvent(self, ev):
        self._sync_height()
        super().resizeEvent(ev)

    def _cell_rect(self, i):
        cell, gap, cols, _ = self._layout()
        r, c = divmod(i, cols)
        return c * (cell + gap), r * (cell + gap), cell, cell

    def _index_at(self, pos):
        cell, gap, cols, _ = self._layout()
        step = cell + gap
        c, r = pos.x() // step, pos.y() // step
        if c >= cols or pos.x() - c * step > cell or pos.y() - r * step > cell:
            return None
        i = int(r * cols + c)
        return i if 0 <= i < self.count else None

    def mouseMoveEvent(self, ev):
        self._hover_i = self._index_at(ev.pos())
        self.update()

    def leaveEvent(self, ev):
        self._hover_i = None
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        cell, gap, cols, rows = self._layout()
        p.setFont(qfont(max(9, min(11.5, cell // 3 + 1)), 700))
        fm = p.fontMetrics()
        for i, v in enumerate(self.values):
            v = max(0, min(100, v))
            x, y, cw, ch = self._cell_rect(i)
            # Neutral ramp, --raised (idle) to --fg (flat out); the ink
            # flips to --inv-fg only on the solid step.
            if v > 88:
                bg, fg = T['RAMP_3'], T['INV_FG']
            elif v > 60:
                # the mid step is light-ish in dark mode: dark ink there
                bg, fg = T['RAMP_2'], (T['INV_FG'] if T['DARK'] else T['FG'])
            elif v > 25:
                bg, fg = T['RAMP_1'], T['FG']
            else:
                bg, fg = T['RAMP_0'], T['FG_3']
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(bg))
            p.drawRoundedRect(QRectF(x, y, cw, ch), 6, 6)
            text = str(i)
            p.setPen(QPen(QColor(fg)))
            p.drawText(x + (cw - fm.horizontalAdvance(text)) // 2,
                       y + (ch + fm.ascent() - fm.descent()) // 2, text)
        if self._hover_i is None or self._hover_i >= len(self.values):
            return
        i = self._hover_i
        x, y, cw, ch = self._cell_rect(i)
        p.setPen(QPen(QColor(T['FG_2']), 1)); p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(QRectF(x + .5, y + .5, cw - 1, ch - 1), 6, 6)
        _paint_tip(p, x + cw, max(0, min(y, self.height() - 22)),
                   f'Core {i} · {self.values[i]}%', self.width())

class LOQControl(QWidget):
    _update_done = pyqtSignal(str)

    def __init__(self):
        super().__init__()
        # Fonts and the native palette first: every widget built below
        # resolves Manrope and the v5 colours at construction.
        register_fonts()
        _app = QApplication.instance()
        _app.setPalette(qpalette(T))
        _app.setFont(qfont(13))
        self.setWindowTitle('LOQ Control')
        self.setWindowIcon(_build_icon())
        self.setMinimumSize(820, 640)
        self.resize(1100, 880)
        self.setStyleSheet(f'background-color: {T["PAGE"]};')
        self.cfg = load_config()
        self.cpu_zone = find_cpu_zone()
        self.bat_path = find_battery()
        self.cpu_freq_paths = sorted(
            glob.glob('/sys/devices/system/cpu/cpu*/cpufreq/scaling_cur_freq'))
        self.n_cores = len(self.cpu_freq_paths) or 1
        self.gpu_power_default = 45
        self._pl_user_set = False
        self._prev_throttle = int(read_sys(
            '/sys/devices/system/cpu/cpu0/thermal_throttle/'
            'package_throttle_count') or '0')
        self._prev_stat = read_cpu_stat()
        self._prev_cores = read_per_core_stats()
        self._prev_net = read_net_stats()
        self._prev_disk = read_disk_stats()
        self._prev_time = time.monotonic()
        # CPU package energy tracking for system power (W) calc.
        # The RAPL energy_uj file is root-only since the PLATYPUS
        # mitigations — chmod it once at startup so refreshes can read
        # it as the user.
        fix_rapl_perms()
        self._cpu_energy_prev = (read_cpu_package_energy_uj(),
                                 time.monotonic())
        self._last_cpu_w = 0.0
        # Last sample-tick timestamps for long-span battery sparklines
        self._battery_spark_last = 0.0
        self.rapl = get_rapl_info()
        self._update_done.connect(self._on_update_done)
        log_battery_history(self.bat_path)
        self.initUI()
        self._setup_tray()
        self._setup_shortcuts()
        self._auto_apply_oc()
        # The factory PL1, read before ours is applied: Auto goes back to it.
        # (A restart while our limit is in force would read ours, so the first
        # value seen is kept in the config.)
        self._tdp_factory = self.cfg.get('cpu_power_factory') or (
            self.rapl[0] if self.rapl and not self.cfg.get('cpu_power_limit') else None)
        self._restore_tdp()
        self._tdp_timer = QTimer(self)
        self._tdp_timer.timeout.connect(self._enforce_tdp)
        self._tdp_timer.start(10_000)
        # Restore slider positions from config — only when auto-apply is on,
        # because only then were those values actually applied. Otherwise the
        # sliders would show an overclock that is not in effect.
        applied = self.cfg.get('auto_apply_oc', False)
        pl = self.cfg.get('oc_power_limit', 0) if applied else 0
        gc = self.cfg.get('oc_gpu_clock', 0) if applied else 0
        mc = self.cfg.get('oc_mem_clock_idx', 0) if applied else 0
        # Restore the slider positions silently (blockSignals avoids
        # re-applying the OC), then re-evaluate each AUTO chip against
        # the freshly-loaded value — otherwise the chip stays lit from
        # construction time when the slider sat at its auto default.
        def _sync_auto(btn, slider):
            if btn is not None and hasattr(btn, '_update_active'):
                btn._update_active(slider.value())

        if pl > 0:
            self.pl_slider.blockSignals(True)
            self.pl_slider.setValue(pl)
            self.pl_slider.blockSignals(False)
            self.pl_val.setText(f'{pl} W')
        _sync_auto(getattr(self, 'pl_auto_btn', None), self.pl_slider)
        if gc >= GPU_CLOCK_MIN:
            self.gc_slider.blockSignals(True)
            self.gc_slider.setValue(gc)
            self.gc_slider.blockSignals(False)
            self.gc_val.setText(f'{gc} MHz')
        _sync_auto(getattr(self, 'gc_auto_btn', None), self.gc_slider)
        if mc > 0:
            self.mc_slider.blockSignals(True)
            self.mc_slider.setValue(mc)
            self.mc_slider.blockSignals(False)
            self.mc_val.setText(MEM_LABELS[mc])
        _sync_auto(getattr(self, 'mc_auto_btn', None), self.mc_slider)
        # IN EFFECT was painted before the sliders were restored above;
        # repaint it against the restored values.
        self.refresh_oc_live()
        # Start with focus on the page, not on the first tab — otherwise its
        # focus ring shows until something else is clicked.
        self._scroll.setFocus()

    def initUI(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # Chrome — the top bar and the view strip — sits OUTSIDE the scroll
        # area, as it does in the console: opaque, edge to edge, and it does
        # not scroll away with the panels.
        # Four views instead of eleven stacked cards in one scroll. Sensors,
        # profile, overclock, keyboard and battery in one column meant
        # scrolling past a live graph to find conservation mode. The switcher
        # lives in the top bar, beside the wordmark, as in the console.
        self.tabs = NavTabs(['Monitor', 'Power', 'Battery', 'System'])
        self.hud = TopBar(self.tabs)
        outer.addWidget(self.hud)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setStyleSheet(SCROLL_STYLE)
        container = GridBackdrop()
        root = QVBoxLayout(container)
        root.setSpacing(16)
        root.setContentsMargins(28, 8, 28, 16)

        self.pages = StackedPages()
        self.pages.setStyleSheet('background: transparent;')
        for cards in (
            # MONITOR — what the machine is doing right now.
            [(self._build_sensors_card(), 2),
             (self._build_activity_card(), 2),
             (self._build_temp_graph_card(), 2)],
            # POWER — the knobs that change how hard it runs.
            [(self._build_profile_card(), 1),
             (self._build_gpu_mode_card(), 1),
             (self._build_overclock_card(), 2)],
            # BATTERY — charge, health, and the one control that protects it.
            [(self._build_battery_card(), 2)],
            # SYSTEM — everything about the machine rather than its load.
            [(self._build_kbd_card(), 1),
             (self._build_toggles_card(), 1),
             (self._build_updates_card(), 2)],
        ):
            self.pages.addWidget(self._page(cards))

        self.tabs.changed.connect(self.pages.setCurrentIndex)
        root.addWidget(self.pages)
        root.addStretch()

        disclaimer = QLabel(
            '\u201cLOQ\u201d and the LOQ logo are trademarks of Lenovo. '
            'Not affiliated with or endorsed by Lenovo.')
        disclaimer.setFont(mkfont(12))
        disclaimer.setAlignment(Qt.AlignCenter)
        disclaimer.setWordWrap(True)
        disclaimer.setStyleSheet(label_css(T['FG_3'], 'padding: 8px 20px 0 20px;'))
        root.addWidget(disclaimer)
        scroll.setWidget(container)
        self._scroll = scroll
        outer.addWidget(scroll, 1)
        outer.addWidget(StatusBar())

        self.refresh_all()
        self.sensor_timer = QTimer()
        self.sensor_timer.timeout.connect(self.refresh_sensors)
        self.sensor_timer.timeout.connect(self.refresh_battery)
        # Performance profile can change out from under us via Fn+Q or an
        # AC plug/unplug — a cheap sysfs read is enough to keep the UI
        # in sync without listening on D-Bus.
        self.sensor_timer.timeout.connect(self.refresh_profile)
        # IN EFFECT only matters while the Power view is on screen, and it
        # costs an nvidia-smi call, so it is not polled otherwise.
        self.sensor_timer.timeout.connect(
            lambda: self.pages.currentIndex() == 1 and self.isVisible()
            and self.refresh_oc_live())
        self.sensor_timer.start(3000)

    # ── widget helpers ────────────────────────────────────────────────

    def _btn(self, text, fs=14, kind='default'):
        # v5 .btn: a 40px pill, sentence case, 14px/600.
        b = QPushButton(text)
        b.setFixedHeight(BTN_H)
        b.setFont(mkfont(fs, weight=600))
        b.setCursor(Qt.PointingHandCursor)
        b.setStyleSheet(btn_css(kind))
        return b

    @staticmethod
    def _ghost_css():
        return btn_css('default')

    def _header(self, text, idx=None, note=None):
        """v5 .panel-head: the title (17px/700, tight) and an optional dim
        note on one line, no rule under it. The old A.1 / B.2 indices are
        gone — they numbered nothing a reader needs."""
        row = QWidget()
        row.setObjectName('panelHead')
        row.setStyleSheet('background: transparent;')
        row.setMinimumHeight(36)
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0); h.setSpacing(10)
        l = QLabel(text)
        l.setFont(qfont(17, 700, tracking=-0.02))
        l.setStyleSheet(label_css(T['FG']))
        h.addWidget(l)
        if note:
            n = QLabel(note)
            n.setFont(mkfont(13))
            n.setStyleSheet(label_css(T['FG_3']))
            h.addWidget(n)
        h.addStretch()
        row._title = l
        self._last_head = row
        return row

    def _sub_header(self, text):
        l = QLabel(text)
        l.setFont(mkfont(14, weight=700))
        l.setStyleSheet(label_css(T['FG']))
        return l

    def _info(self, text=''):
        l = QLabel(text)
        l.setFont(mkfont(13))
        l.setWordWrap(True)
        l.setStyleSheet(label_css(T['FG_3']))
        return l

    def _rule(self):
        sep = QFrame(); sep.setFixedHeight(1)
        sep.setStyleSheet(f'background: {T["LINE"]}; border: none;')
        return sep

    def _set_btn_active(self, b, active):
        # Option buttons live in a Seg; the Seg owns the "selected" face.
        # Refreshes call this every tick, so it only acts on a change.
        if getattr(b, '_active_state', None) is active:
            return
        b._active_state = active
        seg = getattr(b, '_seg', None)
        if seg is not None:
            if active:
                seg.setActive(seg.buttons.index(b))
            elif seg.active() == seg.buttons.index(b):
                seg.setActive(-1)

    def _seg(self, labels, cols=None):
        """A hardware-driven segmented control: clicks run the caller's
        handler; the face moves when refresh reads the new state back."""
        seg = Seg(labels, cols=cols, driven=True, height=34)
        for b in seg.buttons:
            b._seg = seg
        return seg

    def _switch(self, w=None):
        return ToggleSwitch()

    def _style_switch(self, b, on):
        b.setText('ON' if on else 'OFF')
        # Cache the last applied state — refresh handlers call this every
        # tick, and a repaint per tick per switch is wasted work.
        if getattr(b, '_switch_state', None) is on:
            return
        b._switch_state = on
        b.update_state(on)

    def _toggle_row(self, name, desc=None):
        # v5 .set: title (15px/600) and an optional dim description on the
        # left, the switch on the right.
        row = QHBoxLayout(); row.setSpacing(16)
        row.setContentsMargins(0, 6, 0, 6)
        col = QVBoxLayout(); col.setSpacing(2)
        l = QLabel(name); l.setFont(mkfont(15, weight=600))
        l.setWordWrap(True)
        l.setStyleSheet(label_css(T['FG']))
        col.addWidget(l)
        if desc:
            d = QLabel(desc); d.setFont(mkfont(13)); d.setWordWrap(True)
            d.setStyleSheet(label_css(T['FG_3']))
            col.addWidget(d)
        row.addLayout(col, 1)
        b = self._switch(); row.addWidget(b, 0, Qt.AlignVCenter)
        return row, b

    def _val_row(self, name):
        # key left (--oj-ink-2), the value right-aligned in Manrope 600
        row = QHBoxLayout(); row.setSpacing(12)
        l = QLabel(name); l.setFont(mkfont(14))
        l.setStyleSheet(label_css(T['FG_2']))
        l.setMinimumWidth(150); row.addWidget(l, 0, Qt.AlignTop); row.addStretch()
        v = QLabel('--'); v.setFont(qfont(14, 600))
        v.setStyleSheet(label_css(T['FG']))
        v.setWordWrap(True)
        v.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        row.addWidget(v, 1)
        return row, v

    # ── card builders ─────────────────────────────────────────────────

    def _page(self, cards):
        """One tab's worth of cards in a two-column grid.

        `cards` is [(widget, span)] where span is 1 or 2 columns. A span-1
        card pairs with the next span-1 card on the same row; anything else
        takes the full width. Keeping the packing here rather than at each
        call site means a card can move between tabs without its layout
        travelling with it.
        """
        page = QWidget()
        page.setStyleSheet('background: transparent;')
        g = QGridLayout(page)
        g.setSpacing(16)
        g.setContentsMargins(0, 0, 0, 0)
        g.setColumnStretch(0, 1)
        g.setColumnStretch(1, 1)

        row, col = 0, 0
        for widget, span in cards:
            if span >= 2:
                if col:                     # close a half-filled row first
                    row += 1
                    col = 0
                g.addWidget(widget, row, 0, 1, 2)
                row += 1
            else:
                g.addWidget(widget, row, col)
                col += 1
                if col > 1:
                    row += 1
                    col = 0

        g.setRowStretch(row + 1, 1)
        return page

    def _card(self):
        c = Panel()
        # Named so CARD_STYLE targets THIS frame only. An unqualified QFrame
        # rule repainted every separator, tile and rule nested inside it.
        c.setObjectName('card')
        c.setStyleSheet(CARD_STYLE)
        c.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        v = QVBoxLayout(c)
        # v5 .panel.pad: 22px insets, the head sits in them
        v.setContentsMargins(22, 18, 22, 22); v.setSpacing(12)
        return c, v

    def _build_sensors_card(self):
        card, vbox = self._card()
        vbox.addWidget(self._header('Sensors'))

        self._sensor_tiles = {}

        # CPU + GPU subheaders side-by-side
        sub_row = QHBoxLayout(); sub_row.setSpacing(10)
        cpu_sub_w = QWidget()
        cpu_sub_w.setLayout(self._device_subheader(
            'CPU', cpu_model_short() + f' · {self.n_cores} threads'))
        cpu_sub_w.setStyleSheet('background: transparent;')
        gpu_sub_w = QWidget()
        gpu_sub_w.setLayout(self._device_subheader(
            'GPU', gpu_model_short()))
        gpu_sub_w.setStyleSheet('background: transparent;')
        sub_row.addWidget(cpu_sub_w, 1)
        sub_row.addWidget(gpu_sub_w, 1)
        vbox.addLayout(sub_row)

        # Single grid: CPU left col, GPU right col, similar graphs paired
        grid = QGridLayout(); grid.setSpacing(TILE_GAP)
        grid.setColumnStretch(0, 1); grid.setColumnStretch(1, 1)

        self._sensor_tiles['cpu_util'] = self._make_metric_tile(
            'CPU usage', primary='--%', secondary='peak --',
            fixed_max=100, fmt=lambda v: f'{int(v)}%')
        self._sensor_tiles['uptime'] = self._make_metric_tile(
            'Uptime', primary='--', secondary='since boot')
        # Uptime is monotonic — sparkline would be a flat slope, hide it
        self._sensor_tiles['uptime']['spark'].setVisible(False)
        self._sensor_tiles['cpu_clk'] = self._make_metric_tile(
            'CPU clock', primary='-- MHz', secondary='',
            fmt=lambda v: f'{int(v)} MHz')
        self._sensor_tiles['cpu_tmp'] = self._make_metric_tile(
            'CPU temperature', primary='--°C', secondary='peak --',
            fixed_max=105, fmt=lambda v: f'{int(v)}°C')
        self._sensor_tiles['cpu_fan'] = self._make_metric_tile(
            'CPU fan', primary='-- RPM', secondary='',
            fmt=lambda v: f'{int(v)} RPM')
        self._sensor_tiles['gpu_util'] = self._make_metric_tile(
            'GPU usage', primary='--%', secondary='peak --',
            fixed_max=100, fmt=lambda v: f'{int(v)}%')
        self._sensor_tiles['gpu_mem'] = self._make_metric_tile(
            'GPU memory clock', primary='-- MHz', secondary='',
            fmt=lambda v: f'{int(v)} MHz')
        self._sensor_tiles['gpu_clk'] = self._make_metric_tile(
            'GPU clock', primary='-- MHz', secondary='',
            fmt=lambda v: f'{int(v)} MHz')
        self._sensor_tiles['gpu_vram'] = self._make_metric_tile(
            'VRAM', show_bar=True, bar_max=100,
            primary='-- / -- GB', secondary='--',
            fmt=lambda v: f'{v:.1f} GB')
        self._sensor_tiles['loadavg'] = self._make_metric_tile(
            'Load average',
            primary='-- · -- · --', secondary='1m · 5m · 15m',
            fmt=lambda v: f'{v:.2f}')
        self._sensor_tiles['gpu_tmp'] = self._make_metric_tile(
            'GPU temperature', primary='--°C', secondary='peak --',
            fixed_max=105, fmt=lambda v: f'{int(v)}°C')
        self._sensor_tiles['gpu_fan'] = self._make_metric_tile(
            'GPU fan', primary='-- RPM', secondary='',
            fmt=lambda v: f'{int(v)} RPM')

        # Row 0: UTIL    / UTIL
        # Row 1: POWER   / MEM CLK
        # Row 2: CLOCK   / CLOCK
        # Row 3: TEMP    / TEMP
        # Row 4: FAN     / FAN
        self._place(grid, self._sensor_tiles['cpu_util']['frame'], 0, 0)
        self._place(grid, self._sensor_tiles['gpu_util']['frame'], 0, 1)
        self._place(grid, self._sensor_tiles['uptime']['frame'], 1, 0)
        self._place(grid, self._sensor_tiles['gpu_mem']['frame'], 1, 1)
        self._place(grid, self._sensor_tiles['cpu_clk']['frame'], 2, 0)
        self._place(grid, self._sensor_tiles['gpu_clk']['frame'], 2, 1)
        self._place(grid, self._sensor_tiles['loadavg']['frame'], 3, 0)
        self._place(grid, self._sensor_tiles['gpu_vram']['frame'], 3, 1)
        self._place(grid, self._sensor_tiles['cpu_tmp']['frame'], 4, 0)
        self._place(grid, self._sensor_tiles['gpu_tmp']['frame'], 4, 1)
        self._place(grid, self._sensor_tiles['cpu_fan']['frame'], 5, 0)
        self._place(grid, self._sensor_tiles['gpu_fan']['frame'], 5, 1)
        vbox.addLayout(grid)

        # Per-core bar chart
        cl = QLabel('Per-core usage')
        cl.setFont(mkfont(14, weight=700))
        cl.setStyleSheet(label_css(T['FG'], 'margin-top: 8px;'))
        vbox.addWidget(cl)
        self.core_grid = CpuCoreGrid(self.n_cores)
        vbox.addWidget(self.core_grid)
        return card

    def _build_temp_graph_card(self):
        card, vbox = self._card()
        vbox.addWidget(self._header('Temperature', note='last 3 minutes'))
        self.temp_graph = TempGraph(60)
        vbox.addWidget(self.temp_graph)
        return card

    def _build_battery_card(self):
        card, vbox = self._card()
        hdr = QHBoxLayout()
        hdr.addWidget(self._header('Battery'), 1)
        # v5 .tag: dot + word, neutral unless it is a state worth colour
        self.batt_tag = StateTag()
        self.batt_tag.set_state('—', None)
        hdr.addWidget(self.batt_tag, 0, Qt.AlignVCenter)
        vbox.addLayout(hdr)

        # Battery model / design capacity subheader
        bp = self.bat_path
        det = '—'
        if bp:
            model = (read_sys(f'{bp}/model_name') or '').strip()
            mfr = (read_sys(f'{bp}/manufacturer') or '').strip()
            try:
                design_uwh = int(read_sys(f'{bp}/energy_full_design') or '0')
                if design_uwh > 0:
                    design_wh = design_uwh / 1e6
                    parts = [model] if model else []
                    if mfr and mfr not in (model or ''):
                        parts.append(mfr)
                    parts.append(f'{design_wh:.0f} Wh design')
                    det = ' · '.join(parts)
            except (ValueError, TypeError):
                pass
        self._battery_subheader = self._device_subheader('Cell', det)
        vbox.addLayout(self._battery_subheader)

        # Tile grid
        grid = QGridLayout(); grid.setSpacing(TILE_GAP)
        grid.setColumnStretch(0, 1); grid.setColumnStretch(1, 1)
        self._batt_tiles = {}
        self._batt_tiles['charge'] = self._make_metric_tile(
            'Charge', show_bar=True, bar_max=100,
            primary='--%', secondary='--',
            fixed_max=100, fmt=lambda v: f'{int(v)}%')
        # Battery's own power_now reading — what the battery is sourcing
        # or sinking. Will be tiny on AC (just trickle maintenance),
        # meaningful when discharging.
        self._batt_tiles['batt_draw'] = self._make_metric_tile(
            'Battery draw',
            primary='-- W', secondary='peak --',
            fmt=lambda v: f'{v:.2f} W')
        # CPU package (RAPL) + GPU (nvidia-smi power.draw) — the bulk
        # of what's actually being consumed by the system, regardless
        # of whether AC is plugged in.
        self._batt_tiles['system_power'] = self._make_metric_tile(
            'System power',
            primary='-- W', secondary='CPU -- · GPU --',
            fmt=lambda v: f'{v:.1f} W')
        self._batt_tiles['health'] = self._make_metric_tile(
            'Health', show_bar=True, bar_max=100,
            primary='--%', secondary='--',
            fixed_max=100, fmt=lambda v: f'{int(v)}%')
        # Seed health sparkline with historical readings so it has a curve.
        try:
            if os.path.exists(HISTORY_FILE):
                with open(HISTORY_FILE) as f:
                    pts = []
                    for line in f:
                        line = line.strip()
                        if not line:
                            continue
                        parts = line.split(',')
                        if len(parts) >= 2:
                            try:
                                pts.append(float(parts[1]))
                            except ValueError:
                                pass
                    for v in pts[-60:]:
                        self._batt_tiles['health']['spark'].add(v)
        except Exception:
            pass
        # CHARGE | HEALTH / BATTERY DRAW | SYSTEM POWER
        self._place(grid, self._batt_tiles['charge']['frame'], 0, 0)
        self._place(grid, self._batt_tiles['health']['frame'], 0, 1)
        self._place(grid, self._batt_tiles['batt_draw']['frame'], 1, 0)
        self._place(grid, self._batt_tiles['system_power']['frame'], 1, 1)
        vbox.addLayout(grid)

        # History caption
        self.batt_hist_lbl = self._info('')
        self.batt_hist_lbl.setStyleSheet(label_css(T['FG_3'], 'padding-top: 4px;'))
        vbox.addWidget(self.batt_hist_lbl)
        hist = battery_history_summary()
        if hist:
            self.batt_hist_lbl.setText(
                f'Tracking since {hist["since"]} · {hist["n"]} entries · '
                f'started at {hist["first_h"]}% health')

        vbox.addWidget(self._rule())

        cr, self.cons_btn = self._toggle_row(
            'Conservation mode',
            'Keeps the battery between 75 and 80% to extend its lifespan')
        self.cons_btn.clicked.connect(self.toggle_conservation)
        vbox.addLayout(cr)
        return card

    def _build_profile_card(self):
        card, vbox = self._card()
        vbox.addWidget(self._header('Performance profile'))
        self.profile_status = self._info()
        vbox.addWidget(self.profile_status)
        self.profile_btns = {}
        prof = [('quiet', 'Quiet'), ('balanced', 'Balanced'),
                ('balanced-performance', 'Balanced performance'),
                ('performance', 'Performance')]
        seg = self._seg([l for _, l in prof], cols=2)
        for (key, _), b in zip(prof, seg.buttons):
            b.clicked.connect(lambda _, m=key: self.set_profile(m))
            self.profile_btns[key] = b
        vbox.addWidget(seg)

        if self.rapl:
            tdp_max = self.rapl[1]
            tdp_default = self.rapl[0]
            # Reasonable mid-range tick
            mid = (tdp_max // 10) * 5  # round down to a multiple of 5
            tdp_panel, self.tdp_slider, self.tdp_val, self.tdp_auto_btn = (
                self._oc_panel(
                    'CPU power limit', 5, tdp_max, tdp_default,
                    value_fmt=lambda v: f'{int(v)} W',
                    snap=5, tick_interval=5, major_tick_every=25,
                    ticks=[(5, '5'), (25, '25'),
                           (mid, str(mid)),
                           (tdp_max, str(tdp_max))],
                    hint=f'5 W steps · default {tdp_default} W · '
                         f'Auto = factory default',
                    auto_value=tdp_default,
                    on_auto=self._cpu_tdp_auto))
            self.tdp_slider.valueChanged.connect(
                lambda v: self.tdp_val.setText(f'{v} W'))
            self.tdp_slider.sliderReleased.connect(self._apply_tdp)
            vbox.addWidget(tdp_panel)

        vbox.addStretch()
        return card

    def _build_gpu_mode_card(self):
        card, vbox = self._card()
        vbox.addWidget(self._header('GPU mode'))
        self.gpu_mode_status = self._info()
        vbox.addWidget(self.gpu_mode_status)
        self.gpu_mode_btns = {}
        modes = [('on-demand', 'Hybrid'), ('intel', 'Intel'), ('nvidia', 'NVIDIA')]
        seg = self._seg([l for _, l in modes])
        for (key, _), b in zip(modes, seg.buttons):
            b.clicked.connect(lambda _, m=key: self.set_gpu_mode(m))
            self.gpu_mode_btns[key] = b
        vbox.addWidget(seg)
        vbox.addWidget(self._info('Takes effect after a reboot.'))
        vbox.addStretch()
        return card

    def _build_overclock_card(self):
        card, vbox = self._card()
        hdr = QHBoxLayout()
        hdr.addWidget(self._header('GPU overclock'), 1)
        self.oc_note = QLabel()
        self.oc_note.setFont(mkfont(13))
        self.oc_note.setStyleSheet(label_css(T['FG_3']))
        hdr.addWidget(self.oc_note, 0, Qt.AlignVCenter)
        vbox.addLayout(hdr)
        self._paint_oc_note()
        self.oc_status = self._info()
        vbox.addWidget(self.oc_status)

        # What is actually in effect, read back from the driver. The sliders
        # say what was ASKED for; on this GPU the two often differ (Dynamic
        # Boost sets the enforced power limit live, and P2 caps memory), and
        # a control panel that only shows the request is guessing.
        live = QFrame(); live.setObjectName('ocLive')
        # a read-out tile inside the card: --oj-tile, no edge
        live.setStyleSheet(
            f'QFrame#ocLive {{ background: {T["RAISED"]}; border: none; '
            f'border-radius: {R_TILE}px; }}')
        ll = QVBoxLayout(live)
        ll.setContentsMargins(18, 14, 18, 14); ll.setSpacing(8)
        cap = QLabel('In effect now')
        cap.setFont(mkfont(13, weight=500))
        cap.setStyleSheet(label_css(T['FG_3']))
        ll.addWidget(cap)
        self.oc_live = {}
        for key, name in (('tgp', 'Power limit'), ('core', 'Core clock'),
                          ('mem', 'Memory clock')):
            r, v = self._val_row(name)
            v.setTextFormat(Qt.RichText)
            self.oc_live[key] = v
            ll.addLayout(r)
        vbox.addWidget(live)

        # \u2500\u2500 Power Limit \u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500
        pl_panel, self.pl_slider, self.pl_val, self.pl_auto_btn = (
            self._oc_panel(
                'Power limit', 45, 100, 45,
                value_fmt=lambda v: f'{int(v)} W',
                snap=5, tick_interval=5, major_tick_every=15,
                ticks=[(45, '45'), (60, '60'), (75, '75'),
                       (90, '90'), (100, '100')],
                hint='5 W steps \u00b7 45 W base \u00b7 100 W vBIOS max \u00b7 '
                     'Auto = factory default',
                auto_value=45,  # placeholder \u2014 updated by refresh_overclock
                on_auto=self._gpu_pl_auto))
        self.pl_slider.valueChanged.connect(
            lambda v: self.pl_val.setText(f'{v} W'))
        self.pl_slider.sliderReleased.connect(self._apply_power_limit)
        vbox.addWidget(pl_panel)

        # \u2500\u2500 GPU Clock Min \u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500
        gc_panel, self.gc_slider, self.gc_val, self.gc_auto_btn = self._oc_panel(
            'GPU clock floor', 0, 3090, 0,
            value_fmt=lambda v: ('Auto' if v < GPU_CLOCK_MIN
                                 else f'{int(v)} MHz'),
            snap_fn=_gpu_clock_snap, tick_interval=200,
            major_tick_every=200,
            ticks=[(0, 'Auto'),
                   (1000, '1000'), (1500, '1500'),
                   (2000, '2000'), (2500, '2500'), (3090, '3090')],
            hint='Locks the floor, not an overclock \u00b7 the GPU still '
                 'boosts only as far as heat allows \u00b7 a floor above what '
                 'it reaches just stops it idling down',
            auto_value=0, on_auto=self._apply_gpu_clock)
        self.gc_slider.valueChanged.connect(self._on_gc_change)
        self.gc_slider.sliderReleased.connect(self._apply_gpu_clock)
        vbox.addWidget(gc_panel)

        # \u2500\u2500 Memory Clock \u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500
        mc_panel, self.mc_slider, self.mc_val, self.mc_auto_btn = self._oc_panel(
            'Memory clock', 0, 3, 0,
            value_fmt=lambda v: MEM_LABELS[int(v)],
            snap=1, tick_interval=1, major_tick_every=1,
            ticks=[(0, 'Auto'),
                   (1, '9 GHz'), (2, '11 GHz'), (3, '12 GHz')],
            hint='Locks memory, not an overclock \u00b7 12 GHz is stock max '
                 '\u00b7 the driver still caps it at 11 GHz in P2 (compute work)',
            auto_value=0, on_auto=self._apply_mem_clock)
        self.mc_slider.valueChanged.connect(self._on_mc_change)
        self.mc_slider.sliderReleased.connect(self._apply_mem_clock)
        vbox.addWidget(mc_panel)

        # \u2500\u2500 Actions row \u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500
        actions = QHBoxLayout(); actions.setSpacing(10)
        reset = self._btn('Reset to defaults')
        reset.clicked.connect(self._reset_overclock)
        actions.addWidget(reset)
        actions.addStretch()
        vbox.addLayout(actions)

        vbox.addWidget(self._rule())

        ar, self.auto_oc_sw = self._toggle_row(
            'Apply at startup',
            'Saves the current overclock and applies it when the app starts. '
            'Off: nothing is applied at startup.')
        self.auto_oc_sw.clicked.connect(self._toggle_auto_oc)
        self._style_switch(self.auto_oc_sw, self.cfg.get('auto_apply_oc', False))
        vbox.addLayout(ar)
        return card

    def _oc_panel(self, title, lo, hi, default, value_fmt,
                  snap=None, snap_fn=None, tick_interval=None,
                  major_tick_every=None, ticks=None, hint=None,
                  auto_value=None, on_auto=None):
        """Build a card-style overclock control panel.

        ticks: list of (value, label) drawn under the slider, aligned to
        the slider's actual track geometry via SliderTicks.
        auto_value / on_auto: enable an "Auto" chip in the header that
        sets the slider to auto_value and (optionally) calls on_auto().
        """
        panel = QFrame()
        panel.setObjectName('ocPanel')
        # v5: a tile inside the card — the surface step separates it
        panel.setStyleSheet(
            f'QFrame#ocPanel {{ background: {T["RAISED"]}; border: none; '
            f'border-radius: {R_TILE}px; }}')
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(18, 14, 18, 14); lay.setSpacing(6)

        hdr = QHBoxLayout(); hdr.setSpacing(10)
        name = QLabel(title)
        name.setFont(mkfont(15, weight=600))
        name.setStyleSheet(label_css(T['FG']))
        hdr.addWidget(name)
        hdr.addStretch()
        auto_btn = None
        if auto_value is not None:
            auto_btn = QPushButton('Auto')
            auto_btn.setFont(mkfont(13, weight=600))
            auto_btn.setCursor(Qt.PointingHandCursor)
            auto_btn.setFixedHeight(30)
            # Pre-baked stylesheets for the two states. Swapped directly
            # via setStyleSheet — Qt re-applies stylesheets reliably this
            # way; the dynamic-property approach (setProperty + polish)
            # is finicky across themes / Qt versions.
            # v5 .chip: off is a --oj-raised pill on the tile; on is the
            # white pill with black ink — the selected choice.
            auto_btn._style_off = (
                f'QPushButton {{ background: {T["HOVER"]}; '
                f'color: {T["FG_2"]}; '
                f'border: 2px solid transparent; border-radius: 15px; '
                f'padding: 0 12px; }} '
                f'QPushButton:hover {{ color: {T["FG"]}; '
                f'background: {mix(T["HOVER"], T["FG"], .08)}; }} '
                f'QPushButton:focus {{ border-color: {T["ACC"]}; }}')
            auto_btn._style_on = (
                f'QPushButton {{ background: {T["INV"]}; '
                f'color: {T["INV_FG"]}; '
                f'border: 2px solid transparent; border-radius: 15px; '
                f'padding: 0 12px; }} '
                f'QPushButton:focus {{ border-color: {T["ACC"]}; }}')
            auto_btn.setStyleSheet(auto_btn._style_off)
            hdr.addWidget(auto_btn)
        val = FigureLabel(value_fmt(default), size=20)
        val.setMinimumWidth(104)
        val.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        hdr.addWidget(val)
        lay.addLayout(hdr)

        s = NoScrollSlider(Qt.Horizontal)
        s.setRange(lo, hi); s.setValue(default)
        s.setStyleSheet(OC_SLIDER_STYLE)
        if snap is not None:
            s.setSnap(snap)
        if snap_fn is not None:
            s.setSnapFn(snap_fn)
        if tick_interval is not None and tick_interval >= 1:
            s.setTickPosition(QSlider.TicksBelow)
            s.setTickInterval(tick_interval)
            if major_tick_every:
                s.setSingleStep(major_tick_every)
                s.setPageStep(major_tick_every)
        lay.addWidget(s)

        if ticks:
            lay.addWidget(SliderTicks(s, ticks))

        if hint:
            h = QLabel(hint)
            h.setFont(mkfont(12.5))
            h.setStyleSheet(label_css(T['FG_3']))
            h.setWordWrap(True)
            lay.addWidget(h)

        if auto_btn is not None:
            auto_btn._auto_value = auto_value

            def _update_active(v=None):
                if v is None:
                    v = s.value()
                is_auto = v == auto_btn._auto_value
                auto_btn.setStyleSheet(
                    auto_btn._style_on if is_auto else auto_btn._style_off)
            auto_btn._update_active = _update_active

            def _do_auto():
                s.blockSignals(True)
                s.setValue(auto_btn._auto_value)
                s.blockSignals(False)
                val.setText(value_fmt(s.value()))
                _update_active()
                if on_auto:
                    on_auto()

            s.valueChanged.connect(_update_active)
            s.sliderReleased.connect(_update_active)
            auto_btn.clicked.connect(_do_auto)
            _update_active()

        return panel, s, val, auto_btn

    def _build_kbd_card(self):
        card, vbox = self._card()
        vbox.addWidget(self._header('Keyboard backlight'))
        self.kbd_status = self._info()
        vbox.addWidget(self.kbd_status)
        self.kbd_btns = {}
        levels = [('Off', 0), ('Low', 1), ('High', 2)]
        seg = self._seg([n for n, _ in levels])
        for (_, val), b in zip(levels, seg.buttons):
            b.clicked.connect(lambda _, v=val: self.set_kbd(v))
            self.kbd_btns[val] = b
        vbox.addWidget(seg)
        vbox.addStretch()
        return card

    def _build_toggles_card(self):
        card, vbox = self._card()
        vbox.addWidget(self._header('Quick settings'))
        for i, (name, attr, handler) in enumerate([
                ('Microphone', 'mic_sw', 'toggle_mic'),
                ('Fn lock', 'fn_sw', 'toggle_fn_lock'),
                ('Touchpad', 'tp_sw', 'toggle_touchpad'),
                ('Start with the desktop', 'autostart_sw', 'toggle_autostart')]):
            if i:
                vbox.addWidget(self._rule())
            r, sw = self._toggle_row(name)
            sw.clicked.connect(getattr(self, handler))
            setattr(self, attr, sw)
            vbox.addLayout(r)
        vbox.addStretch()
        return card

    def _build_activity_card(self):
        card, vbox = self._card()
        vbox.addWidget(self._header('Activity'))

        self._activity_tiles = {}
        self._activity_order = []  # explicit order list
        self.activity_grid = QGridLayout()
        self.activity_grid.setSpacing(10)
        self.activity_grid.setColumnStretch(0, 1)
        self.activity_grid.setColumnStretch(1, 1)

        # Memory subheader
        try:
            with open('/proc/meminfo') as f:
                total_kb = 0
                for line in f:
                    if line.startswith('MemTotal:'):
                        total_kb = int(line.split()[1]); break
            ram_total_str = f'{round(total_kb / 1048576)} GB'
        except Exception:
            ram_total_str = ''
        vbox.addLayout(self._device_subheader('Memory', ram_total_str))

        self._activity_tiles['ram'] = self._make_metric_tile(
            'RAM', show_bar=True, bar_max=100,
            primary='-- / -- GB', secondary='--', fixed_max=100,
            fmt=lambda v: f'{int(v)}%')
        self._activity_order.append('ram')
        # Swap is added lazily by refresh if SwapTotal > 0

        self._mem_grid = QGridLayout(); self._mem_grid.setSpacing(TILE_GAP)
        self._mem_grid.setColumnStretch(0, 1); self._mem_grid.setColumnStretch(1, 1)
        vbox.addLayout(self._mem_grid)

        # Storage subheader — populated adaptively per drive
        self._storage_header = self._device_subheader('Storage', '')
        vbox.addLayout(self._storage_header)
        self._storage_grid = QGridLayout(); self._storage_grid.setSpacing(TILE_GAP)
        self._storage_grid.setColumnStretch(0, 1); self._storage_grid.setColumnStretch(1, 1)
        vbox.addLayout(self._storage_grid)
        self._drive_tiles = {}  # dev -> tile dict
        self._prev_drive_stats = {}  # dev -> (r, w)

        # Network subheader — populated adaptively per interface
        self._network_header = self._device_subheader('Network', '')
        vbox.addLayout(self._network_header)
        self._network_grid = QGridLayout(); self._network_grid.setSpacing(TILE_GAP)
        self._network_grid.setColumnStretch(0, 1); self._network_grid.setColumnStretch(1, 1)
        vbox.addLayout(self._network_grid)
        self._nic_tiles = {}  # iface -> tile dict
        self._prev_nic_stats = {}  # iface -> (rx, tx)

        self._layout_memory_tiles()
        return card

    def _layout_memory_tiles(self):
        self._fill_paired_grid(
            self._mem_grid,
            [self._activity_tiles[k]['frame']
             for k in self._activity_order
             if k in self._activity_tiles])

    def _fill_paired_grid(self, grid, frames):
        """Pack frames into a 2-col grid; last odd one spans both columns
        so we never leave a visible empty slot beside it."""
        while grid.count():
            it = grid.takeAt(0)
            w = it.widget()
            if w is not None:
                grid.removeWidget(w)
        n = len(frames)
        i = 0
        for idx, frame in enumerate(frames):
            last = (idx == n - 1)
            row, col = i // 2, i % 2
            if last and col == 0:
                self._place(grid, frame, row, 0, 2)
                i += 2
            else:
                self._place(grid, frame, row, col)
                i += 1

    def _ensure_drive_tile(self, dev, model, size):
        if dev in self._drive_tiles:
            return self._drive_tiles[dev]
        size_str = fmt_bytes(size)
        label = f'/dev/{dev}'
        tile = self._make_metric_tile(
            label,
            primary='R -- · W --',
            secondary=(model[:24] + '…') if len(model) > 25 else (model or size_str),
            fmt=lambda v: fmt_rate(int(v)),
            color2=True, label1='R ', label2='W ')
        # Capacity bar shows used %; rates feed sparkline
        tile['cap_bar'] = QProgressBar()
        tile['cap_bar'].setRange(0, 100); tile['cap_bar'].setTextVisible(False)
        tile['cap_bar'].setFixedHeight(8)
        tile['cap_bar'].setStyleSheet(bar_style())
        tile['cap_label'] = QLabel('-- / -- · --°C')
        tile['cap_label'].setFont(mkfont(12.5))
        tile['cap_label'].setStyleSheet(label_css(T['FG_3']))
        lay = tile['frame'].layout()
        at = lay.indexOf(tile['spark'])
        lay.insertWidget(at, tile['cap_label'])
        lay.insertWidget(at, tile['cap_bar'])
        lay.insertSpacing(at, 6)
        tile['size'] = size
        tile['model'] = model
        self._drive_tiles[dev] = tile
        return tile

    def _ensure_nic_tile(self, iface, kind, ssid, ip):
        if iface in self._nic_tiles:
            tile = self._nic_tiles[iface]
            # update info line if changed
            tile['info'].setText(self._nic_info_text(kind, ssid, ip))
            return tile
        label = iface
        tile = self._make_metric_tile(
            label, primary='↓ -- · ↑ --',
            secondary={'wifi': 'Wi-Fi', 'eth': 'Ethernet', 'vpn': 'VPN'}.get(kind, kind.capitalize()),
            fmt=lambda v: fmt_rate(int(v)),
            color2=True, label1='↓ ', label2='↑ ')
        info = QLabel(self._nic_info_text(kind, ssid, ip))
        info.setFont(mkfont(12.5))
        info.setWordWrap(True)
        info.setStyleSheet(label_css(T['FG_3']))
        lay = tile['frame'].layout()
        lay.insertWidget(lay.indexOf(tile['spark']), info)
        tile['info'] = info
        tile['kind'] = kind
        self._nic_tiles[iface] = tile
        return tile

    def _nic_info_text(self, kind, ssid, ip):
        bits = []
        if kind == 'wifi' and ssid:
            bits.append(ssid)
        if ip:
            bits.append(ip)
        return ' · '.join(bits) if bits else 'no address'

    def _relayout_drive_tiles(self):
        keys = sorted(self._drive_tiles.keys())
        self._fill_paired_grid(
            self._storage_grid,
            [self._drive_tiles[k]['frame'] for k in keys])

    def _relayout_nic_tiles(self):
        # ordering: physical first (wifi, eth), then vpn, then other
        order_key = {'wifi': 0, 'eth': 1, 'vpn': 2, 'other': 3}
        keys = sorted(self._nic_tiles.keys(),
                      key=lambda k: (order_key.get(self._nic_tiles[k].get('kind', 'other'), 9), k))
        self._fill_paired_grid(
            self._network_grid,
            [self._nic_tiles[k]['frame'] for k in keys])

    def _device_subheader(self, name, detail):
        # v5 .sh: h2 15px/700 and a dim note beside it (wraps if it must)
        row = QHBoxLayout(); row.setSpacing(8)
        row.setContentsMargins(0, 8, 0, 0)
        nm = QLabel(name)
        nm.setFont(mkfont(15, weight=700, ls=-0.02))
        nm.setStyleSheet(label_css(T['FG']))
        row.addWidget(nm, 0, Qt.AlignVCenter)
        dt = QLabel(detail)
        dt.setFont(mkfont(13))
        dt.setWordWrap(True)
        dt.setStyleSheet(label_css(T['FG_3']))
        row.addWidget(dt, 1, Qt.AlignVCenter)
        row.detail_label = dt
        return row

    def _set_subheader_detail(self, row, text):
        lbl = getattr(row, 'detail_label', None)
        if lbl is not None:
            lbl.setText(text)

    def _make_metric_tile(self, label, color=None, show_bar=False, bar_max=100,
                          primary='--', secondary='', fixed_max=None,
                          fmt=None, color2=None, label1='', label2=''):
        # Colour is meaning: the trace is the lime data line (a second
        # series is the grey comparison); figures turn warn/err only when a
        # reading crosses a threshold, and the words change with it.
        color = T['LIME']
        color2 = T['FG_3'] if color2 is not None else None

        # v5 .cell: a tile inside the card, one surface step up, 16px
        # corners, no edge; tiles sit in a grid with a 10px gap (_place).
        frame = QFrame()
        frame.setObjectName('tile')
        frame.setStyleSheet(self._tile_css())
        lay = QVBoxLayout(frame)
        lay.setContentsMargins(18, 14, 18, 14); lay.setSpacing(2)
        # v5 .ml: 13px/500 --oj-dim, sentence case
        lbl = QLabel(label)
        lbl.setFont(mkfont(13))
        lbl.setWordWrap(True)
        lbl.setStyleSheet(label_css(T['FG_3']))
        lay.addWidget(lbl)
        # v5 .mv.lg: Manrope 700 26px, units dim and smaller
        pri = FigureLabel(primary, size=26)
        lay.addWidget(pri)
        # v5 .cap under the value
        sec = MetaLabel(secondary)
        sec.setFont(mkfont(12.5))
        sec.setWordWrap(True)
        sec.setStyleSheet(label_css(T['FG_3']))
        lay.addWidget(sec)
        bar = None
        if show_bar:
            lay.addSpacing(6)
            bar = QProgressBar()
            bar.setRange(0, bar_max)
            bar.setTextVisible(False)
            bar.setFixedHeight(8)
            bar.setStyleSheet(bar_style())
            lay.addWidget(bar)
        lay.addSpacing(8)
        spark = Sparkline(color=color, height=40, fixed_max=fixed_max,
                          fmt=fmt, color2=color2,
                          label1=label1, label2=label2, ground=T['RAISED'])
        lay.addWidget(spark)
        lay.addStretch()
        return {'frame': frame, 'label': lbl, 'primary': pri,
                'secondary': sec, 'bar': bar, 'spark': spark,
                'peak': 0.0}

    @staticmethod
    def _tile_css(*_):
        return (f'QFrame#tile {{ background: {T["RAISED"]}; border: none; '
                f'border-radius: {R_TILE}px; }}')

    def _place(self, grid, frame, row, col, span=1):
        """Put a tile in a 2-column grid of tiles; the grid's spacing is the
        gap between them (no rules)."""
        grid.addWidget(frame, row, col, 1, span)

    def _build_updates_card(self):
        card, vbox = self._card()
        vbox.addWidget(self._header('System'))
        for name, attr in [('NVIDIA driver', 'nv_ver'),
                           ('Kernel', 'kern_ver'), ('BIOS', 'bios_ver')]:
            r, v = self._val_row(name)
            setattr(self, attr, v)
            vbox.addLayout(r)
        bot = QHBoxLayout(); bot.setSpacing(12)
        self.check_btn = self._btn('Check for updates')
        self.check_btn.clicked.connect(self.check_updates)
        bot.addWidget(self.check_btn)
        self.update_status = QLabel('')
        self.update_status.setFont(mkfont(13))
        self.update_status.setWordWrap(True)
        self.update_status.setStyleSheet(label_css(T['FG_3']))
        bot.addWidget(self.update_status); bot.addStretch()
        vbox.addLayout(bot)
        return card

    # ── refresh ───────────────────────────────────────────────────────

    def refresh_all(self):
        self.refresh_profile()
        self.refresh_gpu_mode()
        self.refresh_overclock()
        self.refresh_kbd()
        self.refresh_toggles()
        self.refresh_sensors()
        self.refresh_battery()
        self.refresh_sysinfo()

    def refresh_sensors(self):
        # CPU utilization
        cur = read_cpu_stat()
        prev = self._prev_stat; self._prev_stat = cur
        dt = cur[0] - prev[0]; di = cur[1] - prev[1]
        pct = max(0, min(100, round((1 - di / dt) * 100))) if dt > 0 else 0
        self._set_sensor('cpu_util', pct, f'{pct}%', 'peak {p}%')

        # Per-core
        cur_cores = read_per_core_stats()
        prev_cores = self._prev_cores; self._prev_cores = cur_cores
        core_pcts = []
        for i in range(min(len(cur_cores), len(prev_cores))):
            cdt = cur_cores[i][0] - prev_cores[i][0]
            cdi = cur_cores[i][1] - prev_cores[i][1]
            cp = (max(0, min(100, round((1 - cdi / cdt) * 100)))
                  if cdt > 0 else 0)
            core_pcts.append(cp)
        self.core_grid.set_values(core_pcts)

        # CPU clock
        try:
            freq = max(
                (int(read_sys(f) or '0') for f in self.cpu_freq_paths),
                default=0) // 1000
            txt = (f'{freq / 1000:.1f} GHz' if freq >= 1000
                   else f'{freq} MHz')
            self._set_sensor('cpu_clk', freq, txt)
        except (ValueError, TypeError):
            pass

        # CPU temp
        cpu_temp = 0
        try:
            raw = read_sys(f'{self.cpu_zone}/temp')
            cpu_temp = int(raw) // 1000 if raw else 0
            self._set_sensor('cpu_tmp', cpu_temp,
                             f'{cpu_temp}\u00b0C', 'peak {p}\u00b0C')
        except (ValueError, TypeError):
            pass

        # CPU package power (RAPL energy delta \u2192 watts).
        # Shared with the battery card so it doesn't have to recompute.
        cpu_w = 0.0
        e_now = read_cpu_package_energy_uj()
        e_prev, t_prev = self._cpu_energy_prev
        now_mono = time.monotonic()
        if e_now is not None and e_prev is not None:
            dt_e = now_mono - t_prev
            if dt_e > 0.1:
                delta_uj = e_now - e_prev
                if delta_uj < 0:
                    mx = read_cpu_max_energy_uj()
                    if mx:
                        delta_uj += mx
                if delta_uj >= 0:
                    cpu_w = (delta_uj / 1e6) / dt_e
        self._cpu_energy_prev = (e_now, now_mono)
        self._last_cpu_w = cpu_w

        # Uptime
        up_tile = self._sensor_tiles.get('uptime')
        if up_tile is not None:
            try:
                with open('/proc/uptime') as f:
                    sec = float(f.read().split()[0])
                days = int(sec // 86400)
                hours = int((sec % 86400) // 3600)
                mins = int((sec % 3600) // 60)
                if days > 0:
                    up_tile['primary'].setText(f'{days}d {hours}h {mins}m')
                elif hours > 0:
                    up_tile['primary'].setText(f'{hours}h {mins}m')
                else:
                    up_tile['primary'].setText(f'{mins}m')
                boot_t = time.time() - sec
                up_tile['secondary'].setText(
                    f'since {time.strftime("%b %d %H:%M", time.localtime(boot_t))}')
            except Exception:
                pass

        # Fans
        cpu_rpm, gpu_rpm = read_fan_rpm()
        self._set_sensor('cpu_fan', cpu_rpm, f'{cpu_rpm} RPM')
        self._set_sensor('gpu_fan', gpu_rpm, f'{gpu_rpm} RPM')

        # GPU group
        gpu_temp = 0
        vals = nvidia_query([
            'utilization.gpu', 'clocks.current.graphics',
            'clocks.current.memory', 'temperature.gpu',
            'memory.used', 'memory.total'])
        for i, (k, suf, peak_fmt) in enumerate([
                ('gpu_util', '%', 'peak {p}%'),
                ('gpu_clk', ' MHz', None),
                ('gpu_mem', ' MHz', None),
                ('gpu_tmp', '\u00b0C', 'peak {p}\u00b0C')]):
            try:
                v = int(vals[i])
                self._set_sensor(k, v, f'{v}{suf}', peak_fmt)
                if k == 'gpu_tmp':
                    gpu_temp = v
            except (ValueError, IndexError):
                pass

        # VRAM usage (nvidia-smi reports MiB). Spark holds GB so hover
        # shows the absolute number, and we pin fixed_max to total VRAM
        # so the curve doesn't look saturated when only ~1 GB is used.
        try:
            used_mib = int(vals[4]); total_mib = int(vals[5])
            if total_mib > 0:
                used_gb = used_mib / 1024
                total_gb = total_mib / 1024
                pct = round(used_mib / total_mib * 100)
                vram_t = self._sensor_tiles.get('gpu_vram')
                if vram_t is not None:
                    vram_t['spark'].fixed_max = total_gb
                    if vram_t['bar'] is not None:
                        vram_t['bar'].setValue(pct)
                    vram_t['primary'].setText(
                        f'{used_gb:.1f} / {total_gb:.1f} GB')
                    vram_t['secondary'].setText(f'{pct}%')
                    vram_t['spark'].add(used_gb)
        except (ValueError, IndexError, ZeroDivisionError):
            pass

        # Load average (1m / 5m / 15m)
        try:
            with open('/proc/loadavg') as f:
                la = f.read().split()
            l1, l5, l15 = float(la[0]), float(la[1]), float(la[2])
            la_t = self._sensor_tiles.get('loadavg')
            if la_t is not None:
                la_t['primary'].setText(f'{l1:.2f} \u00b7 {l5:.2f} \u00b7 {l15:.2f}')
                la_t['spark'].add(l1)
        except Exception:
            pass

        self.temp_graph.add(cpu_temp, gpu_temp)

        # Throttle — only flag if actively increasing
        cpu_throttling = False
        gpu_throttling = []
        try:
            tc = int(read_sys(
                '/sys/devices/system/cpu/cpu0/thermal_throttle/'
                'package_throttle_count') or '0')
            if tc > self._prev_throttle:
                cpu_throttling = True
            self._prev_throttle = tc
        except Exception:
            pass
        try:
            for reason in ['hw_thermal_slowdown', 'sw_thermal_slowdown',
                           'hw_slowdown']:
                v = nvidia_query(f'clocks_throttle_reasons.{reason}')[0]
                if v == 'Active':
                    gpu_throttling.append(reason.replace('_', ' ').title())
        except Exception:
            pass

        # Inline throttle indicator + temp-based label coloring on temp tiles
        self._update_temp_tile('cpu_tmp', cpu_temp,
                               'CPU Thermal' if cpu_throttling else '')
        self._update_temp_tile('gpu_tmp', gpu_temp,
                               ', '.join(gpu_throttling))

        # The top bar's STATE segment. It said NOMINAL forever; now it says
        # the worst thing that is true, in words as well as colour.
        cw, ch = self._HEAT['cpu_tmp']
        gw, gh = self._HEAT['gpu_tmp']
        if cpu_temp >= ch or gpu_temp >= gh:
            hot = 'CPU' if cpu_temp >= ch else 'GPU'
            self.hud.set_state(
                f'{hot} {cpu_temp if hot == "CPU" else gpu_temp}\u00b0C', 'err')
        elif cpu_throttling or gpu_throttling:
            self.hud.set_state(
                'CPU throttling' if cpu_throttling else 'GPU throttling', 'warn')
        elif cpu_temp >= cw or gpu_temp >= gw:
            self.hud.set_state('Running warm', 'warn')
        else:
            self.hud.set_state('Nominal', 'ok')

        self.refresh_activity()

    def _update_temp_tile(self, key, temp, throttle_text):
        tile = self._sensor_tiles.get(key)
        if not tile:
            return
        # The label takes the same state as the value (_HEAT thresholds);
        # below warn it is the ordinary dim label.
        warn, hot = self._HEAT.get(key, (85, 95))
        label_color = (T['ERR'] if temp >= hot
                       else T['WARN'] if temp >= warn else T['FG_3'])
        # Cache the last applied color/secondary-style so we only re-set
        # the stylesheet when it actually changes — restyling forces Qt
        # to re-parse and re-polish, which stalls scroll on each tick.
        if tile.get('_last_label_color') != label_color:
            tile['label'].setStyleSheet(label_css(label_color))
            tile['_last_label_color'] = label_color
        if throttle_text:
            tile['secondary'].setText(f'Throttled · {throttle_text}')
            if tile.get('_last_sec_state') != 'throttle':
                tile['secondary'].setStyleSheet(label_css(T['WARN']))
                tile['_last_sec_state'] = 'throttle'
        else:
            peak = int(tile['peak']) if tile['peak'] else 0
            tile['secondary'].setText(
                f'peak {peak}°C' if peak else 'peak --')
            if tile.get('_last_sec_state') != 'peak':
                tile['secondary'].setStyleSheet(label_css(T['FG_3']))
                tile['_last_sec_state'] = 'peak'

    # Thresholds per metric, matching the web module's: CPU 85/95, GPU 80/88.
    # The desktop coloured a temperature tile permanently red instead, which
    # says "hot" whether the die is at 40°C or 99°C.
    _HEAT = {'cpu_tmp': (85, 95), 'gpu_tmp': (80, 88)}

    def _set_sensor(self, key, value, text, peak_fmt=None):
        tile = self._sensor_tiles.get(key)
        if not tile:
            return
        tile['primary'].setText(text)
        tile['spark'].add(value)
        tile['peak'] = max(tile['peak'], value)
        if peak_fmt:
            tile['secondary'].setText(peak_fmt.format(p=int(tile['peak'])))
        band = self._HEAT.get(key)
        if band:
            warn, hot = band
            col = (T['ERR'] if value >= hot
                   else T['WARN'] if value >= warn else T['FG'])
            tile['primary'].setColor(col)

    def refresh_activity(self):
        now = time.monotonic()
        elapsed = max(now - self._prev_time, 0.1)
        self._prev_time = now

        # ── Memory ──────────────────────────────────────────────────
        mem = self._read_meminfo()
        ram_total = mem.get('MemTotal', 1)
        ram_avail = mem.get('MemAvailable', 0)
        ram_used = ram_total - ram_avail
        ram_pct = round(ram_used / ram_total * 100) if ram_total else 0
        cached = mem.get('Cached', 0) + mem.get('Buffers', 0)
        ram_tile = self._activity_tiles['ram']
        if ram_tile['bar'] is not None:
            ram_tile['bar'].setValue(ram_pct)
        ram_tile['primary'].setText(
            f'{ram_used / 1048576:.1f} / {ram_total / 1048576:.0f} GB')
        ram_tile['secondary'].setText(
            f'{ram_pct}% · cache {cached / 1048576:.1f} GB')
        ram_tile['spark'].add(ram_pct)

        swap_total = mem.get('SwapTotal', 0)
        swap_free = mem.get('SwapFree', 0)
        if swap_total > 0:
            if 'swap' not in self._activity_tiles:
                self._activity_tiles['swap'] = self._make_metric_tile(
                    'Swap', show_bar=True, bar_max=100,
                    primary='-- / -- GB', secondary='--',
                    fixed_max=100, fmt=lambda v: f'{int(v)}%')
                self._activity_order.append('swap')
                self._layout_memory_tiles()
            swap_used = swap_total - swap_free
            swap_pct = (round(swap_used / swap_total * 100)
                        if swap_total else 0)
            swap_tile = self._activity_tiles['swap']
            if swap_tile['bar'] is not None:
                swap_tile['bar'].setValue(swap_pct)
            swap_tile['primary'].setText(
                f'{swap_used / 1048576:.1f} / '
                f'{swap_total / 1048576:.0f} GB')
            swap_tile['secondary'].setText(f'{swap_pct}%')
            swap_tile['spark'].add(swap_pct)
        elif 'swap' in self._activity_tiles:
            self._activity_tiles['swap']['frame'].setParent(None)
            del self._activity_tiles['swap']
            self._activity_order.remove('swap')
            self._layout_memory_tiles()

        # ── Storage (per-drive) ─────────────────────────────────────
        drives = list_drives()
        current_devs = {d['dev'] for d in drives}
        relayout = False
        for dev in list(self._drive_tiles.keys()):
            if dev not in current_devs:
                self._drive_tiles[dev]['frame'].setParent(None)
                del self._drive_tiles[dev]
                self._prev_drive_stats.pop(dev, None)
                relayout = True
        cur_disk = read_disk_stats()
        for d in drives:
            dev = d['dev']
            if dev not in self._drive_tiles:
                self._ensure_drive_tile(dev, d['model'], d['size'])
                relayout = True
            tile = self._drive_tiles[dev]
            if dev in cur_disk and dev in self._prev_drive_stats:
                pr, pw = self._prev_drive_stats[dev]
                cr, cw = cur_disk[dev]
                r = int(max(0, cr - pr) * 512 / elapsed)
                w = int(max(0, cw - pw) * 512 / elapsed)
                tile['primary'].setText(
                    f'R {fmt_rate(r)} · W {fmt_rate(w)}')
                tile['peak'] = max(tile['peak'], r, w)
                tile['spark'].add_pair(r, w)
            if dev in cur_disk:
                self._prev_drive_stats[dev] = cur_disk[dev]
            used, total = drive_usage(dev)
            tmp = drive_temp(dev)
            cap_str = ('— / —' if total == 0
                       else f'{fmt_bytes(used)} / {fmt_bytes(total)}')
            tmp_str = '' if tmp is None else f' · {tmp}°C'
            tile['cap_label'].setText(cap_str + tmp_str)
            if total > 0:
                tile['cap_bar'].setValue(round(used / total * 100))
        if relayout:
            self._relayout_drive_tiles()
        if drives:
            total_size = sum(d['size'] for d in drives)
            n = len(drives)
            self._set_subheader_detail(
                self._storage_header,
                f'{n} drive{"s" if n != 1 else ""} · {fmt_bytes(total_size)}')
        else:
            self._set_subheader_detail(self._storage_header, 'none')

        # ── Network (per-NIC) ───────────────────────────────────────
        nics = list_active_nics()
        current_ifaces = {n['iface'] for n in nics}
        relayout = False
        for iface in list(self._nic_tiles.keys()):
            if iface not in current_ifaces:
                self._nic_tiles[iface]['frame'].setParent(None)
                del self._nic_tiles[iface]
                self._prev_nic_stats.pop(iface, None)
                relayout = True
        cur_net = read_net_stats()
        for n in nics:
            iface = n['iface']
            existed = iface in self._nic_tiles
            self._ensure_nic_tile(iface, n['kind'], n['ssid'], n['ip'])
            if not existed:
                relayout = True
            tile = self._nic_tiles[iface]
            if iface in cur_net and iface in self._prev_nic_stats:
                prx, ptx = self._prev_nic_stats[iface]
                crx, ctx = cur_net[iface]
                rx = int(max(0, crx - prx) / elapsed)
                tx = int(max(0, ctx - ptx) / elapsed)
                tile['primary'].setText(
                    f'↓ {fmt_rate(rx)} · ↑ {fmt_rate(tx)}')
                tile['spark'].add_pair(rx, tx)
            if iface in cur_net:
                self._prev_nic_stats[iface] = cur_net[iface]
        if relayout:
            self._relayout_nic_tiles()
        if nics:
            self._set_subheader_detail(
                self._network_header, f'{len(nics)} active')
        else:
            self._set_subheader_detail(self._network_header, 'offline')

    def _read_meminfo(self):
        info = {}
        try:
            with open('/proc/meminfo') as f:
                for line in f:
                    p = line.split()
                    if not p:
                        continue
                    key = p[0].rstrip(':')
                    if key in ('MemTotal', 'MemAvailable', 'Cached',
                               'Buffers', 'SwapTotal', 'SwapFree'):
                        info[key] = int(p[1])
        except Exception:
            pass
        return info

    def refresh_profile(self):
        p = read_sys('/sys/firmware/acpi/platform_profile')
        self.profile_status.setText(f'Now: {p.replace("-", " ")}' if p else 'Now: unknown')
        # Mirror it into the HUD strip, so the top band says something true
        # rather than being decoration.
        if getattr(self, 'hud', None):
            self.hud.set_profile(p.replace('-', ' '))
        for k, b in self.profile_btns.items():
            self._set_btn_active(b, k == p)

    def refresh_gpu_mode(self):
        mode = run_output(['prime-select', 'query'])
        names = {'on-demand': 'Now: hybrid', 'intel': 'Now: Intel only',
                 'nvidia': 'Now: NVIDIA only'}
        self.gpu_mode_status.setText(names.get(mode, f'Now: {mode or "unknown"}'))
        for k, b in self.gpu_mode_btns.items():
            self._set_btn_active(b, k == mode)

    def refresh_overclock(self):
        info = get_gpu_power()
        cur = info['current']
        if cur == 0:
            self.oc_status.setText('GPU not active')
            self.pl_slider.setEnabled(False)
            self.gc_slider.setEnabled(False)
            self.mc_slider.setEnabled(False)
            return
        self.pl_slider.setEnabled(True)
        self.gc_slider.setEnabled(True)
        self.mc_slider.setEnabled(True)
        self.gpu_power_default = int(info['default'])
        self.pl_slider.setRange(round(info['min']), round(info['max']))
        # The slider is what was ASKED for. It used to be overwritten here
        # with nvidia-smi's "Current Power Limit" — which on this laptop is
        # the limit Dynamic Boost enforces from moment to moment (75-86 W
        # with 100 W requested) — and the next save then wrote that drifted
        # number back to the config as if it were the setting.
        if not self._pl_user_set:
            want = ((self.cfg.get('auto_apply_oc') and self.cfg.get('oc_power_limit'))
                    or self.gpu_power_default)
            want = max(self.pl_slider.minimum(),
                       min(self.pl_slider.maximum(), int(want)))
            self.pl_slider.blockSignals(True)
            self.pl_slider.setValue(want)
            self.pl_slider.blockSignals(False)
            self.pl_val.setText(f'{want} W')
        # Keep the AUTO chip's reset target in sync with the live default.
        if getattr(self, 'pl_auto_btn', None) is not None:
            self.pl_auto_btn._auto_value = round(info['default'])
            self.pl_auto_btn._update_active(self.pl_slider.value())
        self.oc_status.setText(
            f'{int(info["default"])} W base · {int(info["max"])} W vBIOS max')
        self.refresh_oc_live()

    def refresh_oc_live(self):
        """Fill IN EFFECT from the driver: enforced limit, clocks, P-state."""
        if not getattr(self, 'oc_live', None):
            return
        vals = nvidia_query(['enforced.power.limit', 'power.draw',
                             'clocks.current.graphics', 'clocks.current.memory',
                             'pstate'])
        try:
            enf, draw = float(vals[0]), float(vals[1])
            gclk, mclk = int(float(vals[2])), int(float(vals[3]))
        except (ValueError, IndexError):
            for v in self.oc_live.values():
                v.setText('—')
            return
        pstate = vals[4] or '?'
        dim = T['FG_3']

        def two(main, note=''):
            note = (f'&nbsp;&nbsp;<span style="color:{dim}; font-family:\'{SANS}\'; '
                    f'font-size:12.5px; font-weight:500">{note}</span>') if note else ''
            return f'<span style="color:{T["FG"]}">{main}</span>{note}'

        want = self.pl_slider.value()
        self.oc_live['tgp'].setText(two(
            f'{enf:.0f} W', f'drawing {draw:.0f} W'
            + (f' · {want} W requested, Dynamic Boost sets the rest'
               if enf < want - 2 else '')))
        floor = self.gc_slider.value()
        self.oc_live['core'].setText(two(
            f'{gclk} MHz',
            f'floor {floor} MHz not reached (heat/voltage)'
            if floor >= GPU_CLOCK_MIN and gclk < floor - 15 else
            f'floor {floor} MHz' if floor >= GPU_CLOCK_MIN else 'auto'))
        lock = MEM_LEVELS[self.mc_slider.value()]
        self.oc_live['mem'].setText(two(
            f'{mclk} MHz',
            f'{pstate} · lock {lock} MHz capped by P2 (compute)'
            if lock and mclk < lock - 50 and pstate == 'P2' else
            f'{pstate} · lock {lock} MHz' if lock else f'{pstate} · auto'))

    def _paint_oc_note(self):
        self.oc_note.setText(
            'Re-applied at startup' if self.cfg.get('auto_apply_oc')
            else 'Resets on reboot')

    def refresh_kbd(self):
        b = int(read_sys(
            '/sys/class/leds/platform::kbd_backlight/brightness') or '0')
        self.kbd_status.setText({0: 'Now: off', 1: 'Now: low', 2: 'Now: high'}.get(b, 'Now: unknown'))
        for v, btn in self.kbd_btns.items():
            self._set_btn_active(btn, v == b)

    def refresh_toggles(self):
        mic = 'yes' in run_output(
            ['pactl', 'get-source-mute', '@DEFAULT_SOURCE@'])
        self._style_switch(self.mic_sw, not mic)
        self._style_switch(self.fn_sw,
                           read_sys(f'{IDEAPAD}/fn_lock') == '1')
        tp = run_output(['gsettings', 'get',
                         'org.gnome.desktop.peripherals.touchpad',
                         'send-events'])
        self._style_switch(self.tp_sw, tp == "'enabled'")
        self._style_switch(self.autostart_sw,
                           os.path.exists(AUTOSTART_FILE))

    def refresh_battery(self):
        bp = self.bat_path
        charge_t = self._batt_tiles['charge']
        bdraw_t = self._batt_tiles['batt_draw']
        syspow_t = self._batt_tiles['system_power']
        health_t = self._batt_tiles['health']

        # Labels update every refresh tick (same cadence as the CPU/GPU
        # tiles); sparkline samples are kept at a long interval so the
        # 60-point series spans hours rather than minutes. The very first
        # refresh always samples so each graph starts with a point.
        BATTERY_SPARK_INTERVAL = 180  # 3 min/sample → ~3 hours of history
        now_mono = time.monotonic()
        do_sample = (self._battery_spark_last == 0.0
                     or now_mono - self._battery_spark_last
                     >= BATTERY_SPARK_INTERVAL)

        # ── System power (CPU + GPU) — works AC or battery ─────────
        # CPU watts are computed in refresh_sensors and cached for reuse.
        cpu_w = getattr(self, '_last_cpu_w', 0.0)
        gpu_w = read_gpu_power_draw() or 0.0
        sys_w = cpu_w + gpu_w
        syspow_t['primary'].setText(f'{sys_w:.1f} W')
        syspow_t['secondary'].setText(
            f'CPU {cpu_w:.1f} · GPU {gpu_w:.1f}')
        syspow_t['peak'] = max(syspow_t['peak'], sys_w)
        if do_sample:
            syspow_t['spark'].add(sys_w)

        if not bp:
            for t in (charge_t, bdraw_t, health_t):
                t['primary'].setText('--')
                t['secondary'].setText('—')
            if charge_t['bar']: charge_t['bar'].setValue(0)
            if health_t['bar']: health_t['bar'].setValue(0)
            self.batt_tag.set_state('No battery', None)
            self._style_switch(self.cons_btn, False)
            if do_sample:
                self._battery_spark_last = now_mono
            return

        # ── Status badge ────────────────────────────────────────────
        status = read_sys(f'{bp}/status') or ''
        names = {'Charging': 'Charging', 'Discharging': 'On battery',
                 'Full': 'Full', 'Not charging': 'Idle'}
        batt_word = names.get(status, status or '—')
        try:
            low = int(read_sys(f'{bp}/capacity') or '100') <= 15
        except ValueError:
            low = False
        # ok while it is being fed; err only when it is draining AND low;
        # otherwise the mark is off. Running on battery is not a fault.
        self.batt_tag.set_state(
            batt_word,
            'ok' if status in ('Charging', 'Full')
            else 'err' if status == 'Discharging' and low else None)

        # ── Charge ──────────────────────────────────────────────────
        try:
            pct = int(read_sys(f'{bp}/capacity') or '0')
        except ValueError:
            pct = 0
        if charge_t['bar'] is not None:
            charge_t['bar'].setValue(min(pct, 100))
        if do_sample:
            charge_t['spark'].add(pct)

        # ── Battery draw + time-to-empty/full ──────────────────────
        pw = read_sys(f'{bp}/power_now')
        try:
            batt_w = int(pw) / 1e6 if pw else 0
        except ValueError:
            batt_w = 0
        en = read_sys(f'{bp}/energy_now')
        eta = ''
        if status == 'Discharging' and en and batt_w > 0:
            try:
                hrs = int(en) / 1e6 / batt_w
                eta = f'ETA {int(hrs)}h {int((hrs % 1) * 60):02d}m'
            except (ValueError, ZeroDivisionError):
                pass
        elif status == 'Charging' and en and batt_w > 0:
            ef = read_sys(f'{bp}/energy_full')
            try:
                rem = (int(ef) - int(en)) / 1e6
                hrs = rem / batt_w
                eta = f'{int(hrs)}h {int((hrs % 1) * 60):02d}m to full'
            except (ValueError, TypeError, ZeroDivisionError):
                pass
        elif status == 'Full':
            eta = 'plugged in'
        charge_t['primary'].setText(f'{pct}%')
        charge_t['secondary'].setText(eta or '—')

        bdraw_t['peak'] = max(bdraw_t['peak'], batt_w)
        bdraw_t['primary'].setText(
            f'{batt_w:.2f} W' if batt_w > 0 else '—')
        bdraw_t['secondary'].setText(
            f'peak {bdraw_t["peak"]:.2f} W' if bdraw_t['peak'] > 0 else '—')
        if do_sample:
            bdraw_t['spark'].add(batt_w)

        # ── Health (+ cycles in secondary) ─────────────────────────
        try:
            full = int(read_sys(f'{bp}/energy_full') or
                       read_sys(f'{bp}/charge_full') or '0')
            design = int(read_sys(f'{bp}/energy_full_design') or
                         read_sys(f'{bp}/charge_full_design') or '1')
            h_pct = round(full / design * 100)
            if health_t['bar'] is not None:
                health_t['bar'].setValue(min(h_pct, 100))
            health_t['primary'].setText(f'{h_pct}%')
            if do_sample:
                health_t['spark'].add(h_pct)
            wh_now = full / 1e6
            wh_design = design / 1e6
            cyc_raw = read_sys(f'{bp}/cycle_count')
            try:
                cyc = int(cyc_raw or '0')
            except ValueError:
                cyc = 0
            secondary_bits = [f'{wh_now:.1f} / {wh_design:.1f} Wh']
            if cyc > 0:
                secondary_bits.append(f'{cyc} cycles')
            health_t['secondary'].setText(' · '.join(secondary_bits))
        except (ValueError, ZeroDivisionError):
            health_t['primary'].setText('—')
            health_t['secondary'].setText('—')

        if do_sample:
            self._battery_spark_last = now_mono

        # ── Conservation toggle ─────────────────────────────────────
        cons = read_sys(f'{IDEAPAD}/conservation_mode') == '1'
        self._style_switch(self.cons_btn, cons)

    def refresh_sysinfo(self):
        v = nvidia_query('driver_version')
        self.nv_ver.setText(v[0] if v[0] else 'N/A')
        self.kern_ver.setText(run_output(['uname', '-r']) or 'N/A')
        self.bios_ver.setText(
            read_sys('/sys/class/dmi/id/bios_version') or 'N/A')

    # ── actions ───────────────────────────────────────────────────────

    def set_profile(self, mode):
        run_cmd(f'echo {mode} > /sys/firmware/acpi/platform_profile')
        self.refresh_profile()
        # A profile switch makes the firmware set its own PL1.
        QTimer.singleShot(1500, self._enforce_tdp)

    def set_gpu_mode(self, mode):
        current = run_output(['prime-select', 'query'])
        if mode == current:
            return
        names = {'on-demand': 'Hybrid', 'intel': 'Intel Only',
                 'nvidia': 'NVIDIA Only'}
        reply = QMessageBox.question(
            self, 'GPU Mode',
            f'Switch to {names[mode]}?\n\nA reboot is required.',
            QMessageBox.Yes | QMessageBox.No)
        if reply == QMessageBox.Yes:
            run_cmd(f'prime-select {mode}')
            self.refresh_gpu_mode()
            QMessageBox.information(
                self, 'GPU Mode',
                f'Set to {names[mode]}.\nPlease reboot.')

    def _apply_power_limit(self):
        set_gpu_tgp(self.pl_slider.value())
        self._save_oc_if_auto()
        self._pl_user_set = True
        self.refresh_overclock()

    def _gpu_pl_auto(self):
        target = self.gpu_power_default
        set_gpu_tgp(target)
        # Sync slider + chip directly to the target so we don't race
        # nvidia-smi's apply latency (refresh_overclock would otherwise
        # read a stale PL and briefly desync the UI).
        self.pl_slider.blockSignals(True)
        self.pl_slider.setValue(target)
        self.pl_slider.blockSignals(False)
        self.pl_val.setText(f'{target} W')
        if getattr(self, 'pl_auto_btn', None) is not None:
            self.pl_auto_btn._update_active(target)
        self._pl_user_set = True
        self._save_oc_if_auto()

    def _on_gc_change(self, v):
        self.gc_val.setText('Auto' if v < GPU_CLOCK_MIN else f'{v} MHz')

    # mc label uses the same path as on-init formatter (MEM_LABELS).

    def _apply_gpu_clock(self):
        v = self.gc_slider.value()
        run_cmd('nvidia-smi -rgc' if v < GPU_CLOCK_MIN
                else f'nvidia-smi -lgc {v},{GPU_CLOCK_MAX}')
        self._save_oc_if_auto()

    def _on_mc_change(self, idx):
        self.mc_val.setText(MEM_LABELS[idx])

    def _apply_mem_clock(self):
        freq = MEM_LEVELS[self.mc_slider.value()]
        run_cmd('nvidia-smi -rmc' if freq == 0
                else f'nvidia-smi -lmc {freq},{freq}')
        self._save_oc_if_auto()

    def _reset_overclock(self):
        set_gpu_tgp(self.gpu_power_default)
        run_cmd('nvidia-smi -rgc')
        run_cmd('nvidia-smi -rmc')
        self.pl_slider.blockSignals(True)
        self.pl_slider.setValue(self.gpu_power_default)
        self.pl_slider.blockSignals(False)
        self.pl_val.setText(f'{self.gpu_power_default} W')
        self._pl_user_set = True
        for s, v, txt in [(self.mc_slider, self.mc_val, 'Auto'),
                          (self.gc_slider, self.gc_val, 'Auto')]:
            s.blockSignals(True); s.setValue(0); s.blockSignals(False)
            v.setText(txt)
        self._save_oc_if_auto()
        self.refresh_overclock()

    def _save_oc_if_auto(self):
        self.cfg['oc_power_limit'] = self.pl_slider.value()
        self.cfg['oc_gpu_clock'] = self.gc_slider.value()
        self.cfg['oc_mem_clock_idx'] = self.mc_slider.value()
        save_config(self.cfg)

    def _toggle_auto_oc(self):
        on = not self.cfg.get('auto_apply_oc', False)
        self.cfg['auto_apply_oc'] = on
        if on:
            self.cfg['oc_power_limit'] = self.pl_slider.value()
            self.cfg['oc_gpu_clock'] = self.gc_slider.value()
            self.cfg['oc_mem_clock_idx'] = self.mc_slider.value()
        save_config(self.cfg)
        self._style_switch(self.auto_oc_sw, on)
        self._paint_oc_note()

    def _auto_apply_oc(self):
        # This ran on every start whether or not "Auto-apply on startup" was
        # on, so the switch did nothing.
        if not self.cfg.get('auto_apply_oc', False):
            return
        pl = self.cfg.get('oc_power_limit', 0)
        gc = self.cfg.get('oc_gpu_clock', 0)
        mc_idx = self.cfg.get('oc_mem_clock_idx', 0)
        if pl > 0:
            set_gpu_tgp(pl)
        if gc >= GPU_CLOCK_MIN:
            run_cmd(f'nvidia-smi -lgc {gc},{GPU_CLOCK_MAX}')
        if mc_idx > 0:
            freq = MEM_LEVELS[mc_idx]
            run_cmd(f'nvidia-smi -lmc {freq},{freq}')

    def _write_tdp(self, watts):
        run_cmd(
            f'echo {int(watts) * 1000000} > '
            f'{RAPL}/constraint_0_power_limit_uw')

    def _apply_tdp(self):
        # The firmware puts PL1 back to its own value on every boot and on
        # some profile / power-source changes, so the setting lives in the
        # config and is put back from there (start-up, profile switch, and a
        # check every few seconds) rather than being read off the hardware.
        v = self.tdp_slider.value()
        if 'cpu_power_factory' not in self.cfg and getattr(self, '_tdp_factory', None):
            self.cfg['cpu_power_factory'] = int(self._tdp_factory)
        self.cfg['cpu_power_limit'] = int(v)
        save_config(self.cfg)
        self._write_tdp(v)

    def _cpu_tdp_auto(self):
        self.cfg.pop('cpu_power_limit', None)
        save_config(self.cfg)
        v = getattr(self, '_tdp_factory', None) or (self.rapl[1] if self.rapl else self.tdp_slider.value())
        self._write_tdp(v)

    def _restore_tdp(self):
        """Show and apply the saved CPU power limit, if there is one."""
        want = self.cfg.get('cpu_power_limit')
        if not (self.rapl and getattr(self, 'tdp_slider', None) is not None and want):
            return
        want = max(self.tdp_slider.minimum(), min(self.tdp_slider.maximum(), int(want)))
        self.tdp_slider.blockSignals(True)
        self.tdp_slider.setValue(want)
        self.tdp_slider.blockSignals(False)
        self.tdp_val.setText(f'{want} W')
        btn = getattr(self, 'tdp_auto_btn', None)
        if btn is not None and hasattr(btn, '_update_active'):
            btn._update_active(want)
        self._enforce_tdp()

    def _enforce_tdp(self):
        """Put the saved CPU power limit back if the firmware replaced it."""
        want = self.cfg.get('cpu_power_limit')
        if not (self.rapl and want):
            return
        try:
            cur_w = int(read_sys(f'{RAPL}/constraint_0_power_limit_uw') or '0') // 1000000
        except (TypeError, ValueError):
            cur_w = None
        if cur_w != int(want):
            self._write_tdp(want)

    def set_kbd(self, val):
        run_cmd(
            f'echo {val} > /sys/class/leds/platform::kbd_backlight/brightness')
        run_cmd(
            f'echo {val} > /sys/class/leds/platform::kbd_backlight_1/brightness')
        self.refresh_kbd()

    def toggle_mic(self):
        subprocess.run(
            ['pactl', 'set-source-mute', '@DEFAULT_SOURCE@', 'toggle'])
        self.refresh_toggles()

    def toggle_fn_lock(self):
        cur = read_sys(f'{IDEAPAD}/fn_lock')
        run_cmd(f'echo {"0" if cur == "1" else "1"} > {IDEAPAD}/fn_lock')
        self.refresh_toggles()

    def toggle_touchpad(self):
        cur = run_output(['gsettings', 'get',
                          'org.gnome.desktop.peripherals.touchpad',
                          'send-events'])
        new = 'disabled' if cur == "'enabled'" else 'enabled'
        subprocess.run(['gsettings', 'set',
                        'org.gnome.desktop.peripherals.touchpad',
                        'send-events', new])
        self.refresh_toggles()

    def toggle_conservation(self):
        cur = read_sys(f'{IDEAPAD}/conservation_mode')
        run_cmd(
            f'echo {"0" if cur == "1" else "1"} > '
            f'{IDEAPAD}/conservation_mode')
        self.refresh_battery()

    def toggle_autostart(self):
        if os.path.exists(AUTOSTART_FILE):
            try:
                os.remove(AUTOSTART_FILE)
            except Exception:
                pass
        else:
            os.makedirs(AUTOSTART_DIR, exist_ok=True)
            with open(AUTOSTART_FILE, 'w') as f:
                f.write(
                    f'[Desktop Entry]\n'
                    f'Name=LOQ Control Center\n'
                    f'Exec={SCRIPT_PATH} --minimized\n'
                    f'Icon=loq-control\n'
                    f'Terminal=false\n'
                    f'Type=Application\n'
                    f'X-GNOME-Autostart-enabled=true\n')
        self.refresh_toggles()

    def check_updates(self):
        self.update_status.setText('Checking...')
        self.check_btn.setEnabled(False)
        threading.Thread(target=self._update_worker, daemon=True).start()

    def _update_worker(self):
        subprocess.run(['sudo', 'apt', 'update'],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       timeout=120)
        result = run_output(['apt', 'list', '--upgradable'])
        lines = [l for l in result.split('\n')
                 if l and not l.startswith('Listing')]
        n = len(lines)
        self._update_done.emit(
            f'{n} update{"s" if n != 1 else ""} available'
            if n else 'System is up to date')

    def _on_update_done(self, text):
        self.update_status.setText(text)
        self.check_btn.setEnabled(True)

    # ── tray icon ─────────────────────────────────────────────────────

    def _setup_tray(self):
        self.tray = None
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        self.tray = QSystemTrayIcon(_build_icon(), self)
        menu = QMenu()
        # v5 menus have 16px corners; they only show on a translucent window
        menu.setWindowFlags(menu.windowFlags() | Qt.FramelessWindowHint
                            | Qt.NoDropShadowWindowHint)
        menu.setAttribute(Qt.WA_TranslucentBackground)
        show = menu.addAction('Show / Hide')
        show.triggered.connect(self._toggle_visibility)
        menu.addSeparator()
        for key, label in [('quiet', 'Quiet'), ('balanced', 'Balanced'),
                           ('balanced-performance', 'Balanced performance'),
                           ('performance', 'Performance')]:
            a = menu.addAction(label)
            a.triggered.connect(lambda _, m=key: self.set_profile(m))
        menu.addSeparator()
        quit_a = menu.addAction('Quit')
        quit_a.triggered.connect(self._quit)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._on_tray_activated)
        self.tray.show()

    def _toggle_visibility(self):
        if self.isVisible():
            self.hide()
        else:
            self.show()
            self.activateWindow()

    def _on_tray_activated(self, reason):
        if reason == QSystemTrayIcon.Trigger:
            self._toggle_visibility()

    def _quit(self):
        if self.tray:
            self.tray.hide()
        QApplication.quit()

    def closeEvent(self, event):
        if self.tray and self.tray.isVisible():
            self.hide()
            event.ignore()
        else:
            event.accept()

    # ── keyboard shortcuts ────────────────────────────────────────────

    SHORTCUTS = [
        ('Alt+1 … Alt+4', 'Switch view — Monitor, Power, Battery, System'),
        ('Ctrl+1 … Ctrl+4', 'Set profile — Quiet, Balanced, Bal-Perf, Performance'),
        ('Ctrl+E', 'Copy specifications to the clipboard'),
        ('Ctrl+/', 'Show this sheet'),
        ('Ctrl+Q', 'Quit'),
    ]

    def _setup_shortcuts(self):
        # Ctrl+1..4 stays on PROFILES — it is in the README, it is muscle
        # memory, and silently repointing it at the new tabs would be the
        # worst possible outcome of adding tabs. Views get Alt instead.
        for i, key in enumerate(
                ['quiet', 'balanced', 'balanced-performance', 'performance']):
            QShortcut(QKeySequence(f'Ctrl+{i+1}'), self).activated.connect(
                lambda m=key: self.set_profile(m))
        for i in range(4):
            QShortcut(QKeySequence(f'Alt+{i+1}'), self).activated.connect(
                lambda n=i: self.tabs.setActive(n))
        QShortcut(QKeySequence('Ctrl+Q'), self).activated.connect(self._quit)
        QShortcut(QKeySequence('Ctrl+E'), self).activated.connect(
            self._export_specs)
        for seq in ('Ctrl+/', 'Ctrl+?', 'F1'):
            QShortcut(QKeySequence(seq), self).activated.connect(
                self._show_shortcuts)

    def _export_specs(self):
        """Copy a plain-text spec sheet to the clipboard.

        The README has advertised Ctrl+E since the first release and nothing
        was ever bound to it — pressing it did nothing at all. Implemented
        rather than removed from the docs, because it is genuinely the thing
        you want when someone asks what is in the machine.
        """
        bat = find_battery()
        lines = [
            os.uname().nodename,
            '',
            f'CPU      {cpu_model_short()}',
            f'GPU      {gpu_model_short()}',
        ]

        _lo, hi = get_rapl_info()
        if hi:
            lines.append(f'TDP      {hi} W maximum')

        drives = list_drives()
        if drives:
            lines.append('')
            for d in drives:
                lines.append(
                    f'DISK     {d["dev"]:<10} {fmt_bytes(d["size"]):>10}  '
                    f'{d.get("model") or ""}'.rstrip())

        nics = list_active_nics()
        if nics:
            lines.append('')
            for n in nics:
                extra = f' ({n["ssid"]})' if n.get('ssid') else ''
                lines.append(
                    f'NET      {n["iface"]:<10} {n.get("ip") or "-":<16} '
                    f'{n["kind"]}{extra}')

        if bat:
            lines.append('')
            lines.append(f'BATTERY  {read_sys(f"{bat}/capacity")}%')

        try:
            with open('/proc/version') as fh:
                lines.append('')
                lines.append(f'KERNEL   {fh.read().split()[2]}')
        except (OSError, IndexError):
            pass

        text = '\n'.join(lines)
        QApplication.clipboard().setText(text)
        QMessageBox.information(
            self, 'Specifications copied',
            f'{len(lines)} lines copied to the clipboard.\n\n{text}')

    def _show_shortcuts(self):
        """A shortcuts sheet, because an undiscoverable shortcut is not a
        feature — it is a fact only the person who wrote it knows."""
        rows = '\n'.join(
            f'<tr>'
            f'<td style="padding: 5px 20px 5px 0; color: {T["FG_2"]}; '
            f'font-family: \'{SANS}\'; font-size: 13px; font-weight: 600; white-space: nowrap;">{k}</td>'
            f'<td style="padding: 5px 0; color: {T["FG"]};">{v}</td>'
            f'</tr>'
            for k, v in self.SHORTCUTS)
        box = QMessageBox(self)
        box.setWindowTitle('Keyboard shortcuts')
        box.setTextFormat(Qt.RichText)
        box.setText(f'<table style="font-family: {FONT};">{rows}</table>')
        box.setStandardButtons(QMessageBox.Close)
        box.exec_()


# ── Entry Point ───────────────────────────────────────────────────────

def _kill_existing():
    """Kill any other running instance of this app — and nothing else.

    This used to be `pgrep -f loq-control.py`, which matches ANY process whose
    command line contains that string: the editor you have the file open in, a
    grep for it, a shell that merely mentions it. Launching the app would
    silently SIGTERM them. (It killed the terminal it was launched from during
    this very rewrite.)

    So: read /proc directly and require the process to actually be a Python
    interpreter running THIS script, resolved to an absolute path.
    """
    me = os.getpid()
    script = os.path.realpath(__file__)

    for entry in os.listdir('/proc'):
        if not entry.isdigit():
            continue
        pid = int(entry)
        if pid == me:
            continue
        try:
            with open(f'/proc/{pid}/cmdline', 'rb') as fh:
                argv = [a.decode('utf-8', 'replace')
                        for a in fh.read().split(b'\x00') if a]
        except OSError:
            continue                      # process vanished, or not ours
        if not argv:
            continue

        # argv[0] must be a python interpreter, and some later argument must
        # resolve to this exact file. A shell whose command line merely
        # mentions the name satisfies neither.
        if 'python' not in os.path.basename(argv[0]):
            continue
        if not any(os.path.realpath(a) == script for a in argv[1:] if a and not a.startswith('-')):
            continue

        try:
            os.kill(pid, 15)
        except OSError:
            pass


def _set_app_identity(app):
    """Make the dock/taskbar show the right icon and name.

    Under Wayland, GNOME matches a window to its .desktop file by the surface's
    `app_id`, which Qt takes from QGuiApplication::desktopFileName(). The
    StartupWMClass hint in the .desktop file is an X11-ONLY mechanism and is
    ignored entirely — which is why this app lost its dock icon when the
    session moved to Wayland, and why the fix is here rather than in the
    .desktop file.

    The name must match the installed .desktop basename exactly:
    loq-control.desktop.
    """
    app.setApplicationName('LOQ Control')
    app.setApplicationDisplayName('LOQ Control')
    app.setOrganizationName('ojee')
    app.setDesktopFileName('loq-control')
    app.setWindowIcon(_build_icon())


if __name__ == '__main__':
    _kill_existing()

    # Qt5 on Wayland falls back to QtWayland's own client-side decoration
    # plugin ("bradient"), which paints a pale titlebar and border that ignore
    # the app stylesheet — the white frame that made this stop looking like a
    # Linux app. Running under XWayland hands decoration back to the
    # compositor, so the window gets real Zorin/Adwaita chrome again.
    #
    # Override with OJEE_QPA=wayland to test the native path.
    if os.environ.get('OJEE_QPA'):
        os.environ['QT_QPA_PLATFORM'] = os.environ['OJEE_QPA']
    elif os.environ.get('XDG_SESSION_TYPE') == 'wayland' and not os.environ.get('QT_QPA_PLATFORM'):
        os.environ['QT_QPA_PLATFORM'] = 'xcb'

    app = QApplication(sys.argv)
    _set_app_identity(app)
    app.setStyleSheet(MSG_STYLE)
    win = LOQControl()
    if '--minimized' not in sys.argv:
        win.show()
    sys.exit(app.exec_())
