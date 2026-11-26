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
    QProgressBar, QSystemTrayIcon, QMenu, QShortcut, QStackedWidget)
from PyQt5.QtCore import Qt, QTimer, pyqtSignal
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

# ojee-ui v2 tokens — the console's monochrome instrument panel: white on
# black, one mono face, zero radius, colour only for state (ok/warn/err).
# The palette is generated from the vendored ojee-ui2.css — see theme.py.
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
from theme import load_theme  # noqa: E402

_cfg = load_config()
T = load_theme()
# v2 is one face at every size. The old display and HUD faces survive as
# names so nothing has to change at the call sites, and resolve to it — the
# same thing ojee-ui2.css does with --pixel and --hud.
FONT = 'Geist Mono'
FONT_DISPLAY = FONT
FONT_HUD = FONT


def mkfont(size, bold=False, ls=0.0, family=None, weight=None):
    """Design-system font: Qt stylesheets ignore letter-spacing, so
    tracked uppercase labels (web .label/.meta) need it on the QFont.

    `bold` is v2's 900 — labels and button faces are Black, not Bold.
    `weight` overrides it, e.g. QFont.Light for figures."""
    w = weight if weight is not None else (QFont.Black if bold else QFont.Normal)
    f = QFont(family or FONT, size, w)
    if ls:
        f.setLetterSpacing(QFont.AbsoluteSpacing, ls)
    return f


def figure_font(size):
    """v2 figures: a light weight, so a reading is a number and not a
    headline. Geist Mono's digits are already fixed-width, which is what
    keeps a changing value from moving the line."""
    return QFont(FONT, size, QFont.Light)
IDEAPAD = '/sys/bus/platform/drivers/ideapad_acpi/VPC2004:00'
MEM_LEVELS = [0, 9001, 11001, 12001]
MEM_LABELS = ['Auto', '9 GHz', '11 GHz', '12 GHz']

# GPU clock lock: 0 = Auto, otherwise snap to 5 MHz steps starting at 180.
# Crossover point between Auto and locked is at 90 MHz on the slider.


# v2 .panel: a 3% white face over the black ground, a near-invisible
# hairline edge, and a hover that lifts the edge to --line-hover. Depth is
# tonal and the border says where a surface ends — never a shadow.
CARD_STYLE = f"""
    QFrame#card {{
        background-color: {T['PANEL_A']};
        border: 1px solid {T['LINE']};
        border-radius: 0px;
    }}
    QFrame#card:hover {{
        background-color: {T['ACCENT03_A']};
        border-color: {T['LINE_HOVER']};
    }}
"""
# Range input: a hairline track, the filled part in white, a square thumb.
SLIDER_STYLE = f"""
    QSlider {{ background: transparent; border: none; min-height: 26px; }}
    QSlider::groove:horizontal {{
        background: {T['BORDER']}; height: 2px; border-radius: 0px;
    }}
    QSlider::handle:horizontal {{
        background: {T['ACCENT']}; width: 14px; height: 14px;
        margin: -6px 0; border-radius: 0px;
    }}
    QSlider::sub-page:horizontal {{
        background: {T['ACCENT']}; border-radius: 0px;
    }}
    QSlider::handle:horizontal:disabled {{ background: {T['TEXT_MUTED']}; }}
    QSlider::sub-page:horizontal:disabled {{ background: {T['TEXT_MUTED']}; }}
"""
# The overclock sliders are taller so the ticks under them have room.
OC_SLIDER_STYLE = SLIDER_STYLE.replace('min-height: 26px;',
                                       'min-height: 34px; padding: 0;')
# v2 .bar: a 4px track on --line-2 with a white fill.
BAR_STYLE = f"""
    QProgressBar {{
        background: {T['LINE']}; border: none; border-radius: 0px;
        max-height: 4px; min-height: 4px;
    }}
    QProgressBar::chunk {{
        background: {T['ACCENT']}; border-radius: 0px;
    }}
"""


def bar_style(state=None):
    """A .bar whose fill says a state: None (white), 'warn' or 'err'."""
    fill = {'warn': T['WARN'], 'err': T['ERR']}.get(state, T['ACCENT'])
    return (f'QProgressBar {{ background: {T["LINE"]}; border: none; '
            f'border-radius: 0px; }} '
            f'QProgressBar::chunk {{ background: {fill}; border-radius: 0px; }}')


# Dialogs, menus and tooltips come up off the page, so they sit on --bg-2
# (v2 "lift") with a hairline edge.
MSG_STYLE = f"""
    QMessageBox {{ background-color: {T['CARD']}; }}
    QMessageBox QLabel {{ color: {T['TEXT']}; font-family: '{FONT}'; }}
    QMessageBox QPushButton {{
        background-color: transparent; color: {T['TEXT']};
        border: 1px solid {T['BORDER']}; border-radius: 0px;
        padding: 8px 18px; font-family: '{FONT}'; font-weight: 900;
        min-width: 64px; min-height: 26px;
    }}
    QMessageBox QPushButton:hover {{
        background-color: {T['ACCENT03_A']}; color: {T['ACCENT']};
        border-color: {T['ACCENT']};
    }}
    QMenu {{
        background-color: {T['CARD']}; color: {T['TEXT_DIM']};
        border: 1px solid {T['BORDER']}; font-family: '{FONT}';
        padding: 4px 0;
    }}
    QMenu::item {{ padding: 7px 22px; }}
    QMenu::item:selected {{ background: {T['ACCENT08_A']}; color: {T['ACCENT']}; }}
    QMenu::separator {{ height: 1px; background: {T['RULE']}; margin: 4px 0; }}
    QToolTip {{
        background-color: {T['CARD']}; color: {T['TEXT']};
        border: 1px solid {T['BORDER']}; border-radius: 0px;
        font-family: '{FONT}'; font-size: 8pt; padding: 4px 8px;
    }}
"""
SCROLL_STYLE = f"""
    QScrollArea {{ border: none; background: {T['BG']}; }}
    QScrollBar:vertical {{
        background: {T['BG']}; width: 8px; border: none;
    }}
    /* Grey at rest, white on hover. A full-height white bar would be the
       brightest thing on screen, and it is a scrollbar. */
    QScrollBar::handle:vertical {{
        background: {T['BORDER']}; border-radius: 0px; min-height: 30px;
    }}
    QScrollBar::handle:vertical:hover {{ background: {T['ACCENT']}; }}
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
        height: 0; background: none;
    }}
    QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
        background: none;
    }}
"""


# ── Helpers ───────────────────────────────────────────────────────────


# ── Custom Widgets ────────────────────────────────────────────────────

class StackedPages(QStackedWidget):
    """A QStackedWidget that is as tall as its CURRENT page, not its tallest.

    The default takes the maximum size hint across every child, which with
    tabs means the short pages inherit the tall one's height: Battery would
    render ~400px of content inside an 1100px scroll region, with a scrollbar
    offering to scroll through nothing. Giving the hidden pages an Ignored
    size policy is the standard fix.
    """

    def addWidget(self, widget):
        widget.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        index = super().addWidget(widget)
        if self.count() == 1:
            self._adopt(0)
        return index

    def setCurrentIndex(self, index):
        super().setCurrentIndex(index)
        self._adopt(index)

    def _adopt(self, index):
        for i in range(self.count()):
            w = self.widget(i)
            if i == index:
                w.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
            else:
                w.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        self.updateGeometry()

    def sizeHint(self):
        w = self.currentWidget()
        return w.sizeHint() if w else super().sizeHint()

    def minimumSizeHint(self):
        w = self.currentWidget()
        return w.minimumSizeHint() if w else super().minimumSizeHint()


def _chrome_label(text, color=None):
    """v2 chrome type: 0.6rem caps at 0.16em, the floor only the bars use."""
    lab = QLabel(text)
    lab.setFont(mkfont(7, ls=1.6))
    lab.setStyleSheet(
        f'color: {color or T["TEXT_MUTED"]}; background: transparent;')
    return lab


class StateMark(QWidget):
    """The v2 status mark: an 8px square in ok / warn / err, or dim when off.
    Always beside a word that says the same thing — colour never carries a
    state on its own."""

    def __init__(self, size=8, parent=None):
        super().__init__(parent)
        self._size = size
        self._color = T['TEXT_MUTED']
        self.setFixedSize(size, size)

    def set_state(self, state):
        self._color = {'ok': T['OK'], 'warn': T['WARN'],
                       'err': T['ERR']}.get(state, T['TEXT_MUTED'])
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(self._color))
        p.end()


