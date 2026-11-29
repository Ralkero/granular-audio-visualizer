"""A colour picker of the kind image editors have: a large saturation and brightness field, a
hue bar beside it, exact entry as hexadecimal, RGB and HSV, the previous colour next to the
new one, recently used colours and saved swatches, and an opacity control where the thing
being coloured has one.

It holds hue, saturation and brightness themselves (not a ``QColor``), so the hue is not lost
when a colour is taken to grey or black and back. Every change is announced at once
(``changed``, as ``#rrggbbaa``), which is what makes the preview live; ``committed`` follows
when the user lets go or finishes typing, and is when a colour counts as used.
"""

import colorsys

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPen
from PySide6.QtWidgets import (
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSlider,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ..visualizer.colours import RECENT, SWATCHES, code, normal, parse

CHECK = (QColor("#3a3f4d"), QColor("#565c6e"))


def checker(painter, rect, cell=6):
    """The pattern that shows through a colour that is not opaque."""
    painter.save()
    painter.setClipRect(rect)
    painter.fillRect(rect, CHECK[0])
    columns, rows = int(rect.width() // cell) + 1, int(rect.height() // cell) + 1
    for row in range(rows):
        for column in range(row % 2, columns, 2):
            painter.fillRect(QRectF(rect.left() + column * cell, rect.top() + row * cell, cell, cell), CHECK[1])
    painter.restore()


def qcolour(colour):
    r, g, b, a = parse(colour) or (0, 0, 0, 255)
    return QColor(r, g, b, a)


class Field(QWidget):
    """Saturation across, brightness up, for one hue."""

    moved = Signal(float, float)
    released = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.hue, self.saturation, self.value = 0.0, 1.0, 1.0
        self.setMinimumSize(260, 220)
        self.setCursor(Qt.CursorShape.CrossCursor)

    def paintEvent(self, _event):
        painter = QPainter(self)
        area = QRectF(self.rect())
        across = QLinearGradient(area.topLeft(), area.topRight())
        across.setColorAt(0, QColor("#ffffff"))
        across.setColorAt(1, QColor.fromHsvF(self.hue % 1.0, 1.0, 1.0))
        painter.fillRect(area, across)
        down = QLinearGradient(area.topLeft(), area.bottomLeft())
        down.setColorAt(0, QColor(0, 0, 0, 0))
        down.setColorAt(1, QColor(0, 0, 0, 255))
        painter.fillRect(area, down)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        at = QPointF(self.saturation * area.width(), (1.0 - self.value) * area.height())
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor("#000000"), 3))
        painter.drawEllipse(at, 6, 6)
        painter.setPen(QPen(QColor("#ffffff"), 1.5))
        painter.drawEllipse(at, 6, 6)

    def _take(self, event):
        position = event.position()
        self.saturation = min(1.0, max(0.0, position.x() / max(1, self.width())))
        self.value = 1.0 - min(1.0, max(0.0, position.y() / max(1, self.height())))
        self.update()
        self.moved.emit(self.saturation, self.value)

    mousePressEvent = mouseMoveEvent = _take

    def mouseReleaseEvent(self, _event):
        self.released.emit()


class HueBar(QWidget):
    """Every hue, red at the top and round to red at the bottom."""

    moved = Signal(float)
    released = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.hue = 0.0
        self.setFixedWidth(26)
        self.setMinimumHeight(220)

    def paintEvent(self, _event):
        painter = QPainter(self)
        area = QRectF(self.rect()).adjusted(4, 0, -4, 0)
        bar = QLinearGradient(area.topLeft(), area.bottomLeft())
        for step in range(7):
            bar.setColorAt(step / 6, QColor.fromHsvF(step / 6 % 1.0, 1.0, 1.0))
        painter.fillRect(area, bar)
        y = self.hue * area.height()
        painter.setPen(QPen(QColor("#ffffff"), 2))
        painter.drawLine(QPointF(0, y), QPointF(self.width(), y))
        painter.setPen(QPen(QColor("#000000"), 1))
        painter.drawRect(QRectF(0.5, y - 2.5, self.width() - 1, 5))

    def _take(self, event):
        self.hue = min(0.9999, max(0.0, event.position().y() / max(1, self.height())))
        self.update()
        self.moved.emit(self.hue)

    mousePressEvent = mouseMoveEvent = _take

    def mouseReleaseEvent(self, _event):
        self.released.emit()


