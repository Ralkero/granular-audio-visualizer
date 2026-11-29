"""MPRIS media sessions on Linux, read over the D-Bus session bus with Qt's own D-Bus module.

Every player that owns a name ``org.mpris.MediaPlayer2.*`` is followed: Spotify, browsers,
music and video players. For each one it reads, once when the player appears, both MPRIS
interfaces' properties (``GetAll``), and from then on listens to ``PropertiesChanged`` and
``Seeked``. Players appearing and disappearing are seen through the bus's
``NameOwnerChanged``. ``Position`` does not notify, so the position of the player GMV
follows (and of the one on screen) is asked for about once a second; the monitor estimates
it in between. Every call is asynchronous: nothing here waits for a player, so a player
that hangs cannot hold up the window, and none of it is near the audio capture.

Nothing is ever sent to a player but property reads: no Play, Pause, Seek or volume.

PySide6 cannot read a D-Bus dictionary (``a{sv}``: the property dictionaries and the
``Metadata`` inside them): it hands over an opaque ``QDBusArgument`` whose reading functions
it binds wrongly. Qt itself can, when a slot asks for a ``QVariantMap``. ``Decoder`` uses
that: it sends the opaque value over a private, in-process D-Bus connection (a socket in
the user's runtime folder, between two ends of this process; nothing on the session bus)
to a slot typed ``QVariantMap`` and gets a Python dictionary back. A round trip takes
under a millisecond.

Values from players are never given to a slot typed with D-Bus types: when the types
differ from what such a slot expects, Qt ends the whole process. Every answer and signal is
taken as a whole message and its values are checked here; only values already checked to
be dictionaries go to the decoder's typed slot.
"""

import os
import shutil
import tempfile
import time
from collections import deque
from itertools import count

import shiboken6
from PySide6.QtCore import QObject, QTimer, Slot
from PySide6.QtDBus import (
    QDBusArgument,
    QDBusConnection,
    QDBusMessage,
    QDBusObjectPath,
    QDBusServer,
    QDBusVariant,
)

from .model import Track

PREFIX = "org.mpris.MediaPlayer2."
PATH = "/org/mpris/MediaPlayer2"
ROOT = "org.mpris.MediaPlayer2"
PLAYER = "org.mpris.MediaPlayer2.Player"
PROPERTIES = "org.freedesktop.DBus.Properties"
BUS_SERVICE, BUS_PATH, BUS_INTERFACE = (
    "org.freedesktop.DBus",
    "/org/freedesktop/DBus",
    "org.freedesktop.DBus",
)
NO_TRACK = "/org/mpris/MediaPlayer2/TrackList/NoTrack"
# Lengths at or above this are not lengths: browsers send the largest 64-bit value for a
# live stream.
NOT_A_LENGTH_US = 2**62
CAPABILITIES = ("CanControl", "CanPlay", "CanPause", "CanSeek", "CanGoNext", "CanGoPrevious")
EXPECTED = ("PlaybackStatus", "Metadata", "Position", "Rate", *CAPABILITIES)
NAME = "MPRIS over the D-Bus session bus (QtDBus)"
DECODER_PATH, DECODER_INTERFACE, DECODER_SIGNAL = "/gmv/decoder", "org.gmv.MediaDecoder", "Read"
TIMEOUT_MS = 2000
POLL_S = 1.0
# After this many failed position queries in a row a player is asked only every tenth time.
FAILURES_BEFORE_BACKOFF = 3
_names = count(1)


# -- what MPRIS values mean ----------------------------------------------------------------------


def value_type(value):
    """The type of a value as it arrived, in words (for the report)."""
    if isinstance(value, QDBusObjectPath):
        return "object path"
    if isinstance(value, QDBusArgument):
        return f"unreadable D-Bus value ({value.currentSignature()})"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "double"
    if isinstance(value, str):
        return "string"
    if isinstance(value, (list, tuple)):
        return "list of strings" if all(isinstance(v, str) for v in value) else "list"
    if isinstance(value, dict):
        return "dictionary"
    return type(value).__name__


def text(value):
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def texts(value):
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, (list, tuple)):
        return ()
    return tuple(t for t in (text(v) for v in value) if t)


