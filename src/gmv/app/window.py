"""The application: one window. The visualizer fills it; settings open as a page of tabs
over it, below the top bar."""

import json
import os
import sys
from dataclasses import asdict
from pathlib import Path
from threading import Thread

from PySide6.QtCore import (
    QPoint,
    QPointF,
    QSettings,
    Qt,
    QTimer,
    QUrl,
    Signal,
)
from PySide6.QtGui import QAction, QColor, QDesktopServices, QIcon, QPainter, QPen
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QTabWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .. import gamepad, host, paths, sources
from ..character.live import LiveCharacter
from ..media.service import MediaService
from ..profiles.manager import SongProfiles
from ..visualizer.state import ROWS
from ..visualizer.themes import DEFAULT as DEFAULT_THEME
from ..visualizer.themes import THEMES
from ..visualizer.themes import radiant_palette
from ..gamepad.help import CONTROLS, ControlsDialog
from ..visualizer.window import VisualizerWindow
from .character_monitor import CharacterMonitor
from .colour_studio import ColourStudio
from .controller import (
    DEFAULT_EDGES,
    SessionController,
    Settings,
    available_sources,
    discover,
)

# The settings page fills the window; its controls stay in a column of this width, centred,
# so they do not stretch across a wide screen.
SETTINGS_WIDTH = 860
# The colour editor has three columns side by side and gets more room.
COLOURS_WIDTH = 1500
# What "system" captures, where a system says more than the general sentence.
SYSTEM_NOTES = {
    "linux": "Everything the system plays on its default output: Spotify, games, browsers "
    "and other applications, recorded from that output's monitor through PipeWire. Not the "
    "microphone. When the default output changes, capture follows it. Volume and routing "
    "are not changed.",
}
STYLE = """
QWidget#app { background: #05060a; }
QWidget#topbar { background: #0a0c13; border-bottom: 1px solid #1c2030; }
QFrame#drawer { background: #0d1018; }
QScrollArea, QWidget#drawerBody, QWidget#drawerPage { background: transparent; border: none; }
QTabWidget::pane { border: none; border-top: 1px solid #262b3a; }
QScrollBar:vertical { background: transparent; width: 10px; margin: 0; }
QScrollBar::handle:vertical { background: #262b3a; border-radius: 5px; min-height: 30px; }
QScrollBar::handle:vertical:hover { background: #3b4460; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
QTabWidget::tab-bar { left: 22px; }
QTabBar { background: transparent; }
QTabBar::tab { color: #8089a0; background: transparent; border: none;
    border-bottom: 2px solid transparent; padding: 9px 16px; margin-right: 2px;
    font-size: 13px; }
QTabBar::tab:hover { color: #c9cfdd; }
QTabBar::tab:selected { color: #e8ebf4; border-bottom: 2px solid #22d3ee; font-weight: 600; }
QLabel { color: #8089a0; font-size: 12px; }
QLabel#title { color: #e8ebf4; font-size: 15px; font-weight: 600; }
QLabel#heading { color: #e8ebf4; font-size: 11px; font-weight: 600; letter-spacing: 2px;
    padding-top: 14px; }
QLabel#value { color: #c9cfdd; }
QLabel#problem { color: #f59e8b; }
QCheckBox { color: #c9cfdd; font-size: 12px; }
QPushButton, QToolButton, QComboBox, QLineEdit, QSpinBox, QDoubleSpinBox {
    color: #e8ebf4; background: #161a26; border: 1px solid #262b3a;
    border-radius: 6px; padding: 5px 10px; font-size: 12px;
}
QPushButton:hover, QToolButton:hover, QComboBox:hover { border-color: #3b4460; }
QComboBox { padding-right: 26px; }
QComboBox::drop-down { subcontrol-origin: border; subcontrol-position: center right;
    width: 26px; border: none; }
QPushButton:disabled, QComboBox:disabled, QLineEdit:disabled { color: #5b6377; }
QPushButton#primary { background: #22d3ee; color: #05060a; border: none; font-weight: 600;
    padding: 6px 18px; }
QPushButton#primary[running="true"] { background: #1c2030; color: #e8ebf4;
    border: 1px solid #3b4460; }
QPushButton#apply { border-color: #f5c451; color: #f5c451; }
QToolButton::menu-indicator { image: none; }
QComboBox QAbstractItemView, QMenu {
    color: #e8ebf4; background: #161a26; border: 1px solid #262b3a;
    selection-background-color: #22d3ee; selection-color: #05060a;
}
QLabel#pad { color: #22d3ee; }
QSlider::groove:horizontal { height: 4px; background: #262b3a; border-radius: 2px; }
QSlider::handle:horizontal { width: 12px; margin: -5px 0; border-radius: 6px;
    background: #22d3ee; }
"""


class Combo(QComboBox):
    """Drop-down with its arrow drawn inside the box. The style sheet's border and padding
    leave the platform arrow cut off at the right edge, so it is switched off there. The
    row of its list that the keyboard or a gamepad is on is highlighted
    (``gamepad.navigation.plain_rows``)."""

    def __init__(self, *arguments):
        super().__init__(*arguments)
        gamepad.navigation.plain_rows(self)

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(QColor("#c9cfdd" if self.isEnabled() else "#5b6377"), 1.6)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        x, y = self.width() - 16.0, self.height() / 2 + 0.5
        painter.drawPolyline([QPointF(x - 4, y - 2), QPointF(x, y + 2), QPointF(x + 4, y - 2)])
        painter.end()


def file_dialog_options():
    """What to add to a file dialog's call: Qt's own dialog while a gamepad is in use, and
    nothing otherwise (the system's dialog, called exactly as before). The system's dialog
    belongs to another program, which a controller here cannot reach; Qt's is part of this
    one, so the same navigation works in it."""
    app = QApplication.instance()
    if app is not None and app.property("gmv_gamepad_in_use"):
        return {"options": QFileDialog.Option.DontUseNativeDialog}
    return {}


def row(*widgets):
    box = QHBoxLayout()
    box.setSpacing(8)
    for widget in widgets:
        box.addWidget(widget, 1 if isinstance(widget, (QLineEdit, QComboBox, QSlider)) else 0)
    return box