class Swatch(QPushButton):
    """A small square of one colour. ``chosen`` carries it; a right click asks to remove it."""

    chosen = Signal(str)
    removed = Signal(str)

    def __init__(self, colour=None, size=(22, 22), parent=None):
        super().__init__(parent)
        self.colour = colour
        self.selected = False
        self.setFixedSize(*size)
        self.setFlat(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.clicked.connect(lambda: self.colour and self.chosen.emit(self.colour))

    def set_colour(self, colour):
        self.colour = colour
        self.setToolTip(colour or "")
        self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        area = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        if self.colour:
            colour = qcolour(self.colour)
            if colour.alpha() < 255:
                checker(painter, area)
            painter.fillRect(area, colour)
        painter.setPen(QPen(QColor("#ffffff" if self.selected else "#262b3a"), 2 if self.selected else 1))
        painter.drawRect(area)

    def contextMenuEvent(self, _event):
        if self.colour:
            self.removed.emit(self.colour)


class Preview(QWidget):
    """The new colour above the previous one; a click on the previous one goes back to it."""

    reverted = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.new = self.previous = "#000000ff"
        self.setFixedSize(84, 64)
        self.setToolTip("Above: the selected colour. Below: the previous one (click to go back to it).")

    def paintEvent(self, _event):
        painter = QPainter(self)
        area = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        half = area.height() / 2
        checker(painter, area)
        painter.fillRect(QRectF(area.left(), area.top(), area.width(), half), qcolour(self.new))
        painter.fillRect(QRectF(area.left(), area.top() + half, area.width(), half), qcolour(self.previous))
        painter.setPen(QPen(QColor("#262b3a"), 1))
        painter.drawRect(area)

    def mousePressEvent(self, event):
        if event.position().y() > self.height() / 2:
            self.reverted.emit()


class ColourPicker(QWidget):
    changed = Signal(str)  # every change, as ``#rrggbbaa``
    committed = Signal(str)  # the user let go, or finished typing

    def __init__(self, config=None, parent=None):
        super().__init__(parent)
        self.config = config  # holds the recent colours and the swatches; may be None
        self.hue, self.saturation, self.value, self.alpha = 0.0, 0.0, 1.0, 1.0
        self.alpha_enabled = True
        self._syncing = False
        self.field, self.bar, self.preview = Field(), HueBar(), Preview()
        self.field.moved.connect(self._field_moved)
        self.bar.moved.connect(self._hue_moved)
        self.field.released.connect(self._commit)
        self.bar.released.connect(self._commit)
        self.preview.reverted.connect(lambda: self.choose(self.preview.previous))

        self.hex = QLineEdit()
        self.hex.setMaxLength(9)
        self.hex.setPlaceholderText("#RRGGBB")
        self.hex.setToolTip("An exact colour: #RRGGBB, or #RRGGBBAA where opacity applies.")
        self.hex.editingFinished.connect(self._hex_edited)
        self.spins = {}
        for name, most in (("r", 255), ("g", 255), ("b", 255), ("h", 359), ("s", 100), ("v", 100)):
            spin = self.spins[name] = QSpinBox()
            spin.setRange(0, most)
            spin.setWrapping(name == "h")
            spin.valueChanged.connect(self._rgb_edited if name in "rgb" else self._hsv_edited)
            spin.editingFinished.connect(self._commit)
        self.opacity = QSlider(Qt.Orientation.Horizontal)
        self.opacity.setRange(0, 255)
        self.opacity.setValue(255)
        self.opacity.valueChanged.connect(self._alpha_moved)
        self.opacity.sliderReleased.connect(self._commit)
        self.opacity_label = QLabel("Opacity 100%")

        top = QHBoxLayout()
        top.addWidget(self.field, 1)
        top.addWidget(self.bar)
        numbers = QGridLayout()
        numbers.setHorizontalSpacing(6)
        numbers.addWidget(self.preview, 0, 0, 3, 1)
        for column, names in enumerate(("rgb", "hsv")):
            for line, name in enumerate(names):
                numbers.addWidget(QLabel(name.upper()), line, 1 + 2 * column)
                numbers.addWidget(self.spins[name], line, 2 + 2 * column)
        numbers.addWidget(QLabel("Hex"), 3, 0, Qt.AlignmentFlag.AlignRight)
        numbers.addWidget(self.hex, 3, 1, 1, 4)
        opacity = QHBoxLayout()
        opacity.addWidget(self.opacity_label)
        opacity.addWidget(self.opacity, 1)

        self.recent = [Swatch() for _ in range(RECENT)]
        self.saved = [Swatch() for _ in range(SWATCHES)]
        recent = QHBoxLayout()
        recent.setSpacing(3)
        for swatch in self.recent:
            swatch.chosen.connect(self.choose)
            recent.addWidget(swatch)
        recent.addStretch(1)
        saved = QGridLayout()
        saved.setSpacing(3)
        for index, swatch in enumerate(self.saved):
            swatch.chosen.connect(self.choose)
            swatch.removed.connect(self._remove_swatch)
            saved.addWidget(swatch, index // 12, index % 12)
        self.add_swatch = QPushButton("Add to swatches")
        self.add_swatch.setToolTip("Keep the selected colour. Right-click a swatch to remove it.")
        self.add_swatch.clicked.connect(self._add_swatch)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(top, 1)
        layout.addLayout(opacity)
        layout.addLayout(numbers)
        layout.addWidget(QLabel("Recently used"))
        layout.addLayout(recent)
        head = QHBoxLayout()
        head.addWidget(QLabel("Swatches"), 1)
        head.addWidget(self.add_swatch)
        layout.addLayout(head)
        layout.addLayout(saved)
        self._show()
        self.refresh_lists()

    # -- the colour -----------------------------------------------------------------------------

    def colour(self):
        r, g, b = colorsys.hsv_to_rgb(self.hue % 1.0, self.saturation, self.value)
        alpha = self.alpha if self.alpha_enabled else 1.0
        return code(r * 255, g * 255, b * 255, alpha * 255)

    def set_colour(self, colour, previous=True):
        """Show ``colour`` without announcing anything. ``previous``: it is also the colour
        to go back to."""
        parts = parse(colour)
        if parts is None:
            return False
        self._take_rgb(*parts[:3])
        self.alpha = parts[3] / 255.0
        if previous:
            self.preview.previous = normal(colour)
        self._show()
        return True

    def set_alpha_enabled(self, enabled):
        self.alpha_enabled = bool(enabled)
        self.opacity.setEnabled(self.alpha_enabled)
        self.opacity_label.setEnabled(self.alpha_enabled)
        self.opacity.setToolTip("" if enabled else "This effect has no strength of its own.")
        self._show()

    def choose(self, colour):
        """Take ``colour`` as if the user had picked it: announced and counted as used."""
        if self.set_colour(colour, previous=False):
            self.changed.emit(self.colour())
            self._commit()

    def _take_rgb(self, r, g, b):
        hue, saturation, value = colorsys.rgb_to_hsv(r / 255.0, g / 255.0, b / 255.0)
        if saturation > 0.0 and value > 0.0:  # grey and black have no hue: keep the one shown
            self.hue = hue
        if value > 0.0:
            self.saturation = saturation
        self.value = value

    def _show(self):
        """Every control to the colour held."""
        self._syncing = True
        try:
            self.field.hue, self.field.saturation, self.field.value = self.hue, self.saturation, self.value
            self.bar.hue = self.hue
            shown = self.colour()
            r, g, b, a = parse(shown)
            for name, value in (("r", r), ("g", g), ("b", b), ("h", round(self.hue * 360) % 360),
                                ("s", round(self.saturation * 100)), ("v", round(self.value * 100))):  # fmt: skip
                self.spins[name].setValue(value)
            self.opacity.setValue(a)
            self.opacity_label.setText(f"Opacity {round(a / 2.55)}%")
            self.hex.setText((shown if self.alpha_enabled and a < 255 else shown[:7]).upper())
            self.preview.new = shown
            for widget in (self.field, self.bar, self.preview):
                widget.update()
        finally:
            self._syncing = False

    def _announce(self):
        self._show()
        self.changed.emit(self.colour())

    def _field_moved(self, saturation, value):
        self.saturation, self.value = saturation, value
        self._announce()

    def _hue_moved(self, hue):
        self.hue = hue
        self._announce()

    def _alpha_moved(self, value):
        if not self._syncing:
            self.alpha = value / 255.0
            self._announce()

    def _rgb_edited(self, _value=None):
        if not self._syncing:
            self._take_rgb(*(self.spins[name].value() for name in "rgb"))
            self._announce()

    def _hsv_edited(self, _value=None):
        if not self._syncing:
            self.hue = self.spins["h"].value() / 360.0
            self.saturation = self.spins["s"].value() / 100.0
            self.value = self.spins["v"].value() / 100.0
            self._announce()

    def _hex_edited(self):
        if self._syncing:
            return
        parts = parse(self.hex.text())
        if parts is None:  # not a colour: what was there before is shown again
            self._show()
            return
        self._take_rgb(*parts[:3])
        if self.alpha_enabled and len(self.hex.text().strip().lstrip("#")) == 8:
            self.alpha = parts[3] / 255.0
        self._announce()
        self._commit()

    # -- recent colours and swatches ------------------------------------------------------------

    def _commit(self):
        if self._syncing:
            return
        colour = self.colour()
        if self.config is not None:
            self.config.note_recent(colour)
            self.refresh_lists()
        self.committed.emit(colour)

    def _add_swatch(self):
        if self.config is not None:
            self.config.add_swatch(self.colour())
            self.refresh_lists()

    def _remove_swatch(self, colour):
        if self.config is not None:
            self.config.remove_swatch(colour)
            self.refresh_lists()

    def refresh_lists(self):
        recent = self.config.recent if self.config is not None else []
        saved = self.config.swatches if self.config is not None else []
        for swatches, colours in ((self.recent, recent), (self.saved, saved)):
            for index, swatch in enumerate(swatches):
                swatch.set_colour(colours[index] if index < len(colours) else None)