class TopBar(QWidget):
    """The console's top bar, as a widget: one opaque black 56px bar with a
    hairline under it — the wordmark, the state segments, the clock.

    It replaces the separate 30px HUD strip and the page title under it. In
    v2 those are one bar, and the wordmark lives in it and nowhere else.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(56)

        row = QHBoxLayout(self)
        row.setContentsMargins(24, 0, 24, 0)
        row.setSpacing(24)

        mark = QLabel('loq.control')
        mark.setFont(mkfont(15, ls=0.8))
        mark.setStyleSheet(f'color: {T["TEXT"]}; background: transparent;')
        row.addWidget(mark)
        row.addSpacing(8)

        # STATE: the one segment that can carry a hue, and only when the
        # machine is actually in a state worth reporting.
        state = QHBoxLayout(); state.setSpacing(8)
        self._mark = StateMark(6)
        self._mark.set_state('ok')
        state.addWidget(self._mark, 0, Qt.AlignVCenter)
        self._state = _chrome_label('NOMINAL', T['TEXT_DIM'])
        state.addWidget(self._state)
        row.addLayout(state)

        row.addWidget(self._segment('HOST', os.uname().nodename))
        self._profile = self._segment('PROFILE', '—')
        row.addWidget(self._profile)
        row.addStretch()
        self._clock = _chrome_label('', T['TEXT_DIM'])
        row.addWidget(self._clock)

        self._tick = QTimer(self)
        self._tick.timeout.connect(self._paint_clock)
        self._tick.start(1000)
        self._paint_clock()

    @staticmethod
    def _segment(key, value):
        # Key in dim, value in ink-2: the same split the console's bar uses.
        lab = QLabel()
        lab.setFont(mkfont(7, ls=1.6))
        lab.setStyleSheet('background: transparent;')
        lab.setTextFormat(Qt.RichText)
        lab._key = key
        TopBar._write(lab, value)
        return lab

    @staticmethod
    def _write(lab, value):
        lab.setText(f'<span style="color:{T["TEXT_MUTED"]}">{lab._key}</span>'
                    f'&nbsp;&nbsp;<span style="color:{T["TEXT_DIM"]}">'
                    f'{str(value).upper()}</span>')

    def _paint_clock(self):
        self._clock.setText(time.strftime('LOCAL %H:%M:%S'))

    def set_state(self, text, state='ok'):
        """state is 'ok', 'warn' or 'err'; the text always says it too."""
        key = (text, state)
        if getattr(self, '_last', None) == key:
            return
        self._last = key
        self._state.setText(text.upper())
        self._mark.set_state(state)
        color = {'warn': T['WARN'], 'err': T['ERR']}.get(state, T['TEXT_DIM'])
        self._state.setStyleSheet(f'color: {color}; background: transparent;')

    def set_profile(self, name):
        self._write(self._profile, str(name or '—'))

    def paintEvent(self, event):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(T['BG']))
        p.setPen(QPen(QColor(T['RULE']), 1))
        p.drawLine(0, self.height() - 1, self.width(), self.height() - 1)
        p.end()


class StatusBar(QWidget):
    """v2 .statusbar: the 24px chrome strip on the bottom edge."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(26)
        row = QHBoxLayout(self)
        row.setContentsMargins(24, 0, 24, 0)
        row.setSpacing(20)
        row.addWidget(_chrome_label('MADE BY OJEE'))
        row.addStretch()
        link = QLabel(
            f'<a href="https://ojee.net" style="color: {T["TEXT_DIM"]}; '
            f'text-decoration: none;">OJEE.NET</a>')
        link.setFont(mkfont(7, ls=1.6))
        link.setOpenExternalLinks(True)
        link.setStyleSheet('background: transparent;')
        row.addWidget(link)

    def paintEvent(self, event):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(T['BG']))
        p.setPen(QPen(QColor(T['RULE']), 1))
        p.drawLine(0, 0, self.width(), 0)
        p.end()


class NavTabs(QWidget):
    """v2 .tabs — the view strip under the top bar.

    Not a QTabWidget: that paints its own frame and tab shapes from the
    platform style, which is exactly the native chrome this design system
    replaces. It is a row of caps labels; the active one is white with a 1px
    white rule under it, the rest dim, all on one hairline.
    """

    changed = pyqtSignal(int)

    def __init__(self, labels, parent=None):
        super().__init__(parent)
        self._buttons = []
        self._active = 0

        row = QHBoxLayout(self)
        row.setContentsMargins(24, 0, 24, 0)
        row.setSpacing(0)

        for i, text in enumerate(labels):
            b = QPushButton(text)
            b.setFont(mkfont(8, bold=True, ls=2.0))
            b.setCursor(Qt.PointingHandCursor)
            b.setCheckable(True)
            # 44px: the design system's minimum hit area.
            b.setMinimumHeight(44)
            # Tab key only: a clicked tab is not "focused" in any useful
            # sense, and with click focus the first tab kept drawing its
            # focus ring while another view was showing.
            b.setFocusPolicy(Qt.TabFocus)
            b.clicked.connect(lambda _=False, n=i: self.setActive(n))
            row.addWidget(b)
            self._buttons.append(b)

        row.addStretch()
        self._restyle()

    def _restyle(self):
        for i, b in enumerate(self._buttons):
            on = i == self._active
            b.setChecked(on)
            b.setStyleSheet(f"""
                QPushButton {{
                    background: transparent;
                    border: none;
                    border-bottom: 1px solid {T['ACCENT'] if on else 'transparent'};
                    color: {T['ACCENT'] if on else T['TEXT_MUTED']};
                    padding: 0 20px;
                }}
                QPushButton:hover {{ color: {T['TEXT']}; }}
                /* The global v2 focus ring: a white outline, because hover
                   does not exist for keyboard users. */
                QPushButton:focus {{ border: 1px solid {T['ACCENT']}; }}
            """)

    def setActive(self, index):
        index = max(0, min(len(self._buttons) - 1, int(index)))
        if index == self._active:
            self._buttons[index].setChecked(True)
            return
        self._active = index
        self._restyle()
        self.changed.emit(index)

    def active(self):
        return self._active

    def paintEvent(self, event):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(T['BG']))
        p.setPen(QPen(QColor(T['RULE']), 1))
        p.drawLine(0, self.height() - 1, self.width(), self.height() - 1)
        p.end()


class MetaLabel(QLabel):
    """web .meta — uppercase, always.

    Qt has no text-transform, so a plain QLabel only stays uppercase until
    the next refresh writes to it. Every sub-line in the app goes through
    this instead, so no update path can reintroduce mixed case.
    """

    def setText(self, text):
        super().setText((text or '').upper())