class SettingsDrawer(QFrame):
    """Every control that is not Start/Stop, as a page that fills the window below the top
    bar: one tab per section. Reading ``settings()`` never has side effects.

    (It was a drawer at the right edge; the name stays so that code and saved settings that
    say ``drawer`` keep working.) A section is a ``build_`` method that calls ``heading``,
    which opens the section's tab; the rows it adds to ``self.form`` go on that tab."""

    engine_changed = Signal()  # something that needs a restart to take effect
    sensitivity_changed = Signal(str, float)  # applies to the running analysis at once
    refresh_requested = Signal()
    colours_changed = Signal()  # the colours instruments are drawn in may have changed

    def __init__(self, view, parent=None):
        super().__init__(parent, objectName="drawer")
        self.view = view
        self.setAutoFillBackground(True)  # it covers the picture; nothing shows through
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        head = QHBoxLayout()
        head.setContentsMargins(38, 16, 22, 8)
        head.addWidget(QLabel("Settings", objectName="title"), 1)
        self.close_button = QPushButton("Close")
        self.close_button.setToolTip("Back to the visualizer (Esc)")
        head.addWidget(self.close_button)
        outer.addLayout(head)
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.tabs.tabBar().setExpanding(False)
        self.tabs.tabBar().setDrawBase(False)
        self.tabs.tabBar().setUsesScrollButtons(True)  # a narrow window scrolls the tabs
        outer.addWidget(self.tabs, 1)
        self.forms = {}  # section title -> the form on its tab
        self.form = None  # the form of the section being built
        self.scrolls = []  # each tab's scroll area, in tab order
        self.build_source()
        self.build_analysis()
        self.build_visualizer()
        self.build_appearance()
        self.build_instruments()
        self.build_sessions()
        self.build_input()
        self.build_diagnostics()
        self.build_advanced()
        self.source_changed()

    def heading(self, text, note=None, width=SETTINGS_WIDTH):
        """Open the tab of a new section: the rows added after this go on it."""
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        page = QWidget(objectName="drawerPage")
        across = QHBoxLayout(page)
        across.setContentsMargins(0, 0, 0, 0)
        body = QWidget(objectName="drawerBody")
        body.setMaximumWidth(width)
        self.form = QFormLayout(body)
        self.form.setContentsMargins(38, 18, 38, 28)
        self.form.setVerticalSpacing(11)
        self.form.setHorizontalSpacing(18)
        across.addStretch(1)
        across.addWidget(body, 100)
        across.addStretch(1)
        scroll.setWidget(page)
        self.tabs.addTab(scroll, text)
        self.forms[text] = self.form
        self.scrolls.append(scroll)
        if note:
            label = QLabel(note)
            label.setWordWrap(True)
            self.form.addRow(label)

    @property
    def scroll(self):
        """The scroll area of the tab shown."""
        return self.scrolls[self.tabs.currentIndex()]

    def first_control(self, index, window):
        """The first control a gamepad can reach on tab ``index``, top to bottom."""
        body = self.scrolls[index].widget()
        controls = [widget for widget in body.findChildren(QWidget) if gamepad.navigation.navigable(widget, window)]
        return min(controls, key=lambda w: (w.mapTo(body, QPoint(0, 0)).y(), w.mapTo(body, QPoint(0, 0)).x()), default=None)

    # -- sections ------------------------------------------------------------------------------

    def build_source(self):
        self.heading("Audio source")
        self.source = Combo()
        offered = available_sources()  # what this system has: gmv.host
        for key, title in offered:
            self.source.addItem(title, key)
        self.devices, self.applications = Combo(), Combo()
        self.file = QLineEdit()
        self.file.setPlaceholderText("WAV, FLAC, OGG or another supported file")
        self.browse_file = QPushButton("Choose…")
        self.browse_file.clicked.connect(self.choose_file)
        self.refresh = QPushButton("Refresh devices and applications")
        self.refresh.clicked.connect(self.refresh_requested)
        self.source_note = QLabel()
        self.source_note.setWordWrap(True)
        self.form.addRow("Capture", self.source)
        self.form.addRow("Output device", self.devices)
        self.form.addRow("Application", self.applications)
        self.form.addRow("File", row(self.file, self.browse_file))
        self.form.addRow(self.refresh)
        self.form.addRow(self.source_note)
        # A system without live capture has no device or application to choose or refresh.
        kinds = {key for key, _ in offered}
        self.form.setRowVisible(self.devices, "device" in kinds)
        self.form.setRowVisible(self.applications, "application" in kinds)
        self.form.setRowVisible(self.refresh, bool(kinds & {"device", "application"}))
        self.source.currentIndexChanged.connect(self.source_changed)
        for signal in (
            self.source.currentIndexChanged,
            self.devices.currentIndexChanged,
            self.applications.currentIndexChanged,
            self.file.textChanged,
        ):
            signal.connect(self.engine_changed)

    def build_analysis(self):
        self.heading("Analysis")
        self.activity_model, self.guitar_model = QLineEdit(), QLineEdit()
        self.activity_model.setPlaceholderText("Drums / bass / vocals weights (.npz) — none")
        self.guitar_model.setPlaceholderText("Guitar weights (.npz) or model (.json) — off")
        tip = "A local file; weights are not part of the repository."
        self.activity_model.setToolTip(tip)
        self.guitar_model.setToolTip(
            tip + " A .json file selects a context recognition model: it reports about a"
            " second late and marks guitar as detected, candidate or absent."
        )
        browse_activity, browse_guitar = QPushButton("Choose…"), QPushButton("Choose…")
        browse_activity.clicked.connect(lambda: self.choose_weights(self.activity_model))
        browse_guitar.clicked.connect(lambda: self.choose_weights(self.guitar_model))
        self.beat_tracker = QCheckBox("Beat tracker (experimental, not validated)")
        self.pitch = QCheckBox("Note candidates (experimental; any pitched instrument)")
        self.pitch.setChecked(True)
        self.pitch.setToolTip(
            "Pitches found in the guitar register. They are not attributed to an instrument "
            "unless a guitar detector is loaded and active."
        )
        self.capabilities = QLabel(objectName="value")
        self.capabilities.setWordWrap(True)
        self.form.addRow("Instruments", row(self.activity_model, browse_activity))
        self.form.addRow("Guitar", row(self.guitar_model, browse_guitar))
        self.form.addRow(self.beat_tracker)
        self.form.addRow(self.pitch)
        self.form.addRow(self.capabilities)
        for signal in (
            self.activity_model.textChanged,
            self.guitar_model.textChanged,
            self.beat_tracker.toggled,
            self.pitch.toggled,
        ):
            signal.connect(self.engine_changed)
            signal.connect(self.show_capabilities)
        self.show_capabilities()

    def build_visualizer(self):
        self.heading("Visualizer")
        self.mode = Combo()
        self.mode.addItem("Spectrum bars", "bars")
        self.mode.addItem("Radial", "radial")
        self.mode.currentIndexChanged.connect(lambda: self.view.set_mode(self.mode.currentData()))
        self.mode.currentIndexChanged.connect(lambda: self.colours_changed.emit())
        self.radial_theme = Combo()
        for key, title in THEMES:
            self.radial_theme.addItem(title, key)
        self.radial_theme.setToolTip(
            "How the Radial layout is drawn. Classic is the radial view as it always was; "
            "Radiant is a luminous concentric picture with a palette of its own. Only the "
            "drawing: nothing about the analysis, and Spectrum bars is not affected."
        )
        self.radial_theme.currentIndexChanged.connect(self.theme_changed)
        self.lanes = QToolButton(text="Choose lanes and timeline rows  ▾")
        self.lanes.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(self.lanes)
        menu.aboutToShow.connect(self.fill_lane_menu)
        self.lanes.setMenu(menu)
        self.show_beats = QCheckBox("Show beats when the beat tracker is on")
        self.show_beats.setChecked(True)
        self.show_beats.toggled.connect(self.view.set_beats)
        self.smoothing = QSlider(Qt.Orientation.Horizontal)
        self.smoothing.setRange(5, 60)
        self.smoothing.setValue(22)
        self.smoothing.valueChanged.connect(lambda value: self.view.set_smoothing(value / 100))
        self.gain = QSlider(Qt.Orientation.Horizontal)
        self.gain.setRange(-12, 18)
        self.gain.valueChanged.connect(lambda value: self.view.set_gain(float(value)))
        self.window = Combo()
        for seconds in (10, 15, 20, 30):
            self.window.addItem(f"{seconds} seconds", seconds)
        self.window.setCurrentIndex(1)
        self.window.currentIndexChanged.connect(
            lambda: self.view.set_window(self.window.currentData())
        )
        self.reset = QPushButton("Reset history")
        self.reset.clicked.connect(self.view.state.reset)
        self.fullscreen = QPushButton("Full screen (F11)")
        self.form.addRow("Layout", self.mode)
        self.form.addRow("Radial theme", self.radial_theme)
        self.build_radiant_palette()
        self.form.addRow("Show", self.lanes)
        self.form.addRow(self.show_beats)
        self.form.addRow("Smoothing", self.smoothing)
        self.form.addRow("Intensity", self.gain)
        self.form.addRow("Timeline", self.window)
        self.frame_rate = Combo()
        self.frame_rate.addItem("Automatic (a whole fraction of the display's rate)", "auto")
        self.frame_rate.addItem("Every refresh of the display (more CPU)", "display")
        self.frame_rate.addItem("Half the automatic rate (less power)", "half")
        self.frame_rate.setToolTip(
            "Automatic draws at the display's refresh rate divided by a whole number, near "
            "60 to 90 frames a second, so every frame is on screen equally long, and at half "
            "or a third of that while this computer cannot keep up. Half the automatic rate "
            "is for running on a battery."
        )
        self.frame_rate.currentIndexChanged.connect(self.apply_frame_rate)
        self.form.addRow("Frame rate", self.frame_rate)
        self.intensity_colour = QCheckBox("Colour the spectrum by musical intensity")
        self.intensity_colour.setChecked(True)
        self.intensity_colour.setToolTip(
            "The spectrum keeps its indigo in quiet passages and turns towards a dark red as "
            "the music as a whole gets louder and fuller. Instrument colours never change. "
            "Only the drawing: nothing about the analysis."
        )
        self.intensity_colour.toggled.connect(self.view.set_intensity_colour)
        self.form.addRow(self.intensity_colour)
        self.reactive_background = QCheckBox("Instrument-reactive background")
        self.reactive_background.setChecked(True)
        self.reactive_background.setToolTip(
            "Match the radial background illumination to the currently dominant instrument. "
            "Off: the neutral glow. Only the drawing: nothing about the analysis."
        )
        self.reactive_background.toggled.connect(self.view.set_reactive_background)
        self.form.addRow(self.reactive_background)
        self.expressive = QCheckBox("Expressive Mode")
        self.expressive.setToolTip(
            "Amplify the visual impact of instrument animations, spectrum movement, and "
            "illumination without changing audio analysis."
        )
        self.expressive.toggled.connect(self.view.set_expressive)
        self.form.addRow(self.expressive)
        # Sonic Character, Phase C: one switch and one strength, no per-dimension controls.
        self.character_visuals = QCheckBox("Character-responsive visuals")
        self.character_visuals.setChecked(True)
        self.character_visuals.setToolTip(
            "Let the music's Sonic Character shape the picture: its colour direction, how hard "
            "intense passages hit, distortion for rough sound, and the look of the vocal layer. "
            "Off, everything is drawn as before. Audio analysis is not changed."
        )
        self.character_visuals.toggled.connect(self.view.set_character)
        self.view.set_character(True)  # the default; a bare view has it off
        self.character_strength = QSlider(Qt.Orientation.Horizontal)
        self.character_strength.setRange(0, 200)
        self.character_strength.setValue(100)
        self.character_strength.setToolTip("How strongly the character is applied: 0 to 200%.")
        self.character_strength.valueChanged.connect(
            lambda value: self.view.set_character_strength(value / 100)
        )
        self.character_visuals.toggled.connect(self.character_strength.setEnabled)
        self.form.addRow(self.character_visuals)
        self.form.addRow("Character strength", self.character_strength)
        self.form.addRow(row(self.reset, self.fullscreen))

    # -- appearance: the colours of the energy states -------------------------------------------

    def build_appearance(self):
        self.heading(
            "Appearance — Colors",
            "The colours of the five energy states, Calm to Explosive, for every effect. They "
            "are drawn while Character-responsive visuals are on.",
            width=COLOURS_WIDTH,
        )
        self.reduce_flashing = QCheckBox("Reduce flashing")
        self.reduce_flashing.setToolTip(
            "Keep light over the whole picture small and rare, and keep onsets from whitening "
            "the spectrum more than usual. Movement and colour are not changed."
        )
        self.reduce_flashing.toggled.connect(self.view.set_reduce_flashing)
        # The colour editor is the tab's content: themes, every effect's colours in each
        # energy state, and the picker.
        self.studio = ColourStudio(self.view, self, STYLE, embedded=True)
        self.studio.setMinimumHeight(520)
        self.form.addRow(self.studio)
        self.form.addRow(self.reduce_flashing)


    # -- radial theme and the Radiant palette ---------------------------------------------------

    def build_radiant_palette(self):
        """The Radiant theme's colours: a preset to start from and one control per role,
        in groups that fold away. Shown only while Radiant is the radial theme; the
        colours are kept whatever is shown."""
        self.radiant_box = QWidget()
        box = QVBoxLayout(self.radiant_box)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(6)
        self.radiant_effects = Combo()
        self.radiant_effects.addItem("Plasma effects on the graphics card (automatic)", "auto")
        self.radiant_effects.addItem("Off: geometry only (phase 1 drawing)", "off")
        self.radiant_effects.setToolTip(
            "The plasma, energy rings, filaments, core and bloom are drawn by shaders on the "
            "graphics card when it has OpenGL 3.3. Without it, or switched off here, Radiant "
            "is drawn as its geometry alone. Diagnostics says which is in use."
        )
        self.radiant_effects.currentIndexChanged.connect(
            lambda: self.view.set_radiant_effects(self.radiant_effects.currentData())
        )
        box.addLayout(row(QLabel("Effects"), self.radiant_effects))
        self.radiant_detail = Combo()
        self.radiant_detail.addItem("Full", "full")
        self.radiant_detail.addItem("Reduced (softer; about 40% less work for the graphics card)", "reduced")
        self.radiant_detail.setToolTip(
            "The size the plasma effects are worked out at before they are brought up to the "
            "window's size. Reduced is a little softer in fine lines and takes about 40% less "
            "of the graphics card's time: for a small computer running on its battery."
        )
        self.radiant_detail.currentIndexChanged.connect(
            lambda: self.view.set_radiant_detail(self.radiant_detail.currentData())
        )
        box.addLayout(row(QLabel("Detail"), self.radiant_detail))
        self.radiant_fold = QToolButton(text="Radiant palette  \u25b8")
        self.radiant_fold.setCheckable(True)
        self.radiant_fold.setToolTip("Choose the colour of every part of the Radiant theme.")
        box.addWidget(self.radiant_fold)
        self.radiant_body = QWidget()
        body = QVBoxLayout(self.radiant_body)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(6)
        box.addWidget(self.radiant_body)
        self.radiant_body.hide()
        self.radiant_fold.toggled.connect(
            lambda on: (
                self.radiant_body.setVisible(on),
                self.radiant_fold.setText("Radiant palette  " + ("\u25be" if on else "\u25b8")),
            )
        )
        self.radiant_preset = Combo()
        for key, (title, _) in radiant_palette.PRESETS.items():
            self.radiant_preset.addItem(title, key)
        self.radiant_preset.addItem("Custom colours", radiant_palette.CUSTOM)
        self.radiant_preset.setToolTip(
            "A preset is a starting point: choose one, then change any colour you like."
        )
        self.radiant_preset.activated.connect(self.choose_radiant_preset)
        self.radiant_restore = QPushButton("Restore Radiant defaults")
        self.radiant_restore.setToolTip("Put back the original Radiant colours. Nothing else changes.")
        self.radiant_restore.clicked.connect(
            lambda: self.choose_radiant_preset(preset=radiant_palette.FACTORY)
        )
        body.addLayout(row(QLabel("Preset"), self.radiant_preset))
        body.addWidget(self.radiant_restore)
        self.radiant_controls = {}  # role -> (swatch button, hex field)
        for group, group_title in radiant_palette.GROUPS:
            fold = QToolButton(text=group_title + "  \u25b8")
            fold.setCheckable(True)
            panel = QWidget()
            form = QFormLayout(panel)
            form.setContentsMargins(8, 0, 0, 4)
            form.setVerticalSpacing(5)
            panel.hide()
            fold.toggled.connect(
                lambda on, panel=panel, fold=fold, title=group_title: (
                    panel.setVisible(on),
                    fold.setText(title + "  " + ("\u25be" if on else "\u25b8")),
                )
            )
            body.addWidget(fold)
            body.addWidget(panel)
            for role, title, role_group, about in radiant_palette.ROLES:
                if role_group != group:
                    continue
                swatch = QPushButton()
                swatch.setFixedSize(46, 24)
                swatch.setCursor(Qt.CursorShape.PointingHandCursor)
                swatch.setToolTip(about + " Click to choose a colour.")
                swatch.setAccessibleName(f"{title} colour")
                swatch.clicked.connect(lambda _=False, role=role: self.pick_radiant_colour(role))
                code = QLineEdit()
                code.setMaxLength(7)
                code.setFixedWidth(84)
                code.setToolTip("The colour as #rrggbb. Type one and press Enter.")
                code.setAccessibleName(f"{title} colour as hexadecimal")
                code.editingFinished.connect(
                    lambda role=role, code=code: self.set_radiant_colour(role, code.text())
                )
                line = QHBoxLayout()
                line.setSpacing(8)
                line.addWidget(swatch)
                line.addWidget(code)
                line.addStretch(1)
                form.addRow(title, line)
                self.radiant_controls[role] = (swatch, code)
        self.form.addRow(self.radiant_box)
        self.radiant_box.hide()
        self.sync_radiant_controls()

    def theme_changed(self):
        theme = self.radial_theme.currentData()
        self.view.set_radial_theme(theme)
        self.radiant_box.setVisible(theme == "radiant")
        self.colours_changed.emit()

    def sync_radiant_controls(self):
        """Show the palette as it is: every swatch, every code, and the preset's name."""
        palette = self.view.radiant_palette
        for role, (swatch, code) in self.radiant_controls.items():
            colour = palette[role]
            swatch.setStyleSheet(
                f"QPushButton {{ background: {colour}; border: 1px solid #5b6377; border-radius: 5px; }}"
                "QPushButton:hover { border-color: #e8ebf4; }"
            )
            if code.text() != colour:
                code.setText(colour)
        self.radiant_preset.setCurrentIndex(max(0, self.radiant_preset.findData(palette.preset)))
        self.colours_changed.emit()

    def set_radiant_colour(self, role, colour):
        """One role, one colour: drawn from the next frame on. Something that is not a
        colour is refused and the field shows the colour in use again."""
        taken = self.view.set_radiant_colour(role, colour)
        self.sync_radiant_controls()
        return taken

    def choose_radiant_preset(self, _index=None, preset=None):
        preset = preset or self.radiant_preset.currentData()
        if preset != radiant_palette.CUSTOM:  # "Custom colours" only names what is there
            self.view.set_radiant_preset(preset)
        self.sync_radiant_controls()

    def pick_radiant_colour(self, role):
        """Qt's colour dialog for one role (any colour; RGB, HSV or #rrggbb). The picture
        follows the dialog while it is open; cancelling puts the colours back."""
        palette = self.view.radiant_palette
        before = palette.saved()
        dialog = QColorDialog(QColor(palette[role]), self)
        dialog.setOption(QColorDialog.ColorDialogOption.DontUseNativeDialog)  # has a #rrggbb field
        dialog.setWindowTitle(dict((r[0], r[1]) for r in radiant_palette.ROLES)[role])
        dialog.currentColorChanged.connect(
            lambda colour: self.set_radiant_colour(role, colour.name())
        )
        if dialog.exec() != QColorDialog.DialogCode.Accepted:
            palette.load(before)
            self.view.canvas.update()
            self.sync_radiant_controls()

    def apply_frame_rate(self):
        if self.frame_rate.currentData() == "display":
            screen = self.view.screen()
            self.view.set_frame_rate(screen.refreshRate() if screen is not None else 60.0)
        elif self.frame_rate.currentData() == "half":
            self.view.set_frame_rate("half")
        else:
            self.view.set_frame_rate(None)

    def build_instruments(self):
        """One block of controls per instrument layer, built from the layer registry: a new
        instrument gets its controls without any change here."""
        self.heading(
            "Instrument layers",
            "Each instrument is drawn from its own analysis. Sensitivity changes what the "
            "analysis reports; intensity only changes how strongly it is drawn.",
        )
        self.spectrum_place = Combo()
        for key, title in (
            ("behind", "Dimmed behind the instruments"),
            ("beside", "Full brightness"),
            ("hidden", "Hidden"),
        ):
            self.spectrum_place.addItem(title, key)
        self.spectrum_place.currentIndexChanged.connect(
            lambda: self.view.set_spectrum_place(self.spectrum_place.currentData())
        )
        self.form.addRow("Whole-mix spectrum", self.spectrum_place)
        self.radial_rings = Combo()
        self.radial_rings.addItem("Live: each instrument as it plays now", "live")
        self.radial_rings.addItem("History: the last six seconds, swept by a hand", "history")
        self.radial_rings.setToolTip(
            "How the instrument rings of the Radial view are drawn. The timeline and the "
            "detail lanes show the history either way."
        )
        self.radial_rings.currentIndexChanged.connect(
            lambda: self.view.set_radial_rings(self.radial_rings.currentData())
        )
        self.form.addRow("Radial rings", self.radial_rings)
        self.reset_layout = QPushButton("Reset layout")
        self.reset_layout.setToolTip(
            "Show the timeline, hide the details and notes, and size everything automatically."
        )
        self.form.addRow(self.reset_layout)
        self.layer_controls = {}
        for key, layer in self.view.canvas.layers.items():
            shown = QCheckBox(f"Show the {layer.profile.title.lower()} layer")
            shown.setChecked(True)
            shown.setToolTip("Hiding a layer does not stop its analysis.")
            shown.toggled.connect(lambda on, key=key: self.view.set_layer(key, enabled=on))
            sensitivity = QSlider(Qt.Orientation.Horizontal)
            sensitivity.setRange(0, 100)
            sensitivity.setValue(50)
            sensitivity.setToolTip(
                "How readily the analysis reports this instrument's articulation. "
                "It does not change the recognition model or its thresholds."
            )
            sensitivity.valueChanged.connect(
                lambda value, key=key: self.sensitivity_changed.emit(key, value / 100)
            )
            intensity = QSlider(Qt.Orientation.Horizontal)
            intensity.setRange(20, 160)
            intensity.setValue(100)
            intensity.setToolTip("How strongly the layer is drawn. The analysis is not affected.")
            intensity.valueChanged.connect(
                lambda value, key=key: self.view.set_layer(key, intensity=value / 100)
            )
            style = Combo()
            for name, title in layer.profile.styles:
                style.addItem(title, name)
            style.currentIndexChanged.connect(
                lambda _=0, key=key, box=style: self.view.set_layer(key, style=box.currentData())
            )
            self.form.addRow(shown)
            self.form.addRow(f"{layer.profile.title} sensitivity", sensitivity)
            self.form.addRow(f"{layer.profile.title} intensity", intensity)
            if layer.profile.styles:
                self.form.addRow(f"{layer.profile.title} style", style)
            self.layer_controls[key] = {
                "shown": shown,
                "sensitivity": sensitivity,
                "intensity": intensity,
                "style": style,
            }

    def layer_settings(self):
        return {
            key: {
                "shown": controls["shown"].isChecked(),
                "sensitivity": controls["sensitivity"].value(),
                "intensity": controls["intensity"].value(),
                "style": controls["style"].currentData(),
            }
            for key, controls in self.layer_controls.items()
        }

    def build_sessions(self):
        self.heading("Sessions")
        self.logging = QCheckBox("Save analysis logs for each session (never audio)")
        self.logging.setChecked(True)
        self.logging.toggled.connect(self.engine_changed)
        self.session = QLabel("No session yet", objectName="value")
        self.session.setWordWrap(True)
        self.open_session = QPushButton("Open folder")
        self.export_session = QPushButton("Export logs…")
        self.replay = QPushButton("Replay a session…")
        self.form.addRow(self.logging)
        self.form.addRow(self.session)
        self.form.addRow(row(self.open_session, self.export_session, self.replay))

    def build_input(self):
        self.heading("Input")
        self.gamepad = QCheckBox("Gamepad navigation")
        self.gamepad.setChecked(True)
        self.gamepad.setToolTip(
            "Get about the whole application with a game controller (on a Steam Deck, its own "
            "buttons and sticks). Turn off if a controller does something it should not. The "
            "keyboard and mouse work either way."
        )
        self.gamepad_status = QLabel("Not started", objectName="value")
        self.gamepad_status.setWordWrap(True)
        self.gamepad_help = QPushButton("Show the controls")
        self.gamepad_help.setToolTip("; ".join(f"{control}: {does}" for control, does in CONTROLS[:3]) + " …")
        self.form.addRow(self.gamepad)
        self.form.addRow(self.gamepad_status)
        self.form.addRow(row(self.gamepad_help))

    def build_diagnostics(self):
        self.heading("Diagnostics")
        self.diagnostics = QLabel("Not started", objectName="value")
        self.diagnostics.setWordWrap(True)
        self.diagnostics.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.form.addRow(self.diagnostics)
        # What the media players say they are playing, in a window of its own (gmv.media).
        self.media_sessions = QPushButton("Media sessions…")
        self.media_sessions.setToolTip(
            "Which players are running and what they say they play (title, track ID, "
            "position), beside what GMV captures. Read only; nothing here changes."
        )
        self.form.addRow(row(self.media_sessions))

    def build_advanced(self):
        self.heading("Advanced", "Rarely needed. Changes apply at the next start.")
        self.window_ms, self.hop_ms = QDoubleSpinBox(), QDoubleSpinBox()
        self.window_ms.setRange(20, 200)
        self.window_ms.setValue(46.44)
        self.hop_ms.setRange(5, 50)
        self.hop_ms.setValue(20)
        self.band_edges = QLineEdit(", ".join(f"{edge:g}" for edge in DEFAULT_EDGES))
        self.delayed = QCheckBox("Delayed harmonic/percussive analysis (experimental)")
        self.delayed.setToolTip("Two seconds late; does not identify instruments")
        self.debug_audio = QSpinBox()
        self.debug_audio.setRange(0, 60)
        self.debug_audio.setSpecialValueText("Off — no audio saved")
        self.debug_audio.setSuffix(" seconds")
        self.debug_audio.setToolTip("Explicit opt-in: saves at most this much audio per session")
        self.form.addRow("Window / hop (ms)", row(self.window_ms, self.hop_ms))
        self.form.addRow("Band edges (Hz)", self.band_edges)
        self.form.addRow(self.delayed)
        self.own_process = QCheckBox("Run capture and analysis in their own process")
        self.own_process.setChecked(True)
        self.own_process.setToolTip(
            "Smoother animation: drawing and analysis no longer wait for each other. "
            "Uses about 110 MiB more memory. Turn off to run both in one process."
        )
        self.form.addRow(self.own_process)
        self.form.addRow("Debug recording", self.debug_audio)
        for signal in (
            self.window_ms.valueChanged,
            self.hop_ms.valueChanged,
            self.band_edges.textChanged,
            self.delayed.toggled,
            self.own_process.toggled,
            self.debug_audio.valueChanged,
        ):
            signal.connect(self.engine_changed)

    # -- behaviour ---------------------------------------------------------------------------

    def source_changed(self):
        kind = self.source.currentData()
        self.devices.setEnabled(kind == "device")
        self.applications.setEnabled(kind == "application")
        self.file.setEnabled(kind == "file")
        self.browse_file.setEnabled(kind == "file")
        note = {
            "system": SYSTEM_NOTES.get(
                host.system(),
                "Everything playing on the default output. Volume and routing are not changed.",
            ),
            "device": "Everything playing on the chosen output device.",
            "application": "Only the chosen application and its child processes. It never "
            "falls back to capturing everything.",
            "file": "The file is analysed at playback speed; it is not played aloud.",
        }[kind]
        if not host.live_capture():
            note = f"{host.capture_note()} {note} A recorded session can be replayed below."
        elif kind == "system":
            note = " ".join(filter(None, (note, sources.system_capture_problem())))
        self.source_note.setText(note)

    def show_capabilities(self):
        def state(path, what):
            if not path.strip() and what == "Guitar":
                return "Guitar: no recognition model chosen, the guitar layer stays unconfirmed"
            if not path.strip():
                return f"{what}: no weights chosen, lane shows no detector output"
            if not Path(path).is_file():
                return f"{what}: file not found"
            if path.strip().lower().endswith(".json"):
                return f"{what}: context recognition model chosen (experimental, reports late)"
            return f"{what}: weights chosen"

        self.capabilities.setText(
            "\n".join(
                (
                    "Spectrum, level, onsets, changes: always on",
                    state(self.activity_model.text(), "Drums, bass, vocals"),
                    state(self.guitar_model.text(), "Guitar"),
                    "Beats: "
                    + ("experimental tracker on" if self.beat_tracker.isChecked() else "off"),
                    "Notes: "
                    + (
                        "candidates on, not attributed to an instrument"
                        if self.pitch.isChecked()
                        else "off"
                    ),
                )
            )
        )

    def choose_file(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Choose audio file", "", "Audio (*.wav *.flac *.ogg *.mp3 *.aiff);;All files (*)",
            **file_dialog_options(),
        )  # fmt: skip
        if path:
            self.file.setText(path)

    def choose_weights(self, target):
        start = paths.models_start_folder()
        if not start.is_dir() and start == paths.user_models_folder():
            # The user's own models folder (an installed package has no other): made now,
            # so the dialog opens where model files belong, and the home folder if it can't.
            try:
                paths.writable_folder(start, "model files")
            except RuntimeError:
                start = Path.home()
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Choose weights",
            str(start),
            "Weights and models (*.npz *.json)"
            if target is self.guitar_model
            else "Weights (*.npz)",
            **file_dialog_options(),
        )
        if path:
            target.setText(path)

    def fill_lane_menu(self):
        menu = self.lanes.menu()
        menu.clear()
        entries = list(ROWS) + [(lane.key, lane.title) for lane, _ in self.view.state.board.lanes()]
        entries.append(("notes", "Note candidates"))
        for position, (key, title) in enumerate(entries):
            if position == len(ROWS):
                menu.addSeparator()
            action = QAction(title, menu, checkable=True)
            action.setChecked(key not in self.view.canvas.hidden)
            action.toggled.connect(lambda shown, key=key: self.view.set_shown(key, shown))
            menu.addAction(action)

    def set_sources(self, devices, applications):
        for box, items in (
            (self.devices, [(d["name"], d["name"]) for d in devices]),
            (self.applications, [(f"{a['name']} — PID {a['pid']}", a) for a in applications]),
        ):
            previous = box.currentText()
            box.blockSignals(True)
            box.clear()
            for text, data in items:
                box.addItem(text, data)
            box.setCurrentIndex(max(0, box.findText(previous)))
            box.blockSignals(False)

    def settings(self):
        try:
            edges = tuple(float(v) for v in self.band_edges.text().split(","))
        except ValueError:
            edges = ()
        return Settings(
            source=self.source.currentData(),
            device=self.devices.currentData(),
            application=self.applications.currentData(),
            application_label=self.applications.currentText(),
            file=self.file.text().strip(),
            activity_model=self.activity_model.text().strip(),
            guitar_model=self.guitar_model.text().strip(),
            beat_tracker=self.beat_tracker.isChecked(),
            pitch_tracking=self.pitch.isChecked(),
            logging=self.logging.isChecked(),
            instrument_sensitivity=tuple(
                (key, controls["sensitivity"].value() / 100)
                for key, controls in self.layer_controls.items()
            ),
            delayed_analysis=self.delayed.isChecked(),
            analysis_process=self.own_process.isChecked(),
            debug_audio_seconds=self.debug_audio.value(),
            window_ms=self.window_ms.value(),
            hop_ms=self.hop_ms.value(),
            band_edges=edges,
        )

    def remembered(self):
        """What is worth keeping between runs (no process ids, nothing from Advanced)."""
        chosen = asdict(self.settings())
        keep = (
            "source",
            "device",
            "file",
            "activity_model",
            "guitar_model",
            "beat_tracker",
            "logging",
        )
        return {
            **{key: chosen[key] for key in keep},
            "mode": self.mode.currentData(),
            "smoothing": self.smoothing.value(),
            "gain": self.gain.value(),
            "window": self.window.currentData(),
            "show_beats": self.show_beats.isChecked(),
            "spectrum_place": self.spectrum_place.currentData(),
            "layers": self.layer_settings(),
            "sections": self.view.layout_state(),
            "analysis_process": self.own_process.isChecked(),
            "frame_rate": self.frame_rate.currentData(),
            "intensity_colour": self.intensity_colour.isChecked(),
            "radial_rings": self.radial_rings.currentData(),
            "reactive_background": self.reactive_background.isChecked(),
            "expressive": self.expressive.isChecked(),
            "character_visuals": self.character_visuals.isChecked(),
            "character_strength": self.character_strength.value(),
            "colours": self.view.colour_config.to_dict(),
            "reduce_flashing": self.reduce_flashing.isChecked(),
            "radial_theme": self.radial_theme.currentData(),
            "radiant_palette": self.view.radiant_palette.saved(),
            "radiant_effects": self.radiant_effects.currentData(),
            "radiant_detail": self.radiant_detail.currentData(),
            "gamepad": self.gamepad.isChecked(),
        }

    def restore(self, saved):
        self.source.setCurrentIndex(max(0, self.source.findData(saved.get("source", "system"))))
        self.wanted_device = saved.get("device")
        self.file.setText(saved.get("file", ""))
        for box, key in (
            (self.activity_model, "activity_model"),
            (self.guitar_model, "guitar_model"),
        ):
            if saved.get(key) and Path(saved[key]).is_file():
                box.setText(saved[key])
        self.beat_tracker.setChecked(bool(saved.get("beat_tracker", False)))
        self.logging.setChecked(bool(saved.get("logging", True)))
        self.mode.setCurrentIndex(max(0, self.mode.findData(saved.get("mode", "bars"))))
        self.smoothing.setValue(int(saved.get("smoothing", 22)))
        self.gain.setValue(int(saved.get("gain", 0)))
        self.window.setCurrentIndex(max(0, self.window.findData(saved.get("window", 15))))
        self.show_beats.setChecked(bool(saved.get("show_beats", True)))
        self.spectrum_place.setCurrentIndex(
            max(0, self.spectrum_place.findData(saved.get("spectrum_place", "behind")))
        )
        self.view.restore_layout(saved.get("sections"))
        self.own_process.setChecked(bool(saved.get("analysis_process", True)))
        self.intensity_colour.setChecked(bool(saved.get("intensity_colour", True)))
        self.reactive_background.setChecked(bool(saved.get("reactive_background", True)))
        self.expressive.setChecked(bool(saved.get("expressive", False)))
        self.character_visuals.setChecked(bool(saved.get("character_visuals", True)))
        self.character_strength.setValue(int(saved.get("character_strength", 100)))
        self.view.colour_config.restore(saved.get("colours"))
        self.reduce_flashing.setChecked(bool(saved.get("reduce_flashing", False)))
        self.studio.refresh()
        self.view.colours_changed()
        # Settings saved before the themes existed: Classic and the factory Radiant palette.
        self.view.radiant_palette.load(saved.get("radiant_palette"))
        self.sync_radiant_controls()
        self.radiant_effects.setCurrentIndex(
            max(0, self.radiant_effects.findData(saved.get("radiant_effects", "auto")))
        )
        self.radiant_detail.setCurrentIndex(
            max(0, self.radiant_detail.findData(saved.get("radiant_detail", "full")))
        )
        self.gamepad.setChecked(bool(saved.get("gamepad", True)))
        self.radial_theme.setCurrentIndex(
            max(0, self.radial_theme.findData(saved.get("radial_theme", DEFAULT_THEME)))
        )
        self.theme_changed()
        self.radial_rings.setCurrentIndex(
            max(0, self.radial_rings.findData(saved.get("radial_rings", "live")))
        )
        self.frame_rate.setCurrentIndex(
            max(0, self.frame_rate.findData(saved.get("frame_rate", "auto")))
        )
        for key, values in (saved.get("layers") or {}).items():
            controls = self.layer_controls.get(key)
            if controls is None or not isinstance(values, dict):
                continue
            controls["shown"].setChecked(bool(values.get("shown", True)))
            controls["sensitivity"].setValue(int(values.get("sensitivity", 50)))
            controls["intensity"].setValue(int(values.get("intensity", 100)))
            controls["style"].setCurrentIndex(
                max(0, controls["style"].findData(values.get("style")))
            )