def track_id(value):
    """(identifier or None, usable, note) for ``mpris:trackid``."""
    if isinstance(value, QDBusObjectPath):
        path = value.path()
        if not path or path == "/":
            return None, False, "empty"
        if path == NO_TRACK:
            return path, False, "the MPRIS 'no track' marker"
        return path, True, ""
    if isinstance(value, str) and value.strip():
        value = value.strip()
        if value == NO_TRACK:
            return value, False, "the MPRIS 'no track' marker"
        return value, True, "sent as a string; the MPRIS specification asks for an object path"
    if value is None:
        return None, False, ""
    return None, False, f"of an unexpected type ({value_type(value)})"


def length(value):
    """(seconds or None, note) for ``mpris:length`` in microseconds."""
    if value is None:
        return None, ""
    if isinstance(value, bool) or not isinstance(value, int):
        return None, f"of an unexpected type ({value_type(value)})"
    if value >= NOT_A_LENGTH_US:
        return None, "the largest possible value: no real length (a live stream?)"
    if value <= 0:
        return None, "zero or negative"
    return value / 1e6, ""


def track_from_metadata(metadata):
    """The ``Track`` an MPRIS ``Metadata`` dictionary describes. Missing, empty and
    unreadable values are left out (they read "unavailable"), never guessed."""
    if not isinstance(metadata, dict):
        return Track(unsupported=("Metadata",))
    identifier, usable, note = track_id(metadata.get("mpris:trackid"))
    seconds, length_note = length(metadata.get("mpris:length"))
    return Track(
        title=text(metadata.get("xesam:title")),
        artists=texts(metadata.get("xesam:artist")),
        album=text(metadata.get("xesam:album")),
        track_id=identifier,
        track_id_usable=usable,
        track_id_note=note,
        length=seconds,
        length_note=length_note,
        url=text(metadata.get("xesam:url")),
        keys=tuple(sorted(metadata)),
        types=tuple(sorted((key, value_type(value)) for key, value in metadata.items())),
        unsupported=tuple(sorted(k for k, v in metadata.items() if isinstance(v, QDBusArgument))),
    )


def player_values(properties, complete):
    """What the monitor takes from the Player interface's properties. ``complete`` says
    whether this is a full reading (``GetAll``), in which a missing property is
    unsupported, or a change notification, which only names what changed."""
    values = {}
    status = properties.get("PlaybackStatus")
    if "PlaybackStatus" in properties:
        values["status"] = text(status)
    if "Metadata" in properties:
        values["track"] = track_from_metadata(properties["Metadata"])
    rate = properties.get("Rate")
    if isinstance(rate, (int, float)) and not isinstance(rate, bool) and rate > 0:
        values["rate"] = float(rate)
    position = properties.get("Position")
    if isinstance(position, int) and not isinstance(position, bool) and "Position" in properties:
        values["position"] = position / 1e6
    capabilities = {k: properties[k] for k in CAPABILITIES if isinstance(properties.get(k), bool)}
    if capabilities:
        values["capabilities"] = capabilities
    if complete:
        values["missing"] = tuple(k for k in EXPECTED if k not in properties)
    return values


def session_connection(environ=None):
    """(connection, problem): the D-Bus session bus, or None and a sentence.

    ``GMV_MEDIA_BUS`` changes which bus: ``off`` switches media sessions off (the tests do,
    so that none reads the machine's real players), and a D-Bus address names a bus to use
    instead of the session bus."""
    environ = os.environ if environ is None else environ
    chosen = environ.get("GMV_MEDIA_BUS", "").strip()
    if chosen.lower() == "off":
        return None, "Media sessions are switched off (GMV_MEDIA_BUS=off)."
    if chosen:
        connection = QDBusConnection.connectToBus(chosen, f"gmv-media-bus-{next(_names)}")
    else:
        connection = QDBusConnection.sessionBus()
    if not connection.isConnected():
        reason = connection.lastError().message() or "no session bus address is known"
        return None, f"Cannot reach the D-Bus session bus: {reason}."
    return connection, ""


# -- calls ---------------------------------------------------------------------------------------
#
# Two rules keep Qt's D-Bus thread from ever running Python code, which would take Python's
# interpreter lock on that thread (seen here as a crash in the garbage collector, and liable
# to freeze the window):
#
# * nothing is exported to D-Bus from Python (Qt consults an exported object from its D-Bus
#   thread for every call to it); the decoder uses a signal, not a method;
# * a Python object that receives D-Bus signals is deleted, on this thread, before its
#   connection can close (Qt tells a still-connected receiver, from its D-Bus thread, when
#   the connection goes). ``Receiver`` and ``destroy`` do that.
#
# And every answer and signal from a player is taken as a whole message and its values are
# checked here: a slot typed with D-Bus types is never offered to a player, because when a
# player sends a type such a slot does not expect, Qt ends the whole process.


