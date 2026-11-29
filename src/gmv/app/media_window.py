"""The Media Sessions window: a diagnostic of what the media players on this computer say
they are playing, beside what GMV captures.

Three things are kept apart on screen, because they are different things:

* **Discovered sessions**: every player that reports itself (on Linux, through MPRIS);
* **GMV's media source**: the one session a person selected; it is never chosen or
  switched automatically, even when another player starts playing;
* **What GMV is capturing**: the audio of the capture source, read from the engine as it
  already reports itself. GMV cannot tell which player the sound comes from.

The window only reads. It never controls a player and never changes capture or the
visualizer. Media sessions are followed from the first time the window opens until the
application closes, so closing the window keeps the log.
"""

from datetime import datetime

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QScrollArea,
    QSplitter,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .. import paths
from ..media import open_backend, report
from ..media.model import UNAVAILABLE
from ..media.monitor import LOG_SIZE, MediaMonitor, seconds

REFRESH_MS = 250
# Below this short-term level the capture is taken to be near silence, for the hint only.
QUIET_DBFS = -60.0
STYLE = """
QTreeWidget { color: #c9cfdd; background: #0d1018; border: 1px solid #262b3a;
    alternate-background-color: #11141e; font-size: 12px; }
QTreeWidget::item:selected { background: #262b3a; color: #e8ebf4; }
QHeaderView::section { color: #8089a0; background: #0a0c13; border: none;
    border-bottom: 1px solid #262b3a; padding: 4px 6px; font-size: 11px; }
QSplitter::handle { background: #1c2030; }
QScrollArea, QWidget#details { background: transparent; border: none; }
"""
CAPABILITY_WORDS = {
    "CanPlay": "play",
    "CanPause": "pause",
    "CanSeek": "seek",
    "CanGoNext": "next",
    "CanGoPrevious": "previous",
    "CanControl": "control",
}
DETAILS = (
    ("player", "Player"),
    ("bus", "Bus name"),
    ("source", "GMV's source"),
    ("status", "Status"),
    ("title", "Title"),
    ("artist", "Artist"),
    ("album", "Album"),
    ("track_id", "Track ID"),
    ("length", "Duration"),
    ("estimate", "Position (estimated)"),
    ("reported", "Position (last reported)"),
    ("error", "Last estimate error"),
    ("rate", "Rate"),
    ("capabilities", "Can"),
    ("keys", "Metadata keys"),
    ("metadata_time", "Last metadata update"),
    ("query_time", "Last position query"),
    ("missing", "Not provided"),
    ("evidence", "Track changes seen"),
)


def heading(text):
    return QLabel(text.upper(), objectName="heading")


def value_label():
    label = QLabel(UNAVAILABLE, objectName="value")
    label.setWordWrap(True)
    label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return label


def milliseconds(value):
    """A signed difference in seconds, in milliseconds ("+12 ms"; 0 without a sign)."""
    rounded = round(value * 1000)
    return f"{rounded:+d} ms" if rounded else "0 ms"


def ago(now, then):
    return UNAVAILABLE if then is None else f"{max(0.0, now - then):.1f} s ago"