class MainWindow(QWidget):
    discovered = Signal(object, object, str)

    def __init__(self, session_root=None, remember=True, discover_sources=True):
        super().__init__(objectName="app")
        self.setWindowTitle("Granular Music Visualizer")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setStyleSheet(STYLE)
        self.resize(1440, 900)
        self.controller = SessionController(session_root or paths.sessions_folder())
        self.remember = remember
        self.restart_wanted = False
        self.problem = ""
        self.view = VisualizerWindow(self)
        # One reader of the media sessions for the diagnostic and the song profiles; it
        # reads nothing until one of the two is opened. The profiles are asked by the
        # visual state what the energy states should follow (``profiles.manager``).
        self.media = MediaService()
        self.song_profiles = SongProfiles(self.media.monitor)
        self.view.state.profiles = self.song_profiles
        # Sonic Character, Phase B: one more subscriber of the same bus, with its own queue and
        # worker; the monitor window only reads it. Neither touches the view or the analysis.
        self.character = LiveCharacter()
        self.monitor = CharacterMonitor(self.character, self, STYLE)
        self.drawer = SettingsDrawer(self.view, self)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.build_top_bar())
        layout.addWidget(self.view, 1)
        self.drawer.hide()
        self.drawer.raise_()
        self.drawer_open = False
        self.pads = self.navigator = None  # the gamepad manager and navigator (attach_gamepad)
        self.focus_before_settings = None
        self.drawer.gamepad.toggled.connect(self.gamepad_wanted)
        self.drawer.gamepad_help.clicked.connect(self.show_controls)
        self.drawer.close_button.clicked.connect(lambda: self.show_settings(False))
        self.drawer.engine_changed.connect(self.settings_changed)
        self.drawer.reset_layout.clicked.connect(self.reset_layout)
        # A layer's button in the top bar and its checkbox in Settings are one switch.
        for key, chip in self.chips.items():
            box = self.drawer.layer_controls[key]["shown"]
            chip.toggled.connect(box.setChecked)
            box.toggled.connect(chip.setChecked)
        self.drawer.sensitivity_changed.connect(self.controller.set_sensitivity)
        self.drawer.refresh_requested.connect(self.refresh_sources)
        self.drawer.fullscreen.clicked.connect(self.toggle_fullscreen)
        self.drawer.open_session.clicked.connect(self.open_session_folder)
        self.drawer.export_session.clicked.connect(self.export_session)
        self.drawer.replay.clicked.connect(self.choose_replay)
        self.media_window = None  # made when first opened (show_media_sessions)
        self.profile_window = None  # made when first opened (show_song_profile)
        self.drawer.media_sessions.clicked.connect(self.show_media_sessions)
        self.discovered.connect(self.sources_found)
        # The weights to start with: the environment's, else the first found in the model
        # folders (paths.model_folders). Remembered settings and a choice in the drawer
        # replace them below; nothing found here ever replaces a chosen file.
        for name, default in (
            (
                "activity_model",
                os.environ.get("GMV_ACTIVITY_MODEL") or paths.default_model("activity_v2.npz"),
            ),
            (
                "guitar_model",
                os.environ.get("GMV_GUITAR_MODEL") or paths.default_model("guitar_v1.npz"),
            ),
        ):
            if default and Path(default).is_file():
                getattr(self.drawer, name).setText(str(default))
        self.drawer.wanted_device = None
        if remember:
            self.restore_settings()
            self.apply_build_defaults()
        self.sync_layout_controls()
        self.poller = QTimer(self)
        self.poller.timeout.connect(self.poll)
        self.poller.start(250)
        if discover_sources:
            self.refresh_sources()
        self.poll()
        self.toggle.setFocus()  # where the keyboard and a gamepad start: Start

    # -- gamepad -------------------------------------------------------------------------------

    def attach_gamepad(self, manager, navigator):
        """Use ``manager`` (``gamepad.GamepadManager``) and ``navigator``. Reading starts if
        Settings has gamepad navigation on, and stops and starts with that switch."""
        self.pads, self.navigator = manager, navigator
        manager.connection_changed.connect(lambda *_: self.gamepad_changed())
        self.gamepad_wanted(self.drawer.gamepad.isChecked())

    def gamepad_wanted(self, wanted):
        if self.pads is not None:
            self.pads.set_enabled(wanted)
            if wanted:
                self.pads.start()
            else:
                self.pads.stop()
                self.pads.feed(None)
        self.gamepad_changed()

    def gamepad_changed(self):
        """The Input section's line, the mark in the top bar, and which file dialog is used."""
        pads, wanted = self.pads, self.drawer.gamepad.isChecked()
        in_use = bool(pads is not None and wanted and pads.connected)
        if pads is None:
            text = "Gamepad support is not running in this window."
        elif not pads.available:
            text = f"No gamepad support: the controller library (SDL) could not be loaded. {pads.problem}".strip()
        elif not wanted:
            text = "Off. Controllers are not read."
        elif pads.connected:
            text = f"Connected: {pads.name}"
        else:
            text = "On. No gamepad detected; one that appears is picked up by itself."
            if pads.problem:
                text += f" ({pads.problem})"
        self.drawer.gamepad_status.setText(text)
        self.pad_mark.setVisible(in_use)
        self.pad_mark.setToolTip(f"Gamepad connected: {pads.name}. Start (☰) opens Settings." if in_use else "")
        QApplication.instance().setProperty("gmv_gamepad_in_use", in_use)
        if not in_use and self.navigator is not None and (pads is None or not wanted):
            self.navigator.conceal()

    def show_controls(self):
        ControlsDialog(self, STYLE).exec()

    def gamepad_start(self):
        return self.drawer.source if self.drawer_open else self.toggle

    def gamepad_back(self):
        """B: close Settings if it is open. Nothing else: never stop, never quit."""
        if self.drawer_open:
            self.show_settings(False)
        return True

    def gamepad_menu(self):
        self.show_settings(not self.drawer_open)

    def gamepad_section(self, step):
        """L1 / R1: to the previous or next tab of Settings, at its first control."""
        if not self.drawer_open:
            return False
        tabs = self.drawer.tabs
        target = min(tabs.count() - 1, max(0, tabs.currentIndex() + step))
        tabs.setCurrentIndex(target)
        self.drawer.scroll.verticalScrollBar().setValue(0)
        first = self.drawer.first_control(target, self)
        (first or tabs.tabBar()).setFocus(Qt.FocusReason.TabFocusReason)
        return True

    def build_top_bar(self):
        bar = QWidget(objectName="topbar")
        line = QHBoxLayout(bar)
        line.setContentsMargins(22, 9, 16, 9)
        line.setSpacing(12)
        line.addWidget(QLabel("Granular Music Visualizer", objectName="title"))
        self.status = QLabel()
        self.status.setContentsMargins(16, 0, 0, 0)
        line.addWidget(self.status, 1)
        self.apply = QPushButton("Apply changes", objectName="apply")
        self.apply.setToolTip("Restart analysis with the settings you changed")
        self.apply.clicked.connect(self.apply_changes)
        self.apply.hide()
        self.toggle = QPushButton("Start", objectName="primary")
        self.toggle.clicked.connect(self.start_or_stop)
        self.settings_button = QPushButton("Settings")
        self.settings_button.clicked.connect(lambda: self.show_settings(not self.drawer_open))
        # One button per instrument, in its colour: a click shows or hides its layer. Then
        # one per section under the visualizer. All of it works while analysis runs.
        self.chips, self.section_buttons = {}, {}
        for key, layer in self.view.canvas.layers.items():
            chip = QPushButton(layer.profile.title, objectName="chip")
            chip.setCheckable(True)
            chip.setChecked(True)
            chip.setCursor(Qt.CursorShape.PointingHandCursor)
            chip.setToolTip(
                f"Show or hide the {layer.profile.title.lower()} layer. Its analysis keeps running."
            )
            line.addWidget(chip)
            self.chips[key] = chip
        self.colour_chips()
        self.drawer.colours_changed.connect(self.colour_chips)
        line.addSpacing(10)
        for name, title in (("timeline", "Timeline"), ("details", "Details"), ("notes", "Notes")):
            button = QPushButton(title, objectName="section")
            button.setCheckable(True)
            button.setToolTip(
                f"Show or hide the {title.lower()} section. Drag its upper edge to resize it."
            )
            button.toggled.connect(lambda on, name=name: self.view.set_section(name, shown=on))
            line.addWidget(button)
            self.section_buttons[name] = button
        line.addSpacing(10)
        # Expressive Mode at hand: the same switch as in Settings, kept in step with it.
        self.expressive_button = QPushButton("Expressive", objectName="section")
        self.expressive_button.setCheckable(True)
        self.expressive_button.setToolTip(
            "Expressive Mode: amplify the visual impact of instrument animations, spectrum "
            "movement, and illumination without changing audio analysis."
        )
        self.expressive_button.toggled.connect(self.drawer.expressive.setChecked)
        self.drawer.expressive.toggled.connect(self.expressive_button.setChecked)
        line.addWidget(self.expressive_button)
        # The Sonic Character Monitor: a separate diagnostic window (C). It changes nothing
        # in the visualizer.
        self.character_button = QPushButton("Character", objectName="section")
        self.character_button.setCheckable(True)
        self.character_button.setToolTip(
            "Open or close the Sonic Character Monitor (C): the seven live measurements of the "
            "sound and their confidence. Diagnostic only; the visualizer does not change."
        )
        self.character_button.toggled.connect(self.show_monitor)
        self.monitor.visibility_changed.connect(self.monitor_shown)
        line.addWidget(self.character_button)
        # The Song Profile editor: a window of its own (P).
        self.profile_button = QPushButton("Song profile", objectName="section")
        self.profile_button.setToolTip(
            "Open the Song Profile editor (P): the song that is playing as a timeline of its "
            "energy, with sections whose visual intensity you set."
        )
        self.profile_button.clicked.connect(self.show_song_profile)
        line.addWidget(self.profile_button)
        line.addSpacing(10)
        self.pad_mark = QLabel("Gamepad", objectName="pad")  # shown while a gamepad is in use
        self.pad_mark.setAccessibleName("Gamepad connected")
        self.pad_mark.hide()
        line.addWidget(self.pad_mark)
        for widget in (self.apply, self.toggle, self.settings_button):
            line.addWidget(widget)
        return bar

    def colour_chips(self):
        """Each instrument's button in the colour the instrument is drawn in now: its own,
        or the one the Radiant palette gives it while Radiant is on screen."""
        for key, chip in self.chips.items():
            colour = self.view.instrument_colour(key)
            if chip.property("colour") == colour:
                continue
            chip.setProperty("colour", colour)
            chip.setStyleSheet(
                f"QPushButton#chip {{ border: 1px solid {colour}; color: {colour}; border-radius: 11px;"
                " padding: 3px 12px; background: transparent; }"
                f"QPushButton#chip:checked {{ background: {colour}; color: #0a0c13; font-weight: 600; }}"
                "QPushButton#chip:!checked { border-color: #3a4055; color: #8089a0; }"
            )

    def show_readings(self):
        """Each instrument button's tooltip says how its layer reads the music right now."""
        for key, chip in self.chips.items():
            layer = self.view.canvas.layers[key]
            reading = layer.reading(self.view.state)
            chip.setToolTip(
                f"{layer.profile.title}: {reading or 'no activity yet'}. "
                "Click to show or hide this layer; its analysis keeps running."
            )

    def sync_layout_controls(self):
        """Top-bar buttons follow the view (after restoring settings or a reset)."""
        for name, button in self.section_buttons.items():
            button.blockSignals(True)
            button.setChecked(self.view.canvas.sections[name]["shown"])
            button.blockSignals(False)

    def reset_layout(self):
        self.view.reset_layout()
        self.sync_layout_controls()

    # -- settings page -------------------------------------------------------------------------

    def place_settings(self):
        """The settings page covers the picture: everything below the top bar."""
        self.drawer.setGeometry(self.view.geometry())

    def show_settings(self, opened):
        """Show or hide the settings page. It covers the picture and never stops analysis;
        it opens on the tab it was last on."""
        was_open, self.drawer_open = self.drawer_open, opened
        focus = QApplication.focusWidget()
        if opened:
            self.place_settings()
            self.drawer.show()
            self.drawer.raise_()
            if not was_open:
                # The focus goes into Settings, and comes back to where it was on closing.
                self.focus_before_settings = focus if focus is not None and QWidget.window(focus) is self else None
                first = self.drawer.first_control(self.drawer.tabs.currentIndex(), self)
                (first or self.drawer.tabs.tabBar()).setFocus(Qt.FocusReason.TabFocusReason)
        else:
            if was_open and (focus is None or self.drawer.isAncestorOf(focus)):
                back = self.focus_before_settings
                if back is None or not back.isVisibleTo(self) or not back.isEnabled() or self.drawer.isAncestorOf(back):
                    back = self.settings_button
                back.setFocus(Qt.FocusReason.TabFocusReason)
            self.drawer.hide()
        self.settings_button.setText("Close settings" if opened else "Settings")

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.place_settings()

    def show_monitor(self, opened):
        if opened and not self.monitor.isVisible():
            self.monitor.show()
            self.monitor.raise_()
        elif not opened and self.monitor.isVisible():
            self.monitor.hide()

    def monitor_shown(self, shown):
        self.character_button.blockSignals(True)
        self.character_button.setChecked(shown)
        self.character_button.blockSignals(False)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_F11:
            self.toggle_fullscreen()
        elif event.key() == Qt.Key.Key_C:
            self.show_monitor(not self.monitor.isVisible())
        elif event.key() == Qt.Key.Key_P:
            self.show_song_profile()
        elif event.key() == Qt.Key.Key_Escape and self.drawer_open:
            self.show_settings(False)
        elif event.key() == Qt.Key.Key_Escape and self.isFullScreen():
            self.showNormal()
        elif event.key() == Qt.Key.Key_D:
            self.view.canvas.show_stats = not self.view.canvas.show_stats
        else:
            super().keyPressEvent(event)

    def toggle_fullscreen(self):
        if self.isFullScreen():
            self.showNormal()
        else:
            self.showFullScreen()

    # -- sources -------------------------------------------------------------------------------

    def refresh_sources(self):
        self.drawer.refresh.setEnabled(False)
        Thread(
            target=lambda: self.discovered.emit(*discover()), name="source-discovery", daemon=True
        ).start()

    def sources_found(self, devices, applications, error):
        self.drawer.set_sources(devices, applications)
        if self.drawer.wanted_device:
            index = self.drawer.devices.findText(self.drawer.wanted_device)
            if index >= 0:
                self.drawer.devices.setCurrentIndex(index)
            self.drawer.wanted_device = None
        self.drawer.refresh.setEnabled(True)
        if error:
            self.problem = "Source discovery: " + error

    # -- start, stop, replay -------------------------------------------------------------------

    def start(self):
        self.problem = ""
        try:
            engine = self.controller.prepare(self.drawer.settings())
            self.view.attach(engine.bus, **self.controller.describe())
            self.character.attach(engine.bus)
            engine.start()
        except Exception as exc:
            self.problem = "Unable to start: " + str(exc)
            if not self.controller.running:
                self.view.detach()
                self.character.detach()
        self.poll()

    def stop(self):
        self.restart_wanted = False
        if self.controller.replaying is not None:
            self.view.detach()
            self.controller.stop_replay()
            self.character.detach()
        self.controller.stop()
        self.poll()

    def start_or_stop(self):
        if self.controller.running or self.controller.replaying is not None:
            self.stop()
        else:
            self.start()

    def apply_changes(self):
        self.restart_wanted = True
        self.controller.stop()
        self.poll()

    def settings_changed(self):
        self.poll()

    def replay(self, path, speed=1.0):
        self.problem = ""
        try:
            session = self.controller.replay(path, speed)
            self.view.attach(
                session.bus,
                source=session.title,
                beat_tracker=session.configuration.get("experimental_beat_phase"),
                activity_model=session.configuration.get("activity_model_path"),
                instruments=session.configuration.get("instrument_analyzers") or (),
                # As recorded; a recording without its configuration has none.
                band_edges=session.configuration.get("band_edges"),
            )
            self.character.attach(session.bus)
            session.start()
        except Exception as exc:
            self.problem = "Unable to replay: " + str(exc)
        self.poll()

    def choose_replay(self):
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Choose a recorded session",
            str(self.controller.session_root),
            "Messages (messages.jsonl)",
            **file_dialog_options(),
        )
        if path:
            self.replay(path)

    def open_session_folder(self):
        if self.controller.session_path:
            QDesktopServices.openUrl(
                QUrl.fromLocalFile(str(self.controller.session_path.resolve()))
            )

    def export_session(self):
        path, _ = QFileDialog.getSaveFileName(
            self, "Export logs", "analysis.zip", "ZIP (*.zip)", **file_dialog_options()
        )
        if path:
            try:
                self.controller.export(path)
                self.problem = ""
            except Exception as exc:
                self.problem = "Export failed: " + str(exc)

    def show_media_sessions(self):
        """The media-session diagnostic (``app.media_window``). Players are read from the
        first time it opens until the application closes, so closing it keeps its log."""
        if self.media_window is None:
            from .media_window import open_media_window

            self.media_window = open_media_window(
                self,
                STYLE,
                capture=lambda: self.controller.capture_summary(self.drawer.settings()),
                service=self.media.start(self),
            )
        self.media_window.show()
        self.media_window.raise_()
        self.media_window.activateWindow()

    def show_song_profile(self):
        """The Song Profile editor (``app.song_profile``). Opening it starts reading the
        media sessions, if the diagnostic has not already."""
        if self.profile_window is None:
            from .song_profile import SongProfileWindow

            self.media.start(self)
            self.profile_window = SongProfileWindow(self.song_profiles, self.media, self, STYLE)
        self.profile_window.show()
        self.profile_window.raise_()
        self.profile_window.activateWindow()

    # -- keeping the interface current -----------------------------------------------------------

    def poll(self):
        self.show_readings()
        controller, drawer = self.controller, self.drawer
        running, replaying = controller.running, controller.replaying
        if replaying is not None and replaying.error:
            self.problem, replaying.error = "Replay failed: " + replaying.error, None
        if self.restart_wanted and not running:
            self.restart_wanted = False
            self.start()
            return
        engine = controller.engine
        if engine is not None and engine.error and not running:
            self.problem = "Error: " + engine.error
        if self.character.attached and not running and replaying is None:
            self.character.detach()  # the stream has ended: keep the last values, stop the worker
        stopping = running and engine.stop_event.is_set()
        busy = running or replaying is not None
        self.toggle.setText("Stopping…" if stopping else "Stop" if busy else "Start")
        self.toggle.setEnabled(not stopping)
        self.toggle.setProperty("running", "true" if busy else "false")
        self.toggle.style().polish(self.toggle)
        pending = running and not stopping and drawer.settings() != controller.settings
        self.apply.setVisible(pending)
        if self.problem:
            text = self.problem
        elif replaying is not None:
            text = f"Replaying {replaying.title}" + ("  ·  finished" if replaying.finished else "")
        elif running:
            text = f"{controller.settings.source_label()}  ·  {engine.detail}"
        else:
            text = f"{drawer.settings().source_label()}  ·  stopped"
        self.status.setObjectName("problem" if self.problem else "")
        self.status.style().polish(self.status)
        self.status.setText(text)
        drawer.replay.setEnabled(not running)
        path = controller.session_path
        drawer.open_session.setEnabled(path is not None)
        drawer.export_session.setEnabled(path is not None and not running)
        drawer.session.setText(
            f"Last session: {path.name}" if path else "No saved session in this run"
        )
        if self.drawer_open:
            canvas, lines = self.view.canvas, controller.diagnostics()
            if canvas.paint_ms:
                ordered = sorted(canvas.paint_ms)
                lines["Display"] = (
                    f"drawing p95 {ordered[int(len(ordered) * 0.95)]:.1f} ms per frame · "
                    f"messages dropped by the display {canvas.info.get('dropped', 0)}"
                )
                rate = self.view.frame_rate_report()
                lines["Display"] += f" · {rate['frames_per_second']:g} frames a second ({rate['choice']}"
                if rate.get("stepped_down"):
                    lines["Display"] += f", stepped down from {rate['display_choice']:g} to keep frames even"
                lines["Display"] += ")"
            if canvas.themed() is not None:
                report = self.view.renderer_report()
                text = f"{report['backend'].upper()}: {report['detail']}"
                if report.get("gpu_ms") is not None:
                    text += (
                        f" · card {report['gpu_ms']:.1f} ms, submission {report['submit_ms']:.1f} ms "
                        f"per frame · buffers {report['buffers_mib']} MiB"
                    )
                lines["Radiant renderer"] = text
            lines.update(self.describe_system())
            drawer.diagnostics.setText("\n".join(f"{key}: {value}" for key, value in lines.items()))

    def restore_settings(self):
        """Bring back what the last run remembered. Settings that cannot be read are not
        thrown away: a copy stays beside the ones that replace them when the window closes."""
        store = QSettings()
        saved = store.value("settings", "{}")
        try:
            saved = json.loads(saved)
        except (TypeError, ValueError):
            store.setValue("settings_unreadable", saved)
            self.problem = "The remembered settings could not be read; a copy was kept"
            return
        try:
            self.drawer.restore(saved)
        except (TypeError, ValueError):
            pass
        if not store.isWritable():
            self.problem = f"Settings cannot be saved: {store.fileName()} is not writable"

    def describe_system(self):
        """Lines for Diagnostics that do not change while the application runs."""
        app = QApplication.instance()
        return {
            "System": (
                f"{host.name()} · Qt platform {app.platformName()} "
                f"({app.property('gmv_qt_platform') or 'not chosen here'})"
            ),
            "Sessions folder": str(self.controller.session_root),
            "Settings": QSettings().fileName(),
        }

    def apply_build_defaults(self):
        """A packaged build starts with the weights it was made with. Each set of weights is
        applied once, so switching one off afterwards is remembered."""
        store = QSettings()
        for name, path in paths.build_defaults().items():
            key = f"build_default/{name}"
            if store.value(key, "") != Path(path).name:
                getattr(self.drawer, name).setText(path)
                store.setValue(key, Path(path).name)

    def closeEvent(self, event):
        if self.profile_window is not None:
            self.profile_window.shutdown()
            self.profile_window = None
        if self.media_window is not None:
            self.media_window.shutdown()
            self.media_window = None
        self.view.state.profiles = None
        self.song_profiles.close()
        self.media.stop()  # before anything else of Qt's D-Bus goes
        self.poller.stop()
        if self.pads is not None:
            self.pads.stop()
        if self.remember:
            QSettings().setValue("settings", json.dumps(self.drawer.remembered()))
        self.monitor.close()
        self.character.detach()
        self.view.close()
        self.controller.shutdown()
        event.accept()


