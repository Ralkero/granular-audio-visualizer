"""The Song Profile window: one playback of a song as a timeline, and its sections.

Three lanes over the same time axis (the position in the track), and a playhead:

* **Detected energy**: what GMV measured while the song played. Stretches it did not hear
  are hatched: they hold no value.
* **Custom sections**: what a person drew. A section's height is its target intensity.
* **Effective energy**: what the picture follows, after sections and influence.

Drag across the timeline to make a section, drag one to move it, drag an edge to resize it;
the panel below sets the selected section exactly. Everything applies at once to the song
that is playing; nothing here stops capture or analysis, and an occurrence that is over can
be looked at and edited without touching the picture.

The window only reads ``profiles.manager.SongProfiles`` and the media monitor and calls
their methods; the rules are in ``profiles.model``.
"""

import math

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QKeySequence, QPainter, QPainterPath, QPen, QShortcut
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFrame,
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

from ..profiles.model import DEFAULT_INTENSITY, MIN_LENGTH_S, TRANSITIONS, blend

PROFILE_STYLE = """
QLabel#song { color: #e8ebf4; font-size: 18px; font-weight: 600; }
QLabel#artist { color: #c9cfdd; font-size: 13px; }
QLabel#fact { color: #c9cfdd; font-size: 12px; }
QLabel#hint { color: #f5c451; font-size: 12px; }
QLabel#lane { color: #8089a0; font-size: 11px; font-weight: 600; letter-spacing: 1px; }
QFrame#panel { background: #0d1018; border: 1px solid #1c2030; border-radius: 8px; }
"""
GUTTER = 132  # room for the lane names, left of the time axis
RULER = 22
EDGE_PX = 7  # how near an edge a press must be to resize
EXTEND_S = 30.0  # room kept after the playhead when the length is unknown
COLOURS = {
    "detected": QColor("#38bdf8"),
    "effective": QColor("#f5c451"),
    "section": QColor("#a78bfa"),
    "playhead": QColor("#f8fafc"),
    "grid": QColor("#1c2030"),
    "text": QColor("#8089a0"),
    "lane": QColor("#0a0c13"),
    "unheard": QColor("#161a26"),
}
TRANSITION_TITLES = {"immediate": "Immediate", "linear": "Linear", "smooth": "Smooth"}


def clock_text(seconds, tenths=True):
    if seconds is None or math.isnan(seconds):
        return "–:––"
    seconds = max(0.0, seconds)
    minutes, rest = divmod(seconds, 60.0)
    return f"{int(minutes)}:{rest:04.1f}" if tenths else f"{int(minutes)}:{int(rest):02d}"