class ToggleSwitch(QPushButton):
    """v2 .toggle: a 44x22 square track with a 14px square knob, and the
    state word beside it.

    Off: panel face, line-strong edge, grey knob on the left. On: accent-08
    face, white edge, white knob on the right. The word is ON/OFF, so the
    state reads without relying on the knob position alone.
    """

    TRACK_W, TRACK_H, KNOB = 44, 22, 14

    def __init__(self, parent=None):
        super().__init__('OFF', parent)
        self.setFixedSize(84, 30)
        self.setFont(mkfont(8, bold=True, ls=1.5))
        self.setCursor(Qt.PointingHandCursor)
        self._switch_state = None
        self._hover = False

    def enterEvent(self, e):
        self._hover = True; self.update(); super().enterEvent(e)

    def leaveEvent(self, e):
        self._hover = False; self.update(); super().leaveEvent(e)

    def paintEvent(self, event):
        on = bool(self._switch_state)
        p = QPainter(self)
        w, h = self.width(), self.height()
        tx = w - self.TRACK_W - 1
        ty = (h - self.TRACK_H) // 2
        face = QColor(T['PRESSED'] if on else T['PANEL'])
        edge = QColor(T['ACCENT'] if on or self._hover else T['BORDER'])
        p.fillRect(tx, ty, self.TRACK_W, self.TRACK_H, face)
        p.setPen(QPen(edge, 1))
        p.setBrush(Qt.NoBrush)
        p.drawRect(tx, ty, self.TRACK_W - 1, self.TRACK_H - 1)
        kx = tx + (self.TRACK_W - self.KNOB - 4 if on else 4)
        p.fillRect(kx, ty + 4, self.KNOB, self.KNOB,
                   QColor(T['ACCENT'] if on else T['TEXT_DIM']))
        p.setFont(self.font())
        p.setPen(QColor(T['TEXT'] if on else T['TEXT_MUTED']))
        fm = p.fontMetrics()
        label = self.text()
        p.drawText(tx - 10 - fm.horizontalAdvance(label),
                   (h + fm.ascent() - fm.descent()) // 2, label)
        if self.hasFocus():
            p.setPen(QPen(QColor(T['ACCENT']), 1))
            p.drawRect(tx - 3, ty - 3, self.TRACK_W + 5, self.TRACK_H + 5)
        p.end()


class GridBackdrop(QWidget):
    """The page ground. In v2 it is one flat black field: no gradient, no
    glow, no dot grid — the v1 layers that used to be painted here."""

    def paintEvent(self, event):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(T['BG']))
        p.end()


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
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        ml, mb = 35, 20
        gw, gh = w - ml - 8, h - mb - 6
        mx = 105
        gw -= 52                       # room for the end labels
        # horizontal grid + Y labels (v2 .gridline: line-strong, dotted)
        for t in (25, 50, 75, 100):
            y = int(6 + gh * (1 - t / mx))
            grid = QColor(T['GR_GRID']); grid.setAlpha(110)
            p.setPen(QPen(grid, 1, Qt.DotLine))
            p.drawLine(ml, y, ml + gw, y)
            p.setPen(QPen(QColor(T['GR_TEXT']), 1))
            p.setFont(QFont(FONT_HUD, 7))
            p.drawText(0, y + 4, f'{t}\u00b0')
        # vertical time gridlines
        grid = QColor(T['GR_GRID']); grid.setAlpha(60)
        p.setPen(QPen(grid, 1, Qt.DotLine))
        for f in (0.25, 0.5, 0.75):
            x = int(ml + gw * f)
            p.drawLine(x, 6, x, 6 + gh)

        def points(data):
            return [(ml + int(i * gw / (self.max_pts - 1)),
                     int(6 + gh * (1 - min(v, mx) / mx)))
                    for i, v in enumerate(data)]

        cpu_pts = points(self.cpu) if len(self.cpu) >= 2 else []
        gpu_pts = points(self.gpu) if len(self.gpu) >= 2 else []

        # The Grey Ladder Rule: series 1 is white, series 2 a step down the
        # ladder, and each is named by a label at its end — never by hue.
        series = ((cpu_pts, self.cpu, 'CPU', QColor(T['CHART_1'])),
                  (gpu_pts, self.gpu, 'GPU', QColor(T['CHART_4'])))

        def draw(pts, color):
            if not pts:
                return
            p.setPen(QPen(color, 1.5))
            for i in range(len(pts) - 1):
                p.drawLine(pts[i][0], pts[i][1], pts[i+1][0], pts[i+1][1])

        for pts, _data, _name, color in series:
            draw(pts, color)
        p.setFont(QFont(FONT, 7))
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
            p.drawText(ml + gw + 8, int(y + fm0.ascent() / 2 - 1), text)

        # hover crosshair
        if self._hover_x is None or self._hover_x < ml or self._hover_x > ml + gw:
            return
        if not cpu_pts and not gpu_pts:
            return
        # pick best index from whichever line has data
        ref = cpu_pts or gpu_pts
        best_i, best_dx = 0, abs(ref[0][0] - self._hover_x)
        for i, (px, _) in enumerate(ref):
            dx = abs(px - self._hover_x)
            if dx < best_dx:
                best_i, best_dx = i, dx
        hx = ref[best_i][0]
        cross = QColor(T['TEXT']); cross.setAlpha(120)
        p.setPen(QPen(cross, 1))
        p.drawLine(hx, 6, hx, 6 + gh)
        # dots + tooltip text
        cv = self.cpu[best_i] if best_i < len(self.cpu) else None
        gv = self.gpu[best_i] if best_i < len(self.gpu) else None
        # square marks, like every other mark in v2
        if cv is not None and cpu_pts:
            cy = cpu_pts[best_i][1]
            p.fillRect(hx - 3, cy - 3, 6, 6, QColor(T['CHART_1']))
        if gv is not None and gpu_pts:
            gy = gpu_pts[best_i][1]
            p.fillRect(hx - 3, gy - 3, 6, 6, QColor(T['CHART_4']))
        parts = []
        if cv is not None: parts.append(f'CPU {int(cv)}\u00b0')
        if gv is not None: parts.append(f'GPU {int(gv)}\u00b0')
        if not parts:
            return
        text = '  '.join(parts)
        p.setFont(QFont(FONT, 8))
        fm = p.fontMetrics()
        tw = fm.horizontalAdvance(text) + 10
        th = fm.height() + 4
        lx = hx + 8
        if lx + tw > w - 4: lx = hx - tw - 8
        ly = 6
        p.setPen(QPen(QColor(T['BORDER']), 1)); p.setBrush(QColor(T['CARD']))
        p.drawRect(lx, ly, tw, th)
        p.setPen(QPen(QColor(T['TEXT'])))
        p.drawText(lx + 5, ly + fm.ascent() + 2, text)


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
        p.setFont(QFont(FONT_HUD, 7))
        fm = p.fontMetrics()
        for value, label in self.ticks:
            v = max(lo, min(hi, value))
            frac = (v - lo) / rng
            x = x_min + int(frac * (x_max - x_min))
            # tick line
            tick = QColor(T['GR_TEXT']); tick.setAlpha(180)
            p.setPen(QPen(tick, 1))
            p.drawLine(x, 0, x, 4)
            # label centered on tick
            p.setPen(QPen(QColor(T['TEXT_MUTED'])))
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
                 label1='', label2=''):
        super().__init__()
        self.max_pts = max_pts
        self.color = color or T['CHART_1']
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
        # ── grid lines ───────────────────────────────────────────────
        grid = QColor(T['GR_GRID']); grid.setAlpha(90)
        p.setPen(QPen(grid, 1, Qt.DotLine))
        for frac in (0.25, 0.5, 0.75):
            y = int((h - 2) * frac) + 1
            p.drawLine(0, y, w, y)
        for frac in (0.25, 0.5, 0.75):
            x = int((w - 1) * frac)
            p.drawLine(x, 0, x, h)
        # solid baseline
        p.setPen(QPen(QColor(T['GR_GRID']), 1))
        p.drawLine(0, h - 1, w, h - 1)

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
            pts = []
            for i, v in enumerate(series):
                x = int(i * (w - 1) / (self.max_pts - 1))
                y = int((h - 2) * (1 - min(v, mx) / mx)) + 1
                pts.append((x, y))
            return pts

        def draw_series(series, color, alpha_fill=20):
            if len(series) < 2:
                return None
            pts = build_pts(series)
            # v2 .spark-fill: a flat 8% wash under the line. No gradient —
            # gradients wash a surface, and v2 does not wash surfaces.
            fill = QColor(color); fill.setAlpha(alpha_fill)
            path = QPainterPath()
            path.moveTo(pts[0][0], h)
            for x, y in pts:
                path.lineTo(x, y)
            path.lineTo(pts[-1][0], h)
            path.closeSubpath()
            p.fillPath(path, fill)
            p.setPen(QPen(QColor(color), 1.5))
            for i in range(len(pts) - 1):
                p.drawLine(pts[i][0], pts[i][1], pts[i+1][0], pts[i+1][1])
            return pts

        # When two series share a chart, only the first carries a fill
        fill_a = 20
        pts = draw_series(self.data, self.color, alpha_fill=fill_a)
        pts2 = draw_series(self.data2, self.color2, alpha_fill=0) if has2 else None

        # ── hover crosshair + value ─────────────────────────────────
        if self._hover_x is None or not (0 <= self._hover_x < w):
            return
        hx_in = self._hover_x
        best_i, best_dx = 0, abs(pts[0][0] - hx_in)
        for i, (px, _) in enumerate(pts):
            dx = abs(px - hx_in)
            if dx < best_dx:
                best_i, best_dx = i, dx
        hx, hy = pts[best_i]
        cross = QColor(T['TEXT']); cross.setAlpha(120)
        p.setPen(QPen(cross, 1))
        p.drawLine(hx, 0, hx, h)
        # square mark on series 1
        p.fillRect(hx - 3, hy - 3, 6, 6, QColor(self.color))
        # and on series 2
        if pts2 and best_i < len(pts2):
            hx2, hy2 = pts2[best_i]
            p.fillRect(hx2 - 3, hy2 - 3, 6, 6, QColor(self.color2))
        if has2:
            v1 = self.data[best_i]
            v2 = self.data2[best_i] if best_i < len(self.data2) else 0
            t1 = f'{self.label1}{self.fmt(v1)}' if self.label1 else self.fmt(v1)
            t2 = f'{self.label2}{self.fmt(v2)}' if self.label2 else self.fmt(v2)
            text = f'{t1} · {t2}'
        else:
            text = self.fmt(self.data[best_i])
        p.setFont(QFont(FONT, 8))
        fm = p.fontMetrics()
        tw = fm.horizontalAdvance(text) + 8
        th = fm.height() + 2
        lx = hx + 6
        if lx + tw > w:
            lx = hx - tw - 6
        ly = max(0, min(hy, hy2 if pts2 else hy) - th - 2)
        p.setPen(QPen(QColor(T['BORDER']), 1))
        p.setBrush(QColor(T['CARD']))
        p.drawRect(lx, ly, tw, th)
        p.setPen(QPen(QColor(T['TEXT'])))
        p.drawText(lx + 4, ly + fm.ascent() + 1, text)