class MediaSessionsWindow(QWidget):
    """``monitor`` is the ``MediaMonitor`` to show; ``capture`` a function returning what
    GMV is capturing (``SessionController.capture_summary``), or None."""

    def __init__(self, monitor, backend=None, problem="", capture=None, parent=None, style=""):
        super().__init__(parent, Qt.WindowType.Window)
        self.setObjectName("app")
        self.setWindowTitle("Media Sessions — GMV diagnostic")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setStyleSheet(style + STYLE)
        self.monitor, self.backend, self.problem, self.capture = monitor, backend, problem, capture
        self.shared = False  # the backend belongs to the application's media service
        self.shown_version = -1
        self.last_report = None
        self.rows = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(8)
        head = QHBoxLayout()
        head.addWidget(QLabel("Media sessions", objectName="title"))
        self.status = QLabel(objectName="value")
        head.addWidget(self.status, 1)
        self.close_button = QPushButton("Close")
        self.close_button.clicked.connect(self.close)
        head.addWidget(self.close_button)
        layout.addLayout(head)
        note = QLabel(
            "What the media players on this computer say they are playing"
            + (f", read through {backend.name}" if backend else "")
            + ". GMV only reads: it never controls a player. This is separate from the audio "
            "GMV captures, which is everything on the output, whatever plays it."
        )
        note.setWordWrap(True)
        layout.addWidget(note)
        self.problem_label = QLabel(problem, objectName="problem")
        self.problem_label.setWordWrap(True)
        self.problem_label.setVisible(bool(problem))
        layout.addWidget(self.problem_label)
        splitter = QSplitter(Qt.Orientation.Vertical)
        splitter.addWidget(self.build_top())
        splitter.addWidget(self.build_log())
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
        splitter.setSizes([510, 260])
        layout.addWidget(splitter, 1)
        foot = QHBoxLayout()
        self.statistics = QLabel()
        self.statistics.setWordWrap(True)
        foot.addWidget(self.statistics, 1)
        self.export_button = QPushButton("Export report")
        self.export_button.setToolTip(
            "Write a JSON report to a folder on this computer. It names what was playing: "
            "it is never uploaded."
        )
        self.export_button.clicked.connect(self.export)
        self.open_folder = QPushButton("Open reports folder")
        self.open_folder.clicked.connect(self.open_reports)
        foot.addWidget(self.export_button)
        foot.addWidget(self.open_folder)
        layout.addLayout(foot)
        self.exported = QLabel(objectName="value")
        self.exported.setWordWrap(True)
        self.exported.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.exported)
        for event in monitor.events:
            self.add_event(event)
        monitor.listeners.append(self.add_event)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.resize(1180, 860)
        self.refresh()

    # -- building ------------------------------------------------------------------------------

    def build_top(self):
        top = QWidget()
        line = QHBoxLayout(top)
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(16)
        left = QVBoxLayout()
        left.addWidget(heading("Discovered sessions"))
        self.sessions = QTreeWidget()
        self.sessions.setHeaderLabels(
            ("Player", "Status", "Playing now (as the player says)", "Bus name")
        )
        self.sessions.setRootIsDecorated(False)
        self.sessions.setAlternatingRowColors(True)
        self.sessions.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.sessions.header().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.sessions.currentItemChanged.connect(self.viewed)
        self.sessions.setAccessibleName("Discovered media sessions")
        self.sessions.setMinimumHeight(118)  # about four players
        left.addWidget(self.sessions, 1)
        self.ambiguity = QLabel(objectName="problem")
        self.ambiguity.setWordWrap(True)
        left.addWidget(self.ambiguity)
        choose = QHBoxLayout()
        self.use_button = QPushButton("Use as GMV's media source")
        self.use_button.setToolTip(
            "Make the session highlighted above the one GMV follows. GMV never changes this "
            "by itself."
        )
        self.use_button.clicked.connect(self.use_viewed)
        self.clear_button = QPushButton("Clear source")
        self.clear_button.clicked.connect(lambda: self.monitor.select(None))
        choose.addWidget(self.use_button)
        choose.addWidget(self.clear_button)
        choose.addStretch(1)
        left.addLayout(choose)
        self.source = value_label()
        left.addWidget(self.source)
        left.addWidget(heading("What GMV is capturing"))
        capture_form = QFormLayout()
        capture_form.setVerticalSpacing(4)
        self.capture_fields = {}
        for key, title in (("source", "Source"), ("state", "State"), ("level", "Level")):
            self.capture_fields[key] = value_label()
            capture_form.addRow(title, self.capture_fields[key])
        left.addLayout(capture_form)
        self.capture_hint = QLabel()
        self.capture_hint.setWordWrap(True)
        left.addWidget(self.capture_hint)
        # The details scroll, so that the event log below can have room.
        details = QWidget(objectName="details")
        right = QVBoxLayout(details)
        right.setContentsMargins(0, 0, 8, 0)
        self.details_heading = heading("Session details")
        right.addWidget(self.details_heading)
        form = QFormLayout()
        form.setVerticalSpacing(4)
        self.fields = {}
        for key, title in DETAILS:
            self.fields[key] = value_label()
            form.addRow(title, self.fields[key])
        right.addLayout(form)
        right.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidget(details)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        line.addLayout(left, 5)
        line.addWidget(scroll, 4)
        return top

    def build_log(self):
        box = QWidget()
        column = QVBoxLayout(box)
        column.setContentsMargins(0, 0, 0, 0)
        column.addWidget(heading("Event log"))
        self.log = QTreeWidget()
        self.log.setHeaderLabels(("Time", "Player", "Event", "Before", "After", "Evidence", "Note"))
        self.log.setRootIsDecorated(False)
        self.log.setAlternatingRowColors(True)
        self.log.setUniformRowHeights(True)
        self.log.setWordWrap(False)
        self.log.setAccessibleName("Media session event log")
        header = self.log.header()
        for column_index, width in enumerate((92, 150, 190, 200, 200, 74)):
            self.log.setColumnWidth(column_index, width)
        header.setStretchLastSection(True)
        column.addWidget(self.log, 1)
        return box

    # -- the log -------------------------------------------------------------------------------

    def add_event(self, event):
        bar = self.log.verticalScrollBar()
        at_end = bar.value() >= bar.maximum() - 4
        player = self.monitor.players.get(event.player) if event.player else None
        item = QTreeWidgetItem(
            (
                event.wall,
                player.name if player else (event.player or "—"),
                event.title,
                event.before or "",
                event.after or "",
                event.evidence or "",
                event.note,
            )
        )
        for column_index in range(7):
            item.setToolTip(column_index, item.text(column_index))
        self.log.addTopLevelItem(item)
        while self.log.topLevelItemCount() > LOG_SIZE:
            self.log.takeTopLevelItem(0)
        if at_end:
            self.log.scrollToBottom()

    # -- choices ---------------------------------------------------------------------------------

    def viewed(self, current, _previous=None):
        self.monitor.view(current.data(0, Qt.ItemDataRole.UserRole) if current else None)
        self.refresh_details()

    def use_viewed(self):
        item = self.sessions.currentItem()
        if item is not None:
            self.monitor.select(item.data(0, Qt.ItemDataRole.UserRole))
            self.refresh()

    # -- keeping it current ----------------------------------------------------------------------

    def showEvent(self, event):
        super().showEvent(event)
        self.timer.start(REFRESH_MS)
        self.refresh()

    def hideEvent(self, event):
        self.timer.stop()
        super().hideEvent(event)

    def refresh(self):
        if self.monitor.version != self.shown_version:
            self.shown_version = self.monitor.version
            self.refresh_sessions()
        self.refresh_details()
        self.refresh_capture()
        self.refresh_statistics()

    def refresh_sessions(self):
        monitor = self.monitor
        for key, player in monitor.players.items():
            item = self.rows.get(key)
            if item is None:
                item = self.rows[key] = QTreeWidgetItem()
                item.setData(0, Qt.ItemDataRole.UserRole, key)
                self.sessions.addTopLevelItem(item)
            name = player.name + ("  ★ GMV source" if key == monitor.selected else "")
            track = player.track
            texts = (
                name,
                player.status_text(),
                track.label()
                if track is not None and not track.empty
                else ("no current track" if track is not None else UNAVAILABLE),
                key,
            )
            for column_index, value in enumerate(texts):
                item.setText(column_index, value)
                item.setToolTip(column_index, value)
            item.setDisabled(not player.present)
        if self.sessions.currentItem() is None and self.rows:
            wanted = monitor.selected if monitor.selected in self.rows else next(iter(self.rows))
            self.sessions.setCurrentItem(self.rows[wanted])
        self.ambiguity.setText(monitor.ambiguity())
        self.ambiguity.setVisible(bool(self.ambiguity.text()))
        selected = monitor.players.get(monitor.selected)
        if selected is None:
            self.source.setText(
                "GMV's media source: none selected. Highlight a session and choose "
                "“Use as GMV's media source”."
            )
        else:
            self.source.setText(
                f"GMV's media source: {selected.name} ({selected.key}) — {selected.status_text()}. "
                "Chosen by you; GMV does not switch it when another player starts."
            )
        self.use_button.setEnabled(self.sessions.currentItem() is not None)
        self.clear_button.setEnabled(monitor.selected is not None)
        if self.problem:
            text = "Not reading media sessions"
        else:
            present = sum(1 for p in monitor.players.values() if p.present)
            playing = len(monitor.playing())
            text = f"{present} session(s), {playing} playing"
        self.status.setText(text)

    def refresh_details(self):
        monitor, fields = self.monitor, self.fields
        player = monitor.players.get(monitor.viewing)
        if player is None:
            for label in fields.values():
                label.setText(UNAVAILABLE)
            self.details_heading.setText("SESSION DETAILS")
            return
        now = monitor.clock()
        selected = player.key == monitor.selected
        self.details_heading.setText(
            "SESSION DETAILS — GMV'S SOURCE" if selected else "SESSION DETAILS — NOT GMV'S SOURCE"
        )
        track = player.track
        estimate, stale = monitor.estimate(player.key, now)
        values = {
            "player": player.identity or UNAVAILABLE,
            "bus": player.key,
            "source": "yes, selected by you" if selected else "no",
            "status": player.status_text(),
            "title": (track.title if track else None) or UNAVAILABLE,
            "artist": ", ".join(track.artists) if track and track.artists else UNAVAILABLE,
            "album": (track.album if track else None) or UNAVAILABLE,
            "track_id": UNAVAILABLE,
            "length": UNAVAILABLE,
            "estimate": seconds(estimate)
            + (" (stale: no recent position answer)" if stale else ""),
            "reported": (
                f"{seconds(player.last_reported)} (answer {ago(now, player.last_reply)})"
                if player.last_reported is not None
                else UNAVAILABLE
            ),
            "error": UNAVAILABLE if player.last_drift is None else milliseconds(player.last_drift),
            "rate": UNAVAILABLE if player.rate is None else f"{player.rate:g}",
            "capabilities": ", ".join(
                word for key, word in CAPABILITY_WORDS.items() if player.capabilities.get(key)
            )
            or (UNAVAILABLE if not player.capabilities else "nothing"),
            "keys": ", ".join(track.keys) if track and track.keys else UNAVAILABLE,
            "metadata_time": (
                f"{_clock(player.last_metadata[1])} ({ago(now, player.last_metadata[0])})"
                if player.last_metadata
                else UNAVAILABLE
            ),
            "query_time": (
                f"{ago(now, player.last_query)}; {player.replies} of {player.polls} answered"
                if player.last_query is not None
                else "not asked (only GMV's source and the highlighted session are asked)"
            ),
            "missing": ", ".join(sorted(player.missing)) or "nothing",
            "evidence": (
                f"strong {player.evidence.get('strong', 0)}, moderate "
                f"{player.evidence.get('moderate', 0)}, weak {player.evidence.get('weak', 0)}"
            ),
        }
        if track is not None and track.track_id:
            values["track_id"] = track.track_id + (
                f" ({track.track_id_note})" if track.track_id_note else ""
            )
            if not track.track_id_usable:
                values["track_id"] += " — not usable"
        elif track is not None and track.track_id_note:
            values["track_id"] = f"{UNAVAILABLE} ({track.track_id_note})"
        if track is not None and track.length is not None:
            values["length"] = seconds(track.length)
        elif track is not None and track.length_note:
            values["length"] = f"{UNAVAILABLE} ({track.length_note})"
        for key, value in values.items():
            if fields[key].text() != value:
                fields[key].setText(value)

    def refresh_capture(self):
        capture = self.capture() if self.capture else None
        fields = self.capture_fields
        if capture is None:
            for label in fields.values():
                label.setText(UNAVAILABLE)
            self.capture_hint.setText("")
            return
        fields["source"].setText(capture.get("source") or UNAVAILABLE)
        fields["state"].setText(f"{capture.get('state')} — {capture.get('detail')}")
        level = capture.get("level_dbfs")
        fields["level"].setText(
            f"{level:.0f} dBFS (short-term level of the newest analysed frame)"
            if level is not None
            else UNAVAILABLE
        )
        self.capture_hint.setText(self.compare(capture))

    def compare(self, capture):
        """A sentence about whether the selected session and the capture agree. A hint only:
        GMV cannot tell which program a sound comes from."""
        monitor = self.monitor
        selected = monitor.players.get(monitor.selected)
        if not capture.get("live") or capture.get("level_dbfs") is None:
            return "GMV is not capturing live audio now, so nothing can be compared."
        if selected is None:
            return "No media source is selected, so nothing is compared."
        playing = selected.present and selected.status == "Playing"
        quiet = capture["level_dbfs"] < QUIET_DBFS
        if playing and quiet:
            return (
                f"{selected.name} says Playing, but GMV hears near silence: it may be muted, "
                "quiet at that moment, or playing to another output."
            )
        if not playing and not quiet:
            return (
                f"GMV hears sound, but {selected.name} does not say Playing: the sound comes "
                "from something else."
            )
        if playing:
            return (
                f"{selected.name} says Playing and GMV hears sound. That agrees, but does not "
                "prove the sound is from it: GMV captures everything on the output."
            )
        return f"{selected.name} is not playing and GMV hears near silence. That agrees."

    def refresh_statistics(self):
        stats = self.monitor.statistics()
        drift = stats["steady_drift_ms"]
        evidence = self.monitor.evidence_counts()
        self.statistics.setText(
            f"Position queries {stats['position_queries']}, answered {stats['answers']}, "
            f"failed {stats['failures']} · steady estimate error "
            + (
                f"p95 {drift['p95']:.0f} ms, max {stats['max_steady_drift_ms']:.0f} ms"
                if drift
                else "not measured yet"
            )
            + f" · seeks: signalled {stats['seeks_signalled']} ({stats['small_seeks_not_logged']} too small to log), found by query {stats['seeks_found_by_query']}"
            + f" · track-change evidence: strong {evidence['strong']}, moderate {evidence['moderate']}, "
            f"weak {evidence['weak']} · errors {len(self.monitor.errors)}"
        )

    # -- the report --------------------------------------------------------------------------------

    def export(self):
        try:
            built = report.build(
                self.monitor,
                capture=self.capture() if self.capture else None,
                backend_name=self.backend.name if self.backend else None,
                problem=self.problem,
            )
            self.last_report = report.write(built)
            self.exported.setObjectName("value")
            self.exported.setText(
                f"Report written: {self.last_report}. It names what was playing; keep it on "
                "this computer."
            )
        except Exception as exc:
            self.exported.setObjectName("problem")
            self.exported.setText(f"The report could not be written: {exc}")
        self.exported.style().polish(self.exported)

    def open_reports(self):
        folder = paths.media_reports_folder()
        try:
            paths.writable_folder(folder, "media-session reports")
        except RuntimeError as exc:
            self.exported.setText(str(exc))
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))

    def shutdown(self):
        """Stop reading media sessions and let the window go (the application is closing).
        The window is deleted from Qt's event loop rather than left to Python's final
        clean-up, which can delete a window still alive at exit twice."""
        self.timer.stop()
        if self.add_event in self.monitor.listeners:
            self.monitor.listeners.remove(self.add_event)
        if self.backend is not None and not self.shared:
            self.backend.stop()
        self.backend = None
        self.close()
        self.deleteLater()


def _clock(wall):
    return datetime.fromtimestamp(wall).strftime("%H:%M:%S")


def open_media_window(parent=None, style="", capture=None, service=None):
    """The window, reading this system's media sessions from now on. With ``service``
    (``media.service.MediaService``, already started) it shows that one reader, which
    the application shares with the song profiles and stops itself."""
    if service is not None:
        window = MediaSessionsWindow(
            service.monitor, service.backend, service.problem, capture, parent, style
        )
        window.shared = True
        return window
    backend, problem = open_backend()
    monitor = MediaMonitor()
    window = MediaSessionsWindow(monitor, backend, problem, capture, parent, style)
    if backend is not None:
        backend.setParent(window)
        backend.start(monitor)
    return window
