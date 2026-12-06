"""Settings → Appearance — Colors: the colours of the five energy states, and their themes.

The content of that settings tab (``embedded``), or a window of its own: the themes across the top, the customizable effects down the left, the selected
effect's colours in the middle (a row per role, a column per energy state, so it is plain
which colour belongs to which state) and the colour picker on the right, editing the cell
that is selected. Every change is drawn at once by the visualizer; nothing here
needs a restart. While music plays, the column of the state it is in now is marked.

It only edits a ``visualizer.colours.ColourConfig``: colours, never the energy detection,
the effects' behaviour or the analysis.
"""

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QListWidget,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QVBoxLayout,
    QWidget,
)

from ..visualizer.colours import BY_KEY, DEFAULT, EFFECTS
from ..visualizer.energy import STATES, TITLES
from .colour_picker import ColourPicker, Swatch
from ..gamepad.navigation import plain_rows

STUDIO_STYLE = """
QWidget#studio { background: #0d1018; }
QListWidget { color: #c9cfdd; background: #11141d; border: 1px solid #262b3a; border-radius: 6px;
    font-size: 13px; outline: none; }
QListWidget::item { padding: 7px 10px; }
QListWidget::item:selected { background: #1f2536; color: #ffffff; }
QLabel#state { color: #8089a0; font-size: 11px; font-weight: 600; letter-spacing: 1px; padding: 2px 0; }
QLabel#state[now="true"] { color: #22d3ee; border-bottom: 2px solid #22d3ee; }
QLabel#role { color: #c9cfdd; font-size: 12px; }
QLabel#effect { color: #e8ebf4; font-size: 15px; font-weight: 600; }
QRadioButton { color: #c9cfdd; font-size: 12px; }
"""