def platform_plugin_problem(name):
    """Why Qt could not start on the platform plugin ``name``, or "". Qt ends the process
    when the plugin it was told to use does not load, with a message that does not say
    which library is missing; this looks first, so the failure can be explained."""
    if host.system() != "linux":
        return ""
    if name == "xcb" and not os.environ.get("DISPLAY"):
        return "DISPLAY is not set, so there is no X11 display to open a window on."
    import ctypes

    from PySide6.QtCore import QLibraryInfo

    if ";" in name or ":" in name:
        return ""  # a list of plugins, or one with arguments: left to Qt
    folder = Path(QLibraryInfo.path(QLibraryInfo.LibraryPath.PluginsPath)) / "platforms"
    plugin = folder / f"libq{name}.so"
    if not plugin.is_file():
        if any(folder.glob(f"libq{name}-*.so")):
            return ""  # a family of plugins under one name (wayland): left to Qt
        have = ", ".join(sorted(f.stem[4:] for f in folder.glob("libq*.so"))) or "none"
        return f"This Qt has no platform plugin of that name. It has: {have}."
    try:
        ctypes.CDLL(str(plugin))
    except OSError as exc:
        hint = (
            " Install the package that provides it (Arch, CachyOS, SteamOS: xcb-util-cursor; "
            "Debian, Ubuntu: libxcb-cursor0)."
            if "xcb-cursor" in str(exc)
            else ""
        )
        return f"A library it needs is missing: {exc}.{hint}"
    return ""