class CpuCoreGrid(QWidget):
    """Per-core utilization as the design system's .coregrid heatmap:
    square cells, fill graded by load (idle/med/hi/max), core index
    centred in each cell. Hover a cell for "CORE N · xx%"."""

    GAP = 2
    MIN_CELL = 18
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
        cell, gap, cols, rows = self._layout()
        p.setFont(QFont(FONT_HUD, max(6, min(8, cell // 3))))
        fm = p.fontMetrics()
        for i, v in enumerate(self.values):
            v = max(0, min(100, v))
            x, y, cw, ch = self._cell_rect(i)
            # .coregrid thresholds: idle / med / hi / max, each with the
            # label ink v2 pairs with that step (black only on white)
            if v > 88:
                bg, fg = T['CORE_MAX'], T['CELL_HOT_INK']
            elif v > 60:
                bg, fg = T['CORE_HI'], T['CELL_INK']
            elif v > 25:
                bg, fg = T['CORE_MED'], T['CELL_INK']
            else:
                bg, fg = T['CORE_LO'], T['CELL_0_INK']
            p.fillRect(x, y, cw, ch, QColor(bg))
            text = str(i)
            p.setPen(QPen(QColor(fg)))
            p.drawText(x + (cw - fm.horizontalAdvance(text)) // 2,
                       y + (ch + fm.ascent()) // 2 - 1, text)
        # hover: outline + tooltip
        if self._hover_i is None or self._hover_i >= len(self.values):
            return
        i = self._hover_i
        x, y, cw, ch = self._cell_rect(i)
        hi = QColor(T['TEXT']); hi.setAlpha(160)
        p.setPen(QPen(hi, 1)); p.setBrush(Qt.NoBrush)
        p.drawRect(x, y, cw - 1, ch - 1)
        text = f'CORE {i} · {self.values[i]}%'
        p.setFont(QFont(FONT, 8))
        fm2 = p.fontMetrics()
        tw = fm2.horizontalAdvance(text) + 10
        th = fm2.height() + 4
        lx = x + cw + 6
        if lx + tw > self.width():
            lx = max(0, x - tw - 6)
        ly = min(max(0, y), max(0, self.height() - th))
        p.setPen(QPen(QColor(T['BORDER']), 1)); p.setBrush(QColor(T['CARD']))
        p.drawRect(lx, ly, tw, th)
        p.setPen(QPen(QColor(T['TEXT'])))
        p.drawText(lx + 5, ly + fm2.ascent() + 2, text)


class LOQControl(QWidget):
    _update_done = pyqtSignal(str)

    def __init__(self):
        super().__init__()
        self.setWindowTitle('LOQ Control')
        self.setWindowIcon(_build_icon())
        self.setMinimumSize(820, 640)
        self.resize(1100, 880)
        self.setStyleSheet(f'background-color: {T["BG"]};')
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
        self.hud = TopBar()
        outer.addWidget(self.hud)

        # Four views instead of eleven stacked cards in one scroll. Sensors,
        # profile, overclock, keyboard and battery in one column meant
        # scrolling past a live graph to find conservation mode.
        self.tabs = NavTabs(['MONITOR', 'POWER', 'BATTERY', 'SYSTEM'])
        outer.addWidget(self.tabs)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setStyleSheet(SCROLL_STYLE)
        container = GridBackdrop()
        root = QVBoxLayout(container)
        root.setSpacing(16)
        root.setContentsMargins(24, 24, 24, 16)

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
        disclaimer.setFont(QFont(FONT, 7))
        disclaimer.setAlignment(Qt.AlignCenter)
        disclaimer.setWordWrap(True)
        disclaimer.setStyleSheet(
            f'color: {T["TEXT_MUTED"]}; background: transparent; '
            f'padding: 8px 20px 0 20px;')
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

    def _btn(self, text, fs=8):
        # v2 .btn--ghost: transparent face, ink caps at 900 / 2px tracking,
        # a line-strong edge; hover takes edge and text to white over the
        # 3% wash. 44px is the design system's minimum hit area.
        b = QPushButton(text.upper())
        b.setMinimumHeight(44)
        b.setFont(mkfont(fs, bold=True, ls=2.0))
        b.setCursor(Qt.PointingHandCursor)
        b.setStyleSheet(self._ghost_css())
        return b

    @staticmethod
    def _ghost_css():
        return f"""
            QPushButton {{
                background-color: transparent; color: {T['TEXT']};
                border: 1px solid {T['BORDER']}; border-radius: 0px;
                padding: 8px 14px;
            }}
            QPushButton:hover {{
                background-color: {T['ACCENT03_A']}; color: {T['ACCENT']};
                border-color: {T['ACCENT']};
            }}
            QPushButton:focus {{ border-color: {T['ACCENT']}; }}
            QPushButton:disabled {{
                color: {T['TEXT_MUTED']}; border-color: {T['LINE']};
            }}
        """

    def _header(self, text, idx=None):
        """v2 .section-head — the index, the title, a hairline under both.

        Indices are per view, as on the web: A.* is Monitor, B.* Power,
        C.* Battery, D.* System.
        """
        idx = idx or ''
        row = QWidget()
        row.setStyleSheet('background: transparent;')
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 8); h.setSpacing(14)
        i = QLabel(idx)
        i.setFont(mkfont(7, ls=1.6))
        i.setStyleSheet(
            f'color: {T["ACCENT"]}; border: none; background: transparent;')
        h.addWidget(i)
        l = QLabel(text.upper())
        l.setFont(mkfont(10, bold=True, ls=1.0))
        l.setStyleSheet(
            f'color: {T["TEXT"]}; border: none; background: transparent;')
        h.addWidget(l)
        h.addStretch()

        wrap = QWidget()
        wrap.setStyleSheet('background: transparent;')
        v = QVBoxLayout(wrap)
        v.setContentsMargins(0, 0, 0, 0); v.setSpacing(0)
        v.addWidget(row)
        rule = QFrame()
        rule.setFixedHeight(1)
        rule.setStyleSheet(f'background: {T["RULE"]}; border: none;')
        v.addWidget(rule)
        return wrap

    def _sub_header(self, text):
        l = QLabel(text.upper())
        l.setFont(mkfont(8, bold=True, ls=2.5))
        l.setStyleSheet(
            f'color: {T["TEXT_DIM"]}; border: none; background: transparent;')
        return l

    def _info(self, text=''):
        l = QLabel(text)
        l.setFont(QFont(FONT, 8))
        l.setWordWrap(True)
        l.setStyleSheet(
            f'color: {T["TEXT_MUTED"]}; border: none; background: transparent;')
        return l

    def _rule(self):
        sep = QFrame(); sep.setFixedHeight(1)
        sep.setStyleSheet(f'background: {T["RULE"]}; border: none;')
        return sep

    def _set_btn_active(self, b, active):
        # Re-applying a stylesheet forces Qt to re-parse and re-polish the
        # widget, which can stall the UI thread mid-scroll. Skip the work
        # when nothing actually changed (refreshes call this every tick).
        if getattr(b, '_active_state', None) is active:
            return
        b._active_state = active
        if active:
            # v2 pressed segment: white text and edge on the 8% wash. Not a
            # solid white face — that is the primary button, and a selected
            # option is not a call to action.
            b.setStyleSheet(f"""
                QPushButton {{
                    background-color: {T['ACCENT08_A']}; color: {T['ACCENT']};
                    border: 1px solid {T['ACCENT']}; border-radius: 0px;
                    padding: 8px 14px;
                }}
            """)
        else:
            b.setStyleSheet(self._ghost_css().replace(
                f"color: {T['TEXT']};", f"color: {T['TEXT_DIM']};", 1))

    def _switch(self, w=None):
        return ToggleSwitch()

    def _style_switch(self, b, on):
        b.setText('ON' if on else 'OFF')
        # Cache the last applied state — refresh handlers call this every
        # tick, and a repaint per tick per switch is wasted work.
        if getattr(b, '_switch_state', None) is on:
            return
        b._switch_state = on
        b.update()

    def _toggle_row(self, name):
        # v2 .listrow: a caps name on the left, its control on the right
        row = QHBoxLayout(); row.setSpacing(12)
        l = QLabel(name.upper()); l.setFont(mkfont(8, bold=True, ls=1.5))
        l.setStyleSheet(
            f'color: {T["TEXT_DIM"]}; border: none; background: transparent;')
        row.addWidget(l); row.addStretch()
        b = self._switch(); row.addWidget(b)
        return row, b

    def _val_row(self, name):
        # v2 .listrow-v: key left, a tabular value right-aligned
        row = QHBoxLayout(); row.setSpacing(12)
        l = QLabel(name.upper()); l.setFont(mkfont(8, bold=True, ls=1.5))
        l.setStyleSheet(
            f'color: {T["TEXT_DIM"]}; border: none; background: transparent;')
        l.setFixedWidth(150); row.addWidget(l); row.addStretch()
        v = QLabel('--'); v.setFont(QFont(FONT, 9))
        v.setStyleSheet(
            f'color: {T["TEXT"]}; border: none; background: transparent;')
        row.addWidget(v)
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
        c = QFrame()
        # Named so CARD_STYLE targets THIS frame only. An unqualified QFrame
        # rule repainted every separator, tile and rule nested inside it.
        c.setObjectName('card')
        c.setStyleSheet(CARD_STYLE)
        c.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        v = QVBoxLayout(c)
        # v2 .panel padding is --s-4 (24px)
        v.setContentsMargins(24, 20, 24, 24); v.setSpacing(12)
        return c, v

    def _build_sensors_card(self):
        card, vbox = self._card()
        vbox.addWidget(self._header('Sensors', 'A.1'))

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
        grid = QGridLayout(); grid.setSpacing(10)
        grid.setColumnStretch(0, 1); grid.setColumnStretch(1, 1)

        self._sensor_tiles['cpu_util'] = self._make_metric_tile(
            'CPU UTIL', primary='--%', secondary='peak --',
            fixed_max=100, fmt=lambda v: f'{int(v)}%')
        self._sensor_tiles['uptime'] = self._make_metric_tile(
            'UPTIME', primary='--', secondary='since boot')
        # Uptime is monotonic — sparkline would be a flat slope, hide it
        self._sensor_tiles['uptime']['spark'].setVisible(False)
        self._sensor_tiles['cpu_clk'] = self._make_metric_tile(
            'CPU CLOCK', primary='-- MHz', secondary='',
            fmt=lambda v: f'{int(v)} MHz')
        self._sensor_tiles['cpu_tmp'] = self._make_metric_tile(
            'CPU TEMP', primary='--°C', secondary='peak --',
            fixed_max=105, fmt=lambda v: f'{int(v)}°C')
        self._sensor_tiles['cpu_fan'] = self._make_metric_tile(
            'CPU FAN', primary='-- RPM', secondary='',
            fmt=lambda v: f'{int(v)} RPM')
        self._sensor_tiles['gpu_util'] = self._make_metric_tile(
            'GPU UTIL', primary='--%', secondary='peak --',
            fixed_max=100, fmt=lambda v: f'{int(v)}%')
        self._sensor_tiles['gpu_mem'] = self._make_metric_tile(
            'GPU MEM CLK', primary='-- MHz', secondary='',
            fmt=lambda v: f'{int(v)} MHz')
        self._sensor_tiles['gpu_clk'] = self._make_metric_tile(
            'GPU CLOCK', primary='-- MHz', secondary='',
            fmt=lambda v: f'{int(v)} MHz')
        self._sensor_tiles['gpu_vram'] = self._make_metric_tile(
            'VRAM USAGE', show_bar=True, bar_max=100,
            primary='-- / -- GB', secondary='--',
            fmt=lambda v: f'{v:.1f} GB')
        self._sensor_tiles['loadavg'] = self._make_metric_tile(
            'LOAD AVG',
            primary='-- · -- · --', secondary='1m · 5m · 15m',
            fmt=lambda v: f'{v:.2f}')
        self._sensor_tiles['gpu_tmp'] = self._make_metric_tile(
            'GPU TEMP', primary='--°C', secondary='peak --',
            fixed_max=105, fmt=lambda v: f'{int(v)}°C')
        self._sensor_tiles['gpu_fan'] = self._make_metric_tile(
            'GPU FAN', primary='-- RPM', secondary='',
            fmt=lambda v: f'{int(v)} RPM')

        # Row 0: UTIL    / UTIL
        # Row 1: POWER   / MEM CLK
        # Row 2: CLOCK   / CLOCK
        # Row 3: TEMP    / TEMP
        # Row 4: FAN     / FAN
        grid.addWidget(self._sensor_tiles['cpu_util']['frame'], 0, 0)
        grid.addWidget(self._sensor_tiles['gpu_util']['frame'], 0, 1)
        grid.addWidget(self._sensor_tiles['uptime']['frame'], 1, 0)
        grid.addWidget(self._sensor_tiles['gpu_mem']['frame'], 1, 1)
        grid.addWidget(self._sensor_tiles['cpu_clk']['frame'], 2, 0)
        grid.addWidget(self._sensor_tiles['gpu_clk']['frame'], 2, 1)
        grid.addWidget(self._sensor_tiles['loadavg']['frame'], 3, 0)
        grid.addWidget(self._sensor_tiles['gpu_vram']['frame'], 3, 1)
        grid.addWidget(self._sensor_tiles['cpu_tmp']['frame'], 4, 0)
        grid.addWidget(self._sensor_tiles['gpu_tmp']['frame'], 4, 1)
        grid.addWidget(self._sensor_tiles['cpu_fan']['frame'], 5, 0)
        grid.addWidget(self._sensor_tiles['gpu_fan']['frame'], 5, 1)
        vbox.addLayout(grid)

        # Per-core bar chart
        cl = QLabel('PER-CORE UTILIZATION')
        cl.setFont(mkfont(7, bold=True, ls=2.5))
        cl.setStyleSheet(
            f'color: {T["TEXT_MUTED"]}; border: none; background: transparent; '
            f'margin-top: 6px;')
        vbox.addWidget(cl)
        self.core_grid = CpuCoreGrid(self.n_cores)
        vbox.addWidget(self.core_grid)
        return card

    def _build_temp_graph_card(self):
        card, vbox = self._card()
        vbox.addWidget(self._header('Temperature History', 'A.3'))
        self.temp_graph = TempGraph(60)
        vbox.addWidget(self.temp_graph)
        return card

    def _build_battery_card(self):
        card, vbox = self._card()
        hdr = QHBoxLayout()
        hdr.addWidget(self._header('Battery', 'C.1'), 1)
        # v2 .badge: a square state mark and the word, on a bordered chip
        badge = QFrame()
        badge.setObjectName('badge')
        badge.setStyleSheet(
            f'QFrame#badge {{ background: {T["PANEL_A"]}; '
            f'border: 1px solid {T["BORDER"]}; }}')
        bl = QHBoxLayout(badge)
        bl.setContentsMargins(12, 4, 12, 4); bl.setSpacing(8)
        self.batt_status_mark = StateMark(6)
        bl.addWidget(self.batt_status_mark, 0, Qt.AlignVCenter)
        self.batt_status_lbl = QLabel('--')
        self.batt_status_lbl.setFont(mkfont(7, bold=True, ls=1.5))
        self.batt_status_lbl.setStyleSheet(
            f'color: {T["TEXT_DIM"]}; border: none; background: transparent;')
        bl.addWidget(self.batt_status_lbl)
        hdr.addWidget(badge, 0, Qt.AlignTop)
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
        self._battery_subheader = self._device_subheader('CELL', det)
        vbox.addLayout(self._battery_subheader)

        # Tile grid
        grid = QGridLayout(); grid.setSpacing(10)
        grid.setColumnStretch(0, 1); grid.setColumnStretch(1, 1)
        self._batt_tiles = {}
        self._batt_tiles['charge'] = self._make_metric_tile(
            'CHARGE', show_bar=True, bar_max=100,
            primary='--%', secondary='--',
            fixed_max=100, fmt=lambda v: f'{int(v)}%')
        # Battery's own power_now reading — what the battery is sourcing
        # or sinking. Will be tiny on AC (just trickle maintenance),
        # meaningful when discharging.
        self._batt_tiles['batt_draw'] = self._make_metric_tile(
            'BATTERY DRAW',
            primary='-- W', secondary='peak --',
            fmt=lambda v: f'{v:.2f} W')
        # CPU package (RAPL) + GPU (nvidia-smi power.draw) — the bulk
        # of what's actually being consumed by the system, regardless
        # of whether AC is plugged in.
        self._batt_tiles['system_power'] = self._make_metric_tile(
            'SYSTEM POWER',
            primary='-- W', secondary='CPU -- · GPU --',
            fmt=lambda v: f'{v:.1f} W')
        self._batt_tiles['health'] = self._make_metric_tile(
            'HEALTH', show_bar=True, bar_max=100,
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
        grid.addWidget(self._batt_tiles['charge']['frame'], 0, 0)
        grid.addWidget(self._batt_tiles['health']['frame'], 0, 1)
        grid.addWidget(self._batt_tiles['batt_draw']['frame'], 1, 0)
        grid.addWidget(self._batt_tiles['system_power']['frame'], 1, 1)
        vbox.addLayout(grid)

        # History caption
        self.batt_hist_lbl = self._info('')
        self.batt_hist_lbl.setStyleSheet(
            f'color: {T["TEXT_MUTED"]}; border: none; '
            f'background: transparent; padding-top: 4px;')
        vbox.addWidget(self.batt_hist_lbl)
        hist = battery_history_summary()
        if hist:
            self.batt_hist_lbl.setText(
                f'// tracking since {hist["since"]} · {hist["n"]} entries · '
                f'started at {hist["first_h"]}% health')

        vbox.addWidget(self._rule())

        cr = QHBoxLayout(); cr.setSpacing(12)
        ct = QVBoxLayout(); ct.setSpacing(2)
        t = QLabel('CONSERVATION MODE')
        t.setFont(mkfont(10, bold=True, ls=1.0))
        t.setStyleSheet(
            f'color: {T["TEXT"]}; border: none; background: transparent;')
        d = QLabel('Keeps battery between 75-80% to extend lifespan')
        d.setFont(QFont(FONT, 8))
        d.setStyleSheet(
            f'color: {T["TEXT_MUTED"]}; border: none; background: transparent;')
        ct.addWidget(t); ct.addWidget(d)
        cr.addLayout(ct); cr.addStretch()
        self.cons_btn = self._switch(70)
        self.cons_btn.clicked.connect(self.toggle_conservation)
        cr.addWidget(self.cons_btn)
        vbox.addLayout(cr)
        return card

    def _build_profile_card(self):
        card, vbox = self._card()
        vbox.addWidget(self._header('Performance', 'B.1'))
        self.profile_status = self._info()
        vbox.addWidget(self.profile_status)
        g = QGridLayout(); g.setSpacing(6)
        self.profile_btns = {}
        for i, (key, label) in enumerate([
                ('quiet', 'Quiet'), ('balanced', 'Balanced'),
                ('balanced-performance', 'Balanced Performance'),
                ('performance', 'Performance')]):
            b = self._btn(label, fs=9)
            b.clicked.connect(lambda _, m=key: self.set_profile(m))
            g.addWidget(b, i // 2, i % 2)
            self.profile_btns[key] = b
        vbox.addLayout(g)

        if self.rapl:
            vbox.addWidget(self._rule())
            tdp_max = self.rapl[1]
            tdp_default = self.rapl[0]
            # Reasonable mid-range tick
            mid = (tdp_max // 10) * 5  # round down to a multiple of 5
            tdp_panel, self.tdp_slider, self.tdp_val, self.tdp_auto_btn = (
                self._oc_panel(
                    'CPU POWER LIMIT', 5, tdp_max, tdp_default,
                    value_fmt=lambda v: f'{int(v)} W',
                    snap=5, tick_interval=5, major_tick_every=25,
                    ticks=[(5, '5'), (25, '25'),
                           (mid, str(mid)),
                           (tdp_max, str(tdp_max))],
                    hint=f'5 W steps · current default {tdp_default} W · '
                         f'AUTO = factory default',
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
        vbox.addWidget(self._header('GPU Mode', 'B.2'))
        self.gpu_mode_status = self._info()
        vbox.addWidget(self.gpu_mode_status)
        row = QHBoxLayout(); row.setSpacing(6)
        self.gpu_mode_btns = {}
        for key, label in [('on-demand', 'Hybrid'), ('intel', 'Intel'),
                           ('nvidia', 'NVIDIA')]:
            b = self._btn(label)
            b.clicked.connect(lambda _, m=key: self.set_gpu_mode(m))
            row.addWidget(b); self.gpu_mode_btns[key] = b
        vbox.addLayout(row)
        note = QLabel('Requires reboot to take effect')
        note.setFont(QFont(FONT, 8))
        note.setStyleSheet(
            f'color: {T["TEXT_MUTED"]}; border: none; background: transparent;')
        vbox.addWidget(note)
        vbox.addStretch()
        return card

    def _build_overclock_card(self):
        card, vbox = self._card()
        hdr = QHBoxLayout()
        hdr.addWidget(self._header('GPU Overclock', 'B.3'), 1)
        self.oc_note = QLabel()
        self.oc_note.setFont(mkfont(7, ls=1.4))
        self.oc_note.setStyleSheet(
            f'color: {T["TEXT_MUTED"]}; border: none; background: transparent;')
        hdr.addWidget(self.oc_note, 0, Qt.AlignTop)
        vbox.addLayout(hdr)
        self._paint_oc_note()
        self.oc_status = self._info()
        vbox.addWidget(self.oc_status)

        # What is actually in effect, read back from the driver. The sliders
        # say what was ASKED for; on this GPU the two often differ (Dynamic
        # Boost sets the enforced power limit live, and P2 caps memory), and
        # a control panel that only shows the request is guessing.
        live = QFrame(); live.setObjectName('ocLive')
        live.setStyleSheet(
            f'QFrame#ocLive {{ background: transparent; '
            f'border: 1px solid {T["LINE"]}; }}')
        ll = QVBoxLayout(live)
        ll.setContentsMargins(14, 10, 14, 10); ll.setSpacing(6)
        cap = QLabel('IN EFFECT')
        cap.setFont(mkfont(7, bold=True, ls=2.5))
        cap.setStyleSheet(
            f'color: {T["TEXT_MUTED"]}; border: none; background: transparent;')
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
                'POWER LIMIT', 45, 100, 45,
                value_fmt=lambda v: f'{int(v)} W',
                snap=5, tick_interval=5, major_tick_every=15,
                ticks=[(45, '45'), (60, '60'), (75, '75'),
                       (90, '90'), (100, '100')],
                hint='5 W steps \u00b7 45 W base \u00b7 100 W vBIOS max \u00b7 '
                     'AUTO = factory default',
                auto_value=45,  # placeholder \u2014 updated by refresh_overclock
                on_auto=self._gpu_pl_auto))
        self.pl_slider.valueChanged.connect(
            lambda v: self.pl_val.setText(f'{v} W'))
        self.pl_slider.sliderReleased.connect(self._apply_power_limit)
        vbox.addWidget(pl_panel)

        # \u2500\u2500 GPU Clock Min \u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500
        gc_panel, self.gc_slider, self.gc_val, self.gc_auto_btn = self._oc_panel(
            'GPU CLOCK MIN', 0, 3090, 0,
            value_fmt=lambda v: ('Auto' if v < GPU_CLOCK_MIN
                                 else f'{int(v)} MHz'),
            snap_fn=_gpu_clock_snap, tick_interval=200,
            major_tick_every=200,
            ticks=[(0, 'Auto'),
                   (1000, '1000'), (1500, '1500'),
                   (2000, '2000'), (2500, '2500'), (3090, '3090')],
            hint='Locks the FLOOR, not an overclock \u00b7 the GPU still '
                 'boosts only as far as heat allows \u00b7 a floor above what '
                 'it reaches just stops it idling down',
            auto_value=0, on_auto=self._apply_gpu_clock)
        self.gc_slider.valueChanged.connect(self._on_gc_change)
        self.gc_slider.sliderReleased.connect(self._apply_gpu_clock)
        vbox.addWidget(gc_panel)

        # \u2500\u2500 Memory Clock \u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500
        mc_panel, self.mc_slider, self.mc_val, self.mc_auto_btn = self._oc_panel(
            'MEMORY CLOCK', 0, 3, 0,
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
        reset = self._btn('Reset to Defaults')
        reset.clicked.connect(self._reset_overclock)
        actions.addWidget(reset)
        vbox.addLayout(actions)

        vbox.addWidget(self._rule())

        ar, self.auto_oc_sw = self._toggle_row('Auto-apply on startup')
        self.auto_oc_sw.clicked.connect(self._toggle_auto_oc)
        self._style_switch(self.auto_oc_sw, self.cfg.get('auto_apply_oc', False))
        vbox.addLayout(ar)
        vbox.addWidget(self._info(
            'Saves the current overclock and applies it when the app starts. '
            'Off: nothing is applied at startup.'))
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
        panel.setStyleSheet(
            f'QFrame#ocPanel {{ background: transparent; '
            f'border: 1px solid {T["LINE"]}; border-radius: 0px; }} '
            f'QFrame#ocPanel:hover {{ border-color: {T["LINE_HOVER"]}; }}')
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(16, 12, 16, 12); lay.setSpacing(8)

        hdr = QHBoxLayout(); hdr.setSpacing(10)
        name = QLabel(title)
        name.setFont(mkfont(7, bold=True, ls=2.5))
        name.setStyleSheet(
            f'color: {T["TEXT_MUTED"]}; border: none; background: transparent;')
        hdr.addWidget(name)
        hdr.addStretch()
        auto_btn = None
        if auto_value is not None:
            auto_btn = QPushButton('AUTO')
            auto_btn.setFont(mkfont(7, bold=True, ls=1.5))
            auto_btn.setCursor(Qt.PointingHandCursor)
            auto_btn.setFixedHeight(24)
            # Pre-baked stylesheets for the two states. Swapped directly
            # via setStyleSheet — Qt re-applies stylesheets reliably this
            # way; the dynamic-property approach (setProperty + polish)
            # is finicky across themes / Qt versions.
            # v2 small ghost button; pressed = white edge on the 8% wash
            auto_btn._style_off = (
                f'QPushButton {{ background: transparent; '
                f'color: {T["TEXT_MUTED"]}; '
                f'border: 1px solid {T["BORDER"]}; border-radius: 0px; '
                f'padding: 0 10px; }} '
                f'QPushButton:hover {{ color: {T["ACCENT"]}; '
                f'border-color: {T["ACCENT"]}; }}')
            auto_btn._style_on = (
                f'QPushButton {{ background: {T["ACCENT08_A"]}; '
                f'color: {T["ACCENT"]}; '
                f'border: 1px solid {T["ACCENT"]}; border-radius: 0px; '
                f'padding: 0 10px; }}')
            auto_btn.setStyleSheet(auto_btn._style_off)
            hdr.addWidget(auto_btn)
        val = QLabel(value_fmt(default))
        val.setFont(figure_font(15))
        val.setStyleSheet(
            f'color: {T["TEXT"]}; border: none; background: transparent;')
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
            h.setFont(QFont(FONT, 7))
            h.setStyleSheet(
                f'color: {T["TEXT_MUTED"]}; border: none; '
                f'background: transparent;')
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
        vbox.addWidget(self._header('Keyboard Backlight', 'D.1'))
        self.kbd_status = self._info()
        vbox.addWidget(self.kbd_status)
        row = QHBoxLayout(); row.setSpacing(8)
        self.kbd_btns = {}
        for name, val in [('Off', 0), ('Low', 1), ('High', 2)]:
            b = self._btn(name)
            b.clicked.connect(lambda _, v=val: self.set_kbd(v))
            row.addWidget(b); self.kbd_btns[val] = b
        vbox.addLayout(row)
        vbox.addStretch()
        return card

    def _build_toggles_card(self):
        card, vbox = self._card()
        vbox.addWidget(self._header('Quick Settings', 'D.2'))
        for name, attr, handler in [
                ('Microphone', 'mic_sw', 'toggle_mic'),
                ('FN Lock', 'fn_sw', 'toggle_fn_lock'),
                ('Touchpad', 'tp_sw', 'toggle_touchpad'),
                ('Autostart', 'autostart_sw', 'toggle_autostart')]:
            r, sw = self._toggle_row(name)
            sw.clicked.connect(getattr(self, handler))
            setattr(self, attr, sw)
            vbox.addLayout(r)
        vbox.addStretch()
        return card

    def _build_activity_card(self):
        card, vbox = self._card()
        vbox.addWidget(self._header('Activity Monitor', 'A.2'))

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
        vbox.addLayout(self._device_subheader('MEMORY', ram_total_str))

        self._activity_tiles['ram'] = self._make_metric_tile(
            'RAM', show_bar=True, bar_max=100,
            primary='-- / -- GB', secondary='--', fixed_max=100,
            fmt=lambda v: f'{int(v)}%')
        self._activity_order.append('ram')
        # Swap is added lazily by refresh if SwapTotal > 0

        self._mem_grid = QGridLayout(); self._mem_grid.setSpacing(10)
        self._mem_grid.setColumnStretch(0, 1); self._mem_grid.setColumnStretch(1, 1)
        vbox.addLayout(self._mem_grid)

        # Storage subheader — populated adaptively per drive
        self._storage_header = self._device_subheader('STORAGE', '')
        vbox.addLayout(self._storage_header)
        self._storage_grid = QGridLayout(); self._storage_grid.setSpacing(10)
        self._storage_grid.setColumnStretch(0, 1); self._storage_grid.setColumnStretch(1, 1)
        vbox.addLayout(self._storage_grid)
        self._drive_tiles = {}  # dev -> tile dict
        self._prev_drive_stats = {}  # dev -> (r, w)

        # Network subheader — populated adaptively per interface
        self._network_header = self._device_subheader('NETWORK', '')
        vbox.addLayout(self._network_header)
        self._network_grid = QGridLayout(); self._network_grid.setSpacing(10)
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
                grid.addWidget(frame, row, 0, 1, 2)
                i += 2
            else:
                grid.addWidget(frame, row, col)
                i += 1

    def _ensure_drive_tile(self, dev, model, size):
        if dev in self._drive_tiles:
            return self._drive_tiles[dev]
        size_str = fmt_bytes(size)
        label = f'/dev/{dev}'.upper()
        tile = self._make_metric_tile(
            label,
            primary='R -- · W --',
            secondary=(model[:24] + '…') if len(model) > 25 else (model or size_str),
            fmt=lambda v: fmt_rate(int(v)),
            color2=True, label1='R ', label2='W ')
        # Capacity bar shows used %; rates feed sparkline
        tile['cap_bar'] = QProgressBar()
        tile['cap_bar'].setRange(0, 100); tile['cap_bar'].setTextVisible(False)
        tile['cap_bar'].setFixedHeight(4)
        tile['cap_bar'].setStyleSheet(bar_style())
        tile['cap_label'] = QLabel('-- / -- · --°C')
        tile['cap_label'].setFont(QFont(FONT, 8))
        tile['cap_label'].setStyleSheet(
            f'color: {T["TEXT_MUTED"]}; border: none; '
            f'background: transparent;')
        lay = tile['frame'].layout()
        lay.insertWidget(lay.count() - 1, tile['cap_bar'])
        lay.insertWidget(lay.count() - 1, tile['cap_label'])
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
        label = iface.upper()
        tile = self._make_metric_tile(
            label, primary='↓ -- · ↑ --',
            secondary=kind.upper(),
            fmt=lambda v: fmt_rate(int(v)),
            color2=True, label1='↓ ', label2='↑ ')
        info = QLabel(self._nic_info_text(kind, ssid, ip))
        info.setFont(QFont(FONT, 8))
        info.setStyleSheet(
            f'color: {T["TEXT_MUTED"]}; border: none; '
            f'background: transparent;')
        lay = tile['frame'].layout()
        lay.insertWidget(lay.count() - 1, info)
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
        row = QHBoxLayout(); row.setSpacing(8)
        nm = QLabel(name)
        nm.setFont(mkfont(8, bold=True, ls=2.5))
        nm.setStyleSheet(
            f'color: {T["TEXT"]}; border: none; background: transparent;')
        row.addWidget(nm)
        dt = QLabel(detail)
        dt.setFont(QFont(FONT, 8))
        dt.setStyleSheet(
            f'color: {T["TEXT_MUTED"]}; border: none; '
            f'background: transparent;')
        row.addWidget(dt)
        row.addStretch()
        row.detail_label = dt
        return row

    def _set_subheader_detail(self, row, text):
        lbl = getattr(row, 'detail_label', None)
        if lbl is not None:
            lbl.setText(text)

    def _make_metric_tile(self, label, color=None, show_bar=False, bar_max=100,
                          primary='--', secondary='', fixed_max=None,
                          fmt=None, color2=None, label1='', label2=''):
        # The Colour Is State Rule: a tile is white and grey. The per-metric
        # hues callers used to pass (#cc99ff, #88ccff, …) are gone; a tile
        # only turns warn/err when its reading crosses a threshold, and the
        # words change with it.
        color = T['CHART_1']
        color2 = T['CHART_4'] if color2 is not None else None

        # A plain v2 panel face. The v1 corner brackets are dropped: v2's
        # rule is that a tile is not decorated — the reading is the tile.
        frame = QFrame()
        frame.setObjectName('tile')
        frame.setStyleSheet(
            f'QFrame#tile {{ background: {T["PANEL_A"]}; '
            f'border: 1px solid {T["LINE"]}; border-radius: 0px; }} '
            f'QFrame#tile:hover {{ border-color: {T["LINE_HOVER"]}; }}')
        lay = QVBoxLayout(frame)
        lay.setContentsMargins(16, 14, 16, 12); lay.setSpacing(4)
        # v2 .label: 900-weight caps, wide tracking, dim
        lbl = QLabel(label.upper())
        lbl.setFont(mkfont(7, bold=True, ls=2.5))
        lbl.setStyleSheet(
            f'color: {T["TEXT_MUTED"]}; border: none; background: transparent;')
        lay.addWidget(lbl)
        # v2 figure: light weight, white
        pri = QLabel(primary)
        pri.setFont(figure_font(17))
        pri.setStyleSheet(
            f'color: {T["TEXT"]}; border: none; background: transparent;')
        lay.addWidget(pri)
        # v2 .meta under the value
        sec = MetaLabel(secondary)
        sec.setFont(mkfont(7, ls=1.4))
        sec.setStyleSheet(
            f'color: {T["TEXT_MUTED"]}; border: none; background: transparent;')
        lay.addWidget(sec)
        bar = None
        if show_bar:
            bar = QProgressBar()
            bar.setRange(0, bar_max)
            bar.setTextVisible(False)
            bar.setFixedHeight(4)
            bar.setStyleSheet(bar_style())
            lay.addWidget(bar)
        spark = Sparkline(color=color, height=46, fixed_max=fixed_max,
                          fmt=fmt, color2=color2,
                          label1=label1, label2=label2)
        lay.addWidget(spark)
        return {'frame': frame, 'label': lbl, 'primary': pri,
                'secondary': sec, 'bar': bar, 'spark': spark,
                'peak': 0.0}

    def _build_updates_card(self):
        card, vbox = self._card()
        vbox.addWidget(self._header('System Info', 'D.4'))
        for name, attr in [('NVIDIA Driver', 'nv_ver'),
                           ('Kernel', 'kern_ver'), ('BIOS', 'bios_ver')]:
            r, v = self._val_row(name)
            setattr(self, attr, v)
            vbox.addLayout(r)
        bot = QHBoxLayout(); bot.setSpacing(12)
        self.check_btn = self._btn('Check Updates')
        self.check_btn.clicked.connect(self.check_updates)
        bot.addWidget(self.check_btn)
        self.update_status = QLabel('')
        self.update_status.setFont(QFont(FONT, 9))
        self.update_status.setStyleSheet(
            f'color: {T["TEXT_MUTED"]}; border: none; background: transparent;')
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
                'CPU THROTTLING' if cpu_throttling else 'GPU THROTTLING', 'warn')
        elif cpu_temp >= cw or gpu_temp >= gw:
            self.hud.set_state('RUNNING WARM', 'warn')
        else:
            self.hud.set_state('NOMINAL', 'ok')

        self.refresh_activity()

    def _update_temp_tile(self, key, temp, throttle_text):
        tile = self._sensor_tiles.get(key)
        if not tile:
            return
        # The label takes the same state as the value (_HEAT thresholds);
        # below warn it is the ordinary dim label.
        warn, hot = self._HEAT.get(key, (85, 95))
        label_color = (T['ERR'] if temp >= hot
                       else T['WARN'] if temp >= warn else T['TEXT_MUTED'])
        # Cache the last applied color/secondary-style so we only re-set
        # the stylesheet when it actually changes — restyling forces Qt
        # to re-parse and re-polish, which stalls scroll on each tick.
        if tile.get('_last_label_color') != label_color:
            tile['label'].setStyleSheet(
                f'color: {label_color}; border: none; background: transparent;')
            tile['_last_label_color'] = label_color
        if throttle_text:
            tile['secondary'].setText(f'THROTTLED · {throttle_text}')
            if tile.get('_last_sec_state') != 'throttle':
                tile['secondary'].setStyleSheet(
                    f'color: {T["WARN"]}; border: none; background: transparent;')
                tile['_last_sec_state'] = 'throttle'
        else:
            peak = int(tile['peak']) if tile['peak'] else 0
            tile['secondary'].setText(
                f'peak {peak}°C' if peak else 'peak --')
            if tile.get('_last_sec_state') != 'peak':
                tile['secondary'].setStyleSheet(
                    f'color: {T["TEXT_MUTED"]}; border: none; background: transparent;')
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
                   else T['WARN'] if value >= warn else T['TEXT'])
            tile['primary'].setStyleSheet(
                f'color: {col}; border: none; background: transparent;')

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
                    'SWAP', show_bar=True, bar_max=100,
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
        self.profile_status.setText(p.upper().replace('-', ' '))
        # Mirror it into the HUD strip, so the top band says something true
        # rather than being decoration.
        if getattr(self, 'hud', None):
            self.hud.set_profile(p.replace('-', ' '))
        for k, b in self.profile_btns.items():
            self._set_btn_active(b, k == p)

    def refresh_gpu_mode(self):
        mode = run_output(['prime-select', 'query'])
        names = {'on-demand': 'HYBRID', 'intel': 'INTEL ONLY',
                 'nvidia': 'NVIDIA ONLY'}
        self.gpu_mode_status.setText(names.get(mode, mode.upper()))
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
            f'// {int(info["default"])} W base · {int(info["max"])} W vBIOS max')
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
        dim = T['TEXT_MUTED']

        def two(main, note=''):
            note = f'&nbsp;&nbsp;<span style="color:{dim}">{note}</span>' if note else ''
            return f'<span style="color:{T["TEXT"]}">{main}</span>{note}'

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
            '// RE-APPLIED AT STARTUP' if self.cfg.get('auto_apply_oc')
            else '// RESETS ON REBOOT')

    def refresh_kbd(self):
        b = int(read_sys(
            '/sys/class/leds/platform::kbd_backlight/brightness') or '0')
        self.kbd_status.setText({0: 'OFF', 1: 'LOW', 2: 'HIGH'}.get(b, '?'))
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
            self.batt_status_lbl.setText('NO BATTERY')
            self.batt_status_mark.set_state(None)
            self._style_switch(self.cons_btn, False)
            if do_sample:
                self._battery_spark_last = now_mono
            return

        # ── Status badge ────────────────────────────────────────────
        status = read_sys(f'{bp}/status') or ''
        names = {'Charging': 'CHARGING', 'Discharging': 'ON BATTERY',
                 'Full': 'FULL', 'Not charging': 'IDLE'}
        self.batt_status_lbl.setText(names.get(status, status.upper() or '—'))
        try:
            low = int(read_sys(f'{bp}/capacity') or '100') <= 15
        except ValueError:
            low = False
        # ok while it is being fed; err only when it is draining AND low;
        # otherwise the mark is off. Running on battery is not a fault.
        self.batt_status_mark.set_state(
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

    def _apply_tdp(self):
        v = self.tdp_slider.value()
        run_cmd(
            f'echo {v * 1000000} > '
            f'{RAPL}/constraint_0_power_limit_uw')

    def _cpu_tdp_auto(self):
        v = self.rapl[0] if self.rapl else self.tdp_slider.value()
        run_cmd(
            f'echo {v * 1000000} > '
            f'{RAPL}/constraint_0_power_limit_uw')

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
        show = menu.addAction('Show / Hide')
        show.triggered.connect(self._toggle_visibility)
        menu.addSeparator()
        for key, label in [('quiet', 'Quiet'), ('balanced', 'Balanced'),
                           ('balanced-performance', 'Balanced-Performance'),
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
            f'<td style="padding: 4px 18px 4px 0; color: {T["ACCENT"]}; '
            f'white-space: nowrap;"><b>{k}</b></td>'
            f'<td style="padding: 4px 0; color: {T["TEXT"]};">{v}</td>'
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