def plain(value):
    """A value with its D-Bus variant wrappers taken off."""
    while isinstance(value, QDBusVariant):
        value = value.variant()
    return value


def is_dictionary(value):
    """Whether ``value`` is a D-Bus ``a{sv}`` dictionary that PySide6 left unread."""
    return isinstance(value, QDBusArgument) and value.currentSignature() == "a{sv}"


def destroy(item):
    """Delete a Qt object now, on this thread (see the rules above). One that is busy
    delivering a message is deleted as soon as it returns."""
    if item is None or not shiboken6.isValid(item):
        return
    if getattr(item, "busy", 0):
        item.doomed = True
        return
    shiboken6.delete(item)


class Reply(QObject):
    """One asynchronous call's answer, handed to Python functions: ``done(arguments)`` with
    the reply's values as a list, or ``failed(error name, message)``. Qt holds only a weak
    pointer to it, so it may outlive or predecease its connection."""

    def __init__(self, owner, done, failed):
        super().__init__()
        self.owner, self.done, self.failed = owner, done, failed
        owner.replies.add(self)

    def finish(self, function, *arguments):
        self.owner.replies.discard(self)
        self.deleteLater()
        if function is not None:
            function(*arguments)

    @Slot("QDBusMessage")
    def message(self, message):
        self.finish(self.done, list(message.arguments()))

    @Slot("QDBusError", "QDBusMessage")
    def error(self, error, _message):
        self.finish(self.failed, error.name(), error.message())


def call(owner, connection, message, done, failed=None, timeout=TIMEOUT_MS):
    """Send ``message`` without waiting; ``done(arguments)`` or ``failed(name, message)``
    follows on this thread. ``owner`` keeps the reply objects alive (``owner.replies``)."""
    reply = Reply(owner, done, failed)
    sent = connection.callWithCallback(
        message, reply, "1message(QDBusMessage)", "1error(QDBusError,QDBusMessage)", timeout
    )
    if not sent:
        error = connection.lastError()
        reply.finish(failed, error.name() or "not sent", error.message() or "the call was not sent")
    return sent


class Receiver(QObject):
    """Receives one D-Bus signal as a whole message and hands it to ``function``. ``close``
    disconnects it and deletes it; it must be closed before its connection is."""

    def __init__(
        self, connection, service, path, interface, name, function, slot="1deliver(QDBusMessage)"
    ):
        super().__init__()
        self.connection, self.function = connection, function
        self.hook = (service, path, interface, name, self, slot)
        self.busy, self.doomed = 0, False
        self.connected = connection.connect(*self.hook)

    def run(self, *arguments):
        if self.function is None:
            return
        self.busy += 1
        try:
            self.function(*arguments)
        finally:
            self.busy -= 1
            if self.doomed and not self.busy:
                self.deleteLater()

    @Slot("QDBusMessage")
    def deliver(self, message):
        self.run(message)

    @Slot(int, "QVariantMap")
    def decoded(self, number, value):
        self.run(number, value)

    def close(self):
        if self.function is None:
            return
        self.function = None
        if self.connected:
            self.connection.disconnect(*self.hook)
        destroy(self)