def start_qt():
    """The ``QApplication``, made after the platform plugin has been chosen (``gmv.host``):
    Qt reads that choice only while it starts. Says on standard error which plugin is in
    use and why whenever the application chose one, and always on Linux."""
    chosen, reason = host.select_qt_platform(arguments=sys.argv)
    if chosen:
        problem = platform_plugin_problem(chosen)
        if problem:
            raise SystemExit(
                f'Granular Music Visualizer cannot start on the Qt platform "{chosen}" '
                f"({reason}). {problem} To let Qt choose, set {host.QT_OVERRIDE}=auto."
            )
    app = QApplication(sys.argv)
    app.setProperty("gmv_qt_platform", reason)
    if sys.stderr is not None and (chosen or host.system() == "linux"):
        print(f"gmv: Qt platform {app.platformName()} ({reason})", file=sys.stderr)
    return app


def application():
    # Analysis and drawing are separate threads of one interpreter. Letting them hand over
    # every millisecond (the default is five) keeps a busy analysis frame from holding up
    # a paint, and a paint from holding up analysis.
    sys.setswitchinterval(0.001)
    app = QApplication.instance() or start_qt()
    app.setOrganizationName("GranularMusicVisualizer")
    app.setApplicationName("Granular Music Visualizer")
    app.setStyle("Fusion")
    if host.system() == "linux":
        # Wayland compositors (and KDE on X11) match a window to its desktop entry by this
        # name, which gives the taskbar and the task switcher the entry's name and icon.
        app.setDesktopFileName(paths.APP_ID)
    icon = window_icon()
    if not icon.isNull():  # title bar, taskbar and Alt+Tab; the executable has its own copy
        app.setWindowIcon(icon)
    return app


def window_icon():
    """The icon file of a checkout or packaged build; for an installed package, the icon
    its package put in the system's icon theme. A null icon when there is neither."""
    icon = paths.icon()
    return QIcon(str(icon)) if icon is not None else QIcon.fromTheme(paths.APP_ID)


def main(replay=None, speed=1.0):
    app = application()
    window = MainWindow()
    window.attach_gamepad(*gamepad.install(app, window))
    window.show()
    if replay:
        window.replay(replay, speed)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
