"""The one place game-controller input comes in: a reader on a thread of its own, and a
manager in the interface's thread that turns what it read into actions.

Nothing here touches capture, analysis or drawing. The reader asks the controller library
for the state sixty times a second while a controller is in use, twenty times a second once
it has been left alone for a few seconds, and twice a second while there is none (which is
also how one that appears is found). It passes a state on only when it differs from the
last: a controller nobody is touching wakes nothing in the interface's thread. Measured on a
Steam Deck: 0.17 ms a read, about 1% of one core while in use and a third of that at rest. The manager runs a
timer only while something is held that acts as time passes (a direction, a trigger, the
right stick). Reading never waits for the controller and is never done in the thread that
draws.

``source`` is anything with ``poll()`` returning a ``PadState`` or None and, optionally,
``close()``: ``sdl.SdlPads`` in the application, a stand-in in tests.
"""

import threading
from time import perf_counter

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication

from .mapping import Mapper
from .sdl import AXES, PadState

IN_USE_S, RESTING_S, SEARCHING_S = 1 / 60, 1 / 20, 0.5  # between reads
REST_AFTER_S = 3.0  # nothing changed for this long: the controller is resting
TICK_MS = 16  # the manager's timer while something is held
AXIS_STEPS = 64  # an axis is passed on when it has moved by a 64th of its range


def settled(state):
    """``state`` with its axes rounded, so that a stick's tremor is not a change."""
    if state is None:
        return None
    axes = {name: round(getattr(state, name) * AXIS_STEPS) / AXIS_STEPS for name in AXES}
    return PadState(state.name, state.buttons, **axes)


class Reader(threading.Thread):
    """Reads ``source`` and calls ``deliver(state)`` (from this thread) whenever the state
    has changed, None included. A source that raises is reported once and read again later:
    a controller library in trouble never ends the application."""

    def __init__(self, source, deliver):
        super().__init__(name="gmv-gamepad", daemon=True)
        self.source, self.deliver = source, deliver
        self.stopping = threading.Event()
        self.problem = ""
        self.reads = 0

    def run(self):
        last = object()  # not a state: the first read is always passed on
        changed_at = perf_counter()
        while not self.stopping.is_set():
            try:
                state = settled(self.source.poll())
                self.reads += 1
            except Exception as error:  # noqa: BLE001 - whatever the library did, carry on without it
                state, self.problem = None, f"{type(error).__name__}: {error}"
            if state != last:
                last, changed_at = state, perf_counter()
                self.deliver(state)
            if state is None:
                self.stopping.wait(SEARCHING_S)
            else:
                self.stopping.wait(IN_USE_S if perf_counter() - changed_at < REST_AFTER_S else RESTING_S)
        close = getattr(self.source, "close", None)
        if close is not None:
            try:
                close()
            except Exception:  # noqa: BLE001, S110 - on the way out: nothing to do about it
                pass

    def stop(self):
        self.stopping.set()


class GamepadManager(QObject):
    """Actions from the controller, as a signal. ``start()`` begins reading on the reader's
    thread; tests call ``feed(state, clock)`` instead and nothing is threaded.

    ``action`` carries one tuple from ``mapping`` at a time. Nothing is emitted while
    ``enabled`` is off or the application is not the one in front; when it comes back to the
    front, what is held then counts for nothing until let go.
    """

    action = Signal(object)
    connection_changed = Signal(bool, str)  # a controller is attached, and its name
    arrived = Signal(object)  # reader's thread to this one

    def __init__(self, source=None, parent=None, clock=perf_counter):
        super().__init__(parent)
        self.source, self.clock = source, clock
        self.mapper = Mapper()
        self.enabled = True
        self.state = None
        self.connected, self.name = False, ""
        self.reader = None
        self.front = True
        self.timer = QTimer(self)
        self.timer.setInterval(TICK_MS)
        self.timer.timeout.connect(self.tick)
        self.arrived.connect(self.feed, Qt.ConnectionType.QueuedConnection)
        app = QGuiApplication.instance()
        if app is not None:
            app.applicationStateChanged.connect(self.front_changed)

    @property
    def available(self):
        return self.source is not None and getattr(self.source, "available", True)

    @property
    def problem(self):
        return getattr(self.source, "problem", "") or (self.reader.problem if self.reader else "")

    def start(self):
        if self.reader is None and self.available:
            self.reader = Reader(self.source, self.arrived.emit)
            self.reader.start()

    def stop(self):
        self.timer.stop()
        if self.reader is not None:
            self.reader.stop()
            self.reader.join(2.0)
            self.reader = None

    def set_enabled(self, enabled):
        self.enabled = bool(enabled)
        self.mapper.hold()
        if not self.enabled:
            self.timer.stop()

    def front_changed(self, state):
        front = state == Qt.ApplicationState.ApplicationActive
        if front and not self.front:
            self.mapper.hold()
        self.front = front

    def hold(self):
        """Nothing that is held now counts until it is let go (``Mapper.hold``)."""
        self.mapper.hold()

    def feed(self, state, clock=None):
        """A state from the reader (or a test): note the connection, emit what it means."""
        connected = state is not None
        if connected != self.connected or (connected and state.name != self.name):
            self.connected, self.name = connected, state.name if connected else ""
            self.connection_changed.emit(self.connected, self.name)
        self.state = state
        self.step(self.clock() if clock is None else clock)

    def tick(self):
        self.step(self.clock())

    def step(self, clock):
        actions = self.mapper.update(self.state, clock)
        if not (self.enabled and self.front):
            self.mapper.hold()
            actions = []
        for action in actions:
            self.action.emit(action)
        if self.mapper.wants_time and self.enabled and self.front:
            if not self.timer.isActive():
                self.timer.start()
        else:
            self.timer.stop()