class Decoder(QObject):
    """Reads the D-Bus dictionaries PySide6 cannot (see the module's description).

    The dictionary goes out as a signal on a private peer-to-peer connection between two
    ends of this process and comes back to a slot typed ``(int, QVariantMap)``, for which
    Qt reads it. Only values checked to be ``a{sv}`` are sent, and only this process's own
    end may connect. A dictionary that does not come back in time fails, so that nothing
    waits for it forever."""

    def __init__(self, parent=None, timeout_s=TIMEOUT_MS / 1000):
        super().__init__(parent)
        self.timeout_s = timeout_s
        self.pending = {}  # number -> (done, failed, monotonic time sent)
        self.waiting = []  # dictionaries given before the private connection was ready
        self.numbers = count(1)
        self.peer = self.receiver = None
        self.decoded = self.expired = 0
        # A folder of its own for the socket, removed on close: libdbus leaves the socket
        # file behind. The runtime folder is the user's alone and is emptied at log-out.
        parent = os.environ.get("XDG_RUNTIME_DIR")
        self.folder = tempfile.mkdtemp(
            prefix="gmv-media-", dir=parent if parent and os.path.isdir(parent) else None
        )
        self.server = QDBusServer(f"unix:dir={self.folder}", self)
        self.server.newConnection.connect(self.accepted)
        self.name = f"gmv-media-decoder-{next(_names)}"
        self.client = QDBusConnection.connectToPeer(self.server.address(), self.name)
        self.problem = ""
        if not (self.server.isConnected() and self.client.isConnected()):
            reason = self.client.lastError().message() or self.server.lastError().message()
            self.problem = "the private connection for reading metadata could not be opened: " + (
                reason or "unknown reason"
            )
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.expire)
        self.timer.start(500)

    def accepted(self, connection):
        if self.peer is not None or self.server is None:  # only this process's own end
            QDBusConnection.disconnectFromPeer(connection.name())
            return
        self.peer = connection
        self.receiver = Receiver(connection, "", DECODER_PATH, DECODER_INTERFACE, DECODER_SIGNAL,
                                 self.got, "1decoded(int,QVariantMap)")  # fmt: skip
        if not self.receiver.connected:
            self.problem = "the private connection for reading metadata could not be used"
        waiting, self.waiting = self.waiting, []
        for argument, done, failed in waiting:
            self.read(argument, done, failed)

    def read(self, argument, done, failed):
        """``done(dict)`` with the ``a{sv}`` dictionary ``argument`` holds, or
        ``failed(name, message)``."""
        if self.problem:
            failed("decoder", self.problem)
            return
        if self.peer is None:
            self.waiting.append((argument, done, failed))
            return
        number = next(self.numbers) % 2**31 or next(self.numbers)
        self.pending[number] = (done, failed, time.monotonic())
        signal = QDBusMessage.createSignal(DECODER_PATH, DECODER_INTERFACE, DECODER_SIGNAL)
        signal.setArguments([number, argument])
        if not self.client.send(signal):
            self.pending.pop(number, None)
            failed("decoder", "the dictionary could not be sent to the decoder")

    def got(self, number, value):
        entry = self.pending.pop(number, None)
        if entry is not None:
            self.decoded += 1
            entry[0]({key: plain(item) for key, item in dict(value).items()})

    def expire(self):
        now = time.monotonic()
        for number in [
            n for n, (_, _, sent) in self.pending.items() if now - sent > self.timeout_s
        ]:
            _, failed, _ = self.pending.pop(number)
            self.expired += 1
            failed("decoder", "the metadata did not come back from the decoder in time")

    def dictionary(self, value, done, failed):
        """``done(dict)`` with the dictionary ``value`` is (a Python one, or an unread
        ``a{sv}``), its values unwrapped and the dictionaries among them read too (one level:
        ``Metadata`` in the properties). A value that is no dictionary is ``failed``."""
        value = plain(value)
        if isinstance(value, dict):
            self.inner({key: plain(item) for key, item in value.items()}, done, failed)
        elif is_dictionary(value):
            self.read(value, lambda read: self.inner(read, done, failed), failed)
        else:
            failed("unexpected type", f"expected a dictionary, got {value_type(value)}")

    def inner(self, values, done, failed):
        waiting = [key for key, item in values.items() if is_dictionary(item)]
        if not waiting:
            done(values)
            return
        left = set(waiting)

        def settled(key, read):
            if read is not None:
                values[key] = read
            left.discard(key)
            if not left:
                done(values)

        for key in waiting:
            self.read(
                values[key],
                lambda read, key=key: settled(key, read),
                lambda name, text, key=key: (failed(key, f"{name}: {text}"), settled(key, None)),
            )

    def close(self):
        """Close the private connection: its receiver first, then both ends."""
        self.timer.stop()
        self.pending.clear()
        self.waiting = []
        if self.receiver is not None:
            self.receiver.close()
            self.receiver = None
        if self.peer is not None:
            QDBusConnection.disconnectFromPeer(self.peer.name())
            self.peer = None
        QDBusConnection.disconnectFromPeer(self.name)
        server, self.server = self.server, None
        destroy(server)
        shutil.rmtree(self.folder, ignore_errors=True)


# -- one player ----------------------------------------------------------------------------------