class TimelineView(QWidget):
    """The three lanes. It draws an ``Occurrence`` and edits its ``Profile``."""

    selected = Signal(object)  # a section id or None
    edited = Signal()  # the profile changed by a drag

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(300)
        self.setMouseTracking(True)
        self.occurrence = None
        self.playhead = None  # seconds, or None when this occurrence is not playing
        self.section = None  # the selected section's id
        self._drag = None  # (kind, section id or None, press time, grab offset)
        self._band = None  # (start, end) of a section being drawn

    # -- geometry -------------------------------------------------------------------------------

    def extent(self):
        """Seconds the axis covers: the track's length, or what was heard plus some room."""
        occurrence = self.occurrence
        if occurrence is None:
            return 60.0
        if occurrence.profile.duration:
            return occurrence.profile.duration
        reach = max(
            occurrence.timeline.end,
            self.playhead or 0.0,
            max((s.end for s in occurrence.profile.sections), default=0.0),
        )
        return max(60.0, math.ceil((reach + EXTEND_S) / 30.0) * 30.0)

    def axis(self):
        return GUTTER, max(10, self.width() - GUTTER - 12)

    def x_of(self, seconds):
        left, width = self.axis()
        return left + width * seconds / self.extent()

    def time_at(self, x):
        left, width = self.axis()
        return min(self.extent(), max(0.0, (x - left) / width * self.extent()))

    def lanes(self):
        """(detected, sections, effective) rectangles."""
        left, width = self.axis()
        room = self.height() - RULER - 8
        gap = 10
        each = (room - 2 * gap) / 3.0
        return [QRectF(left, RULER + index * (each + gap), width, each) for index in range(3)]

    def hit(self, x):
        """(kind, section) under a horizontal place: 'start', 'end', 'body' or (None, None)."""
        if self.occurrence is None:
            return None, None
        best = (None, None)
        for section in self.occurrence.profile.sections:
            start, end = self.x_of(section.start), self.x_of(section.end)
            if abs(x - start) <= EDGE_PX:
                return "start", section
            if abs(x - end) <= EDGE_PX:
                return "end", section
            if start < x < end:
                best = ("body", section)
        return best

    # -- the mouse ------------------------------------------------------------------------------

    def mousePressEvent(self, event):
        if self.occurrence is None or event.button() != Qt.MouseButton.LeftButton:
            return
        x = event.position().x()
        if x < GUTTER:
            return
        kind, section = self.hit(x)
        when = self.time_at(x)
        if section is None:
            self._drag = ("new", None, when, 0.0)
            self._band = (when, when)
            self.select(None)
        else:
            self.occurrence.history.mark()
            self._drag = (kind, section.id, when, when - section.start)
            self.select(section.id)
        self.update()

    def mouseMoveEvent(self, event):
        x = event.position().x()
        if self._drag is None:
            kind, _ = self.hit(x) if x >= GUTTER else (None, None)
            self.setCursor(
                Qt.CursorShape.SizeHorCursor
                if kind in ("start", "end")
                else Qt.CursorShape.OpenHandCursor
                if kind == "body"
                else Qt.CursorShape.CrossCursor
                if x >= GUTTER and self.occurrence is not None
                else Qt.CursorShape.ArrowCursor
            )
            return
        kind, section_id, pressed, grab = self._drag
        when, profile = self.time_at(x), self.occurrence.profile
        if kind == "new":
            self._band = (pressed, when)
        elif kind == "body":
            profile.move(section_id, when - grab)
        elif kind == "start":
            profile.resize(section_id, start=when)
        elif kind == "end":
            profile.resize(section_id, end=when)
        if kind != "new":
            self.edited.emit()
        self.update()

    def mouseReleaseEvent(self, event):
        if self._drag is None:
            return
        kind, _, _, _ = self._drag
        self._drag = None
        if kind == "new":
            start, end = sorted(self._band)
            self._band = None
            if end - start >= MIN_LENGTH_S:
                profile = self.occurrence.profile
                self.occurrence.history.mark()
                made = profile.add(start, end, intensity=DEFAULT_INTENSITY)
                if made is None:
                    self.occurrence.history.done.pop()
                else:
                    self.select(made.id)
                    self.edited.emit()
        self.update()

    def select(self, section_id):
        if section_id != self.section:
            self.section = section_id
            self.selected.emit(section_id)
            self.update()

    # -- drawing --------------------------------------------------------------------------------

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        lanes = self.lanes()
        names = ("DETECTED ENERGY", "CUSTOM SECTIONS", "EFFECTIVE ENERGY")
        font = painter.font()
        font.setPixelSize(11)
        painter.setFont(font)
        for lane, name in zip(lanes, names, strict=True):
            painter.fillRect(lane, COLOURS["lane"])
            painter.setPen(COLOURS["text"])
            painter.drawText(
                QRectF(0, lane.top(), GUTTER - 12, lane.height()),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                name,
            )
        occurrence = self.occurrence
        if occurrence is None:
            painter.setPen(COLOURS["text"])
            painter.drawText(lanes[1], Qt.AlignmentFlag.AlignCenter, "No song to show yet")
            painter.end()
            return
        self._ruler(painter, lanes)
        timeline, profile = occurrence.timeline, occurrence.profile
        # What was not heard: hatched, in the two lanes that show measurements.
        heard = timeline.ranges()
        for lane in (lanes[0], lanes[2]):
            painter.fillRect(lane, QBrush(COLOURS["unheard"], Qt.BrushStyle.BDiagPattern))
            for start, end in heard:
                left, right = self.x_of(start), self.x_of(min(end, self.extent()))
                painter.fillRect(QRectF(left, lane.top(), right - left, lane.height()), COLOURS["lane"])
        self._curve(painter, lanes[0], timeline, None, COLOURS["detected"])
        self._curve(painter, lanes[2], timeline, profile, COLOURS["effective"])
        self._sections(painter, lanes[1], profile)
        if self._band is not None:
            start, end = sorted(self._band)
            band = QRectF(self.x_of(start), lanes[1].top(), self.x_of(end) - self.x_of(start), lanes[1].height())
            painter.fillRect(band, QColor(167, 139, 250, 70))
        if self.playhead is not None:
            x = self.x_of(min(self.playhead, self.extent()))
            painter.setPen(QPen(COLOURS["playhead"], 1.5))
            painter.drawLine(QPointF(x, RULER - 4), QPointF(x, lanes[2].bottom()))
        painter.end()

    def _ruler(self, painter, lanes):
        extent = self.extent()
        step = next(s for s in (5, 10, 15, 30, 60, 120, 300, 600, 1800) if extent / s <= 14)
        painter.setPen(COLOURS["text"])
        mark = 0.0
        while mark <= extent + 1e-6:
            x = self.x_of(mark)
            painter.setPen(QPen(COLOURS["grid"], 1))
            painter.drawLine(QPointF(x, RULER), QPointF(x, lanes[2].bottom()))
            painter.setPen(COLOURS["text"])
            painter.drawText(QPointF(x + 3, RULER - 7), clock_text(mark, tenths=False))
            mark += step

    def _curve(self, painter, lane, timeline, profile, colour):
        """The detected energy, or with ``profile`` the effective energy, where heard."""
        values, rate = timeline.values, timeline.rate
        if not values:
            return
        # One point per pixel column at most, however long the song is.
        per = max(1, int(len(values) / max(1.0, lane.width())))
        path, drawing = QPainterPath(), False
        for index in range(0, len(values), per):
            value = values[index]
            if math.isnan(value):
                drawing = False
                continue
            position = (index + 0.5) / rate
            if profile is not None:
                custom, weight = profile.target(position)
                value = blend(value, custom, weight, profile.influence)
            point = QPointF(self.x_of(position), lane.bottom() - 2 - value * (lane.height() - 4))
            if drawing:
                path.lineTo(point)
            else:
                path.moveTo(point)
                drawing = True
        painter.setPen(QPen(colour, 1.6))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(path)

    def _sections(self, painter, lane, profile):
        for section in profile.sections:
            left, right = self.x_of(section.start), self.x_of(section.end)
            chosen = section.id == self.section
            automatic = section.intensity is None
            level = 0.5 if automatic else section.intensity
            top = lane.bottom() - 2 - level * (lane.height() - 4)
            box = QRectF(left, lane.top(), right - left, lane.height())
            fill = QRectF(left, top, right - left, lane.bottom() - top)
            colour = QColor(COLOURS["section"])
            colour.setAlpha(40)
            painter.fillRect(box, colour)
            if not automatic:
                colour.setAlpha(150 if chosen else 105)
                painter.fillRect(fill, colour)
            pen = QPen(QColor("#ffffff") if chosen else COLOURS["section"], 2 if chosen else 1)
            if automatic:
                pen.setStyle(Qt.PenStyle.DashLine)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(box.adjusted(0.5, 0.5, -0.5, -0.5))
            text = "auto" if automatic else f"{round(section.intensity * 100)}%"
            if section.label:
                text = f"{section.label} · {text}"
            painter.setPen(QColor("#ffffff"))
            painter.drawText(
                box.adjusted(5, 3, -5, -3),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop,
                painter.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, int(box.width() - 10)),
            )