class ColourStudio(QWidget):
    changed = Signal()  # the colours, the themes or the mode changed

    def __init__(self, view, parent=None, style="", embedded=False):
        kind = Qt.WindowType.Widget if embedded else Qt.WindowType.Window
        super().__init__(parent, kind, objectName="studio")
        self.embedded = embedded
        self.view = view
        self.config = view.colour_config
        self.setWindowTitle("GMV — Colors")
        self.setStyleSheet(style + STUDIO_STYLE)
        self.effect, self.role, self.state = EFFECTS[0].key, EFFECTS[0].roles[0][0], 0
        self.cells = {}  # (role, state) -> Swatch
        self._filling = False

        # Themes.
        self.themes = QComboBox()
        plain_rows(self.themes)  # the row the keyboard or a gamepad is on is highlighted
        self.themes.setMinimumWidth(220)
        self.themes.activated.connect(lambda _index: self.apply_theme(self.themes.currentData()))
        self.save_button = QPushButton("Save as…")
        self.duplicate_button = QPushButton("Duplicate")
        self.rename_button = QPushButton("Rename")
        self.delete_button = QPushButton("Delete")
        self.restore_button = QPushButton("Restore default")
        self.save_button.setToolTip("Save every colour as it is now as a theme of your own.")
        self.restore_button.setToolTip("Back to the built-in Default Energy theme. Your own themes are kept.")
        self.save_button.clicked.connect(self.ask_save)
        self.duplicate_button.clicked.connect(self.ask_duplicate)
        self.rename_button.clicked.connect(self.ask_rename)
        self.delete_button.clicked.connect(self.ask_delete)
        self.restore_button.clicked.connect(self.restore_defaults)
        themes = QHBoxLayout()
        themes.addWidget(QLabel("Theme"))
        themes.addWidget(self.themes)
        for button in (self.save_button, self.duplicate_button, self.rename_button, self.delete_button):
            themes.addWidget(button)
        themes.addStretch(1)
        themes.addWidget(self.restore_button)

        self.automatic = QRadioButton("Automatic palette (the built-in default)")
        self.customized = QRadioButton("Customized palette (the colours below)")
        modes = QButtonGroup(self)
        modes.addButton(self.automatic)
        modes.addButton(self.customized)
        self.automatic.toggled.connect(self._mode_chosen)
        mode = QHBoxLayout()
        mode.addWidget(self.automatic)
        mode.addWidget(self.customized)
        mode.addStretch(1)

        # Effects.
        self.effects = QListWidget()
        self.effects.setFixedWidth(230)
        for effect in EFFECTS:
            self.effects.addItem(effect.title)
        self.effects.currentRowChanged.connect(self._effect_chosen)
        self.title = QLabel(objectName="effect")
        self.what = QLabel()
        self.what.setWordWrap(True)
        self.reset_button = QPushButton("Reset this effect")
        self.reset_button.setToolTip("This effect's colours back to the built-in default, in all five states.")
        self.reset_button.clicked.connect(self.reset_effect)
        self.grid = QGridLayout()
        self.grid.setHorizontalSpacing(8)
        self.grid.setVerticalSpacing(8)
        self.headers = []
        for state, title in enumerate(TITLES):
            label = QLabel(f"{state + 1}  {title.upper()}", objectName="state")
            label.setAlignment(Qt.AlignmentFlag.AlignHCenter)
            self.headers.append(label)
            self.grid.addWidget(label, 0, state + 1)
        self.role_labels = []
        middle = QVBoxLayout()
        middle.addWidget(self.title)
        middle.addWidget(self.what)
        middle.addSpacing(8)
        middle.addLayout(self.grid)
        self.editing = QLabel()
        middle.addSpacing(8)
        middle.addWidget(self.editing)
        middle.addStretch(1)
        middle.addWidget(self.reset_button, 0, Qt.AlignmentFlag.AlignLeft)

        self.picker = ColourPicker(self.config)
        self.picker.changed.connect(self._picked)
        self.picker.setFixedWidth(340)

        body = QHBoxLayout()
        body.addWidget(self.effects)
        body.addLayout(middle, 1)
        body.addWidget(self.picker)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(*((0, 6, 0, 10) if embedded else (18, 14, 18, 16)))
        layout.setSpacing(12)
        layout.addLayout(themes)
        layout.addLayout(mode)
        layout.addLayout(body, 1)
        self.resize(1080, 560)

        self.timer = QTimer(self)  # marks the state the music is in, while the window is open
        self.timer.setInterval(150)
        self.timer.timeout.connect(self.mark_state)
        self._marked = None
        self.effects.setCurrentRow(0)
        self.refresh()

    # -- showing --------------------------------------------------------------------------------

    def showEvent(self, event):
        self.refresh()
        self.timer.start()
        super().showEvent(event)

    def hideEvent(self, event):
        self.timer.stop()
        super().hideEvent(event)

    def mark_state(self):
        """Mark the column of the energy state the music is in now; none when nothing plays."""
        canvas = self.view.canvas
        playing = canvas.condition in ("live", "replay") and self.view.state.energy.presence > 0.5
        now = self.view.state.energy.state if playing else None
        if now != self._marked:
            self._marked = now
            for state, label in enumerate(self.headers):
                label.setProperty("now", "true" if state == now else "false")
                label.style().unpolish(label)
                label.style().polish(label)

    def refresh(self):
        """Everything shown, from the configuration."""
        config = self.config
        self._filling = True
        try:
            self.themes.clear()
            for name in config.names():
                mark = " (edited)" if name == config.active and config.modified else ""
                self.themes.addItem(name + mark + ("" if not config.builtin(name) else "  · built-in"), name)
            self.themes.setCurrentIndex(max(0, self.themes.findData(config.active)))
            (self.automatic if config.mode == "automatic" else self.customized).setChecked(True)
            custom = not config.builtin(config.active)
            self.rename_button.setEnabled(custom)
            self.delete_button.setEnabled(custom)
        finally:
            self._filling = False
        self._fill_effect()

    def _fill_effect(self):
        effect = BY_KEY[self.effect]
        self.title.setText(effect.title)
        self.what.setText(effect.what)
        for widget in (*self.cells.values(), *self.role_labels):
            self.grid.removeWidget(widget)
            widget.hide()  # gone at once, not when Qt gets round to deleting it
            widget.deleteLater()
        self.cells, self.role_labels = {}, []
        if self.role not in [role[0] for role in effect.roles]:
            self.role = effect.roles[0][0]
        for line, (role, title, _slot, _alpha) in enumerate(effect.roles, start=1):
            label = QLabel(title, objectName="role")
            self.role_labels.append(label)
            self.grid.addWidget(label, line, 0)
            for state in range(len(STATES)):
                cell = Swatch(self.config.get(self.effect, role, state), size=(74, 40))
                cell.setToolTip(f"{effect.title} · {title} · {TITLES[state]}")
                cell.clicked.connect(lambda _=False, role=role, state=state: self.select(role, state))
                self.cells[(role, state)] = cell
                self.grid.addWidget(cell, line, state + 1, Qt.AlignmentFlag.AlignHCenter)
        self.select(self.role, self.state)

    def select(self, role, state):
        """Make one colour the one the picker edits."""
        self.role, self.state = role, state
        effect = BY_KEY[self.effect]
        for key, cell in self.cells.items():
            cell.selected = key == (role, state)
            cell.set_colour(self.config.get(self.effect, key[0], key[1]))
        title = next(row[1] for row in effect.roles if row[0] == role)
        self.editing.setText(f"Editing: {title}, in {TITLES[state]}")
        self.picker.set_alpha_enabled(effect.alpha)
        self.picker.set_colour(self.config.get(self.effect, role, state))

    def _effect_chosen(self, row):
        if 0 <= row < len(EFFECTS):
            self.effect = EFFECTS[row].key
            self._fill_effect()

    # -- changes --------------------------------------------------------------------------------

    def _done(self):
        self.view.colours_changed()
        self.changed.emit()

    def _picked(self, colour):
        """The picker moved: the colour is the selected cell's at once, and is drawn."""
        stored = self.config.set(self.effect, self.role, self.state, colour)
        if stored is None:
            return
        self.cells[(self.role, self.state)].set_colour(stored)
        if not self.customized.isChecked():
            self._filling = True
            self.customized.setChecked(True)
            self._filling = False
        self._done()

    def _mode_chosen(self, _checked=None):
        if self._filling:
            return
        self.config.set_mode("automatic" if self.automatic.isChecked() else "custom")
        self._done()

    def reset_effect(self):
        self.config.reset_effect(self.effect)
        self._fill_effect()
        self._done()

    def restore_defaults(self):
        self.config.restore_defaults()
        self.refresh()
        self._done()

    def apply_theme(self, name):
        if self.config.apply(name):
            self.refresh()
            self._done()
            return True
        return False

    def save_theme(self, name):
        if not self.config.save_as(name):
            return False
        self.refresh()
        self._done()
        return True

    def duplicate_theme(self, name, new):
        if not self.config.duplicate(name, new):
            return False
        self.refresh()
        self._done()
        return True

    def rename_theme(self, name, new):
        if not self.config.rename(name, new):
            return False
        self.refresh()
        self._done()
        return True

    def delete_theme(self, name):
        if not self.config.delete(name):
            return False
        self.refresh()
        self._done()
        return True

    # -- asking for names -----------------------------------------------------------------------

    def _ask(self, title, label, text=""):
        name, accepted = QInputDialog.getText(self, title, label, text=text)
        return name.strip() if accepted and name.strip() else None

    def _refused(self, name):
        QMessageBox.information(
            self, "Colors",
            f"“{name}” cannot be used: the name is taken, or belongs to a built-in theme.",
        )  # fmt: skip

    def ask_save(self):
        suggestion = self.config.active if not self.config.builtin(self.config.active) else "My theme"
        name = self._ask("Save theme", "Name of the theme:", suggestion)
        if name and not self.save_theme(name):
            self._refused(name)

    def ask_duplicate(self):
        source = self.themes.currentData() or DEFAULT
        name = self._ask("Duplicate theme", "Name of the copy:", f"{source} copy")
        if name and not self.duplicate_theme(source, name):
            self._refused(name)

    def ask_rename(self):
        source = self.themes.currentData()
        name = self._ask("Rename theme", "New name:", source or "")
        if name and name != source and not self.rename_theme(source, name):
            self._refused(name)

    def ask_delete(self):
        source = self.themes.currentData()
        if self.config.builtin(source):
            return
        answer = QMessageBox.question(self, "Delete theme", f"Delete the theme “{source}”? This cannot be undone.")
        if answer == QMessageBox.StandardButton.Yes:
            self.delete_theme(source)