class Link:
    """The connection to one player: its signals, its readings and its position queries.
    Reports reach the monitor in the order they arrived, even when some wait for
    ``Decoder``."""

    def __init__(self, backend, key):
        self.backend, self.key = backend, key
        self.replies = set()
        self.queue = deque()  # [values, origin, arrival, ready]
        self.asking = None  # monotonic time of the position query in flight
        self.failures_in_row = 0
        self.skipped = 0
        self.closed = False
        bus = backend.bus
        self.receivers = (
            Receiver(bus, key, PATH, PROPERTIES, "PropertiesChanged", self.changed),
            Receiver(bus, key, PATH, PLAYER, "Seeked", self.seeked),
        )
        self.connected = all(receiver.connected for receiver in self.receivers)

    @property
    def monitor(self):
        return self.backend.monitor

    @property
    def decoder(self):
        return self.backend.decoder

    def now(self):
        return self.monitor.clock()

    def message(self, interface, member, *arguments):
        message = QDBusMessage.createMethodCall(self.key, PATH, interface, member)
        message.setArguments(list(arguments))
        return message

    def ask(self, member, interface, done, where, *more):
        call(self, self.backend.bus, self.message(PROPERTIES, member, interface, *more),
             lambda arguments: None if self.closed else done(arguments[0] if arguments else None),
             lambda name, text: self.failed(where, name, text))  # fmt: skip

    def start(self):
        if not self.connected:
            self.monitor.failure(self.key, "signals", "could not subscribe to the player's signals")
        self.ask("GetAll", ROOT, self.identity, "identity")
        self.ask(
            "GetAll",
            PLAYER,
            lambda values: self.arrived(values, "query", self.now()),
            "player properties",
        )

    def identity(self, value):
        def read(values):
            if not self.closed:
                self.monitor.identity(
                    self.key, text(values.get("Identity")), text(values.get("DesktopEntry"))
                )

        self.decoder.dictionary(value, read, lambda name, text: self.failed("identity", name, text))

    def failed(self, where, name, message):
        if self.closed:
            return
        if name in (
            "org.freedesktop.DBus.Error.ServiceUnknown",
            "org.freedesktop.DBus.Error.NameHasNoOwner",
        ):
            self.backend.vanish(self.key)  # gone before it answered
            return
        self.monitor.failure(self.key, where, f"{name}: {message}")

    # -- signals ---------------------------------------------------------------------------------

    def changed(self, message):
        if self.closed:
            return
        arrival = self.now()
        arguments = list(message.arguments())
        interface = arguments[0] if arguments else None
        if len(arguments) < 2 or not isinstance(interface, str):
            self.monitor.failure(
                self.key, "PropertiesChanged", f"unexpected values ({message.signature()})"
            )
            return
        if interface == ROOT:
            self.identity(arguments[1])
            return
        if interface != PLAYER:
            return
        invalidated = arguments[2] if len(arguments) > 2 else []
        # Properties said to have changed without their value are read again.
        for name in invalidated if isinstance(invalidated, list) else ():
            if name in EXPECTED:
                self.ask("Get", PLAYER, lambda value, name=name: self.arrived({name: value}, "signal", self.now()),
                         name, name)  # fmt: skip
        self.arrived(arguments[1], "signal", arrival)

    def seeked(self, message):
        if self.closed:
            return
        arguments = message.arguments()
        position = plain(arguments[0]) if arguments else None
        if isinstance(position, int) and not isinstance(position, bool):
            self.monitor.seeked(self.key, position / 1e6, self.now())
        else:
            self.monitor.failure(
                self.key,
                "Seeked",
                f"a Seeked signal without a usable position ({message.signature()})",
            )

    # -- in order ----------------------------------------------------------------------------------

    def arrived(self, value, origin, arrival):
        """Queue a report of properties; it reaches the monitor once read, in order."""
        if self.closed:
            return
        entry = [None, origin, arrival, False]
        self.queue.append(entry)

        def read(values):
            entry[0], entry[3] = values, True
            self.flush()

        def unreadable(name, text):
            self.failed("properties", name, text)
            if not entry[3]:
                read({})

        self.decoder.dictionary(value, read, unreadable)

    def flush(self):
        while self.queue and self.queue[0][3] and not self.closed:
            values, origin, arrival, _ = self.queue.popleft()
            self.monitor.properties(
                self.key, player_values(values, origin == "query"), origin=origin, now=arrival
            )

    # -- position ------------------------------------------------------------------------------

    def ask_position(self, scheduled=False):
        if self.closed or self.asking is not None:
            return
        if scheduled and self.failures_in_row >= FAILURES_BEFORE_BACKOFF:
            self.skipped += 1
            if self.skipped % 10:
                return
        sent = self.asking = self.now()
        self.monitor.query_sent(self.key, sent)
        call(self, self.backend.bus, self.message(PROPERTIES, "Get", PLAYER, "Position"),
             lambda arguments: self.position(plain(arguments[0]) if arguments else None, sent),
             self.position_failed)  # fmt: skip

    def position(self, value, sent):
        self.asking = None
        if self.closed:
            return
        if isinstance(value, int) and not isinstance(value, bool):
            self.failures_in_row = 0
            self.monitor.position(self.key, value / 1e6, sent, self.now())
        else:
            self.position_failed("unexpected type", f"Position was {value_type(value)}")

    def position_failed(self, name, message):
        self.asking = None
        if self.closed:
            return
        self.failures_in_row += 1
        self.failed("Position", name, message)

    def close(self):
        self.closed = True
        for receiver in self.receivers:
            receiver.close()
        self.queue.clear()


