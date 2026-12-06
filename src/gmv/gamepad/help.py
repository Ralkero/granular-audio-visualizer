"""The controls, said once: for the Input section of Settings and the help window."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QGridLayout, QLabel, QVBoxLayout

CONTROLS = (
    ("D-pad, left stick", "Move between controls. On a slider: left and right change it."),
    ("A", "Press, tick, open or choose. On a number: change it with the D-pad, then A again. "
          "On a text field: Steam's keyboard (also Steam + X)."),
    ("B", "Back: close the menu, dialog, window or Settings that is in front."),
    ("Y", "The focused control's own menu, where it has one."),
    ("Right stick", "Scroll."),
    ("L1 / R1", "Previous / next tab of Settings, or of another window."),
    ("L2 / R2", "Page up / page down."),
    ("Start (☰)", "Open or close Settings."),
)
NOTE = (
    "The Steam and Quick Access (…) buttons stay Steam's. B never stops capture and never closes "
    "the application. The keyboard and mouse work as they always have."
)


class ControlsDialog(QDialog):
    """A window that lists the controls. One button, Close, which has the focus."""

    def __init__(self, parent=None, style=""):
        super().__init__(parent)
        self.setObjectName("app")
        self.setWindowTitle("Gamepad controls")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        if style:
            self.setStyleSheet(style)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 18)
        layout.setSpacing(12)
        layout.addWidget(QLabel("Gamepad controls", objectName="title"))
        grid = QGridLayout()
        grid.setHorizontalSpacing(18)
        grid.setVerticalSpacing(8)
        for line, (control, does) in enumerate(CONTROLS):
            name = QLabel(control, objectName="value")
            name.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
            what = QLabel(does)
            what.setWordWrap(True)
            grid.addWidget(name, line, 0)
            grid.addWidget(what, line, 1)
        grid.setColumnStretch(1, 1)
        layout.addLayout(grid)
        note = QLabel(NOTE)
        note.setWordWrap(True)
        layout.addWidget(note)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(self.accept)
        self.close_button = buttons.button(QDialogButtonBox.StandardButton.Close)
        layout.addWidget(buttons)
        self.setMinimumWidth(520)
        self.close_button.setFocus()