class SongProfileWindow(QWidget):
    """``profiles`` is the application's ``SongProfiles``; ``service`` its media service
    (for the list of players and the selection)."""

    def __init__(self, profiles, service, parent=None, style=""):
        super().__init__(parent, Qt.WindowType.Window)
        self.setObjectName("app")
        self.setWindowTitle("Song Profile — GMV")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setStyleSheet(style + PROFILE_STYLE)
        self.profiles, self.service, self.monitor = profiles, service, service.monitor
        self.viewed = None  # the occurrence shown
        self.follow = True  # show whatever is playing
        self._filling = False
        self._seen = (-1, -1, None)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 14, 18, 14)
        layout.setSpacing(10)

        # The song.
        self.song = QLabel(objectName="song")
        self.artist = QLabel(objectName="artist")
        self.facts = QLabel(objectName="fact")
        self.hint = QLabel(objectName="hint")
        self.hint.setWordWrap(True)
        head = QVBoxLayout()
        head.setSpacing(2)
        for label in (self.song, self.artist, self.facts, self.hint):
            head.addWidget(label)
        # The source and the occurrences.
        self.sources = QComboBox()
        self.sources.setMinimumWidth(220)
        self.sources.setToolTip(
            "The player GMV follows. GMV never chooses or switches it by itself; the same "
            "choice as in the Media sessions diagnostic."
        )
        self.sources.activated.connect(self.choose_source)
        self.occurrences = QComboBox()
        self.occurrences.setMinimumWidth(320)
        self.occurrences.setToolTip(
            "Every playback GMV followed since it started. Editing one that is over does not "
            "change the picture of the song playing now."
        )
        self.occurrences.activated.connect(self.choose_occurrence)
        self.new_button = QPushButton("New occurrence")
        self.new_button.setToolTip(
            "Start a new playback of this song by hand: for a replay the player did not "
            "announce. The one so far is kept."
        )
        self.new_button.clicked.connect(self.new_occurrence)
        pick = QGridLayout()
        pick.addWidget(QLabel("Media source"), 0, 0)
        pick.addWidget(self.sources, 0, 1)
        pick.addWidget(QLabel("Playback"), 1, 0)
        pick.addWidget(self.occurrences, 1, 1)
        pick.addWidget(self.new_button, 1, 2)
        top = QHBoxLayout()
        top.addLayout(head, 1)
        top.addLayout(pick)
        layout.addLayout(top)

        self.timeline = TimelineView()
        self.timeline.selected.connect(self.show_section)
        self.timeline.edited.connect(self.show_section)
        layout.addWidget(self.timeline, 1)

        # The selected section.
        panel = QFrame(objectName="panel")
        grid = QGridLayout(panel)
        grid.setContentsMargins(14, 10, 14, 10)
        grid.setHorizontalSpacing(10)
        self.section_title = QLabel("Drag across the timeline to make a section", objectName="fact")
        self.label = QLineEdit()
        self.label.setPlaceholderText("Label (optional): bridge, chorus, …")
        self.label.editingFinished.connect(self.set_label)
        self.intensity = QSlider(Qt.Orientation.Horizontal)
        self.intensity.setRange(0, 100)
        self.intensity_box = QSpinBox()
        self.intensity_box.setRange(0, 100)
        self.intensity_box.setSuffix(" %")
        self.intensity.sliderPressed.connect(self.mark)
        self.intensity.valueChanged.connect(self.set_intensity)
        self.intensity_box.valueChanged.connect(self.intensity.setValue)
        self.automatic = QPushButton("Reset to automatic")
        self.automatic.setToolTip("Keep the section's place and label, but follow the detected energy in it.")
        self.automatic.clicked.connect(self.reset_section)
        self.transition = QComboBox()
        for key in TRANSITIONS:
            self.transition.addItem(TRANSITION_TITLES[key], key)
        self.transition.setToolTip(
            "How the picture enters and leaves the section: at once, in a straight line, or "
            "eased at both ends."
        )
        self.transition.activated.connect(self.set_transition)
        self.transition_s = QDoubleSpinBox()
        self.transition_s.setRange(0.1, 30.0)
        self.transition_s.setSingleStep(0.5)
        self.transition_s.setSuffix(" s")
        self.transition_s.setToolTip("How long the transition takes at each end.")
        self.transition_s.editingFinished.connect(self.set_transition)
        self.start, self.end = QDoubleSpinBox(), QDoubleSpinBox()
        for box in (self.start, self.end):
            box.setDecimals(1)
            box.setSingleStep(0.5)
            box.setRange(0.0, 86400.0)
            box.setSuffix(" s")
            box.editingFinished.connect(self.set_bounds)
        self.delete = QPushButton("Delete")
        self.split = QPushButton("Split at playhead")
        self.merge = QPushButton("Merge with next")
        self.delete.clicked.connect(self.delete_section)
        self.split.clicked.connect(self.split_section)
        self.merge.clicked.connect(self.merge_section)
        grid.addWidget(self.section_title, 0, 0, 1, 8)
        grid.addWidget(QLabel("Label"), 1, 0)
        grid.addWidget(self.label, 1, 1, 1, 3)
        grid.addWidget(QLabel("Start"), 1, 4)
        grid.addWidget(self.start, 1, 5)
        grid.addWidget(QLabel("End"), 1, 6)
        grid.addWidget(self.end, 1, 7)
        grid.addWidget(QLabel("Intensity"), 2, 0)
        grid.addWidget(self.intensity, 2, 1, 1, 2)
        grid.addWidget(self.intensity_box, 2, 3)
        grid.addWidget(QLabel("Transition"), 2, 4)
        grid.addWidget(self.transition, 2, 5)
        grid.addWidget(self.transition_s, 2, 6, 1, 2)
        actions = QHBoxLayout()
        for button in (self.automatic, self.split, self.merge, self.delete):
            actions.addWidget(button)
        actions.addStretch(1)
        grid.addLayout(actions, 3, 0, 1, 8)
        grid.setColumnStretch(1, 1)
        layout.addWidget(panel)
        self.section_widgets = (
            self.label, self.intensity, self.intensity_box, self.automatic, self.transition,
            self.transition_s, self.start, self.end, self.delete, self.split, self.merge,
        )  # fmt: skip

        # The whole profile.
        self.influence = QSlider(Qt.Orientation.Horizontal)
        self.influence.setRange(0, 100)
        self.influence.setValue(100)
        self.influence.setToolTip(
            "How far the picture follows the sections: 0% is the automatic picture, 100% the "
            "sections' own intensities."
        )
        self.influence.sliderPressed.connect(self.mark)
        self.influence.valueChanged.connect(self.set_influence)
        self.influence_text = QLabel("100%", objectName="fact")
        self.enabled = QCheckBox("Apply profiles to the picture")
        self.enabled.setChecked(profiles.enabled)
        self.enabled.setToolTip("Off: profiles are kept and can be edited, and the picture stays automatic.")
        self.enabled.toggled.connect(self.set_enabled)
        self.undo_button, self.redo_button = QPushButton("Undo"), QPushButton("Redo")
        self.undo_button.clicked.connect(self.undo)
        self.redo_button.clicked.connect(self.redo)
        QShortcut(QKeySequence.StandardKey.Undo, self, self.undo)
        QShortcut(QKeySequence.StandardKey.Redo, self, self.redo)
        QShortcut(QKeySequence(Qt.Key.Key_Delete), self, self.delete_section)
        self.now = QLabel(objectName="fact")
        foot = QHBoxLayout()
        foot.addWidget(QLabel("Profile influence"))
        foot.addWidget(self.influence, 1)
        foot.addWidget(self.influence_text)
        foot.addSpacing(14)
        foot.addWidget(self.enabled)
        foot.addSpacing(14)
        foot.addWidget(self.undo_button)
        foot.addWidget(self.redo_button)
        layout.addLayout(foot)
        layout.addWidget(self.now)
        self.resize(1180, 720)

        self.timer = QTimer(self)
        self.timer.setInterval(100)  # ten times a second is plenty for a playhead
        self.timer.timeout.connect(self.refresh)
        self.show_section()
        self.refresh()

    # -- showing --------------------------------------------------------------------------------

    def showEvent(self, event):
        self.service.start(self.parent())
        self.refresh()
        self.timer.start()
        super().showEvent(event)

    def hideEvent(self, event):
        self.timer.stop()
        super().hideEvent(event)

    def shutdown(self):
        """The application is closing."""
        self.timer.stop()
        self.close()
        self.deleteLater()

    @property
    def profile(self):
        return None if self.viewed is None else self.viewed.profile

    @property
    def section(self):
        profile = self.profile
        return None if profile is None else profile.get(self.timeline.section)

    def refresh(self):
        """Ten times a second while shown: what plays, where, and whatever changed."""
        profiles, monitor = self.profiles, self.monitor
        key = (profiles.version, monitor.version, monitor.selected)
        if key != self._seen:
            self._seen = key
            self._lists()
        if self.follow and profiles.current is not None and self.viewed is not profiles.current:
            self.view(profiles.current)
        elif self.viewed is None and profiles.occurrences:
            self.view(profiles.occurrences[-1])
        live = self.viewed is not None and self.viewed is profiles.current
        position = None
        if live and monitor.selected:
            position = monitor.estimate(monitor.selected)[0]
        self.timeline.playhead = position
        self._header(position)
        self.split.setEnabled(self.section is not None and position is not None)
        self.timeline.update()

    def _lists(self):
        monitor, profiles = self.monitor, self.profiles
        self.sources.blockSignals(True)
        self.sources.clear()
        self.sources.addItem("None selected", None)
        for player in monitor.players.values():
            state = player.status_text()
            self.sources.addItem(f"{player.name} — {state}", player.key)
        self.sources.setCurrentIndex(max(0, self.sources.findData(monitor.selected)))
        self.sources.blockSignals(False)
        self.occurrences.blockSignals(True)
        self.occurrences.clear()
        for occurrence in reversed(profiles.occurrences):
            state = "playing now" if occurrence is profiles.current else "over"
            if occurrence is profiles.current and occurrence.interrupted:
                state = "player closed"
            self.occurrences.addItem(f"#{occurrence.id}  {occurrence.track.label()}  ({state})", occurrence.id)
        if self.viewed is not None:
            self.occurrences.setCurrentIndex(max(0, self.occurrences.findData(self.viewed.id)))
        self.occurrences.blockSignals(False)
        self.new_button.setEnabled(profiles.source is not None and profiles.source.track is not None)

    def _header(self, position):
        occurrence, monitor = self.viewed, self.monitor
        hint = ""
        if occurrence is None:
            self.song.setText("No song yet")
            if self.service.problem:
                self.artist.setText(self.service.problem)
            elif monitor.selected is None:
                self.artist.setText(
                    "Choose the player GMV should follow under Media source, then play a song."
                )
            else:
                self.artist.setText("The selected player has no current track.")
            self.facts.setText("")
            self.hint.setText("")
            self.now.setText("")
            return
        track = occurrence.track
        self.song.setText(track.title or "Title unavailable")
        self.artist.setText(
            " · ".join(part for part in (", ".join(track.artists) or "Artist unavailable", track.album) if part)
        )
        length = clock_text(track.length, tenths=False) if track.length else "length unknown"
        live = occurrence is self.profiles.current
        player = monitor.players.get(occurrence.player)
        status = "over" if not live else (player.status_text() if player else "unavailable")
        where = clock_text(position) if position is not None else clock_text(occurrence.position)
        self.facts.setText(
            f"{where} / {length}   ·   {status}   ·   {occurrence.player_name}   ·   "
            f"heard {clock_text(occurrence.timeline.observed_s, tenths=False)}"
        )
        if occurrence.partial:
            hint = f"GMV came in at {clock_text(occurrence.start_offset, tenths=False)}: what came before was not heard."
        if live and occurrence.possible_replay:
            hint = (
                "The position returned to the start without the player announcing a new track. "
                "If the song is playing again, click New occurrence."
            )
        if live and occurrence.interrupted:
            hint = "The player closed. This playback is kept and continues if it returns with the same song."
        if not live:
            hint = "This playback is over. Editing it does not change the picture of the song playing now."
        self.hint.setText(hint)
        last = self.profiles.last if live else None
        if last is None:
            self.now.setText("")
        else:
            _, detected, custom, weight, effective = last
            custom_text = "none" if custom is None else f"{custom * 100:.0f}% (weight {weight * 100:.0f}%)"
            self.now.setText(
                f"Now — detected {detected * 100:.0f}%   ·   custom {custom_text}   ·   "
                f"effective {effective * 100:.0f}%"
            )

    def view(self, occurrence):
        self.viewed = occurrence
        self.timeline.occurrence = occurrence
        self.timeline.select(None)
        self._seen = (-1, -1, None)
        self.show_section()
        self._filling = True
        self.influence.setValue(round(occurrence.profile.influence * 100) if occurrence else 100)
        self._filling = False

    def show_section(self, _id=None):
        """The panel, from the selected section."""
        section = self.section
        self._filling = True
        for widget in self.section_widgets:
            widget.setEnabled(section is not None)
        history = None if self.viewed is None else self.viewed.history
        self.undo_button.setEnabled(bool(history and history.done))
        self.redo_button.setEnabled(bool(history and history.undone))
        if section is None:
            self.section_title.setText(
                "Drag across the timeline to make a section; click one to select it."
                if self.viewed is not None
                else "No song to edit yet."
            )
        else:
            self.section_title.setText(
                f"Section {clock_text(section.start)} – {clock_text(section.end)}  "
                f"({section.length:.1f} s)"
                + ("  ·  automatic" if section.intensity is None else "")
            )
            if not self.label.hasFocus():
                self.label.setText(section.label)
            value = DEFAULT_INTENSITY if section.intensity is None else section.intensity
            self.intensity.setValue(round(value * 100))
            self.intensity_box.setValue(round(value * 100))
            self.transition.setCurrentIndex(self.transition.findData(section.transition))
            self.transition_s.setValue(section.transition_s)
            self.transition_s.setEnabled(section.transition != "immediate")
            if not self.start.hasFocus():
                self.start.setValue(section.start)
            if not self.end.hasFocus():
                self.end.setValue(section.end)
            after = self.profile.neighbours(section.id)[1]
            self.merge.setEnabled(after is not None)
        self._filling = False
        self.influence_text.setText(f"{self.influence.value()}%")
        self.timeline.update()

    # -- what a person does ---------------------------------------------------------------------

    def mark(self):
        if self.viewed is not None:
            self.viewed.history.mark()

    def _change(self, action, mark=True):
        """Run one change on the selected section, with an undo step."""
        section = self.section
        if section is None or self._filling:
            return None
        if mark:
            self.mark()
        result = action(self.profile, section)
        self.show_section()
        return result

    def choose_source(self, _index=None):
        self.monitor.select(self.sources.currentData())
        self.follow = True

    def choose_occurrence(self, _index=None):
        chosen = next(
            (o for o in self.profiles.occurrences if o.id == self.occurrences.currentData()), None
        )
        if chosen is not None:
            self.follow = chosen is self.profiles.current
            self.view(chosen)
            self.refresh()

    def new_occurrence(self):
        if self.profiles.new_occurrence() is not None:
            self.follow = True
            self.refresh()

    def set_label(self):
        text = self.label.text()
        if self.section is not None and text.strip() != self.section.label:
            self._change(lambda profile, section: profile.set(section.id, label=text))

    def set_intensity(self, value):
        self.intensity_box.blockSignals(True)
        self.intensity_box.setValue(value)
        self.intensity_box.blockSignals(False)
        dragging = self.intensity.isSliderDown()
        self._change(lambda profile, section: profile.set(section.id, intensity=value / 100.0), mark=not dragging)

    def reset_section(self):
        self._change(lambda profile, section: profile.set(section.id, intensity=None))

    def set_transition(self, _index=None):
        kind, seconds = self.transition.currentData(), self.transition_s.value()
        section = self.section
        if section is not None and (kind, seconds) != (section.transition, section.transition_s):
            self._change(lambda profile, s: profile.set(s.id, transition=kind, transition_s=seconds))

    def set_bounds(self):
        section = self.section
        if section is None:
            return
        start, end = self.start.value(), self.end.value()
        if abs(start - section.start) > 0.04 or abs(end - section.end) > 0.04:
            self._change(lambda profile, s: profile.resize(s.id, start=start, end=end))
            self.start.setValue(self.section.start)
            self.end.setValue(self.section.end)

    def delete_section(self):
        if self._change(lambda profile, section: profile.remove(section.id)):
            self.timeline.select(None)
            self.show_section()

    def split_section(self):
        position = self.timeline.playhead
        if position is None or self.section is None:
            return
        self.mark()
        if self.profile.split(self.section.id, position) is None:
            self.viewed.history.done.pop()  # too near an edge: nothing happened
        self.show_section()

    def merge_section(self):
        if self.section is None:
            return
        self.mark()
        if self.profile.merge(self.section.id) is None:
            self.viewed.history.done.pop()  # not adjacent: nothing happened
        self.show_section()

    def set_influence(self, value):
        self.influence_text.setText(f"{value}%")
        if self.profile is not None and not self._filling:
            if not self.influence.isSliderDown():
                self.mark()
            self.profile.set_influence(value / 100.0)
            self.timeline.update()

    def set_enabled(self, on):
        self.profiles.enabled = bool(on)

    def undo(self):
        if self.viewed is not None and self.viewed.history.undo():
            self._after_history()

    def redo(self):
        if self.viewed is not None and self.viewed.history.redo():
            self._after_history()

    def _after_history(self):
        if self.section is None:
            self.timeline.select(None)
        self._filling = True
        self.influence.setValue(round(self.profile.influence * 100))
        self._filling = False
        self.show_section()