# -- every player --------------------------------------------------------------------------------


class MprisBackend(QObject):
    """Every MPRIS player on one bus, reported to a ``MediaMonitor``. ``stop`` must be
    called before the bus connection is closed (see the rules above)."""

    name = NAME

    def __init__(self, bus, poll_s=POLL_S, parent=None):
        super().__init__(parent)
        self.bus = bus
        self.poll_s = poll_s
        self.monitor = None
        self.links = {}
        self.replies = set()
        self.decoder = None
        self.watch = None
        self.stopped = False
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll)

    def start(self, monitor):
        self.monitor = monitor
        monitor.backend = self
        self.decoder = Decoder(self)
        if self.decoder.problem:
            monitor.failure(None, "metadata decoder", self.decoder.problem)
        self.watch = Receiver(
            self.bus, BUS_SERVICE, BUS_PATH, BUS_INTERFACE, "NameOwnerChanged", self.owner_changed
        )
        if not self.watch.connected:
            monitor.failure(
                None, "NameOwnerChanged", "cannot watch players appearing and disappearing"
            )
        message = QDBusMessage.createMethodCall(BUS_SERVICE, BUS_PATH, BUS_INTERFACE, "ListNames")
        call(self, self.bus, message, lambda arguments: self.listed(arguments[0] if arguments else []),
             lambda name, text: monitor.failure(None, "ListNames", f"{name}: {text}"))  # fmt: skip
        self.timer.start(round(self.poll_s * 1000))

    def listed(self, names):
        if not isinstance(names, list) or self.stopped:
            return
        for name in sorted(n for n in names if isinstance(n, str) and n.startswith(PREFIX)):
            self.appear(name, None)
            message = QDBusMessage.createMethodCall(
                BUS_SERVICE, BUS_PATH, BUS_INTERFACE, "GetNameOwner"
            )
            message.setArguments([name])
            call(self, self.bus, message, lambda arguments, name=name: self.owned(name, arguments))

    def owned(self, name, arguments):
        owner = arguments[0] if arguments and isinstance(arguments[0], str) else None
        if name in self.links and not self.stopped and owner:
            self.monitor.appeared(name, owner)

    def owner_changed(self, message):
        arguments = list(message.arguments())
        if self.stopped or len(arguments) != 3 or not all(isinstance(a, str) for a in arguments):
            return
        name, old, new = arguments
        if not name.startswith(PREFIX):
            return
        if old:
            self.vanish(name)
        if new:
            self.appear(name, new)

    def appear(self, name, owner):
        if name in self.links:
            return
        link = self.links[name] = Link(self, name)
        self.monitor.appeared(name, owner, self.monitor.clock())
        link.start()

    def vanish(self, name):
        link = self.links.pop(name, None)
        if link is None:
            return
        link.close()
        self.monitor.vanished(name, self.monitor.clock())

    def request_position(self, key):
        link = self.links.get(key)
        if link is not None:
            link.ask_position()

    def poll(self):
        for key in self.monitor.poll_targets():
            link = self.links.get(key)
            if link is not None:
                link.ask_position(scheduled=True)

    def stop(self):
        """Stop following players and delete every receiver, so that the connections can
        close safely."""
        if self.stopped:
            return
        self.stopped = True
        self.timer.stop()
        if self.watch is not None:
            self.watch.close()
            self.watch = None
        for name in list(self.links):
            self.links.pop(name).close()
        if self.decoder is not None:
            self.decoder.close()
            self.decoder = None
